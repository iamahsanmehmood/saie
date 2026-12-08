"""evals/single_room_house/checks.py — Offline file_* checks for the single-room house brief.

Reads a candidate `.skp` purely through SAIE's offline `file_info`, `file_tree`,
`file_inspect`, and `file_quantities` tools and grades:
  - overall world bounds (`[-400, -400, 0] -> [6400, 4400, 4154.7] mm`)
  - zero loose root geometry & 100% closed manifold solids
  - counts per element category (1 slab, 6 walls [4 main + 2 gable], 2 roof slopes,
    3 openings [1 door + 2 windows])
  - wall openings punched cleanly (`hole_count >= 1` for window faces, net punched wall
    volumes matching 1 door + 2 windows, opening frame positions aligned to brief)
  - symmetrical gable roof pitch (`30.0 deg +/- 0.5 deg` on both South and North slopes)
  - total surface areas by tag and total solid volumes within tolerance
"""

from __future__ import annotations

import math
import pathlib
from typing import Any

from evals.runner import CheckResult, EvalReport
from su_mcp_bridge.core.file_mode import file_info, file_inspect, file_quantities, file_tree

BRIEF_NAME = "single_room_house"

# Target overall bounds including 400 mm roof overhang (mm)
EXPECTED_MIN_MM = [-400.0, -400.0, 0.0]
EXPECTED_MAX_MM = [6400.0, 4400.0, 4154.7005]
BOUNDS_TOL_MM = 5.0

# Target roof pitch (degrees)
EXPECTED_PITCH_DEG = 30.0
PITCH_TOL_DEG = 0.5

# Target opening frame boxes (x_min, x_max, y_min, y_max, z_min, z_max)
EXPECTED_OPENINGS_MM = {
    "door": (1000.0, 1900.0, 0.0, 200.0, 150.0, 2250.0),
    "window_south": (3400.0, 4600.0, 0.0, 200.0, 1050.0, 2250.0),
    "window_north": (2400.0, 3600.0, 3800.0, 4000.0, 1050.0, 2250.0),
}

# Expected counts
EXPECTED_COUNTS = {
    "slab": 1,
    "main_walls": 4,
    "gable_walls": 2,
    "roof_slopes": 2,
    "doors": 1,
    "windows": 2,
    "total_elements": 12,
}

# Analytical areas (m2) and volumes (m3)
EXPECTED_AREA_BY_TAG_M2 = {
    "Slab": 51.0,
    "Walls": 121.5851,
    "Roof": 80.8989,
    "Openings": 7.12,
}
EXPECTED_TOTAL_AREA_M2 = 260.604
EXPECTED_TOTAL_VOLUME_M3 = 18.97576
EXPECTED_WALL_SOUTH_VOL_M3 = 2.574
EXPECTED_WALL_NORTH_VOL_M3 = 2.952
REL_TOL = 0.02


def _node_box(node: dict[str, Any]) -> tuple[float, float, float, float, float, float] | None:
    b = node.get("bounds_mm")
    if not b:
        return None
    mn = b["min"]
    mx = b["max"]
    return (float(mn[0]), float(mx[0]), float(mn[1]), float(mx[1]), float(mn[2]), float(mx[2]))


def _box_matches(
    actual: tuple[float, float, float, float, float, float] | None,
    expected: tuple[float, float, float, float, float, float],
    tol_mm: float = BOUNDS_TOL_MM,
) -> bool:
    if actual is None:
        return False
    return all(abs(actual[i] - expected[i]) <= tol_mm for i in range(6))


