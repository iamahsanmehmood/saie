"""core/jurisdictions.py — Building codes and structural standards lookup by location.

Reads SAIE's bundled ``rules/jurisdictions.json`` table (from ``rules/`` in a repo
checkout or ``su_mcp_bridge/_bundled_rules/`` in a wheel install) and answers:
which model building code and residential/structural standards apply for a country
(and state, province, or devolved nation where it changes things) across LGS,
timber, concrete, and masonry — including whether each standard is free to read
and its official link.

Scope boundary:
    Reference lookup and vocabulary ONLY. Local adoption, code cycle, state or
    municipal amendments, climatic/wind/seismic maps, and Eurocode National
    Annexes vary by authority having jurisdiction (AHJ) and must always be
    confirmed by the user or engineer of record. Nothing here sizes members or
    designs structure.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

VALID_STANDARD_SYSTEMS = frozenset({"all", "lgs", "timber", "concrete", "masonry"})

_SYSTEM_ALIASES: dict[str, str] = {
    "all": "all",
    "lgs": "lgs",
    "cfs": "lgs",
    "steel": "lgs",
    "cold_formed_steel": "lgs",
    "cold-formed-steel": "lgs",
    "lgs_wall": "lgs",
    "lgs_floor": "lgs",
    "lgs_roof": "lgs",
    "timber": "timber",
    "wood": "timber",
    "lumber": "timber",
    "timber_wall": "timber",
    "timber_wall_us": "timber",
    "timber_floor": "timber",
    "timber_roof": "timber",
    "concrete": "concrete",
    "concrete_slab": "concrete",
    "concrete_footing": "concrete",
    "concrete_wall": "concrete",
    "concrete_rebar": "concrete",
    "masonry": "masonry",
    "cmu": "masonry",
    "brick": "masonry",
    "block": "masonry",
    "masonry_wall": "masonry",
    "masonry_openings": "masonry",
}


def _get_rules_dir(rules_dir: pathlib.Path | None = None) -> pathlib.Path:
    if rules_dir is not None:
        return rules_dir
    pkg_root = pathlib.Path(__file__).resolve().parent.parent  # su_mcp_bridge/
    repo_candidate = pkg_root.parent.parent / "rules"
    if repo_candidate.is_dir():
        return repo_candidate
    bundled = pkg_root / "_bundled_rules"
    if bundled.is_dir():
        return bundled
    raise FileNotFoundError(f"SAIE rules directory not found at {repo_candidate} or {bundled}")


def load_jurisdictions_table(rules_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Load and validate ``rules/jurisdictions.json``."""
    root = _get_rules_dir(rules_dir)
    jpath = root / "jurisdictions.json"
    if not jpath.is_file():
        raise FileNotFoundError(f"Jurisdictions table not found at {jpath}")
    payload = json.loads(jpath.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("jurisdictions"), list):
        raise ValueError(f"{jpath} must be a JSON object with a 'jurisdictions' list")

    by_code: dict[str, dict[str, Any]] = {}
    for entry in payload["jurisdictions"]:
        if not isinstance(entry, dict) or not entry.get("code"):
            raise ValueError(f"Invalid jurisdiction entry in {jpath}: missing 'code'")
        code = str(entry["code"]).strip()
        if code in by_code:
            raise ValueError(f"Duplicate jurisdiction code {code!r} in {jpath}")
        by_code[code] = dict(entry)

    # Resolve inherited `systems` blocks so every entry is self-contained.
    resolved_list: list[dict[str, Any]] = []
    for entry in payload["jurisdictions"]:
        item = dict(entry)
        parent_ref = item.get("inherits_systems_from")
        if parent_ref:
            parent = by_code.get(str(parent_ref))
            if parent is None or "systems" not in parent:
                raise ValueError(
                    f"Jurisdiction {item['code']!r} inherits systems from unknown code {parent_ref!r}"
                )
            merged_systems = dict(parent["systems"])
            if isinstance(item.get("systems"), dict):
                merged_systems.update(item["systems"])
            item["systems"] = merged_systems
        if not isinstance(item.get("systems"), dict):
            raise ValueError(f"Jurisdiction {item['code']!r} is missing 'systems'")
        bc = item.get("building_code_in_force")
        if not isinstance(bc, dict) or not str(bc.get("checked") or "").strip():
            raise ValueError(
                f"Jurisdiction {item['code']!r} building_code_in_force is missing 'checked' month"
            )
        for sys_key in ("lgs", "timber", "concrete", "masonry"):
            if sys_key not in item["systems"]:
                raise ValueError(f"Jurisdiction {item['code']!r} missing system {sys_key!r}")
        resolved_list.append(item)

    payload["jurisdictions"] = resolved_list
    return payload


