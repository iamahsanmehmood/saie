"""evals/lgs_wall_panel/checks.py — Offline file_* checks for the LGS wall panel brief.

Reads a candidate `.skp` purely through SAIE's offline `file_info`, `file_tree`,
`file_inspect`, and `file_quantities` tools and grades:
  - overall world bounds (`4800 x 90 x 2700 mm`)
  - zero loose root geometry & 100% closed manifold solids
  - counts per member category (tracks, full studs, headers, sills, cripples, noggins)
  - clear door opening (`X=[640, 1540], Z=[0, 2100]`) and clear window opening
    (`X=[2740, 3940], Z=[900, 2100]`) with zero intruding members
  - zero member-to-member interior overlaps
  - surface areas by tag and total steel volume within tolerance
"""

from __future__ import annotations

import math
import pathlib
from typing import Any

from evals.runner import CheckResult, EvalReport
from su_mcp_bridge.core.file_mode import file_info, file_quantities, file_tree

BRIEF_NAME = "lgs_wall_panel"

# Target envelope (mm)
EXPECTED_MIN_MM = [0.0, 0.0, 0.0]
EXPECTED_MAX_MM = [4800.0, 90.0, 2700.0]
EXPECTED_SIZE_MM = [4800.0, 90.0, 2700.0]
BOUNDS_TOL_MM = 2.0

# Clear rough openings (mm): (x_min, x_max, y_min, y_max, z_min, z_max)
DOOR_OPENING_MM = (640.0, 1540.0, 0.0, 90.0, 0.0, 2100.0)
WINDOW_OPENING_MM = (2740.0, 3940.0, 0.0, 90.0, 900.0, 2100.0)
INTRUSION_TOL_MM = 1.0

# Expected counts by role
EXPECTED_COUNTS = {
    "tracks": 3,
    "studs": 8,
    "headers": 2,
    "sills": 1,
    "cripples": 5,
    "head_cripples": 3,
    "sill_cripples": 2,
    "noggins": 5,
    "total_members": 24,
}

# Analytical areas (m2) & total solid volume (m3)
EXPECTED_AREA_BY_TAG_M2 = {
    "Tracks": 2.2836,
    "Studs": 5.5072,
    "Headers_Sills": 1.2444,
    "Cripples": 0.8056,
    "Noggins": 0.6548,
}
EXPECTED_TOTAL_AREA_M2 = 10.4956
EXPECTED_TOTAL_VOLUME_M3 = 0.153
REL_TOL = 0.02


def _aabb_interior_overlap(
    box_a: tuple[float, float, float, float, float, float],
    box_b: tuple[float, float, float, float, float, float],
    tol_mm: float = INTRUSION_TOL_MM,
) -> tuple[float, float, float] | None:
    """Return `(ox, oy, oz)` if two AABBs overlap strictly beyond *tol_mm* on all 3 axes."""
    ox = min(box_a[1], box_b[1]) - max(box_a[0], box_b[0])
    oy = min(box_a[3], box_b[3]) - max(box_a[2], box_b[2])
    oz = min(box_a[5], box_b[5]) - max(box_a[4], box_b[4])
    if ox > tol_mm and oy > tol_mm and oz > tol_mm:
        return (round(ox, 2), round(oy, 2), round(oz, 2))
    return None


def _node_box(node: dict[str, Any]) -> tuple[float, float, float, float, float, float] | None:
    b = node.get("bounds_mm")
    if not b:
        return None
    mn = b["min"]
    mx = b["max"]
    return (float(mn[0]), float(mx[0]), float(mn[1]), float(mx[1]), float(mn[2]), float(mx[2]))


def _classify_member(node: dict[str, Any]) -> str:
    """Classify a placed framing member into a role using tag, name, and Z geometry."""
    tag = str(node.get("tag", "")).lower()
    name = f"{node.get('name', '')} {node.get('definition_name', '')}".lower()
    box = _node_box(node)

    if tag == "tracks" or "track" in name or "plate" in name:
        return "tracks"
    if tag == "noggins" or "noggin" in name or "blocking" in name:
        return "noggins"
    if tag == "cripples" or "cripple" in name:
        return "cripples"
    if tag == "headers_sills" or "header" in name or "lintel" in name or "sill" in name:
        if "sill" in name:
            return "sills"
        if "header" in name or "lintel" in name:
            return "headers"
        if box is not None and box[5] <= 950.0:
            return "sills"
        return "headers"
    if tag == "studs" or "stud" in name or "jamb" in name:
        return "studs"
    return "other"