def check_single_room_house(skp_path: str | pathlib.Path) -> EvalReport:
    """Grade *skp_path* against `evals/single_room_house/brief.md` using `file_*` tools."""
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

    # 1. Overall house bounds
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
                expected={"min": EXPECTED_MIN_MM, "max": EXPECTED_MAX_MM},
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

    leaf_nodes = [
        n
        for n in tree.get("nodes", [])
        if n["counts"]["faces"] > 0 and n["counts"]["children"] == 0
    ]

    # 3. Closed manifold solids
    non_solids = [n["path"] for n in leaf_nodes if not n.get("is_solid")]
    solid_count = qty["totals"]["solid_count"]
    solids_ok = (not non_solids) and solid_count == EXPECTED_COUNTS["total_elements"]
    checks.append(
        CheckResult(
            name="all_elements_closed_solids",
            passed=solids_ok,
            detail=(
                f"All {solid_count} elements are closed manifold solids"
                if solids_ok
                else f"solid_count={solid_count} (expected {EXPECTED_COUNTS['total_elements']}), "
                f"non_solids={non_solids}"
            ),
            actual={"solid_count": solid_count, "non_solids": non_solids},
            expected={"solid_count": EXPECTED_COUNTS["total_elements"], "non_solids": []},
        )
    )

    # 4. Counts per element category
    slabs = [n for n in leaf_nodes if n.get("tag") == "Slab"]
    walls = [n for n in leaf_nodes if n.get("tag") == "Walls"]
    roofs = [n for n in leaf_nodes if n.get("tag") == "Roof"]
    openings = [n for n in leaf_nodes if n.get("tag") == "Openings"]

    main_walls = [n for n in walls if (_node_box(n) or (0, 0, 0, 0, 9999, 0))[4] < 200.0]
    gable_walls = [n for n in walls if (_node_box(n) or (0, 0, 0, 0, 0, 0))[4] >= 2800.0]
    doors = [
        n
        for n in openings
        if "door" in f"{n.get('name', '')} {n.get('definition_name', '')}".lower()
        or ((_node_box(n) or (0, 0, 0, 0, 0, 0))[5] - (_node_box(n) or (0, 0, 0, 0, 0, 0))[4])
        >= 1900.0
    ]
    windows = [n for n in openings if n not in doors]

    actual_counts = {
        "slab": len(slabs),
        "main_walls": len(main_walls),
        "gable_walls": len(gable_walls),
        "roof_slopes": len(roofs),
        "doors": len(doors),
        "windows": len(windows),
        "total_elements": len(leaf_nodes),
    }
    counts_ok = actual_counts == EXPECTED_COUNTS
    checks.append(
        CheckResult(
            name="element_counts_by_type",
            passed=counts_ok,
            detail=(
                f"Exact element counts matched: {actual_counts}"
                if counts_ok
                else f"Count mismatch: actual={actual_counts}, expected={EXPECTED_COUNTS}"
            ),
            actual=actual_counts,
            expected=EXPECTED_COUNTS,
        )
    )

    # 5. Wall openings punched and aligned with brief
    opening_issues: list[str] = []
    # Find South wall (Y in [0, 200]) and North wall (Y in [3800, 4000])
    south_wall = next(
        (n for n in main_walls if _box_matches(_node_box(n), (0, 6000, 0, 200, 150, 2850))),
        None,
    )
    north_wall = next(
        (n for n in main_walls if _box_matches(_node_box(n), (0, 6000, 3800, 4000, 150, 2850))),
        None,
    )
    if south_wall is None:
        opening_issues.append("South wall (0..6000, 0..200, 150..2850) not found")
    else:
        sw_insp = file_inspect(path_str, target=south_wall["path"], kind="instance")
        sw_holed = sum(1 for f in sw_insp.get("faces", []) if f.get("hole_count", 0) >= 1)
        sw_vol = sw_insp.get("volume_m3") or 0.0
        if sw_holed < 2:
            opening_issues.append(
                f"South wall has only {sw_holed} face(s) with window holes (expected >=2)"
            )
        if not math.isclose(sw_vol, EXPECTED_WALL_SOUTH_VOL_M3, rel_tol=REL_TOL):
            opening_issues.append(
                f"South wall volume={sw_vol} m3 (expected {EXPECTED_WALL_SOUTH_VOL_M3} m3 after door+window cutouts)"
            )

    if north_wall is None:
        opening_issues.append("North wall (0..6000, 3800..4000, 150..2850) not found")
    else:
        nw_insp = file_inspect(path_str, target=north_wall["path"], kind="instance")
        nw_holed = sum(1 for f in nw_insp.get("faces", []) if f.get("hole_count", 0) >= 1)
        nw_vol = nw_insp.get("volume_m3") or 0.0
        if nw_holed < 2:
            opening_issues.append(
                f"North wall has only {nw_holed} face(s) with window holes (expected >=2)"
            )
        if not math.isclose(nw_vol, EXPECTED_WALL_NORTH_VOL_M3, rel_tol=REL_TOL):
            opening_issues.append(
                f"North wall volume={nw_vol} m3 (expected {EXPECTED_WALL_NORTH_VOL_M3} m3 after window cutout)"
            )

    # Verify door and both window frames sit at the briefed opening positions and windows have clear apertures
    for label, exp_box in EXPECTED_OPENINGS_MM.items():
        matched = next((n for n in openings if _box_matches(_node_box(n), exp_box)), None)
        if matched is None:
            opening_issues.append(f"Opening frame for {label} not found at {exp_box}")
        elif label.startswith("window"):
            win_insp = file_inspect(path_str, target=matched["path"], kind="instance")
            win_holed = sum(1 for f in win_insp.get("faces", []) if f.get("hole_count", 0) >= 1)
            if win_holed < 2:
                opening_issues.append(f"{label} frame is not pierced (holed faces={win_holed})")

    checks.append(
        CheckResult(
            name="wall_openings_cut_and_aligned",
            passed=not opening_issues,
            detail=(
                "South wall (1 door + 1 window) and North wall (1 window) cutouts and frames verified"
                if not opening_issues
                else "; ".join(opening_issues)
            ),
            actual={"issues": opening_issues},
            expected={"issues": []},
        )
    )

    # 6. Symmetrical 30-degree gable roof pitch verified from inspected face normals
    south_pitches: list[float] = []
    north_pitches: list[float] = []
    for r_node in roofs:
        r_insp = file_inspect(path_str, target=r_node["path"], kind="instance")
        for f in r_insp.get("faces", []):
            nx, ny, nz = f["normal"]
            if nz > 0.1 and abs(ny) > 0.1 and abs(nx) < 0.05:
                pitch = round(math.degrees(math.acos(min(1.0, abs(nz)))), 3)
                if ny < 0:
                    south_pitches.append(pitch)
                else:
                    north_pitches.append(pitch)

    pitch_ok = (
        bool(south_pitches)
        and bool(north_pitches)
        and all(abs(p - EXPECTED_PITCH_DEG) <= PITCH_TOL_DEG for p in south_pitches + north_pitches)
    )
    checks.append(
        CheckResult(
            name="roof_pitch_30_deg",
            passed=pitch_ok,
            detail=(
                f"Symmetrical gable pitch verified: south={south_pitches} deg, north={north_pitches} deg "
                f"(target {EXPECTED_PITCH_DEG} +/- {PITCH_TOL_DEG} deg)"
                if pitch_ok
                else f"Roof pitch check failed: south={south_pitches}, north={north_pitches}, "
                f"expected {EXPECTED_PITCH_DEG} +/- {PITCH_TOL_DEG} deg on both slopes"
            ),
            actual={"south_deg": south_pitches, "north_deg": north_pitches},
            expected={"pitch_deg": EXPECTED_PITCH_DEG, "tolerance_deg": PITCH_TOL_DEG},
        )
    )

    # 7. Total areas by tag and total solid volume
    area_by_tag = {
        tag: round(rec["area_m2"], 4) for tag, rec in qty.get("face_area_by_tag", {}).items()
    }
    takeoff_issues: list[str] = []
    for tag, exp_area in EXPECTED_AREA_BY_TAG_M2.items():
        got = area_by_tag.get(tag)
        if got is None or not math.isclose(got, exp_area, rel_tol=REL_TOL):
            takeoff_issues.append(f"{tag}: got={got} expected={exp_area}")
    total_area = round(qty["totals"]["total_face_area_m2"], 4)
    total_vol = round(qty["totals"]["total_solid_volume_m3"], 5)
    if not math.isclose(total_area, EXPECTED_TOTAL_AREA_M2, rel_tol=REL_TOL):
        takeoff_issues.append(f"total_area: got={total_area} expected={EXPECTED_TOTAL_AREA_M2}")
    if not math.isclose(total_vol, EXPECTED_TOTAL_VOLUME_M3, rel_tol=REL_TOL):
        takeoff_issues.append(f"total_volume: got={total_vol} expected={EXPECTED_TOTAL_VOLUME_M3}")

    checks.append(
        CheckResult(
            name="total_areas_and_volumes",
            passed=not takeoff_issues,
            detail=(
                f"Areas by tag ({area_by_tag}), total area={total_area} m2, "
                f"total volume={total_vol} m3 match targets within {int(REL_TOL * 100)}%"
                if not takeoff_issues
                else f"Takeoff mismatch: {'; '.join(takeoff_issues)}"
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
