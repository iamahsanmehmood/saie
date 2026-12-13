"""core/construction_checks.py — Offline sourced construction rule checks for `.skp` models.

Reads `.skp` models through SAIE's offline OpenSKP file-mode layer (no running
SketchUp instance, no WebSocket bridge) and evaluates framing geometry against
machine-readable public rule tables under ``rules/*.json`` (bundled inside
``su_mcp_bridge/_bundled_rules/`` for wheel installations).

Scope boundary:
    Checks and vocabulary ONLY. Nothing in this module generates structural
    framing automatically, sizes members for load, or contains proprietary or
    paid-product framing rules. Every rule threshold comes from a cited public
    standard (AISI S230-19, AISI S240-20, HUD Residential Structural Design
    Guide 2017 Edition, CMHC Canadian Wood-Frame House Construction 2014
    Revised Edition) and every violation is reported as an advisory warning.
"""

from __future__ import annotations

import json
import math
import pathlib
from typing import Any

from su_mcp_bridge.core.file_mode import file_info, file_tree
from su_mcp_bridge.core.jurisdictions import (
    list_supported_jurisdictions,
    resolve_jurisdiction,
    rule_matches_jurisdiction,
)

# ---------------------------------------------------------------------------
# Constants & valid filters
# ---------------------------------------------------------------------------

REQUIRED_RULE_FIELDS = (
    "rule_id",
    "system",
    "material_system",
    "jurisdiction",
    "category",
    "parameter",
    "description",
    "comparison",
    "value",
    "unit",
    "condition",
    "source",
    "edition",
    "section",
)

VALID_LIST_SYSTEMS = frozenset(
    {
        "all",
        "lgs_wall",
        "timber_wall",
        "floor",
        "roof",
        "openings",
        "lgs",
        "timber",
        "concrete",
        "concrete_slab",
        "concrete_footing",
        "concrete_wall",
        "concrete_rebar",
        "masonry",
        "masonry_wall",
        "masonry_openings",
    }
)

VALID_LIST_CATEGORIES = frozenset(
    {
        "all",
        "spacing",
        "size",
        "clearance",
        "bearing",
        "alignment",
        "deflection",
        "presence",
        "ratio",
    }
)

VALID_CONCRETE_EXPOSURES = frozenset(
    {
        "earth_cast",
        "formed_exposed_large",
        "formed_exposed_small",
        "interior",
    }
)
VALID_CONCRETE_WALL_TYPES = frozenset({"reinforced", "plain"})
VALID_CONCRETE_SLAB_CODES = frozenset({"irc", "cmhc"})
VALID_MASONRY_WALL_TYPES = frozenset(
    {
        "bearing_solid",
        "bearing_hollow",
        "nonbearing_exterior",
        "nonbearing_interior",
    }
)

VALID_WALL_SYSTEMS = frozenset({"lgs_wall", "timber_wall", "timber_wall_us"})

VALID_MEMBER_SYSTEMS = frozenset(
    {
        "lgs_wall",
        "timber_wall",
        "timber_wall_us",
        "lgs_floor",
        "timber_floor",
        "lgs_roof",
        "timber_roof",
        "floor",
        "roof",
    }
)

# Minimum vertical height (mm) for an untagged geometry-fallback member to be
# considered a vertical wall stud when no naming/tag metadata is present.
_GEOM_FALLBACK_STUD_MIN_HEIGHT_MM = 1200.0
_GEOM_FALLBACK_STUD_MAX_SECTION_MM = 300.0
_GEOM_FALLBACK_HORIZ_MIN_LEN_MM = 1200.0
_GEOM_FALLBACK_HORIZ_MAX_HEIGHT_MM = 450.0


# ---------------------------------------------------------------------------
# Rule table discovery and loading
# ---------------------------------------------------------------------------


def get_rules_dir() -> pathlib.Path:
    """Locate the ``rules`` directory (repo root first, wheel bundle fallback)."""
    pkg_root = pathlib.Path(__file__).resolve().parent.parent  # su_mcp_bridge/
    repo_candidate = pkg_root.parent.parent / "rules"
    if repo_candidate.is_dir():
        return repo_candidate
    bundled = pkg_root / "_bundled_rules"
    if bundled.is_dir():
        return bundled
    raise FileNotFoundError(f"SAIE rules directory not found at {repo_candidate} or {bundled}")


def _validate_rule_row(row: dict[str, Any], table_file: pathlib.Path) -> dict[str, Any]:
    """Validate that a rule row carries every required field and a public source."""
    if not isinstance(row, dict):
        raise ValueError(f"Rule row in {table_file} must be a JSON object")
    for field in REQUIRED_RULE_FIELDS:
        if field not in row:
            raise ValueError(f"Rule row in {table_file} is missing required field {field!r}")
        val = row[field]
        if field == "value":
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise ValueError(
                    f"Rule {row.get('rule_id')!r} in {table_file} has non-numeric/non-finite value: {val!r}"
                )
        elif field == "jurisdiction":
            if (
                not isinstance(val, list)
                or not val
                or not all(isinstance(item, str) and item.strip() for item in val)
            ):
                raise ValueError(
                    f"Rule {row.get('rule_id')!r} in {table_file} must have a non-empty list of "
                    f"jurisdiction codes, got {val!r}"
                )
        elif not isinstance(val, str) or not val.strip():
            raise ValueError(
                f"Rule {row.get('rule_id')!r} in {table_file} has empty required string field {field!r}"
            )
    return dict(row)


