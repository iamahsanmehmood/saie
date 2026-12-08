"""tests/unit/test_brief_evals.py — CI tests for offline Stage 3 brief evaluations (`evals/`).

Verifies:
  1. Both briefs (`lgs_wall_panel`, `single_room_house`) ship `brief.md`, `checks.py`,
     and an explicit declarative `reference_plan.json` (plus `evals/README.md`).
  2. Each `reference_plan.json` validates cleanly, builds with `file_build` (both VFF
     and classic), and passes 100% of its `file_*` grading checks.
  3. Negative regression tests prove the checkers catch real framing/building faults
     (stud in door, noggin across window, missing member, wrong roof pitch, unpunched wall).
  4. The CLI runner (`python -m evals.runner`) exits 0 on passing models and 1 on failing ones.
  5. When SketchUp 2025's C API library (`SketchUpAPI.dll`) is present locally on Windows,
     opens both built reference `.skp` files via ctypes (`SUModelCreateFromFileWithStatus`,
     never launching the SketchUp GUI) and verifies status 0 and exact counts.
"""

from __future__ import annotations

import copy
import ctypes
import json
import math
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.runner import AVAILABLE_BRIEFS, build_reference_skp, get_reference_plan_path, run_eval
from su_mcp_bridge.core.file_mode import file_build, validate_build_plan

EVALS_ROOT = REPO_ROOT / "evals"
SKETCHUP_API_DLL = pathlib.Path(r"C:\Program Files\SketchUp\SketchUp 2025\SketchUp\SketchUpAPI.dll")


def test_eval_structure_and_reference_plans_validate():
    """All required brief files exist and every reference_plan.json passes validate_build_plan."""
    assert (EVALS_ROOT / "README.md").is_file()
    for brief in AVAILABLE_BRIEFS:
        bdir = EVALS_ROOT / brief
        assert (bdir / "brief.md").is_file()
        assert (bdir / "checks.py").is_file()
        plan_path = get_reference_plan_path(brief)
        assert plan_path.is_file()
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        normalized, errors = validate_build_plan(plan)
        assert errors == [], f"{brief} reference_plan.json failed validation: {errors}"
        assert normalized is not None


@pytest.mark.parametrize("brief", AVAILABLE_BRIEFS)
@pytest.mark.parametrize("fmt", ["vff", "classic"])
def test_reference_plan_builds_and_passes_all_checks(brief: str, fmt: str, tmp_path: pathlib.Path):
    """Building each explicit reference plan via file_build passes every check in CI."""
    plan = json.loads(get_reference_plan_path(brief).read_text(encoding="utf-8"))
    plan["format"] = fmt
    out_skp = tmp_path / f"{brief}_{fmt}.skp"

    built = file_build(plan, out_path=str(out_skp))
    assert "error" not in built, built
    assert out_skp.is_file()

    report = run_eval(brief, out_skp)
    failed = [c for c in report.checks if not c.passed]
    assert report.passed, f"{brief} ({fmt}) failed checks: {failed}"
    assert report.failed_count == 0