def check_lgs_wall_panel(skp_path: str | pathlib.Path) -> EvalReport:
    """Grade *skp_path* against `evals/lgs_wall_panel/brief.md` using `file_*` tools."""
    path_str = str(skp_path)
    checks: list[CheckResult] = []

    info = file_info(path_str)
    if "error" in info:
        checks.append(
            CheckResult(
                name="parse_ok",
                passed=False,
                detail=f"file_info failed: {info['error']}",
                actual=info,
                expected="valid .skp file",
            )
        )
        return EvalReport(brief=BRIEF_NAME, skp_path=path_str, checks=tuple(checks))

    checks.append(
        CheckResult(
            name="parse_ok",
            passed=True,
            detail=f"Parsed {info['format']} .skp (SketchUp {info['sketchup_version']})",
            actual=info["format"],
            expected="vff or classic",
        )
    )

    tree = file_tree(path_str)
    qty = file_quantities(path_str, include_hidden=True)

    # 1. Overall panel bounds
    bounds = info.get("bounds_mm")
    if not bounds:
        checks.append(
            CheckResult(
                name="overall_bounds_mm",
                passed=False,
                detail="Model has no geometry bounds",
                actual=None,
                expected={"min": EXPECTED_MIN_MM, "max": EXPECTED_MAX_MM},
            )
        )
    else:
        errs = [abs(bounds["min"][i] - EXPECTED_MIN_MM[i]) for i in range(3)] + [
            abs(bounds["max"][i] - EXPECTED_MAX_MM[i]) for i in range(3)
        ]
        max_err = round(max(errs), 4)
        ok_bounds = max_err <= BOUNDS_TOL_MM
        checks.append(
            CheckResult(
                name="overall_bounds_mm",
                passed=ok_bounds,
                detail=(
                    f"Bounds min={bounds['min']} max={bounds['max']} "
                    f"(max axis error {max_err} mm <= {BOUNDS_TOL_MM} mm)"
                    if ok_bounds
                    else f"Bounds mismatch: got min={bounds['min']} max={bounds['max']}, "
                    f"expected min={EXPECTED_MIN_MM} max={EXPECTED_MAX_MM} (err={max_err} mm)"
                ),
                actual=bounds,
                expected={
                    "min": EXPECTED_MIN_MM,
                    "max": EXPECTED_MAX_MM,
                    "size": EXPECTED_SIZE_MM,
                },
            )
        )

    # 2. No loose root geometry
    root_faces = info["counts"]["root_faces"]
    root_edges = info["counts"]["root_edges"]
    checks.append(
        CheckResult(
            name="no_loose_root_geometry",
            passed=(root_faces == 0 and root_edges == 0),
            detail=f"root_faces={root_faces}, root_edges={root_edges}",
            actual={"root_faces": root_faces, "root_edges": root_edges},
            expected={"root_faces": 0, "root_edges": 0},
        )
    )

    # Collect leaf framing member nodes (nodes with direct faces and no child instances)
    leaf_nodes = [
        n
        for n in tree.get("nodes", [])
        if n["counts"]["faces"] > 0 and n["counts"]["children"] == 0
    ]

    # 3. All framing members are closed manifold solids
    non_solids = [n["path"] for n in leaf_nodes if not n.get("is_solid")]
    solid_count = qty["totals"]["solid_count"]
    solids_ok = (not non_solids) and solid_count == EXPECTED_COUNTS["total_members"]
    checks.append(
        CheckResult(
            name="all_members_closed_solids",
            passed=solids_ok,
            detail=(
                f"All {solid_count} members are closed manifold solids"
                if solids_ok
                else f"solid_count={solid_count} (expected {EXPECTED_COUNTS['total_members']}), "
                f"non_solids={non_solids}"
            ),
            actual={"solid_count": solid_count, "non_solids": non_solids},
            expected={"solid_count": EXPECTED_COUNTS["total_members"], "non_solids": []},
        )
    )

    # 4. Member counts by role
    role_buckets: dict[str, list[dict[str, Any]]] = {
        "tracks": [],
        "studs": [],
        "headers": [],
        "sills": [],
        "cripples": [],
        "noggins": [],
        "other": [],
    }
    for n in leaf_nodes:
        role_buckets[_classify_member(n)].append(n)

    head_cripples = [
        n for n in role_buckets["cripples"] if (_node_box(n) or (0, 0, 0, 0, 0, 0))[4] >= 2090.0
    ]
    sill_cripples = [
        n
        for n in role_buckets["cripples"]
        if (_node_box(n) or (0, 0, 0, 0, 9999, 9999))[5] <= 910.0
    ]
    actual_counts = {
        "tracks": len(role_buckets["tracks"]),
        "studs": len(role_buckets["studs"]),
        "headers": len(role_buckets["headers"]),
        "sills": len(role_buckets["sills"]),
        "cripples": len(role_buckets["cripples"]),
        "head_cripples": len(head_cripples),
        "sill_cripples": len(sill_cripples),
        "noggins": len(role_buckets["noggins"]),
        "total_members": len(leaf_nodes),
    }
    counts_ok = actual_counts == EXPECTED_COUNTS and not role_buckets["other"]
    checks.append(
        CheckResult(
            name="member_counts_by_type",
            passed=counts_ok,
            detail=(
                f"Exact member counts matched: {actual_counts}"
                if counts_ok
                else f"Count mismatch: actual={actual_counts} (other={len(role_buckets['other'])}), "
                f"expected={EXPECTED_COUNTS}"
            ),
            actual=actual_counts,
            expected=EXPECTED_COUNTS,
        )
    )

    # 5. Door opening clear of studs, tracks, cripples, headers, sills, and noggins
    door_intruders: list[dict[str, Any]] = []
    for n in leaf_nodes:
        box = _node_box(n)
        if box is None:
            continue
        ov = _aabb_interior_overlap(box, DOOR_OPENING_MM)
        if ov is not None:
            door_intruders.append({"member": n["path"], "overlap_mm": list(ov)})
    checks.append(
        CheckResult(
            name="door_opening_clear",
            passed=not door_intruders,
            detail=(
                "Door opening X=[640,1540] Z=[0,2100] is clear of all framing members"
                if not door_intruders
                else f"Door opening intruded by: {door_intruders}"
            ),
            actual=door_intruders,
            expected=[],
        )
    )

    # 6. Window opening clear of studs, tracks, cripples, headers, sills, and noggins
    win_intruders: list[dict[str, Any]] = []
    for n in leaf_nodes:
        box = _node_box(n)
        if box is None:
            continue
        ov = _aabb_interior_overlap(box, WINDOW_OPENING_MM)
        if ov is not None:
            win_intruders.append({"member": n["path"], "overlap_mm": list(ov)})
    checks.append(
        CheckResult(
            name="window_opening_clear",
            passed=not win_intruders,
            detail=(
                "Window opening X=[2740,3940] Z=[900,2100] is clear of all framing members"
                if not win_intruders
                else f"Window opening intruded by: {win_intruders}"
            ),
            actual=win_intruders,
            expected=[],
        )
    )

    # 7. Zero pairwise interior overlaps between framing members
    member_overlaps: list[dict[str, Any]] = []
    boxes = [(n["path"], _node_box(n)) for n in leaf_nodes]
    for i in range(len(boxes)):
        name_a, box_a = boxes[i]
        if box_a is None:
            continue
        for j in range(i + 1, len(boxes)):
            name_b, box_b = boxes[j]
            if box_b is None:
                continue
            ov = _aabb_interior_overlap(box_a, box_b)
            if ov is not None:
                member_overlaps.append({"a": name_a, "b": name_b, "overlap_mm": list(ov)})
    checks.append(
        CheckResult(
            name="no_member_overlaps",
            passed=not member_overlaps,
            detail=(
                "Zero interior overlaps among all framing members"
                if not member_overlaps
                else f"Found {len(member_overlaps)} overlapping member pair(s): {member_overlaps[:3]}"
            ),
            actual=member_overlaps,
            expected=[],
        )
    )

    # 8. Surface areas by tag and total steel volume
    area_by_tag = {
        tag: round(rec["area_m2"], 4) for tag, rec in qty.get("face_area_by_tag", {}).items()
    }
    area_mismatches: list[str] = []
    for tag, exp_area in EXPECTED_AREA_BY_TAG_M2.items():
        got = area_by_tag.get(tag)
        if got is None or not math.isclose(got, exp_area, rel_tol=REL_TOL):
            area_mismatches.append(f"{tag}: got={got} expected={exp_area}")
    total_area = round(qty["totals"]["total_face_area_m2"], 4)
    total_vol = round(qty["totals"]["total_solid_volume_m3"], 6)
    if not math.isclose(total_area, EXPECTED_TOTAL_AREA_M2, rel_tol=REL_TOL):
        area_mismatches.append(f"total_area: got={total_area} expected={EXPECTED_TOTAL_AREA_M2}")
    if not math.isclose(total_vol, EXPECTED_TOTAL_VOLUME_M3, rel_tol=REL_TOL):
        area_mismatches.append(f"total_volume: got={total_vol} expected={EXPECTED_TOTAL_VOLUME_M3}")

    checks.append(
        CheckResult(
            name="total_areas_and_volume",
            passed=not area_mismatches,
            detail=(
                f"Areas by tag ({area_by_tag}), total area={total_area} m2, "
                f"steel volume={total_vol} m3 match targets within {int(REL_TOL * 100)}%"
                if not area_mismatches
                else f"Takeoff mismatch: {'; '.join(area_mismatches)}"
            ),
            actual={
                "area_by_tag_m2": area_by_tag,
                "total_area_m2": total_area,
                "total_volume_m3": total_vol,
            },
            expected={
                "area_by_tag_m2": EXPECTED_AREA_BY_TAG_M2,
                "total_area_m2": EXPECTED_TOTAL_AREA_M2,
                "total_volume_m3": EXPECTED_TOTAL_VOLUME_M3,
            },
        )
    )

    return EvalReport(brief=BRIEF_NAME, skp_path=path_str, checks=tuple(checks))