def list_supported_jurisdictions(rules_dir: pathlib.Path | None = None) -> list[dict[str, str]]:
    """Return compact summary of all supported jurisdiction codes and labels."""
    table = load_jurisdictions_table(rules_dir)
    out: list[dict[str, str]] = []
    for entry in table["jurisdictions"]:
        label = (
            f"{entry['subdivision']}, {entry['country']}"
            if entry.get("subdivision")
            else str(entry["country"])
        )
        out.append({"code": str(entry["code"]), "label": label})
    return out


def _normalize_query(text: str) -> str:
    return " ".join(text.strip().lower().replace("_", " ").split())


def resolve_jurisdiction(
    location: str,
    rules_dir: pathlib.Path | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve a free-form country/state/province string to a jurisdiction entry.

    Returns ``(entry, disambiguation_note)``. Returns ``(None, None)`` if no
    jurisdiction matches; never guesses an unrelated country.
    """
    raw = (location or "").strip()
    if not raw:
        return None, None

    norm = _normalize_query(raw)
    table = load_jurisdictions_table(rules_dir)
    entries = table["jurisdictions"]

    disambiguation_note: str | None = None
    if norm == "ca":
        disambiguation_note = (
            "Interpreted 'CA' as Canada (ISO 3166-1 country code). "
            "For California, USA, pass 'US-CA' or 'California'."
        )

    # 1. Exact code match (e.g. 'US', 'US-CA', 'UK-SCT', 'EU-DE')
    for entry in entries:
        if _normalize_query(str(entry["code"])) == norm:
            return entry, disambiguation_note

    # 2. Exact alias or country / subdivision match
    for entry in entries:
        aliases = {_normalize_query(str(a)) for a in entry.get("aliases", [])}
        aliases.add(_normalize_query(str(entry.get("country", ""))))
        if entry.get("subdivision"):
            sub = _normalize_query(str(entry["subdivision"]))
            aliases.add(sub)
            aliases.add(f"{sub}, {_normalize_query(str(entry['country']))}")
            aliases.add(f"{sub} {_normalize_query(str(entry['country']))}")
        if norm in aliases:
            return entry, disambiguation_note

    # 3. Handle comma-separated 'City, State/Country' or 'State, Country' forms
    #    by matching the most specific segment first, then country segment.
    if "," in norm:
        parts = [p.strip() for p in norm.split(",") if p.strip()]
        # Try combined last two parts (e.g. 'Los Angeles, California, USA' -> 'california, usa')
        if len(parts) >= 2:
            tail_pair = f"{parts[-2]}, {parts[-1]}"
            for entry in entries:
                aliases = {_normalize_query(str(a)) for a in entry.get("aliases", [])}
                if tail_pair in aliases:
                    return entry, None
        # Try each part from most specific (subdivision) to broadest (country)
        for part in parts:
            if part == "ca" and any(p in ("us", "usa", "united states") for p in parts):
                for entry in entries:
                    if entry["code"] == "US-CA":
                        return entry, None
            for entry in entries:
                if entry.get("subdivision") and (
                    part == _normalize_query(str(entry["subdivision"]))
                    or part in {_normalize_query(str(a)) for a in entry.get("aliases", [])}
                ):
                    return entry, None
        for part in reversed(parts):
            for entry in entries:
                if not entry.get("subdivision") and part in {
                    _normalize_query(str(a)) for a in entry.get("aliases", [])
                }:
                    return entry, (
                        f"Matched country-level jurisdiction {entry['code']!r} from {raw!r}; "
                        "confirm state/provincial or municipal amendments locally."
                    )

    return None, None


def rule_matches_jurisdiction(
    rule: dict[str, Any],
    jurisdiction_entry: dict[str, Any],
) -> bool:
    """Return True if a ``rules/*.json`` row applies to ``jurisdiction_entry``."""
    rule_jurs = {str(j).upper() for j in rule.get("jurisdiction", [])}
    if not rule_jurs:
        return False
    target_jurs = {str(j).upper() for j in jurisdiction_entry.get("rule_table_jurisdictions", [])}
    target_jurs.add(str(jurisdiction_entry["code"]).upper())
    return bool(rule_jurs & target_jurs)


def standards_lookup(
    location: str | None = None,
    system: str = "all",
    rules_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Look up building codes and residential/structural standards for a location.

    Parameters
    ----------
    location:
        Country, state, province, or devolved nation (e.g. ``"US"``,
        ``"California"``, ``"Canada"``, ``"Ontario"``, ``"Australia"``,
        ``"New Zealand"``, ``"UK"``, ``"Scotland"``, ``"EU"``, ``"Germany"``).
        If omitted or empty, returns an explicit no-location response instead
        of guessing.
    system:
        ``"all"`` (default), ``"lgs"``, ``"timber"``, ``"concrete"``, or
        ``"masonry"`` (also accepts aliases like ``"cfs"``, ``"wood"``, ``"cmu"``).
    """
    norm_sys_raw = (system or "all").strip().lower()
    norm_sys = _SYSTEM_ALIASES.get(norm_sys_raw)
    if norm_sys is None:
        return {
            "error": (
                f"Unknown system {system!r}. Valid systems: {sorted(VALID_STANDARD_SYSTEMS)}."
            )
        }

    try:
        table = load_jurisdictions_table(rules_dir)
    except Exception as exc:
        return {"error": f"Failed to load jurisdictions table: {exc}"}

    supported = list_supported_jurisdictions(rules_dir)

    if location is None or not str(location).strip():
        return {
            "status": "location_required",
            "location_specified": False,
            "matched": False,
            "system": norm_sys,
            "message": (
                "No project location was provided. SAIE does not guess a building code "
                "jurisdiction. Pass a country or state/province (for example 'US', "
                "'California', 'Canada', 'Ontario', 'Australia', 'New Zealand', 'UK', "
                "'Scotland', 'EU', or 'Germany')."
            ),
            "local_amendments_warning": table["local_amendments_notice"],
            "supported_jurisdictions": supported,
        }

    entry, disambiguation_note = resolve_jurisdiction(str(location), rules_dir=rules_dir)
    if entry is None:
        return {
            "status": "not_found",
            "location_specified": True,
            "matched": False,
            "location_query": str(location),
            "system": norm_sys,
            "error": (
                f"No jurisdiction entry found for {location!r}. SAIE does not guess "
                "codes for unlisted locations; confirm local codes with the Authority "
                "Having Jurisdiction (AHJ)."
            ),
            "local_amendments_warning": table["local_amendments_notice"],
            "supported_jurisdictions": supported,
        }

    all_systems: dict[str, Any] = entry["systems"]
    selected_systems = all_systems if norm_sys == "all" else {norm_sys: all_systems[norm_sys]}

    # Cross-reference SAIE's bundled rules/*.json to report which automated check rows
    # actually cover this jurisdiction + system.
    from su_mcp_bridge.core.construction_checks import load_rule_tables

    all_rules, _ = load_rule_tables(rules_dir)
    matching_rule_ids: list[str] = []
    for row in all_rules:
        if not rule_matches_jurisdiction(row, entry):
            continue
        if norm_sys != "all":
            mat = row.get("material_system", "")
            if norm_sys in ("lgs", "timber"):
                if mat not in (norm_sys, "both"):
                    continue
            elif mat != norm_sys:
                continue
        matching_rule_ids.append(str(row["rule_id"]))

    result: dict[str, Any] = {
        "status": "ok",
        "location_specified": True,
        "matched": True,
        "location_query": str(location),
        "jurisdiction_code": entry["code"],
        "country": entry["country"],
        "subdivision": entry.get("subdivision"),
        "parent_code": entry.get("parent_code"),
        "system": norm_sys,
        "building_code_in_force": entry["building_code_in_force"],
        "standards": selected_systems,
        "saie_bundled_rule_ids": matching_rule_ids,
        "saie_bundled_rule_count": len(matching_rule_ids),
        "local_amendments_warning": entry["local_amendments_warning"],
        "advisory_note": (
            "Reference lookup only; SAIE checks geometry against free-to-read public rules "
            "and never sizes structural members or replaces the Authority Having Jurisdiction "
            "(AHJ) or structural engineer of record."
        ),
    }
    if disambiguation_note:
        result["disambiguation_note"] = disambiguation_note
    if not matching_rule_ids:
        result["bundled_rules_note"] = (
            f"SAIE currently bundles no free-to-read automated rule rows in rules/*.json "
            f"for {entry['code']} ({norm_sys}). Use the cited standards above for manual "
            "verification; check_* tools will not silently substitute another country's rules."
        )
    return result