def test_lgs_wall_panel_checks_catch_opening_intrusions_and_missing_members(
    tmp_path: pathlib.Path,
):
    """Negative tests: checkers must reject studs/noggins inside openings and wrong counts."""
    base_plan = json.loads(get_reference_plan_path("lgs_wall_panel").read_text(encoding="utf-8"))

    # 1. Stud placed inside the door clear opening (X=1000, Z=40..2660)
    plan_door_stud = copy.deepcopy(base_plan)
    plan_door_stud["instances"].append(
        {
            "definition": "Stud_Full_2620",
            "name": "Bad_Stud_In_Door",
            "translation": [1000, 0, 40],
            "material": "Steel_Stud",
            "tag": "Studs",
        }
    )
    skp_door = tmp_path / "lgs_bad_door.skp"
    assert "error" not in file_build(plan_door_stud, str(skp_door))
    rep_door = run_eval("lgs_wall_panel", skp_door)
    assert rep_door.passed is False
    by_name = {c.name: c for c in rep_door.checks}
    assert by_name["door_opening_clear"].passed is False
    assert "Bad_Stud_In_Door" in by_name["door_opening_clear"].detail
    assert by_name["member_counts_by_type"].passed is False

    # 2. Noggin spanning across the window opening (X=3000..3560, Z=1330..1370)
    plan_win_nog = copy.deepcopy(base_plan)
    plan_win_nog["instances"].append(
        {
            "definition": "Noggin_560",
            "name": "Bad_Noggin_In_Window",
            "translation": [3000, 0, 1330],
            "material": "Steel_Noggin",
            "tag": "Noggins",
        }
    )
    skp_win = tmp_path / "lgs_bad_win.skp"
    assert "error" not in file_build(plan_win_nog, str(skp_win))
    rep_win = run_eval("lgs_wall_panel", skp_win)
    assert rep_win.passed is False
    by_name_w = {c.name: c for c in rep_win.checks}
    assert by_name_w["window_opening_clear"].passed is False
    assert "Bad_Noggin_In_Window" in by_name_w["window_opening_clear"].detail

    # 3. Missing one noggin fails member_counts_by_type and total_areas_and_volume
    plan_missing = copy.deepcopy(base_plan)
    plan_missing["instances"] = [
        inst for inst in plan_missing["instances"] if inst.get("name") != "Noggin_Bay_5"
    ]
    skp_miss = tmp_path / "lgs_missing_nog.skp"
    assert "error" not in file_build(plan_missing, str(skp_miss))
    rep_miss = run_eval("lgs_wall_panel", skp_miss)
    assert rep_miss.passed is False
    by_name_m = {c.name: c for c in rep_miss.checks}
    assert by_name_m["member_counts_by_type"].passed is False
    assert by_name_m["door_opening_clear"].passed is True
    assert by_name_m["window_opening_clear"].passed is True


def test_single_room_house_checks_catch_wrong_pitch_and_unpunched_wall(tmp_path: pathlib.Path):
    """Negative tests: checkers must reject wrong roof pitch and unpunched window openings."""
    base_plan = json.loads(get_reference_plan_path("single_room_house").read_text(encoding="utf-8"))

    # 1. Remove the window hole from Wall_North_Punched (plugging the north window)
    plan_no_hole = copy.deepcopy(base_plan)
    for d in plan_no_hole["definitions"]:
        if d["name"] == "Wall_North_Punched":
            # Replace with an unpunched 6000 x 200 x 2700 solid box
            d["faces"] = [
                {"points": [[0, 0, 0], [0, 200, 0], [6000, 200, 0], [6000, 0, 0]]},
                {"points": [[0, 0, 2700], [6000, 0, 2700], [6000, 200, 2700], [0, 200, 2700]]},
                {"points": [[0, 0, 0], [6000, 0, 0], [6000, 0, 2700], [0, 0, 2700]]},
                {"points": [[0, 200, 0], [0, 200, 2700], [6000, 200, 2700], [6000, 200, 0]]},
                {"points": [[0, 0, 0], [0, 0, 2700], [0, 200, 2700], [0, 200, 0]]},
                {"points": [[6000, 0, 0], [6000, 200, 0], [6000, 200, 2700], [6000, 0, 2700]]},
            ]
    skp_no_hole = tmp_path / "house_unpunched.skp"
    assert "error" not in file_build(plan_no_hole, str(skp_no_hole))
    rep_nh = run_eval("single_room_house", skp_no_hole)
    assert rep_nh.passed is False
    by_name = {c.name: c for c in rep_nh.checks}
    assert by_name["wall_openings_cut_and_aligned"].passed is False

    # 2. Steepen the roof slopes from 30 deg to 45 deg
    plan_45 = copy.deepcopy(base_plan)
    # 45 deg: tan(45) = 1.0 -> rise = 2000 mm above 2850 = 4850, eave drop = 400 -> 2450
    for d in plan_45["definitions"]:
        if d["name"] == "Roof_Slope_South_30deg":
            for f in d["faces"]:
                for pt in f["points"]:
                    if math.isclose(pt[1], 2000.0, abs_tol=1.0):
                        pt[2] += 845.2995  # lift ridge from ~4004.7 to ~4850
                    elif math.isclose(pt[1], -400.0, abs_tol=1.0):
                        pt[2] -= 169.0599  # lower eave from ~2619.1 to ~2450
    skp_45 = tmp_path / "house_45deg.skp"
    assert "error" not in file_build(plan_45, str(skp_45))
    rep_45 = run_eval("single_room_house", skp_45)
    assert rep_45.passed is False
    by_name_45 = {c.name: c for c in rep_45.checks}
    assert by_name_45["roof_pitch_30_deg"].passed is False