def load_rule_tables(
    rules_dir: pathlib.Path | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Load and validate all sourced rule tables from ``rules/*.json``.

    Skips ``jurisdictions.json`` (loaded separately by ``core/jurisdictions.py``).
    Returns ``(rules, table_filenames)``.
    """
    root = rules_dir if rules_dir is not None else get_rules_dir()
    if not root.is_dir():
        raise FileNotFoundError(f"Rules directory not found: {root}")

    all_rules: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    table_names: list[str] = []

    for json_file in sorted(root.glob("*.json")):
        if json_file.name == "jurisdictions.json":
            continue
        payload = json.loads(json_file.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
            raise ValueError(f"Rule table {json_file} must be a JSON object with a 'rules' list")
        table_id = str(payload.get("table_id") or json_file.stem)
        table_names.append(json_file.name)
        for raw_row in payload["rules"]:
            row = _validate_rule_row(raw_row, json_file)
            rid = row["rule_id"]
            if rid in seen_ids:
                raise ValueError(f"Duplicate rule_id {rid!r} in {json_file}")
            seen_ids.add(rid)
            row["table_id"] = table_id
            all_rules.append(row)

    return all_rules, table_names


def _rules_by_id(rules_dir: pathlib.Path | None = None) -> dict[str, dict[str, Any]]:
    rules, _ = load_rule_tables(rules_dir)
    return {r["rule_id"]: r for r in rules}


def _resolve_check_location(
    location: str | None,
    rules_dir: pathlib.Path | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, Any] | None]:
    """Resolve optional ``location`` for check tools without ever guessing a jurisdiction."""
    if location is None or not str(location).strip():
        return (
            None,
            {
                "location_specified": False,
                "jurisdiction": None,
                "location_notice": (
                    "No project location was specified — SAIE did not guess a jurisdiction. "
                    "Pass location (e.g. 'US', 'Canada', 'Australia', 'New Zealand', 'UK', 'EU') "
                    "to apply rules for the project's jurisdiction, or call "
                    "standards_lookup(location, system) first. Every rule row and warning below "
                    "labels its own source jurisdiction."
                ),
            },
            None,
        )

    entry, disambig = resolve_jurisdiction(str(location), rules_dir=rules_dir)
    if entry is None:
        return (
            None,
            {},
            {
                "error": (
                    f"Unknown project location {location!r}. SAIE does not guess building code "
                    "jurisdictions. Pass a supported country or state/province, or omit location."
                ),
                "supported_jurisdictions": list_supported_jurisdictions(rules_dir),
            },
        )

    meta: dict[str, Any] = {
        "location_specified": True,
        "jurisdiction": {
            "code": entry["code"],
            "country": entry["country"],
            "subdivision": entry.get("subdivision"),
            "rule_table_jurisdictions": list(entry.get("rule_table_jurisdictions", [])),
        },
        "local_amendments_warning": entry["local_amendments_warning"],
    }
    if disambig:
        meta["disambiguation_note"] = disambig
    return entry, meta, None


def _rule_for_location(
    rule: dict[str, Any] | None,
    jur_entry: dict[str, Any] | None,
    skipped: list[str],
) -> dict[str, Any] | None:
    """Return ``rule`` if it applies to ``jur_entry`` (or no location filter), else skip it."""
    if rule is None:
        return None
    if jur_entry is None or rule_matches_jurisdiction(rule, jur_entry):
        return rule
    rid = str(rule["rule_id"])
    if rid not in skipped:
        skipped.append(rid)
    return None


def _attach_location_meta(
    result: dict[str, Any],
    loc_meta: dict[str, Any],
    jur_entry: dict[str, Any] | None,
    rules_checked: list[str],
    skipped: list[str],
    system_hint: str,
) -> dict[str, Any]:
    """Attach jurisdiction metadata and honest no-bundled-rules notices to a check response."""
    result.update(loc_meta)
    if skipped:
        result["skipped_rules_not_in_jurisdiction"] = skipped
    if jur_entry is not None and not rules_checked and skipped:
        result["location_notice"] = (
            f"SAIE currently bundles no free-to-read automated rule rows in rules/*.json "
            f"matching {jur_entry['code']} for {system_hint!r}; skipped foreign-jurisdiction "
            f"rules ({', '.join(skipped)}) instead of guessing. Call "
            f"standards_lookup(location={jur_entry['code']!r}, system={system_hint!r}) "
            "to see the governing local standards."
        )
    return result


def _make_warning(
    rule: dict[str, Any],
    *,
    message: str,
    measured: float | int | dict[str, Any] | list[Any],
    limit: float | int | None = None,
    members: list[str] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a uniform advisory warning backed by a sourced rule row."""
    warn: dict[str, Any] = {
        "severity": "warning",
        "rule_id": rule["rule_id"],
        "system": rule["system"],
        "jurisdiction": list(rule["jurisdiction"]),
        "category": rule["category"],
        "parameter": rule["parameter"],
        "measured": measured,
        "limit": rule["value"] if limit is None else limit,
        "unit": rule["unit"],
        "comparison": rule["comparison"],
        "message": message,
        "source": rule["source"],
        "edition": rule["edition"],
        "section": rule["section"],
    }
    if rule.get("url"):
        warn["url"] = rule["url"]
    if members:
        warn["members"] = members
    if context:
        warn["context"] = context
    return warn


# ---------------------------------------------------------------------------
# Tool 1: check_rules_list
# ---------------------------------------------------------------------------


def check_rules_list(
    system: str = "all",
    category: str = "all",
    location: str | None = None,
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Return SAIE's sourced public construction rule tables filtered by system/category/location."""
    norm_sys = (system or "all").strip().lower()
    norm_cat = (category or "all").strip().lower()

    if norm_sys not in VALID_LIST_SYSTEMS:
        return {
            "error": (f"Unknown system {system!r}. Valid systems: {sorted(VALID_LIST_SYSTEMS)}.")
        }
    if norm_cat not in VALID_LIST_CATEGORIES:
        return {
            "error": (
                f"Unknown category {category!r}. Valid categories: {sorted(VALID_LIST_CATEGORIES)}."
            )
        }

    try:
        root = rules_dir if rules_dir is not None else get_rules_dir()
        all_rules, table_names = load_rule_tables(root)
    except Exception as exc:
        return {"error": f"Failed to load construction rule tables: {exc}"}

    jur_entry, loc_meta, loc_err = _resolve_check_location(location, rules_dir=root)
    if loc_err is not None:
        return loc_err

    filtered: list[dict[str, Any]] = []
    for row in all_rules:
        if norm_sys != "all":
            if norm_sys in ("lgs", "timber"):
                if row["material_system"] not in (norm_sys, "both"):
                    continue
            elif norm_sys in ("concrete", "masonry"):
                if row["material_system"] != norm_sys:
                    continue
            elif row["system"] != norm_sys:
                continue
        if norm_cat != "all" and row["category"] != norm_cat:
            continue
        if jur_entry is not None and not rule_matches_jurisdiction(row, jur_entry):
            continue
        filtered.append(row)

    result: dict[str, Any] = {
        "status": "ok",
        "scope_notice": (
            "Advisory reference rules from public standards only; SAIE checks models and "
            "never generates structural framing automatically."
        ),
        "tables_loaded": table_names,
        "filter": {
            "system": norm_sys,
            "category": norm_cat,
            "location": jur_entry["code"] if jur_entry is not None else None,
        },
        "total_rules": len(all_rules),
        "returned": len(filtered),
        "rules": filtered,
    }
    result.update(loc_meta)
    if jur_entry is not None and not filtered:
        result["location_notice"] = (
            f"No bundled free-to-read rule rows in rules/*.json match location "
            f"{jur_entry['code']!r} with system={norm_sys!r}, category={norm_cat!r}. "
            "Call standards_lookup(location, system) to see the governing local standards."
        )
    return result


# ---------------------------------------------------------------------------
# Shared geometry & member-extraction helpers (offline via file_info/file_tree)
# ---------------------------------------------------------------------------


def _node_box(node: dict[str, Any]) -> tuple[float, float, float, float, float, float] | None:
    bounds = node.get("bounds_mm")
    if not bounds:
        return None
    mn = bounds.get("min")
    mx = bounds.get("max")
    if not mn or not mx or len(mn) != 3 or len(mx) != 3:
        return None
    return (
        float(mn[0]),
        float(mx[0]),
        float(mn[1]),
        float(mx[1]),
        float(mn[2]),
        float(mx[2]),
    )


def _box_dims(box: tuple[float, float, float, float, float, float]) -> tuple[float, float, float]:
    return (box[1] - box[0], box[3] - box[2], box[5] - box[4])


def _aabb_interior_overlap(
    box_a: tuple[float, float, float, float, float, float],
    box_b: tuple[float, float, float, float, float, float],
    tol_mm: float = 1.0,
) -> tuple[float, float, float] | None:
    """Return ``(ox, oy, oz)`` when two AABBs overlap strictly beyond *tol_mm* on all 3 axes."""
    ox = min(box_a[1], box_b[1]) - max(box_a[0], box_b[0])
    oy = min(box_a[3], box_b[3]) - max(box_a[2], box_b[2])
    oz = min(box_a[5], box_b[5]) - max(box_a[4], box_b[4])
    if ox > tol_mm and oy > tol_mm and oz > tol_mm:
        return (round(ox, 2), round(oy, 2), round(oz, 2))
    return None


def _matrix4x4_det3(mat4: list[list[float]] | None) -> float:
    if not mat4 or len(mat4) < 3:
        return 1.0
    a, b, c = mat4[0][0], mat4[0][1], mat4[0][2]
    d, e, f = mat4[1][0], mat4[1][1], mat4[1][2]
    g, h, i = mat4[2][0], mat4[2][1], mat4[2][2]
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def _load_leaf_members(
    path: str,
    *,
    include_hidden: bool = False,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any] | None]:
    """Read a ``.skp`` file offline and return ``(info, leaf_nodes, error_dict)``."""
    info = file_info(path)
    if "error" in info:
        return None, [], info

    tree = file_tree(path)
    if "error" in tree:
        return None, [], tree

    leaves: list[dict[str, Any]] = []
    for node in tree.get("nodes", []):
        if not include_hidden and node.get("hidden"):
            continue
        counts = node.get("counts") or {}
        if counts.get("faces", 0) <= 0:
            continue
        if counts.get("children", 0) > 0:
            continue
        box = _node_box(node)
        if box is None:
            continue
        dx, dy, dz = _box_dims(box)
        if dx <= 0.0 and dy <= 0.0 and dz <= 0.0:
            continue
        enriched = dict(node)
        enriched["_box"] = box
        enriched["_dims"] = (dx, dy, dz)
        enriched["_role"] = _classify_member(node, box)
        leaves.append(enriched)

    return info, leaves, None


def _classify_member(
    node: dict[str, Any],
    box: tuple[float, float, float, float, float, float],
) -> str:
    """Classify a placed leaf `.skp` member into a construction framing role."""
    tag = str(node.get("tag") or "").lower()
    name_blob = (
        f"{node.get('name', '')} {node.get('instance_name', '')} {node.get('definition_name', '')}"
    ).lower()
    combined = f"{tag} {name_blob}"
    dx, dy, dz = _box_dims(box)

    # 1. Explicit short infill studs (cripples) must be excluded from full-height stud checks.
    if "cripple" in combined:
        return "cripple"

    # 2. Horizontal headers / lintels and window sills.
    if "header" in name_blob or "lintel" in name_blob:
        return "header"
    if "sill" in name_blob and "plate" not in name_blob:
        return "sill"
    if "header" in tag and "sill" not in tag:
        return "header"
    if "headers_sills" in tag or ("header" in tag and "sill" in tag):
        if "sill" in name_blob:
            return "sill"
        return "header" if box[5] > 1200.0 else "sill"

    # 3. Horizontal tracks, plates, rim joists/tracks.
    if any(
        tok in combined
        for tok in (
            "track",
            "plate",
            "rim_joist",
            "rim joist",
            "band_joist",
            "band joist",
            "rim_track",
            "rim track",
        )
    ):
        return "track_plate"

    # 4. Noggins, blocking, bridging, bracing.
    if any(
        tok in combined for tok in ("noggin", "dwang", "blocking", "bridging", "brace", "strap")
    ):
        return "noggin"

    # 5. Roof framing members (check before generic joist so ceiling_joist maps to roof).
    if any(
        tok in combined
        for tok in (
            "rafter",
            "truss",
            "ceiling_joist",
            "ceiling joist",
            "collar_tie",
            "collar tie",
            "ridge",
            "purlin",
            "batten",
        )
    ):
        return "roof_member"

    # 6. Floor joists and bearers/girders.
    if "joist" in combined:
        return "joist"
    if any(tok in combined for tok in ("bearer", "girder", "floor_beam")):
        return "beam"

    # 7. Opening placeholder volumes (excluding framing members checked above).
    if any(tok in combined for tok in ("opening", "aperture", "rough_open")) and not any(
        tok in name_blob for tok in ("stud", "jamb", "king", "jack", "trimmer")
    ):
        return "opening_box"
    if any(tok in combined for tok in ("door", "window")) and not any(
        tok in name_blob
        for tok in ("stud", "jamb", "king", "jack", "trimmer", "header", "lintel", "sill")
    ):
        return "opening_box"

    # 8. Vertical wall studs (jack/trimmer, king, or common/jamb stud).
    if "jack" in name_blob or "trimmer" in name_blob:
        return "jack_stud"
    if "king" in name_blob:
        return "king_stud"
    if "stud" in combined or "jamb" in name_blob:
        return "stud"

    # 9. Non-framing architectural elements to ignore in geometry fallback.
    if any(
        tok in combined
        for tok in ("slab", "sheathing", "cladding", "lining", "gypsum", "roof_deck")
    ):
        return "other"

    # 10. Geometry fallback for untagged vertical studs.
    horiz_max = max(dx, dy)
    if (
        dz >= _GEOM_FALLBACK_STUD_MIN_HEIGHT_MM
        and horiz_max <= _GEOM_FALLBACK_STUD_MAX_SECTION_MM
        and horiz_max > 0.0
        and dz >= 4.0 * horiz_max
    ):
        return "stud"

    # 11. Geometry fallback for untagged long horizontal framing members.
    if (
        horiz_max >= _GEOM_FALLBACK_HORIZ_MIN_LEN_MM
        and min(dx, dy) <= 150.0
        and dz <= _GEOM_FALLBACK_HORIZ_MAX_HEIGHT_MM
    ):
        return "horizontal_member"

    return "other"


def _stud_wall_axis(
    stud: dict[str, Any],
    forced_axis: str,
    fallback_axis: str,
) -> str:
    """Return ``'x'`` or ``'y'`` for the wall run direction of a vertical stud."""
    if forced_axis in ("x", "y"):
        return forced_axis
    dx, dy, _dz = stud["_dims"]
    # Wall stud cross-section has thin flange/thickness along the wall length
    # and deeper web across the wall thickness.
    if dy > dx * 1.15:
        return "x"
    if dx > dy * 1.15:
        return "y"
    return fallback_axis


def _model_fallback_axis(members: list[dict[str, Any]]) -> str:
    if not members:
        return "x"
    xs0 = [m["_box"][0] for m in members]
    xs1 = [m["_box"][1] for m in members]
    ys0 = [m["_box"][2] for m in members]
    ys1 = [m["_box"][3] for m in members]
    return "x" if (max(xs1) - min(xs0)) >= (max(ys1) - min(ys0)) else "y"


def _axis_coords(
    box: tuple[float, float, float, float, float, float],
    axis: str,
) -> tuple[float, float, float, float, float, float]:
    """Return ``(along_min, along_max, perp_min, perp_max, z_min, z_max)``."""
    if axis == "x":
        return (box[0], box[1], box[2], box[3], box[4], box[5])
    return (box[2], box[3], box[0], box[1], box[4], box[5])


def _cluster_by_plane_and_storey(
    members: list[dict[str, Any]],
    axis: str,
    plane_tol_mm: float = 160.0,
    storey_tol_mm: float = 600.0,
) -> list[list[dict[str, Any]]]:
    """Cluster framing members belonging to the same wall run / storey level."""
    ordered = sorted(
        members,
        key=lambda m: (
            (_axis_coords(m["_box"], axis)[2] + _axis_coords(m["_box"], axis)[3]) * 0.5,
            m["_box"][4],
            (_axis_coords(m["_box"], axis)[0] + _axis_coords(m["_box"], axis)[1]) * 0.5,
        ),
    )
    clusters: list[list[dict[str, Any]]] = []
    for member in ordered:
        _, _, p0, p1, z0, _ = _axis_coords(member["_box"], axis)
        p_mid = 0.5 * (p0 + p1)
        placed = False
        for cluster in clusters:
            ref_coords = [_axis_coords(c["_box"], axis) for c in cluster]
            ref_p = sum(0.5 * (rc[2] + rc[3]) for rc in ref_coords) / len(ref_coords)
            ref_z = min(rc[4] for rc in ref_coords)
            if abs(p_mid - ref_p) <= plane_tol_mm and abs(z0 - ref_z) <= storey_tol_mm:
                cluster.append(member)
                placed = True
                break
        if not placed:
            clusters.append([member])
    return clusters


def _bay_is_bridged_by_opening(
    a_max: float,
    b_min: float,
    wall_p_min: float,
    wall_p_max: float,
    wall_z_min: float,
    wall_z_max: float,
    axis: str,
    headers_and_openings: list[dict[str, Any]],
) -> bool:
    """Return True if a header or opening box bridges the bay between two studs."""
    gap = b_min - a_max
    if gap <= 0.0:
        return False
    for item in headers_and_openings:
        h0, h1, hp0, hp1, hz0, hz1 = _axis_coords(item["_box"], axis)
        # Same wall plane & overlapping vertical wall elevation
        perp_overlap = min(wall_p_max, hp1) - max(wall_p_min, hp0)
        z_overlap = min(wall_z_max, hz1) - max(wall_z_min, hz0)
        if perp_overlap <= 0.0 or z_overlap <= 0.0:
            continue
        span_overlap = min(b_min, h1) - max(a_max, h0)
        if span_overlap >= 0.7 * gap:
            return True
    return False


# ---------------------------------------------------------------------------
# Tool 2: check_stud_spacing
# ---------------------------------------------------------------------------


def check_stud_spacing(
    path: str,
    system: str = "lgs_wall",
    max_spacing_mm: float | None = None,
    wall_axis: str = "auto",
    tolerance_mm: float = 15.0,
    include_hidden: bool = False,
    location: str | None = None,
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Check wall stud on-center spacing (and LGS height limit) on a `.skp` file offline."""
    norm_sys = (system or "lgs_wall").strip().lower()
    if norm_sys not in VALID_WALL_SYSTEMS:
        return {
            "error": (
                f"Unknown wall system {system!r}. Valid systems: {sorted(VALID_WALL_SYSTEMS)}."
            )
        }
    norm_axis = (wall_axis or "auto").strip().lower()
    if norm_axis not in ("auto", "x", "y"):
        return {"error": f"Invalid wall_axis {wall_axis!r}; expected 'auto', 'x', or 'y'."}
    if tolerance_mm < 0.0 or not math.isfinite(tolerance_mm):
        return {"error": f"tolerance_mm must be a finite number >= 0, got {tolerance_mm!r}"}
    if max_spacing_mm is not None and (max_spacing_mm <= 0.0 or not math.isfinite(max_spacing_mm)):
        return {"error": f"max_spacing_mm must be a finite number > 0, got {max_spacing_mm!r}"}

    try:
        rules_map = _rules_by_id(rules_dir)
    except Exception as exc:
        return {"error": f"Failed to load construction rule tables: {exc}"}

    jur_entry, loc_meta, loc_err = _resolve_check_location(location, rules_dir=rules_dir)
    if loc_err is not None:
        return loc_err

    info, leaves, err = _load_leaf_members(path, include_hidden=include_hidden)
    if err is not None or info is None:
        return err or {"error": "Unable to inspect .skp file."}

    skipped_rules: list[str] = []
    if norm_sys == "lgs_wall":
        spacing_rule = _rule_for_location(
            rules_map["LGS-WALL-SPACING-MAX"], jur_entry, skipped_rules
        )
        height_rule: dict[str, Any] | None = _rule_for_location(
            rules_map["LGS-WALL-HEIGHT-MAX"], jur_entry, skipped_rules
        )
    elif norm_sys == "timber_wall":
        if jur_entry is not None and rule_matches_jurisdiction(
            rules_map["TIMBER-WALL-SPACING-MAX-US"], jur_entry
        ):
            spacing_rule = rules_map["TIMBER-WALL-SPACING-MAX-US"]
        else:
            spacing_rule = _rule_for_location(
                rules_map["TIMBER-WALL-SPACING-MAX-METRIC"], jur_entry, skipped_rules
            )
        height_rule = None
    else:
        spacing_rule = _rule_for_location(
            rules_map["TIMBER-WALL-SPACING-MAX-US"], jur_entry, skipped_rules
        )
        height_rule = None

    effective_max_mm: float | None = (
        float(max_spacing_mm)
        if max_spacing_mm is not None
        else (float(spacing_rule["value"]) if spacing_rule is not None else None)
    )
    rules_checked: list[str] = []
    if spacing_rule is not None:
        rules_checked.append(spacing_rule["rule_id"])
    if height_rule is not None:
        rules_checked.append(height_rule["rule_id"])

    # Collect vertical studs (common, king, jack/trimmer); exclude short cripples.
    stud_roles = {"stud", "king_stud", "jack_stud"}
    all_studs = [n for n in leaves if n["_role"] in stud_roles]
    headers_and_openings = [n for n in leaves if n["_role"] in ("header", "opening_box")]

    fallback_axis = _model_fallback_axis(all_studs or leaves)
    by_axis: dict[str, list[dict[str, Any]]] = {"x": [], "y": []}
    for stud in all_studs:
        ax = _stud_wall_axis(stud, norm_axis, fallback_axis)
        by_axis[ax].append(stud)

    warnings: list[dict[str, Any]] = []
    walls_report: list[dict[str, Any]] = []
    all_regular_spacings: list[float] = []

    wall_idx = 0
    for ax in ("x", "y"):
        if not by_axis[ax]:
            continue
        clusters = _cluster_by_plane_and_storey(by_axis[ax], ax)
        for cluster in clusters:
            wall_idx += 1
            cluster.sort(
                key=lambda s: (
                    0.5 * (_axis_coords(s["_box"], ax)[0] + _axis_coords(s["_box"], ax)[1]),
                    s["_box"][4],
                )
            )
            coords = [_axis_coords(s["_box"], ax) for s in cluster]
            wall_p_min = min(c[2] for c in coords)
            wall_p_max = max(c[3] for c in coords)
            wall_z_min = min(c[4] for c in coords)
            wall_z_max = max(c[5] for c in coords)
            plane_mm = round(0.5 * (wall_p_min + wall_p_max), 2)

            bays: list[dict[str, Any]] = []
            for i in range(len(cluster) - 1):
                s_a, s_b = cluster[i], cluster[i + 1]
                a0, a1, _, _, _, _ = _axis_coords(s_a["_box"], ax)
                b0, b1, _, _, _, _ = _axis_coords(s_b["_box"], ax)
                w_a = a1 - a0
                w_b = b1 - b0
                c_a = 0.5 * (a0 + a1)
                c_b = 0.5 * (b0 + b1)
                spacing_mm = round(c_b - c_a, 2)
                clear_gap_mm = round(b0 - a1, 2)

                # Built-up / packed / king+jack abutting pair
                if spacing_mm <= max(w_a, w_b) * 1.5 + 5.0:
                    bay_type = "built_up_pair"
                elif _bay_is_bridged_by_opening(
                    a1,
                    b0,
                    wall_p_min,
                    wall_p_max,
                    wall_z_min,
                    wall_z_max,
                    ax,
                    headers_and_openings,
                ):
                    bay_type = "opening_span"
                else:
                    bay_type = "regular_bay"
                    all_regular_spacings.append(spacing_mm)
                    if (
                        spacing_rule is not None
                        and effective_max_mm is not None
                        and spacing_mm > effective_max_mm + tolerance_mm
                    ):
                        warnings.append(
                            _make_warning(
                                spacing_rule,
                                message=(
                                    f"Wall run #{wall_idx} (axis={ax.upper()}, plane={plane_mm} mm): "
                                    f"stud center-to-center spacing {spacing_mm} mm between "
                                    f"{s_a['path']!r} and {s_b['path']!r} exceeds limit "
                                    f"{effective_max_mm} mm (tolerance {tolerance_mm} mm)."
                                ),
                                measured=spacing_mm,
                                limit=effective_max_mm,
                                members=[s_a["path"], s_b["path"]],
                                context={
                                    "wall_run": wall_idx,
                                    "wall_axis": ax,
                                    "plane_mm": plane_mm,
                                    "clear_gap_mm": clear_gap_mm,
                                    "tolerance_mm": tolerance_mm,
                                    "limit_overridden": max_spacing_mm is not None,
                                },
                            )
                        )

                bays.append(
                    {
                        "from_member": s_a["path"],
                        "to_member": s_b["path"],
                        "center_to_center_mm": spacing_mm,
                        "clear_gap_mm": clear_gap_mm,
                        "bay_type": bay_type,
                    }
                )

            # Prescriptive stud height check (AISI S230-19 Table A4-1)
            if height_rule is not None:
                h_limit = float(height_rule["value"])
                for stud in cluster:
                    dz = round(stud["_dims"][2], 2)
                    if dz > h_limit + tolerance_mm:
                        warnings.append(
                            _make_warning(
                                height_rule,
                                message=(
                                    f"Stud {stud['path']!r} height {dz} mm exceeds prescriptive "
                                    f"wall stud height limit {h_limit} mm "
                                    f"(tolerance {tolerance_mm} mm)."
                                ),
                                measured=dz,
                                limit=h_limit,
                                members=[stud["path"]],
                                context={"wall_run": wall_idx, "tolerance_mm": tolerance_mm},
                            )
                        )

            walls_report.append(
                {
                    "wall_run": wall_idx,
                    "axis": ax,
                    "plane_mm": plane_mm,
                    "stud_count": len(cluster),
                    "stud_paths": [s["path"] for s in cluster],
                    "bays": bays,
                }
            )

    spacing_summary: dict[str, Any] = {
        "regular_bay_count": len(all_regular_spacings),
        "min_mm": round(min(all_regular_spacings), 2) if all_regular_spacings else None,
        "max_mm": round(max(all_regular_spacings), 2) if all_regular_spacings else None,
        "limit_mm": effective_max_mm,
        "tolerance_mm": tolerance_mm,
    }

    res = {
        "status": "warnings" if warnings else "ok",
        "path": info["path"],
        "system": norm_sys,
        "rules_checked": rules_checked,
        "stud_count": len(all_studs),
        "walls_analyzed": len(walls_report),
        "spacing_summary": spacing_summary,
        "walls": walls_report,
        "warnings_count": len(warnings),
        "warnings": warnings,
    }
    return _attach_location_meta(
        res,
        loc_meta,
        jur_entry,
        rules_checked,
        skipped_rules,
        "lgs" if norm_sys == "lgs_wall" else "timber",
    )


# ---------------------------------------------------------------------------
# Tool 3: check_opening_clearances
# ---------------------------------------------------------------------------


def _parse_explicit_openings(
    openings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str | None]:
    """Validate and normalize caller-supplied opening boxes (in mm)."""
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(openings):
        if not isinstance(item, dict):
            return [], f"openings[{idx}] must be an object/dict"
        name = str(item.get("name") or f"opening_{idx + 1}")
        if "min_mm" in item and "max_mm" in item:
            mn = item["min_mm"]
            mx = item["max_mm"]
            if (
                not isinstance(mn, (list, tuple))
                or not isinstance(mx, (list, tuple))
                or len(mn) != 3
                or len(mx) != 3
            ):
                return [], f"openings[{idx}] min_mm and max_mm must be 3-element lists"
            coords = [mn[0], mx[0], mn[1], mx[1], mn[2], mx[2]]
        else:
            req = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")
            missing = [k for k in req if k not in item]
            if missing:
                return (
                    [],
                    f"openings[{idx}] missing keys {missing}; provide x_min..z_max or min_mm/max_mm",
                )
            coords = [item[k] for k in req]

        vals: list[float] = []
        for c in coords:
            if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c):
                return [], f"openings[{idx}] contains non-finite numeric coordinate: {c!r}"
            vals.append(float(c))

        x0, x1, y0, y1, z0, z1 = vals
        if x1 <= x0 or y1 <= y0 or z1 <= z0:
            return [], f"openings[{idx}] ({name!r}) must have max > min on all three axes"

        axis = "x" if (x1 - x0) >= (y1 - y0) else "y"
        parsed.append(
            {
                "name": name,
                "source": "explicit",
                "box": (x0, x1, y0, y1, z0, z1),
                "axis": axis,
                "header_node": None,
                "sill_node": None,
            }
        )
    return parsed, None


def _detect_openings_from_model(leaves: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Auto-detect framed wall openings from opening boxes or header/sill assemblies."""
    detected: list[dict[str, Any]] = []
    stud_like = [n for n in leaves if n["_role"] in ("stud", "king_stud", "jack_stud")]
    headers = [n for n in leaves if n["_role"] == "header"]
    sills = [n for n in leaves if n["_role"] == "sill"]
    opening_boxes = [n for n in leaves if n["_role"] == "opening_box"]

    # 1. Explicit opening placeholder boxes in the .skp
    for ob in opening_boxes:
        box = ob["_box"]
        dx, dy, _dz = ob["_dims"]
        axis = "x" if dx >= dy else "y"
        detected.append(
            {
                "name": ob["name"],
                "source": "opening_box",
                "node_path": ob["path"],
                "box": box,
                "axis": axis,
                "header_node": None,
                "sill_node": None,
            }
        )

    # 2. Framed openings inferred beneath headers (skipped if already covered by an opening_box)
    wall_z_min = min((n["_box"][4] for n in leaves), default=0.0)
    for hdr in headers:
        hbox = hdr["_box"]
        dx, dy, _dz = hdr["_dims"]
        axis = "x" if dx >= dy else "y"
        h0, h1, hp0, hp1, hz0, _hz1 = _axis_coords(hbox, axis)

        # Check if an already-detected opening_box sits directly beneath this header
        already_covered = False
        for existing in detected:
            if existing["axis"] != axis:
                continue
            e0, e1, ep0, ep1, _ez0, ez1 = _axis_coords(existing["box"], axis)
            if (
                min(h1, e1) - max(h0, e0) > 0.5 * (e1 - e0)
                and min(hp1, ep1) - max(hp0, ep0) > 0.0
                and abs(hz0 - ez1) <= 100.0
            ):
                existing["header_node"] = hdr
                already_covered = True
                break
        if already_covered:
            continue

        # Locate bearing jack studs directly underneath the ends of the header
        # (top flush with hz0 within 25 mm, spanning inside [h0, h1]).
        left_jacks: list[dict[str, Any]] = []
        right_jacks: list[dict[str, Any]] = []
        h_mid = 0.5 * (h0 + h1)
        for st in stud_like:
            s0, s1, sp0, sp1, _sz0, sz1 = _axis_coords(st["_box"], axis)
            if min(hp1, sp1) - max(hp0, sp0) <= 0.0:
                continue
            if abs(sz1 - hz0) > 25.0:
                continue
            # Must overlap inside the header horizontal span
            if min(h1, s1) - max(h0, s0) <= 0.5:
                continue
            s_mid = 0.5 * (s0 + s1)
            if s_mid < h_mid and s0 <= h0 + 200.0:
                left_jacks.append(st)
            elif s_mid > h_mid and s1 >= h1 - 200.0:
                right_jacks.append(st)

        # Clear aperture between inner faces of bearing jack studs (if any), else header ends
        ap0 = max((_axis_coords(j["_box"], axis)[1] for j in left_jacks), default=h0)
        ap1 = min((_axis_coords(j["_box"], axis)[0] for j in right_jacks), default=h1)
        if ap1 <= ap0 + 50.0:
            ap0, ap1 = h0, h1

        # Look for a matching window sill directly underneath the opening
        matched_sill: dict[str, Any] | None = None
        for sl in sills:
            s0, s1, sp0, sp1, _sz0, sz1 = _axis_coords(sl["_box"], axis)
            if min(hp1, sp1) - max(hp0, sp0) <= 0.0:
                continue
            if sz1 >= hz0 - 100.0:
                continue
            if min(ap1, s1) - max(ap0, s0) >= 0.6 * (ap1 - ap0):
                matched_sill = sl
                break

        ap_z0 = matched_sill["_box"][5] if matched_sill is not None else wall_z_min
        ap_z1 = hz0
        if ap_z1 <= ap_z0 + 50.0:
            continue

        if axis == "x":
            op_box = (ap0, ap1, hp0, hp1, ap_z0, ap_z1)
        else:
            op_box = (hp0, hp1, ap0, ap1, ap_z0, ap_z1)

        detected.append(
            {
                "name": hdr["name"],
                "source": "inferred_from_header",
                "node_path": hdr["path"],
                "box": op_box,
                "axis": axis,
                "header_node": hdr,
                "sill_node": matched_sill,
            }
        )

    return detected


def _find_header_for_opening(
    op_box: tuple[float, float, float, float, float, float],
    axis: str,
    headers: list[dict[str, Any]],
) -> dict[str, Any] | None:
    o0, o1, op0, op1, _oz0, oz1 = _axis_coords(op_box, axis)
    span = o1 - o0
    best: dict[str, Any] | None = None
    best_dist = float("inf")
    for hdr in headers:
        h0, h1, hp0, hp1, hz0, _hz1 = _axis_coords(hdr["_box"], axis)
        if min(op1, hp1) - max(op0, hp0) <= 0.0:
            continue
        if min(o1, h1) - max(o0, h0) < 0.8 * span:
            continue
        z_gap = abs(hz0 - oz1)
        if z_gap <= 150.0 and z_gap < best_dist:
            best = hdr
            best_dist = z_gap
    return best


def check_opening_clearances(
    path: str,
    system: str = "lgs_wall",
    openings: list[dict[str, Any]] | None = None,
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Check opening clearances, headers, king studs, and header end bearing on a `.skp` file."""
    norm_sys = (system or "lgs_wall").strip().lower()
    if norm_sys not in VALID_WALL_SYSTEMS:
        return {
            "error": (
                f"Unknown wall system {system!r}. Valid systems: {sorted(VALID_WALL_SYSTEMS)}."
            )
        }
    if tolerance_mm < 0.0 or not math.isfinite(tolerance_mm):
        return {"error": f"tolerance_mm must be a finite number >= 0, got {tolerance_mm!r}"}

    try:
        rules_map = _rules_by_id(rules_dir)
    except Exception as exc:
        return {"error": f"Failed to load construction rule tables: {exc}"}

    jur_entry, loc_meta, loc_err = _resolve_check_location(location, rules_dir=rules_dir)
    if loc_err is not None:
        return loc_err

    parsed_explicit: list[dict[str, Any]] | None = None
    if openings is not None:
        if not isinstance(openings, list):
            return {"error": "openings must be a list of opening box dictionaries."}
        parsed_explicit, parse_err = _parse_explicit_openings(openings)
        if parse_err:
            return {"error": parse_err}

    info, leaves, err = _load_leaf_members(path, include_hidden=include_hidden)
    if err is not None or info is None:
        return err or {"error": "Unable to inspect .skp file."}

    is_lgs = norm_sys == "lgs_wall"
    skipped_rules: list[str] = []
    clear_rule = _rule_for_location(rules_map["OPENING-CLEAR-APERTURE"], jur_entry, skipped_rules)
    header_rule = _rule_for_location(rules_map["OPENING-HEADER-REQUIRED"], jur_entry, skipped_rules)
    king_rule = _rule_for_location(
        rules_map["OPENING-LGS-KING-STUDS-MIN"]
        if is_lgs
        else rules_map["OPENING-TIMBER-KING-STUDS-MIN"],
        jur_entry,
        skipped_rules,
    )
    lgs_bearing_rule = (
        _rule_for_location(rules_map["OPENING-LGS-HEADER-BEARING-MIN"], jur_entry, skipped_rules)
        if is_lgs
        else None
    )
    timber_bearing_short_rule = (
        None
        if is_lgs
        else _rule_for_location(
            rules_map["OPENING-TIMBER-LINTEL-BEARING-SHORT"], jur_entry, skipped_rules
        )
    )
    timber_bearing_long_rule = (
        None
        if is_lgs
        else _rule_for_location(
            rules_map["OPENING-TIMBER-LINTEL-BEARING-LONG"], jur_entry, skipped_rules
        )
    )
    rules_checked: list[str] = []
    for r_opt in (clear_rule, header_rule, king_rule):
        if r_opt is not None:
            rules_checked.append(r_opt["rule_id"])
    if is_lgs and lgs_bearing_rule is not None:
        rules_checked.append(lgs_bearing_rule["rule_id"])
    elif not is_lgs and (
        timber_bearing_short_rule is not None or timber_bearing_long_rule is not None
    ):
        rules_checked.append("OPENING-TIMBER-LINTEL-BEARING-SHORT/LONG")

    opening_list = (
        parsed_explicit if parsed_explicit is not None else _detect_openings_from_model(leaves)
    )

    framing_members = [n for n in leaves if n["_role"] != "opening_box"]
    headers = [n for n in leaves if n["_role"] == "header"]
    stud_like = [n for n in leaves if n["_role"] in ("stud", "king_stud", "jack_stud")]

    # Reference wall height from tallest vertical framing stud
    wall_stud_heights = [s["_dims"][2] for s in stud_like]
    ref_full_height = max(wall_stud_heights) if wall_stud_heights else 2400.0

    warnings: list[dict[str, Any]] = []
    openings_summary: list[dict[str, Any]] = []

    for op in opening_list:
        op_name = op["name"]
        op_box = op["box"]
        axis = op["axis"]
        o0, o1, op0, op1, oz0, oz1 = _axis_coords(op_box, axis)
        clear_span_mm = round(o1 - o0, 2)
        clear_height_mm = round(oz1 - oz0, 2)

        # 1. Clear aperture intrusion check
        intruders: list[dict[str, Any]] = []
        if clear_rule is not None:
            for member in framing_members:
                ov = _aabb_interior_overlap(member["_box"], op_box, tol_mm=tolerance_mm)
                if ov is not None:
                    intruders.append({"member": member["path"], "overlap_mm": list(ov)})
                    warnings.append(
                        _make_warning(
                            clear_rule,
                            message=(
                                f"Opening {op_name!r} clear aperture is intruded by framing member "
                                f"{member['path']!r} (overlap_mm={list(ov)})."
                            ),
                            measured=max(ov),
                            limit=0.0,
                            members=[member["path"]],
                            context={
                                "opening": op_name,
                                "overlap_mm": list(ov),
                                "opening_bounds_mm": list(op_box),
                            },
                        )
                    )

        # 2. Header presence check
        hdr = op.get("header_node") or _find_header_for_opening(op_box, axis, headers)
        if hdr is None and header_rule is not None:
            warnings.append(
                _make_warning(
                    header_rule,
                    message=(
                        f"Opening {op_name!r} (span {clear_span_mm} mm) has no header/lintel "
                        f"spanning above z={oz1} mm."
                    ),
                    measured=0,
                    limit=1,
                    context={"opening": op_name, "clear_span_mm": clear_span_mm},
                )
            )

        # 3. Flanking king stud & header end bearing checks
        # Search for vertical studs in the same wall plane near the left and right jambs.
        jamb_search_mm = 260.0
        left_kings: list[dict[str, Any]] = []
        right_kings: list[dict[str, Any]] = []
        left_jacks: list[dict[str, Any]] = []
        right_jacks: list[dict[str, Any]] = []

        for st in stud_like:
            s0, s1, sp0, sp1, _sz0, sz1 = _axis_coords(st["_box"], axis)
            if min(op1, sp1) - max(op0, sp0) <= 0.0:
                continue
            s_height = st["_dims"][2]
            is_full_height = s_height >= 0.85 * ref_full_height and sz1 >= oz1 + 50.0
            is_jack_height = abs(sz1 - oz1) <= 25.0

            # Left jamb side: stud sits at or left of opening edge o0
            if s1 <= o0 + tolerance_mm + 2.0 and s1 >= o0 - jamb_search_mm:
                if is_full_height:
                    left_kings.append(st)
                elif is_jack_height:
                    left_jacks.append(st)

            # Right jamb side: stud sits at or right of opening edge o1
            if s0 >= o1 - tolerance_mm - 2.0 and s0 <= o1 + jamb_search_mm:
                if is_full_height:
                    right_kings.append(st)
                elif is_jack_height:
                    right_jacks.append(st)

        if not left_kings and king_rule is not None:
            warnings.append(
                _make_warning(
                    king_rule,
                    message=(
                        f"Opening {op_name!r} is missing a full-height king stud on the left jamb "
                        f"(near {axis.upper()}={round(o0, 2)} mm)."
                    ),
                    measured=0,
                    limit=1,
                    context={"opening": op_name, "side": "left", "jamb_coord_mm": round(o0, 2)},
                )
            )
        if not right_kings and king_rule is not None:
            warnings.append(
                _make_warning(
                    king_rule,
                    message=(
                        f"Opening {op_name!r} is missing a full-height king stud on the right jamb "
                        f"(near {axis.upper()}={round(o1, 2)} mm)."
                    ),
                    measured=0,
                    limit=1,
                    context={"opening": op_name, "side": "right", "jamb_coord_mm": round(o1, 2)},
                )
            )

        # 4. Header end bearing check (when a header is present)
        bearing_rule = (
            lgs_bearing_rule
            if is_lgs
            else (timber_bearing_long_rule if clear_span_mm > 3000.0 else timber_bearing_short_rule)
        )
        min_bearing_mm = float(bearing_rule["value"]) if bearing_rule is not None else 0.0
        left_bearing_mm: float | None = None
        right_bearing_mm: float | None = None
        support_mode = "none"

        if hdr is not None and bearing_rule is not None:
            h0, h1, _hp0, _hp1, _hz0, _hz1 = _axis_coords(hdr["_box"], axis)
            # Measure actual overlap of header onto jack studs directly below each end
            l_ov = sum(
                max(
                    0.0,
                    min(o0, _axis_coords(j["_box"], axis)[1])
                    - max(h0, _axis_coords(j["_box"], axis)[0]),
                )
                for j in left_jacks
            )
            r_ov = sum(
                max(
                    0.0,
                    min(h1, _axis_coords(j["_box"], axis)[1])
                    - max(o1, _axis_coords(j["_box"], axis)[0]),
                )
                for j in right_jacks
            )

            # Check if header is top-bearing onto jack studs OR clip-hung between full-height jamb studs (LGS)
            hdr_overhang_l = max(0.0, o0 - h0)
            hdr_overhang_r = max(0.0, h1 - o1)
            if left_jacks or right_jacks or hdr_overhang_l > 5.0 or hdr_overhang_r > 5.0:
                support_mode = "top_bearing_on_jacks"
                left_bearing_mm = round(l_ov, 2)
                right_bearing_mm = round(r_ov, 2)
            elif is_lgs and left_kings and right_kings:
                # Panelised LGS header framed cleanly between full-height jamb studs (clip/flange connection):
                # verify abutting jamb stud width on each side.
                support_mode = "between_jamb_clip_or_flange"
                nearest_l = min(
                    left_kings, key=lambda s: abs(o0 - _axis_coords(s["_box"], axis)[1])
                )
                nearest_r = min(
                    right_kings, key=lambda s: abs(_axis_coords(s["_box"], axis)[0] - o1)
                )
                nl0, nl1, _, _, _, _ = _axis_coords(nearest_l["_box"], axis)
                nr0, nr1, _, _, _, _ = _axis_coords(nearest_r["_box"], axis)
                left_bearing_mm = round(nl1 - nl0, 2) if abs(o0 - nl1) <= 15.0 else 0.0
                right_bearing_mm = round(nr1 - nr0, 2) if abs(nr0 - o1) <= 15.0 else 0.0
            else:
                support_mode = "unsupported_ends"
                left_bearing_mm = 0.0
                right_bearing_mm = 0.0

            if left_bearing_mm < min_bearing_mm - tolerance_mm:
                warnings.append(
                    _make_warning(
                        bearing_rule,
                        message=(
                            f"Opening {op_name!r} header {hdr['path']!r} left-end bearing "
                            f"{left_bearing_mm} mm is below minimum {min_bearing_mm} mm "
                            f"(span={clear_span_mm} mm, mode={support_mode})."
                        ),
                        measured=left_bearing_mm,
                        limit=min_bearing_mm,
                        members=[hdr["path"]],
                        context={
                            "opening": op_name,
                            "side": "left",
                            "clear_span_mm": clear_span_mm,
                            "support_mode": support_mode,
                        },
                    )
                )
            if right_bearing_mm < min_bearing_mm - tolerance_mm:
                warnings.append(
                    _make_warning(
                        bearing_rule,
                        message=(
                            f"Opening {op_name!r} header {hdr['path']!r} right-end bearing "
                            f"{right_bearing_mm} mm is below minimum {min_bearing_mm} mm "
                            f"(span={clear_span_mm} mm, mode={support_mode})."
                        ),
                        measured=right_bearing_mm,
                        limit=min_bearing_mm,
                        members=[hdr["path"]],
                        context={
                            "opening": op_name,
                            "side": "right",
                            "clear_span_mm": clear_span_mm,
                            "support_mode": support_mode,
                        },
                    )
                )

        openings_summary.append(
            {
                "name": op_name,
                "source": op["source"],
                "axis": axis,
                "clear_span_mm": clear_span_mm,
                "clear_height_mm": clear_height_mm,
                "bounds_mm": [round(v, 2) for v in op_box],
                "header": hdr["path"] if hdr is not None else None,
                "sill": op["sill_node"]["path"] if op.get("sill_node") is not None else None,
                "left_king_studs": [s["path"] for s in left_kings],
                "right_king_studs": [s["path"] for s in right_kings],
                "left_jack_studs": [s["path"] for s in left_jacks],
                "right_jack_studs": [s["path"] for s in right_jacks],
                "support_mode": support_mode,
                "left_bearing_mm": left_bearing_mm,
                "right_bearing_mm": right_bearing_mm,
                "intruders": intruders,
            }
        )

    res = {
        "status": "warnings" if warnings else "ok",
        "path": info["path"],
        "system": norm_sys,
        "rules_checked": rules_checked,
        "openings_checked": len(openings_summary),
        "openings": openings_summary,
        "warnings_count": len(warnings),
        "warnings": warnings,
    }
    return _attach_location_meta(
        res,
        loc_meta,
        jur_entry,
        rules_checked,
        skipped_rules,
        "lgs" if is_lgs else "timber",
    )


# ---------------------------------------------------------------------------
# Tool 4: check_framing_members
# ---------------------------------------------------------------------------


def _check_parallel_member_spacings(
    members: list[dict[str, Any]],
    spacing_rule: dict[str, Any],
    tolerance_mm: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check center-to-center spacing of parallel horizontal joists or roof members."""
    if len(members) < 2:
        return [], []

    # Group by span direction (longer horizontal dimension)
    by_span_axis: dict[str, list[dict[str, Any]]] = {"x": [], "y": []}
    for m in members:
        dx, dy, _dz = m["_dims"]
        span_ax = "x" if dx >= dy else "y"
        by_span_axis[span_ax].append(m)

    limit_mm = float(spacing_rule["value"])
    warnings: list[dict[str, Any]] = []
    groups_summary: list[dict[str, Any]] = []

    for span_ax, grp in by_span_axis.items():
        if len(grp) < 2:
            continue
        # Members spanning along X are arrayed along Y (and vice versa).
        array_ax = "y" if span_ax == "x" else "x"
        grp.sort(
            key=lambda m: (
                0.5 * (_axis_coords(m["_box"], array_ax)[0] + _axis_coords(m["_box"], array_ax)[1])
            )
        )
        spacings: list[float] = []
        for i in range(len(grp) - 1):
            m_a, m_b = grp[i], grp[i + 1]
            a0, a1, _, _, _, _ = _axis_coords(m_a["_box"], array_ax)
            b0, b1, _, _, _, _ = _axis_coords(m_b["_box"], array_ax)
            c_a = 0.5 * (a0 + a1)
            c_b = 0.5 * (b0 + b1)
            dist = round(c_b - c_a, 2)
            if dist <= max(a1 - a0, b1 - b0) * 1.5 + 5.0:
                continue  # doubled trimmer / rim pair
            spacings.append(dist)
            if dist > limit_mm + tolerance_mm:
                warnings.append(
                    _make_warning(
                        spacing_rule,
                        message=(
                            f"Framing spacing {dist} mm between {m_a['path']!r} and "
                            f"{m_b['path']!r} exceeds limit {limit_mm} mm "
                            f"(tolerance {tolerance_mm} mm)."
                        ),
                        measured=dist,
                        limit=limit_mm,
                        members=[m_a["path"], m_b["path"]],
                        context={"span_axis": span_ax, "array_axis": array_ax},
                    )
                )
        groups_summary.append(
            {
                "span_axis": span_ax,
                "array_axis": array_ax,
                "member_count": len(grp),
                "bay_count": len(spacings),
                "min_spacing_mm": round(min(spacings), 2) if spacings else None,
                "max_spacing_mm": round(max(spacings), 2) if spacings else None,
                "limit_mm": limit_mm,
            }
        )

    return warnings, groups_summary


def check_framing_members(
    path: str,
    system: str = "lgs_wall",
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Check stud minimum cross-section sizes, floor/roof spacings, and mirrored transforms."""
    norm_sys = (system or "lgs_wall").strip().lower()
    if norm_sys == "floor":
        norm_sys = "lgs_floor"
    elif norm_sys == "roof":
        norm_sys = "lgs_roof"

    if norm_sys not in VALID_MEMBER_SYSTEMS:
        return {
            "error": (f"Unknown system {system!r}. Valid systems: {sorted(VALID_MEMBER_SYSTEMS)}.")
        }
    if tolerance_mm < 0.0 or not math.isfinite(tolerance_mm):
        return {"error": f"tolerance_mm must be a finite number >= 0, got {tolerance_mm!r}"}

    try:
        rules_map = _rules_by_id(rules_dir)
    except Exception as exc:
        return {"error": f"Failed to load construction rule tables: {exc}"}

    jur_entry, loc_meta, loc_err = _resolve_check_location(location, rules_dir=rules_dir)
    if loc_err is not None:
        return loc_err

    info, leaves, err = _load_leaf_members(path, include_hidden=include_hidden)
    if err is not None or info is None:
        return err or {"error": "Unable to inspect .skp file."}

    warnings: list[dict[str, Any]] = []
    rules_checked: list[str] = []
    skipped_rules: list[str] = []
    members_checked = 0
    spacing_groups: list[dict[str, Any]] = []

    if norm_sys == "lgs_wall":
        depth_rule = _rule_for_location(
            rules_map["LGS-WALL-STUD-DEPTH-MIN"], jur_entry, skipped_rules
        )
        flange_rule = _rule_for_location(
            rules_map["LGS-WALL-STUD-FLANGE-MIN"], jur_entry, skipped_rules
        )
        for r_opt in (depth_rule, flange_rule):
            if r_opt is not None:
                rules_checked.append(r_opt["rule_id"])
        studs = [n for n in leaves if n["_role"] in ("stud", "king_stud", "jack_stud")]
        members_checked = len(studs)
        for st in studs:
            dx, dy, _dz = st["_dims"]
            web_depth = round(max(dx, dy), 2)
            flange_w = round(min(dx, dy), 2)
            if depth_rule is not None and web_depth < float(depth_rule["value"]) - tolerance_mm:
                warnings.append(
                    _make_warning(
                        depth_rule,
                        message=(
                            f"LGS stud {st['path']!r} web depth {web_depth} mm is below "
                            f"prescriptive minimum {depth_rule['value']} mm."
                        ),
                        measured=web_depth,
                        members=[st["path"]],
                    )
                )
            if flange_rule is not None and flange_w < float(flange_rule["value"]) - tolerance_mm:
                warnings.append(
                    _make_warning(
                        flange_rule,
                        message=(
                            f"LGS stud {st['path']!r} flange width {flange_w} mm is below "
                            f"prescriptive minimum {flange_rule['value']} mm."
                        ),
                        measured=flange_w,
                        members=[st["path"]],
                    )
                )

    elif norm_sys in ("timber_wall", "timber_wall_us"):
        thick_rule = _rule_for_location(
            rules_map["TIMBER-WALL-STUD-THICKNESS-MIN"], jur_entry, skipped_rules
        )
        depth_rule = _rule_for_location(
            rules_map["TIMBER-WALL-STUD-DEPTH-MIN"], jur_entry, skipped_rules
        )
        for r_opt in (thick_rule, depth_rule):
            if r_opt is not None:
                rules_checked.append(r_opt["rule_id"])
        studs = [n for n in leaves if n["_role"] in ("stud", "king_stud", "jack_stud")]
        members_checked = len(studs)
        for st in studs:
            dx, dy, _dz = st["_dims"]
            thick = round(min(dx, dy), 2)
            depth = round(max(dx, dy), 2)
            if thick_rule is not None and thick < float(thick_rule["value"]) - tolerance_mm:
                warnings.append(
                    _make_warning(
                        thick_rule,
                        message=(
                            f"Timber stud {st['path']!r} dressed thickness {thick} mm is below "
                            f"standard minimum {thick_rule['value']} mm."
                        ),
                        measured=thick,
                        members=[st["path"]],
                    )
                )
            if depth_rule is not None and depth < float(depth_rule["value"]) - tolerance_mm:
                warnings.append(
                    _make_warning(
                        depth_rule,
                        message=(
                            f"Timber stud {st['path']!r} dressed depth {depth} mm is below "
                            f"standard minimum {depth_rule['value']} mm (nominal 2x4)."
                        ),
                        measured=depth,
                        members=[st["path"]],
                    )
                )

    elif norm_sys in ("lgs_floor", "timber_floor"):
        sp_rule = _rule_for_location(
            rules_map["LGS-FLOOR-JOIST-SPACING-MAX"]
            if norm_sys == "lgs_floor"
            else rules_map["TIMBER-FLOOR-JOIST-SPACING-MAX"],
            jur_entry,
            skipped_rules,
        )
        joists = [n for n in leaves if n["_role"] in ("joist", "horizontal_member")]
        members_checked = len(joists)
        if sp_rule is not None:
            rules_checked.append(sp_rule["rule_id"])
            sp_warns, spacing_groups = _check_parallel_member_spacings(
                joists, sp_rule, tolerance_mm
            )
            warnings.extend(sp_warns)

        if norm_sys == "timber_floor":
            jt_rule = _rule_for_location(
                rules_map["TIMBER-FLOOR-JOIST-THICKNESS-MIN"], jur_entry, skipped_rules
            )
            if jt_rule is not None:
                rules_checked.append(jt_rule["rule_id"])
                for j in joists:
                    dx, dy, _dz = j["_dims"]
                    thick = round(min(dx, dy), 2)
                    if thick < float(jt_rule["value"]) - tolerance_mm:
                        warnings.append(
                            _make_warning(
                                jt_rule,
                                message=(
                                    f"Timber floor joist {j['path']!r} thickness {thick} mm is below "
                                    f"standard minimum {jt_rule['value']} mm."
                                ),
                                measured=thick,
                                members=[j["path"]],
                            )
                        )

    elif norm_sys in ("lgs_roof", "timber_roof"):
        sp_rule = _rule_for_location(
            rules_map["LGS-ROOF-SPACING-MAX"]
            if norm_sys == "lgs_roof"
            else rules_map["TIMBER-ROOF-SPACING-MAX"],
            jur_entry,
            skipped_rules,
        )
        roof_members = [n for n in leaves if n["_role"] in ("roof_member", "horizontal_member")]
        members_checked = len(roof_members)
        if sp_rule is not None:
            rules_checked.append(sp_rule["rule_id"])
            sp_warns, spacing_groups = _check_parallel_member_spacings(
                roof_members, sp_rule, tolerance_mm
            )
            warnings.extend(sp_warns)

    # Diagnostic check (geometry sanity, separate from code rule warnings):
    # negatively scaled (mirrored) framing instances with det < 0.
    mirrored_instances: list[str] = []
    for node in leaves:
        mat4 = (node.get("transform") or {}).get("world_matrix_mm")
        if _matrix4x4_det3(mat4) < -1e-6:
            mirrored_instances.append(node["path"])

    result: dict[str, Any] = {
        "status": "warnings" if warnings else "ok",
        "path": info["path"],
        "system": norm_sys,
        "rules_checked": rules_checked,
        "members_checked": members_checked,
        "mirrored_instances": mirrored_instances,
        "warnings_count": len(warnings),
        "warnings": warnings,
    }
    if spacing_groups:
        result["spacing_groups"] = spacing_groups
    return _attach_location_meta(
        result,
        loc_meta,
        jur_entry,
        rules_checked,
        skipped_rules,
        "lgs" if norm_sys.startswith("lgs") else "timber",
    )


# ---------------------------------------------------------------------------
# Tool 5: check_concrete_elements
# ---------------------------------------------------------------------------


def _element_text_tokens(node: dict[str, Any]) -> tuple[str, set[str]]:
    raw = " ".join(
        str(node.get(k) or "")
        for k in ("tag", "name", "instance_name", "definition_name", "material")
    ).lower()
    tokens = set("".join(ch if ch.isalnum() else " " for ch in raw).split())
    return raw, tokens


def _classify_concrete_element(node: dict[str, Any]) -> str:
    """Classify a leaf `.skp` solid into a concrete role (slab, footing, wall, rebar, or other)."""
    raw, tokens = _element_text_tokens(node)

    # 1. Modelled reinforcement (bars, mesh, stirrups, starters, dowels)
    if any(
        tok in tokens
        for tok in ("rebar", "reinforcement", "mesh", "wwf", "wwr", "stirrup", "ligature", "dowel")
    ) or any(sub in raw for sub in ("rebar", "starter_bar", "starter bar", "reinf_bar")):
        return "rebar"

    # 2. Footings (strip, pad, edge beam)
    if any(tok in tokens for tok in ("footing", "footings", "ftg")) or any(
        sub in raw for sub in ("footing", "edge_beam", "edge beam", "pad_ftg", "strip_ftg")
    ):
        return "footing"

    # 3. Slabs (slab-on-grade, suspended slab, raft slab)
    if "slab" in tokens or "slabs" in tokens or "slab" in raw or "raft" in tokens:
        return "slab"

    # 4. Concrete walls (cast-in-place, foundation, stem, retaining, ICF, precast, tilt-up)
    if any(
        sub in raw
        for sub in (
            "concrete_wall",
            "concrete wall",
            "conc_wall",
            "foundation_wall",
            "foundation wall",
            "stem_wall",
            "stem wall",
            "retaining_wall",
            "retaining wall",
            "tilt_up",
            "tilt-up",
            "precast",
            "icf",
        )
    ) and not any(tok in tokens for tok in ("masonry", "cmu", "brick", "block")):
        return "concrete_wall"
    if (
        ("wall" in tokens or "walls" in tokens)
        and ("concrete" in tokens or "conc" in tokens or "foundation" in tokens)
        and not any(tok in tokens for tok in ("masonry", "cmu", "brick", "block"))
    ):
        return "concrete_wall"

    return "other"


def _aabb_overlap_volume(
    box_a: tuple[float, float, float, float, float, float],
    box_b: tuple[float, float, float, float, float, float],
) -> float:
    ox = max(0.0, min(box_a[1], box_b[1]) - max(box_a[0], box_b[0]))
    oy = max(0.0, min(box_a[3], box_b[3]) - max(box_a[2], box_b[2]))
    oz = max(0.0, min(box_a[5], box_b[5]) - max(box_a[4], box_b[4]))
    return ox * oy * oz


def check_concrete_elements(
    path: str,
    exposure: str = "formed_exposed_small",
    wall_type: str = "reinforced",
    slab_code: str | None = None,
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Check modelled concrete slabs, footings, foundation walls, and rebar cover offline.

    Checks only what is physically modelled in the `.skp` file (slab thickness, footing
    width & depth, concrete foundation wall thickness, and clear reinforcement cover
    only when rebar/mesh solids are modelled inside concrete pours). Reports every broken
    row from ``rules/concrete.json`` as an advisory warning citing its free-to-read public
    source, edition, and section. Never modifies geometry or designs structure.
    """
    norm_exp = (exposure or "formed_exposed_small").strip().lower()
    if norm_exp not in VALID_CONCRETE_EXPOSURES:
        return {
            "error": (
                f"Unknown exposure {exposure!r}. Valid exposures: {sorted(VALID_CONCRETE_EXPOSURES)}."
            )
        }
    norm_wall = (wall_type or "reinforced").strip().lower()
    if norm_wall not in VALID_CONCRETE_WALL_TYPES:
        return {
            "error": (
                f"Unknown wall_type {wall_type!r}. Valid wall_types: {sorted(VALID_CONCRETE_WALL_TYPES)}."
            )
        }
    if tolerance_mm < 0.0 or not math.isfinite(tolerance_mm):
        return {"error": f"tolerance_mm must be a finite number >= 0, got {tolerance_mm!r}"}

    try:
        rules_map = _rules_by_id(rules_dir)
    except Exception as exc:
        return {"error": f"Failed to load construction rule tables: {exc}"}

    jur_entry, loc_meta, loc_err = _resolve_check_location(location, rules_dir=rules_dir)
    if loc_err is not None:
        return loc_err

    if slab_code is not None and str(slab_code).strip():
        norm_slab = str(slab_code).strip().lower()
    elif jur_entry is not None and jur_entry["country_code"] == "CA":
        norm_slab = "cmhc"
    else:
        norm_slab = "irc"

    if norm_slab not in VALID_CONCRETE_SLAB_CODES:
        return {
            "error": (
                f"Unknown slab_code {slab_code!r}. Valid slab_codes: {sorted(VALID_CONCRETE_SLAB_CODES)}."
            )
        }

    info, leaves, err = _load_leaf_members(path, include_hidden=include_hidden)
    if err is not None or info is None:
        return err or {"error": "Unable to inspect .skp file."}

    skipped_rules: list[str] = []
    slab_rule = _rule_for_location(
        rules_map["CONC-SLAB-THICKNESS-MIN-IRC"]
        if norm_slab == "irc"
        else rules_map["CONC-SLAB-THICKNESS-MIN-CMHC"],
        jur_entry,
        skipped_rules,
    )
    ftg_w_rule = _rule_for_location(rules_map["CONC-FOOTING-WIDTH-MIN"], jur_entry, skipped_rules)
    ftg_d_rule = _rule_for_location(
        rules_map["CONC-FOOTING-DEPTH-MIN"]
        if norm_slab == "irc"
        else rules_map["CONC-FOOTING-DEPTH-MIN-CMHC"],
        jur_entry,
        skipped_rules,
    )
    wall_rule = _rule_for_location(
        rules_map["CONC-FOUND-WALL-THICKNESS-REINF-MIN"]
        if norm_wall == "reinforced"
        else rules_map["CONC-FOUND-WALL-THICKNESS-PLAIN-MIN"],
        jur_entry,
        skipped_rules,
    )
    cover_rule_id = {
        "earth_cast": "CONC-COVER-EARTH-CAST-MIN",
        "formed_exposed_large": "CONC-COVER-EXPOSED-LARGE-MIN",
        "formed_exposed_small": "CONC-COVER-EXPOSED-SMALL-MIN",
        "interior": "CONC-COVER-INTERIOR-MIN",
    }[norm_exp]
    cover_rule = _rule_for_location(rules_map[cover_rule_id], jur_entry, skipped_rules)

    slabs: list[dict[str, Any]] = []
    footings: list[dict[str, Any]] = []
    walls: list[dict[str, Any]] = []
    rebars: list[dict[str, Any]] = []

    for node in leaves:
        role = _classify_concrete_element(node)
        if role == "slab":
            slabs.append(node)
        elif role == "footing":
            footings.append(node)
        elif role == "concrete_wall":
            walls.append(node)
        elif role == "rebar":
            rebars.append(node)

    warnings: list[dict[str, Any]] = []
    rules_checked: list[str] = []

    # 1. Concrete slabs — minimum thickness (dz)
    if slabs and slab_rule is not None:
        rules_checked.append(slab_rule["rule_id"])
        slab_min = float(slab_rule["value"])
        for sl in slabs:
            dz = round(sl["_dims"][2], 2)
            if dz < slab_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        slab_rule,
                        message=(
                            f"Concrete slab {sl['path']!r} thickness {dz} mm is below "
                            f"prescriptive minimum {slab_min} mm."
                        ),
                        measured=dz,
                        members=[sl["path"]],
                    )
                )

    # 2. Concrete footings — minimum width min(dx, dy) and depth (dz)
    if footings:
        if ftg_w_rule is not None:
            rules_checked.append(ftg_w_rule["rule_id"])
        if ftg_d_rule is not None:
            rules_checked.append(ftg_d_rule["rule_id"])
        for ftg in footings:
            dx, dy, dz = ftg["_dims"]
            width = round(min(dx, dy), 2)
            depth = round(dz, 2)
            if ftg_w_rule is not None and width < float(ftg_w_rule["value"]) - tolerance_mm:
                fw_min = float(ftg_w_rule["value"])
                warnings.append(
                    _make_warning(
                        ftg_w_rule,
                        message=(
                            f"Concrete footing {ftg['path']!r} width {width} mm is below "
                            f"prescriptive minimum {fw_min} mm."
                        ),
                        measured=width,
                        members=[ftg["path"]],
                    )
                )
            if ftg_d_rule is not None and depth < float(ftg_d_rule["value"]) - tolerance_mm:
                fd_min = float(ftg_d_rule["value"])
                warnings.append(
                    _make_warning(
                        ftg_d_rule,
                        message=(
                            f"Concrete footing {ftg['path']!r} depth {depth} mm is below "
                            f"prescriptive minimum {fd_min} mm."
                        ),
                        measured=depth,
                        members=[ftg["path"]],
                    )
                )

    # 3. Concrete foundation walls — minimum thickness min(dx, dy)
    if walls and wall_rule is not None:
        rules_checked.append(wall_rule["rule_id"])
        wt_min = float(wall_rule["value"])
        for w in walls:
            dx, dy, _dz = w["_dims"]
            thick = round(min(dx, dy), 2)
            if thick < wt_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        wall_rule,
                        message=(
                            f"Concrete wall {w['path']!r} thickness {thick} mm is below "
                            f"prescriptive {norm_wall} minimum {wt_min} mm."
                        ),
                        measured=thick,
                        members=[w["path"]],
                    )
                )

    # 4. Reinforcement clear cover — ONLY checked when rebar/mesh solids are modelled
    if rebars and cover_rule is not None:
        rules_checked.append(cover_rule["rule_id"])
        cov_min = float(cover_rule["value"])
        concrete_hosts = slabs + footings + walls
        face_names = ("left_x", "right_x", "front_y", "back_y", "bottom_z", "top_z")
        for bar in rebars:
            bbox = bar["_box"]
            best_host: dict[str, Any] | None = None
            best_vol = 0.0
            for host in concrete_hosts:
                vol = _aabb_overlap_volume(bbox, host["_box"])
                if vol > best_vol:
                    best_vol = vol
                    best_host = host

            if best_host is None:
                warnings.append(
                    _make_warning(
                        cover_rule,
                        message=(
                            f"Modelled reinforcement {bar['path']!r} does not lie inside any "
                            f"concrete slab, footing, or wall (0 mm cover; min {cov_min} mm)."
                        ),
                        measured=0.0,
                        members=[bar["path"]],
                        context={"exposure": norm_exp},
                    )
                )
                continue

            hbox = best_host["_box"]
            clearances = (
                bbox[0] - hbox[0],
                hbox[1] - bbox[1],
                bbox[2] - hbox[2],
                hbox[3] - bbox[3],
                bbox[4] - hbox[4],
                hbox[5] - bbox[5],
            )
            min_idx = min(range(6), key=lambda idx: clearances[idx])
            min_cov = round(clearances[min_idx], 2)
            if min_cov < cov_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        cover_rule,
                        message=(
                            f"Reinforcement {bar['path']!r} inside {best_host['path']!r} has "
                            f"minimum clear cover {min_cov} mm at {face_names[min_idx]} face, "
                            f"below {cov_min} mm ({norm_exp})."
                        ),
                        measured=min_cov,
                        members=[bar["path"], best_host["path"]],
                        context={
                            "exposure": norm_exp,
                            "critical_face": face_names[min_idx],
                            "host": best_host["path"],
                        },
                    )
                )

    total_checked = len(slabs) + len(footings) + len(walls) + len(rebars)
    result = {
        "status": "warnings" if warnings else "ok",
        "path": info["path"],
        "options": {
            "exposure": norm_exp,
            "wall_type": norm_wall,
            "slab_code": norm_slab,
            "tolerance_mm": tolerance_mm,
        },
        "rules_checked": rules_checked,
        "counts": {
            "slabs": len(slabs),
            "footings": len(footings),
            "concrete_walls": len(walls),
            "rebar_elements": len(rebars),
        },
        "elements_checked": total_checked,
        "warnings_count": len(warnings),
        "warnings": warnings,
    }
    return _attach_location_meta(
        result, loc_meta, jur_entry, rules_checked, skipped_rules, "concrete"
    )


# ---------------------------------------------------------------------------
# Tool 6: check_masonry_elements
# ---------------------------------------------------------------------------


def _classify_masonry_element(node: dict[str, Any]) -> str:
    """Classify a leaf `.skp` solid into a masonry role (wall, lintel, bond_beam, or other)."""
    raw, tokens = _element_text_tokens(node)

    if "lintel" in tokens or "lintels" in tokens or "lintel" in raw:
        return "lintel"
    if "bond_beam" in raw or "bond beam" in raw:
        return "bond_beam"
    # Exclude concrete slabs/footings/rebar/framing studs
    if any(
        tok in tokens for tok in ("slab", "footing", "rebar", "stud", "joist", "rafter", "truss")
    ):
        return "other"
    if any(
        tok in tokens
        for tok in ("masonry", "cmu", "brick", "brickwork", "block", "blockwork", "wythe", "leaf")
    ) or any(
        sub in raw
        for sub in ("masonry", "brick", "cmu", "block_wall", "cavity_outer", "cavity_inner")
    ):
        return "masonry_wall"
    return "other"


def _find_cavity_pairs(
    walls: list[dict[str, Any]],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any], str, float]], set[str]]:
    """Pair parallel masonry leaves separated by a 1..250 mm clear cavity gap."""
    pairs: list[tuple[dict[str, Any], dict[str, Any], str, float]] = []
    paired_paths: set[str] = set()

    for i in range(len(walls)):
        w_a = walls[i]
        if w_a["path"] in paired_paths:
            continue
        dx_a, dy_a, _dz_a = w_a["_dims"]
        ax_a = "x" if dx_a >= dy_a else "y"
        a0, a1, ap0, ap1, az0, az1 = _axis_coords(w_a["_box"], ax_a)
        len_a = a1 - a0
        h_a = az1 - az0

        best_j: int | None = None
        best_gap = float("inf")
        for j in range(i + 1, len(walls)):
            w_b = walls[j]
            if w_b["path"] in paired_paths:
                continue
            dx_b, dy_b, _dz_b = w_b["_dims"]
            ax_b = "x" if dx_b >= dy_b else "y"
            if ax_b != ax_a:
                continue
            b0, b1, bp0, bp1, bz0, bz1 = _axis_coords(w_b["_box"], ax_a)
            len_b = b1 - b0
            h_b = bz1 - bz0
            long_ov = min(a1, b1) - max(a0, b0)
            z_ov = min(az1, bz1) - max(az0, bz0)
            if long_ov < 0.5 * min(len_a, len_b) or z_ov < 0.5 * min(h_a, h_b):
                continue
            # Clear perpendicular gap between the two parallel leaves
            gap = max(bp0 - ap1, ap0 - bp1)
            if 1.0 <= gap <= 250.0 and gap < best_gap:
                best_gap = gap
                best_j = j

        if best_j is not None:
            w_b = walls[best_j]
            pairs.append((w_a, w_b, ax_a, round(best_gap, 2)))
            paired_paths.add(w_a["path"])
            paired_paths.add(w_b["path"])

    return pairs, paired_paths


def check_masonry_elements(
    path: str,
    wall_type: str = "bearing_hollow",
    cavity: bool = False,
    tolerance_mm: float = 1.0,
    include_hidden: bool = False,
    location: str | None = None,
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Check modelled masonry wall thickness, cavity leaves/gap, h/t ratio, and lintel bearing.

    Reads a `.skp` file offline via OpenSKP and evaluates observable masonry geometry
    against ``rules/masonry.json`` (2021 IRC free read-only, UK Approved Document A,
    Australia NCC 2022 Housing Provisions). Reports advisory warnings citing exact
    rule_id, source, edition, and section. Never modifies geometry or designs masonry.
    """
    norm_wt = (wall_type or "bearing_hollow").strip().lower()
    if norm_wt not in VALID_MASONRY_WALL_TYPES:
        return {
            "error": (
                f"Unknown wall_type {wall_type!r}. Valid wall_types: {sorted(VALID_MASONRY_WALL_TYPES)}."
            )
        }
    if tolerance_mm < 0.0 or not math.isfinite(tolerance_mm):
        return {"error": f"tolerance_mm must be a finite number >= 0, got {tolerance_mm!r}"}

    try:
        rules_map = _rules_by_id(rules_dir)
    except Exception as exc:
        return {"error": f"Failed to load construction rule tables: {exc}"}

    jur_entry, loc_meta, loc_err = _resolve_check_location(location, rules_dir=rules_dir)
    if loc_err is not None:
        return loc_err

    info, leaves, err = _load_leaf_members(path, include_hidden=include_hidden)
    if err is not None or info is None:
        return err or {"error": "Unable to inspect .skp file."}

    skipped_rules: list[str] = []
    ext_thick_rule = _rule_for_location(
        rules_map["MAS-EXT-WALL-THICKNESS-MIN"], jur_entry, skipped_rules
    )
    found_thick_rule = _rule_for_location(
        rules_map["MAS-FOUND-WALL-THICKNESS-MIN"], jur_entry, skipped_rules
    )
    leaf_rule = _rule_for_location(
        rules_map["MAS-CAVITY-LEAF-THICKNESS-MIN"], jur_entry, skipped_rules
    )
    cav_width_rule = _rule_for_location(rules_map["MAS-CAVITY-WIDTH-MIN"], jur_entry, skipped_rules)
    ht_rule = _rule_for_location(
        {
            "bearing_solid": rules_map["MAS-HT-RATIO-BEARING-SOLID-MAX"],
            "bearing_hollow": rules_map["MAS-HT-RATIO-BEARING-HOLLOW-MAX"],
            "nonbearing_exterior": rules_map["MAS-HT-RATIO-BEARING-HOLLOW-MAX"],
            "nonbearing_interior": rules_map["MAS-HT-RATIO-NONBEARING-INT-MAX"],
        }[norm_wt],
        jur_entry,
        skipped_rules,
    )
    lintel_short_rule = _rule_for_location(
        rules_map["MAS-LINTEL-BEARING-SHORT-MIN"], jur_entry, skipped_rules
    )
    lintel_long_rule = _rule_for_location(
        rules_map["MAS-LINTEL-BEARING-LONG-MIN"], jur_entry, skipped_rules
    )

    walls: list[dict[str, Any]] = []
    lintels: list[dict[str, Any]] = []
    bond_beams: list[dict[str, Any]] = []
    for node in leaves:
        role = _classify_masonry_element(node)
        if role == "masonry_wall":
            walls.append(node)
        elif role == "lintel":
            lintels.append(node)
        elif role == "bond_beam":
            bond_beams.append(node)

    warnings: list[dict[str, Any]] = []
    rules_checked: list[str] = []

    def _add_rule(rid: str) -> None:
        if rid not in rules_checked:
            rules_checked.append(rid)

    # 1. Cavity wall pairs (auto-detected parallel leaves OR explicit cavity=True)
    cavity_pairs, paired_paths = _find_cavity_pairs(walls)
    ht_max = float(ht_rule["value"]) if ht_rule is not None else None

    for w_a, w_b, _ax, gap_mm in cavity_pairs:
        t_a = round(min(w_a["_dims"][0], w_a["_dims"][1]), 2)
        t_b = round(min(w_b["_dims"][0], w_b["_dims"][1]), 2)
        if leaf_rule is not None:
            _add_rule(leaf_rule["rule_id"])
            leaf_min = float(leaf_rule["value"])
            for leaf, t_val in ((w_a, t_a), (w_b, t_b)):
                if t_val < leaf_min - tolerance_mm:
                    warnings.append(
                        _make_warning(
                            leaf_rule,
                            message=(
                                f"Cavity wall leaf {leaf['path']!r} thickness {t_val} mm is below "
                                f"minimum {leaf_min} mm."
                            ),
                            measured=t_val,
                            members=[leaf["path"]],
                        )
                    )

        if cav_width_rule is not None:
            _add_rule(cav_width_rule["rule_id"])
            cav_min = float(cav_width_rule["value"])
            if gap_mm < cav_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        cav_width_rule,
                        message=(
                            f"Clear cavity width {gap_mm} mm between {w_a['path']!r} and "
                            f"{w_b['path']!r} is below minimum {cav_min} mm."
                        ),
                        measured=gap_mm,
                        members=[w_a["path"], w_b["path"]],
                    )
                )

        # IRC Table R606.6.4 Note 1: effective thickness for cavity wall h/t is sum of leaf thicknesses
        if ht_rule is not None and ht_max is not None:
            _add_rule(ht_rule["rule_id"])
            t_sum = t_a + t_b
            h_max = round(max(w_a["_dims"][2], w_b["_dims"][2]), 2)
            if t_sum > 0.0:
                ht_ratio = round(h_max / t_sum, 2)
                if ht_ratio > ht_max + 0.05:
                    warnings.append(
                        _make_warning(
                            ht_rule,
                            message=(
                                f"Cavity wall ({w_a['path']!r} + {w_b['path']!r}) height-to-thickness "
                                f"ratio {ht_ratio} (h={h_max} mm, t_sum={t_sum} mm) exceeds "
                                f"{norm_wt} limit {ht_max}."
                            ),
                            measured=ht_ratio,
                            members=[w_a["path"], w_b["path"]],
                            context={"height_mm": h_max, "effective_thickness_mm": t_sum},
                        )
                    )

    # 2. Unpaired single-wythe masonry walls
    for w in walls:
        if w["path"] in paired_paths:
            continue
        dx, dy, dz = w["_dims"]
        thick = round(min(dx, dy), 2)
        height = round(dz, 2)
        raw_txt, _toks = _element_text_tokens(w)

        if cavity or any(tok in raw_txt for tok in ("leaf", "wythe", "cavity")):
            t_rule = leaf_rule
        elif "foundation" in raw_txt or "stem" in raw_txt:
            t_rule = found_thick_rule
        else:
            t_rule = ext_thick_rule

        if t_rule is not None:
            _add_rule(t_rule["rule_id"])
            t_min = float(t_rule["value"])
            if thick < t_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        t_rule,
                        message=(
                            f"Masonry wall {w['path']!r} thickness {thick} mm is below "
                            f"prescriptive minimum {t_min} mm."
                        ),
                        measured=thick,
                        members=[w["path"]],
                    )
                )

        if ht_rule is not None and ht_max is not None and thick > 0.0:
            _add_rule(ht_rule["rule_id"])
            ht_ratio = round(height / thick, 2)
            if ht_ratio > ht_max + 0.05:
                warnings.append(
                    _make_warning(
                        ht_rule,
                        message=(
                            f"Masonry wall {w['path']!r} height-to-thickness ratio {ht_ratio} "
                            f"(h={height} mm, t={thick} mm) exceeds {norm_wt} limit {ht_max}."
                        ),
                        measured=ht_ratio,
                        members=[w["path"]],
                        context={"height_mm": height, "thickness_mm": thick},
                    )
                )

    # 3. Masonry lintel end bearing (checked when lintels and supporting jamb wall segments exist)
    lintel_summaries: list[dict[str, Any]] = []
    for lin in lintels:
        ldx, ldy, _ldz = lin["_dims"]
        ax = "x" if ldx >= ldy else "y"
        l0, l1, lp0, lp1, lz0, _lz1 = _axis_coords(lin["_box"], ax)
        l_mid = 0.5 * (l0 + l1)

        left_supports: list[float] = []
        right_supports: list[float] = []
        left_inner_edges: list[float] = []
        right_inner_edges: list[float] = []

        for w in walls:
            w0, w1, wp0, wp1, wz0, wz1 = _axis_coords(w["_box"], ax)
            if min(lp1, wp1) - max(lp0, wp0) <= 0.0:
                continue
            # Wall segment must support beneath the lintel (top near lz0, or rising past lz0)
            if wz1 < lz0 - 25.0 or wz0 >= lz0 - 10.0:
                continue
            ov = min(l1, w1) - max(l0, w0)
            if ov <= 0.5:
                continue
            # Ignore a continuous spandrel/wall panel spanning all the way across the lintel
            if w0 <= l0 + 1.0 and w1 >= l1 - 1.0:
                continue
            if 0.5 * (w0 + w1) < l_mid:
                left_supports.append(ov)
                left_inner_edges.append(min(l1, w1))
            else:
                right_supports.append(ov)
                right_inner_edges.append(max(l0, w0))

        left_b = round(max(left_supports), 2) if left_supports else 0.0
        right_b = round(max(right_supports), 2) if right_supports else 0.0
        span_l = max(left_inner_edges) if left_inner_edges else l0
        span_r = min(right_inner_edges) if right_inner_edges else l1
        clear_span = round(max(0.0, span_r - span_l), 2)

        b_rule = lintel_long_rule if clear_span > 1200.0 else lintel_short_rule
        b_min: float | None = None
        if b_rule is not None:
            _add_rule(b_rule["rule_id"])
            b_min = float(b_rule["value"])

            if left_b < b_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        b_rule,
                        message=(
                            f"Masonry lintel {lin['path']!r} left-end bearing {left_b} mm is below "
                            f"minimum {b_min} mm (clear span {clear_span} mm)."
                        ),
                        measured=left_b,
                        members=[lin["path"]],
                        context={"side": "left", "clear_span_mm": clear_span},
                    )
                )
            if right_b < b_min - tolerance_mm:
                warnings.append(
                    _make_warning(
                        b_rule,
                        message=(
                            f"Masonry lintel {lin['path']!r} right-end bearing {right_b} mm is below "
                            f"minimum {b_min} mm (clear span {clear_span} mm)."
                        ),
                        measured=right_b,
                        members=[lin["path"]],
                        context={"side": "right", "clear_span_mm": clear_span},
                    )
                )

        lintel_summaries.append(
            {
                "lintel": lin["path"],
                "clear_span_mm": clear_span,
                "left_bearing_mm": left_b,
                "right_bearing_mm": right_b,
                "min_bearing_mm": b_min,
            }
        )

    result: dict[str, Any] = {
        "status": "warnings" if warnings else "ok",
        "path": info["path"],
        "options": {
            "wall_type": norm_wt,
            "cavity": bool(cavity),
            "tolerance_mm": tolerance_mm,
        },
        "rules_checked": rules_checked,
        "counts": {
            "masonry_walls": len(walls),
            "cavity_pairs": len(cavity_pairs),
            "lintels": len(lintels),
            "bond_beams": len(bond_beams),
        },
        "warnings_count": len(warnings),
        "warnings": warnings,
    }
    if lintel_summaries:
        result["lintels"] = lintel_summaries
    return _attach_location_meta(
        result, loc_meta, jur_entry, rules_checked, skipped_rules, "masonry"
    )