def test_eval_runner_cli_round_trip(tmp_path: pathlib.Path):
    """CLI runner exits 0 on built reference models and 1 on missing/failing files."""
    for brief in AVAILABLE_BRIEFS:
        out_skp = tmp_path / f"{brief}_cli.skp"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "evals.runner",
                brief,
                "--build-reference",
                str(out_skp),
                "--json",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stderr.strip() == ""
        payload = json.loads(proc.stdout)
        assert payload["brief"] == brief
        assert payload["passed"] is True
        assert payload["checks_failed"] == 0

    # Non-existent file exits 1 with parse_ok failure
    bad_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals.runner",
            "lgs_wall_panel",
            str(tmp_path / "missing.skp"),
            "--json",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert bad_proc.returncode == 1
    bad_payload = json.loads(bad_proc.stdout)
    assert bad_payload["passed"] is False


def test_reference_skps_open_in_sketchup_c_api_if_installed(tmp_path: pathlib.Path):
    """When SketchUp 2025's SketchUpAPI.dll is available locally, verify status 0 & counts via ctypes."""
    if sys.platform != "win32" or not SKETCHUP_API_DLL.is_file():
        pytest.skip("SketchUp 2025 SketchUpAPI.dll not installed on this runner")

    su = ctypes.CDLL(str(SKETCHUP_API_DLL))

    class SUModelRef(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p)]

    class SUEntitiesRef(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p)]

    su.SUInitialize.restype = None
    su.SUTerminate.restype = None
    su.SUModelCreateFromFileWithStatus.argtypes = [
        ctypes.POINTER(SUModelRef),
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    su.SUModelCreateFromFileWithStatus.restype = ctypes.c_int
    su.SUModelRelease.argtypes = [ctypes.POINTER(SUModelRef)]
    su.SUModelRelease.restype = ctypes.c_int
    su.SUModelGetNumComponentDefinitions.argtypes = [SUModelRef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUModelGetNumComponentDefinitions.restype = ctypes.c_int
    su.SUModelGetEntities.argtypes = [SUModelRef, ctypes.POINTER(SUEntitiesRef)]
    su.SUModelGetEntities.restype = ctypes.c_int
    su.SUEntitiesGetNumInstances.argtypes = [SUEntitiesRef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUEntitiesGetNumInstances.restype = ctypes.c_int
    su.SUEntitiesGetNumFaces.argtypes = [SUEntitiesRef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUEntitiesGetNumFaces.restype = ctypes.c_int

    expected_counts = {
        "lgs_wall_panel": (13, 24, 0),
        "single_room_house": (9, 12, 0),
    }

    su.SUInitialize()
    try:
        for brief, (exp_defs, exp_insts, exp_root_faces) in expected_counts.items():
            out_skp = tmp_path / f"{brief}_capi.skp"
            built = build_reference_skp(brief, out_skp)
            assert "error" not in built, built

            model = SUModelRef()
            load_status = ctypes.c_int(-1)
            rc = su.SUModelCreateFromFileWithStatus(
                ctypes.byref(model),
                str(out_skp).encode("utf-8"),
                ctypes.byref(load_status),
            )
            assert rc == 0, f"{brief}: SUModelCreateFromFileWithStatus rc={rc}"
            assert load_status.value == 0, f"{brief}: load_status={load_status.value}"

            n_defs = ctypes.c_size_t(0)
            n_insts = ctypes.c_size_t(0)
            n_root_faces = ctypes.c_size_t(0)
            ents = SUEntitiesRef()
            assert su.SUModelGetNumComponentDefinitions(model, ctypes.byref(n_defs)) == 0
            assert su.SUModelGetEntities(model, ctypes.byref(ents)) == 0
            assert su.SUEntitiesGetNumInstances(ents, ctypes.byref(n_insts)) == 0
            assert su.SUEntitiesGetNumFaces(ents, ctypes.byref(n_root_faces)) == 0
            assert su.SUModelRelease(ctypes.byref(model)) == 0

            assert n_defs.value == exp_defs
            assert n_insts.value == exp_insts
            assert n_root_faces.value == exp_root_faces
    finally:
        su.SUTerminate()
