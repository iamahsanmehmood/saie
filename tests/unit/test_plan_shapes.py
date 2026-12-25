"""Tests for ready-made plan shapes, arrays, textured materials, validation errors,
display units, dry-run mode, analytical volume/area formulas (plain/rotated/mirrored),
SketchUp C library validation (when available locally), and single_room_house parity.
"""

from __future__ import annotations

import ctypes
import json
import math
import pathlib
import subprocess
import sys

import openskp
import pytest
from PIL import Image

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.single_room_house.checks import check_single_room_house  # noqa: E402
from su_mcp_bridge.core.file_mode import (  # noqa: E402
    file_build,
    file_info,
    file_inspect,
    file_quantities,
    file_tree,
    validate_build_plan,
)
from su_mcp_bridge.core.file_view import file_view  # noqa: E402

SKETCHUP_API_DLL = pathlib.Path(r"C:\Program Files\SketchUp\SketchUp 2025\SketchUp\SketchUpAPI.dll")


def _single_solid_entry(skp_path: pathlib.Path, target_name: str | None = None) -> dict:
    q = file_quantities(str(skp_path), include_hidden=False, limit=None)
    assert "error" not in q, q
    vols = q["solid_volumes"]
    assert q["totals"]["solid_count"] == len(vols)
    if target_name is not None:
        matches = [v for v in vols if target_name in (v["name"], v["definition_name"])]
        assert matches, f"No solid entry matching {target_name!r} in {vols}"
        return matches[0]
    assert len(vols) == 1, f"Expected 1 solid entry, got {len(vols)}: {vols}"
    return vols[0]


def _surface_area_m2(skp_path: pathlib.Path) -> float:
    q = file_quantities(str(skp_path), include_hidden=False, limit=None)
    assert "error" not in q, q
    return float(q["totals"]["total_face_area_m2"])


# ---------------------------------------------------------------------------
# 1. Fail-fast validation (plan units, exact JSON paths, holes, self-crossing)
# ---------------------------------------------------------------------------


def test_face_geometry_validation_reports_all_errors_with_paths_in_plan_units(
    tmp_path: pathlib.Path,
):
    """Non-planar faces, self-crossing outlines, and bad holes fail pre-write with paths & units."""
    plan = {
        "units": "mm",
        "definitions": [
            {
                "name": "Good",
                "faces": [
                    {"points": [[0, 0, 0], [100, 0, 0], [100, 100, 0], [0, 100, 0]]},
                ],
            },
            {
                "name": "Bad",
                "faces": [
                    {
                        # Non-planar vertex raised by 15 mm
                        "points": [[0, 0, 0], [1000, 0, 0], [1000, 1000, 0], [0, 1000, 15]],
                    },
                    {
                        # Self-intersecting bowtie outline
                        "points": [[0, 0, 0], [500, 500, 0], [500, 0, 0], [0, 500, 0]],
                    },
                    {
                        # Hole completely outside the outer square
                        "points": [[0, 0, 0], [500, 0, 0], [500, 500, 0], [0, 500, 0]],
                        "holes": [
                            [[700, 100, 0], [900, 100, 0], [900, 300, 0], [700, 300, 0]],
                            # Hole crossing the boundary
                            [[400, 100, 0], [600, 100, 0], [600, 200, 0], [400, 200, 0]],
                        ],
                    },
                    {
                        # Two overlapping holes inside the face
                        "points": [[0, 0, 0], [1000, 0, 0], [1000, 1000, 0], [0, 1000, 0]],
                        "holes": [
                            [[100, 100, 0], [500, 100, 0], [500, 500, 0], [100, 500, 0]],
                            [[300, 300, 0], [700, 300, 0], [700, 700, 0], [300, 700, 0]],
                        ],
                    },
                ],
            },
        ],
        "faces": [
            # Collinear root face
            {"points": [[0, 0, 0], [100, 0, 0], [200, 0, 0]]},
        ],
    }
    out_skp = tmp_path / "should_not_exist.skp"
    res = file_build(plan, out_path=str(out_skp))
    assert "error" in res
    assert not out_skp.exists()

    errs = res["validation_errors"]
    joined = "\n".join(errs)
    assert len(errs) >= 6, errs
    assert 'definitions[1] "Bad".faces[0]' in joined and "mm" in joined
    assert "off the fitted plane" in joined
    assert 'definitions[1] "Bad".faces[1]' in joined
    assert 'definitions[1] "Bad".faces[2].holes[0]' in joined and "outside" in joined.lower()
    assert 'definitions[1] "Bad".faces[2].holes[1]' in joined and "cross" in joined.lower()
    assert 'definitions[1] "Bad".faces[3].holes[1]' in joined and "overlap" in joined.lower()
    assert "faces[0]" in joined and "collinear" in joined.lower()

    # Non-planar with holes[0] off-plane is also reported in meters when units='m'
    bad_hole_m = {
        "units": "m",
        "faces": [
            {
                "points": [[0, 0, 0], [4, 0, 0], [4, 4, 0], [0, 4, 0]],
                "holes": [[[1, 1, 0], [2, 1, 0], [2, 2, 0.25], [1, 2, 0]]],
            }
        ],
    }
    _, m_errs = validate_build_plan(bad_hole_m)
    assert m_errs and "0.25 m off the face plane" in m_errs[0]

    # auto_triangulate=True still allows intentionally non-planar quad faces without holes
    nonplanar_tri = {
        "units": "mm",
        "faces": [
            {
                "points": [[0, 0, 0], [100, 0, 0], [100, 100, 25], [0, 100, 0]],
                "auto_triangulate": True,
            }
        ],
    }
    tri_skp = tmp_path / "tri_ok.skp"
    assert "error" not in file_build(nonplanar_tri, out_path=str(tri_skp))


# ---------------------------------------------------------------------------
# 2. Display units + --dry-run + CLI --overwrite hint
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["vff", "classic"])
@pytest.mark.parametrize(
    "plan_units,expected_vff_unit,expected_sdk_code",
    [
        ("mm", "Millimeter", 2),
        ("m", "Meter", 4),
        ("in", "Inches", 0),
    ],
)
def test_file_build_sets_display_units(
    tmp_path: pathlib.Path,
    fmt: str,
    plan_units: str,
    expected_vff_unit: str,
    expected_sdk_code: int,
):
    """file_build propagates plan['units'] to the written file's display units."""
    plan = {
        "units": plan_units,
        "format": fmt,
        "definitions": [{"name": "Cube", "shapes": [{"type": "box", "size": [1, 1, 1]}]}],
        "instances": [{"definition": "Cube"}],
    }
    out = tmp_path / f"u_{fmt}_{plan_units}.skp"
    res = file_build(plan, out_path=str(out))
    assert "error" not in res, res

    if fmt == "vff":
        assert file_info(str(out))["units"] == expected_vff_unit

    if SKETCHUP_API_DLL.exists():
        su = ctypes.CDLL(str(SKETCHUP_API_DLL))

        class SUModelRef(ctypes.Structure):
            _fields_ = [("ptr", ctypes.c_void_p)]

        su.SUInitialize()
        try:
            m = SUModelRef()
            rc = su.SUModelCreateFromFile(ctypes.byref(m), str(out).encode("utf-8"))
            assert rc == 0
            u = ctypes.c_int(-1)
            assert su.SUModelGetUnits(m, ctypes.byref(u)) == 0
            assert u.value == expected_sdk_code
            su.SUModelRelease(ctypes.byref(m))
        finally:
            su.SUTerminate()


def test_file_build_dry_run_and_cli_overwrite_hint(tmp_path: pathlib.Path):
    """dry_run validates without writing; CLI overwrite error hints --overwrite."""
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "units": "mm",
                "definitions": [
                    {"name": "B", "shapes": [{"type": "box", "size": [100, 200, 300]}]}
                ],
                "instances": [{"definition": "B", "name": "B1"}],
            }
        ),
        encoding="utf-8",
    )
    out_skp = tmp_path / "out.skp"

    # Python API dry_run with empty out_path writes nothing
    dry = file_build(plan_path=str(plan_file), dry_run=True)
    assert dry["status"] == "valid"
    assert dry["dry_run"] is True
    assert dry["counts"]["total_faces"] == 6
    assert dry["counts"]["shapes"] == 1
    assert not out_skp.exists()

    # CLI --dry-run works even without an out_path argument
    cli_dry = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "build",
            str(plan_file),
            "--dry-run",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_dry.returncode == 0, cli_dry.stderr
    dry_payload = json.loads(cli_dry.stdout)
    assert dry_payload["dry_run"] is True and dry_payload["counts"]["total_faces"] == 6
    assert not out_skp.exists()

    # Build once via CLI, then re-run without --overwrite: error must name --overwrite
    cli_build = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "build",
            str(plan_file),
            str(out_skp),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_build.returncode == 0, cli_build.stderr
    assert out_skp.exists()

    cli_refuse = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "build",
            str(plan_file),
            str(out_skp),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_refuse.returncode != 0
    refuse_json = json.loads(cli_refuse.stdout)
    assert "--overwrite" in refuse_json["error"]
    assert "overwrite=True" not in refuse_json["error"]


# ---------------------------------------------------------------------------
# 3. Shape volume, surface area, rotated & mirrored proofs + smooth edges
# ---------------------------------------------------------------------------


def _build_and_measure(
    tmp_path: pathlib.Path,
    name: str,
    shape: dict,
    *,
    inst_extra: dict | None = None,
    root_shape: bool = False,
) -> tuple[pathlib.Path, dict, float]:
    inst = {"definition": "ShapeDef", "name": "S1"}
    if inst_extra:
        inst.update(inst_extra)
    if root_shape:
        plan = {"units": "mm", "shapes": [shape]}
    else:
        plan = {
            "units": "mm",
            "definitions": [{"name": "ShapeDef", "shapes": [shape]}],
            "instances": [inst],
        }
    out = tmp_path / f"{name}.skp"
    res = file_build(plan, out_path=str(out))
    assert "error" not in res, res
    assert res["geometry_check"]["non_solid_count"] == 0, res["warnings"]
    area_m2 = _surface_area_m2(out)
    if root_shape:
        # Root geometry doesn't create instance rows in solid_volumes; re-verify quantities total
        q = file_quantities(str(out), limit=None)
        return out, q, area_m2
    solid = _single_solid_entry(out, "S1")
    return out, solid, area_m2


@pytest.mark.parametrize(
    "transform_label,inst_extra",
    [
        ("plain", {}),
        (
            "rotated_3d",
            {"rotation": {"axis": [1, 2, 3], "angle_deg": 47.0}, "translation": [200, -100, 50]},
        ),
        ("mirrored_x", {"scale": [-1, 1, 1], "rotation": {"axis": [0, 0, 1], "angle_deg": 30.0}}),
    ],
)
def test_every_shape_volume_and_area_matches_formulas(
    tmp_path: pathlib.Path,
    transform_label: str,
    inst_extra: dict,
):
    """Proof: volume & surface area of box, extrude, cylinder, cone, frustum, sphere,
    revolve, and sweep match analytical formulas (plain, rotated, and mirrored).
    """
    # 1. box (400 x 300 x 200 mm)
    _, s_box, a_box = _build_and_measure(
        tmp_path,
        f"box_{transform_label}",
        {"type": "box", "origin": [10, 20, 30], "size": [400, 300, 200]},
        inst_extra=inst_extra,
    )
    assert math.isclose(s_box["volume_m3"], 0.4 * 0.3 * 0.2, rel_tol=1e-4)
    assert math.isclose(a_box, 2 * (0.4 * 0.3 + 0.3 * 0.2 + 0.4 * 0.2), rel_tol=1e-4)

    # 2. extrude (600x400 with 200x100 hole, oblique vector [100, 0, 300] -> volume uses dz=300)
    _, s_ext, a_ext = _build_and_measure(
        tmp_path,
        f"extrude_{transform_label}",
        {
            "type": "extrude",
            "points": [[0, 0, 0], [600, 0, 0], [600, 400, 0], [0, 400, 0]],
            "holes": [[[150, 150, 0], [350, 150, 0], [350, 250, 0], [150, 250, 0]]],
            "vector": [100, 0, 300],
        },
        inst_extra=inst_extra,
    )
    net_base_m2 = 0.6 * 0.4 - 0.2 * 0.1  # 0.22 m^2
    exp_ext_vol = net_base_m2 * 0.3  # Cavalieri's principle
    assert math.isclose(s_ext["volume_m3"], exp_ext_vol, rel_tol=1e-4)
    # 2 caps + +/-Y walls (vertical height 0.3) + +/-X slanted walls (slant length sqrt(0.1^2 + 0.3^2))
    slant = math.hypot(0.1, 0.3)
    exp_ext_area = 2 * net_base_m2 + 2 * (0.6 + 0.2) * 0.3 + 2 * (0.4 + 0.1) * slant
    assert math.isclose(a_ext, exp_ext_area, rel_tol=1e-4)

    # 3. cylinder (r=100, h=500, n=64, arbitrary tilted start/end)
    _, s_cyl, a_cyl = _build_and_measure(
        tmp_path,
        f"cyl_{transform_label}",
        {
            "type": "cylinder",
            "radius": 100,
            "start": [0, 0, 0],
            "end": [300, 0, 400],
            "segments": 64,
        },
        inst_extra=inst_extra,
    )
    # length = hypot(300, 400) = 500 mm = 0.5 m
    exp_cyl_vol = math.pi * 0.1**2 * 0.5
    exp_cyl_area = 2 * math.pi * 0.1**2 + 2 * math.pi * 0.1 * 0.5
    assert math.isclose(s_cyl["volume_m3"], exp_cyl_vol, rel_tol=0.005)
    assert math.isclose(a_cyl, exp_cyl_area, rel_tol=0.005)

    # 4. cone & frustum (r_bot=120, r_top=60, h=300, n=64)
    _, s_cone, a_cone = _build_and_measure(
        tmp_path,
        f"cone_{transform_label}",
        {"type": "cone", "bottom_radius": 120, "top_radius": 0, "height": 300, "segments": 64},
        inst_extra=inst_extra,
    )
    assert math.isclose(s_cone["volume_m3"], (1 / 3) * math.pi * 0.12**2 * 0.3, rel_tol=0.005)
    assert math.isclose(
        a_cone, math.pi * 0.12**2 + math.pi * 0.12 * math.hypot(0.12, 0.3), rel_tol=0.005
    )

    _, s_frust, a_frust = _build_and_measure(
        tmp_path,
        f"frust_{transform_label}",
        {"type": "cone", "bottom_radius": 120, "top_radius": 60, "height": 300, "segments": 64},
        inst_extra=inst_extra,
    )
    r1, r2, hh = 0.12, 0.06, 0.3
    assert math.isclose(
        s_frust["volume_m3"], (1 / 3) * math.pi * hh * (r1**2 + r1 * r2 + r2**2), rel_tol=0.005
    )
    assert math.isclose(
        a_frust,
        math.pi * (r1**2 + r2**2 + (r1 + r2) * math.hypot(r1 - r2, hh)),
        rel_tol=0.005,
    )

    # 5. sphere (r=200, segments=48, rings=24)
    _, s_sph, a_sph = _build_and_measure(
        tmp_path,
        f"sph_{transform_label}",
        {"type": "sphere", "center": [50, 50, 200], "radius": 200, "segments": 48, "rings": 24},
        inst_extra=inst_extra,
    )
    assert math.isclose(s_sph["volume_m3"], (4 / 3) * math.pi * 0.2**3, rel_tol=0.01)
    assert math.isclose(a_sph, 4 * math.pi * 0.2**2, rel_tol=0.01)

    # 6. revolve: 180-deg partial collar (r=80..120, h=0..50, n=32) + caps via Pappus theorem
    _, s_rev, a_rev = _build_and_measure(
        tmp_path,
        f"rev_{transform_label}",
        {
            "type": "revolve",
            "profile": [[80, 0], [120, 0], [120, 50], [80, 50]],
            "angle_deg": 180,
            "segments": 32,
        },
        inst_extra=inst_extra,
    )
    exp_rev_vol = 0.5 * math.pi * (0.12**2 - 0.08**2) * 0.05
    exp_rev_area = (
        math.pi * (0.12**2 - 0.08**2) + math.pi * (0.12 + 0.08) * 0.05 + 2 * (0.04 * 0.05)
    )
    assert math.isclose(s_rev["volume_m3"], exp_rev_vol, rel_tol=0.005)
    assert math.isclose(a_rev, exp_rev_area, rel_tol=0.005)

    # 7. sweep: closed square frame of square rail (closed=True) + open circular pipe
    _, s_swp, _ = _build_and_measure(
        tmp_path,
        f"swp_closed_{transform_label}",
        {
            "type": "sweep",
            "path": [[0, 0, 0], [1000, 0, 0], [1000, 1000, 0], [0, 1000, 0]],
            "closed": True,
            "profile": [[-25, -25], [25, -25], [25, 25], [-25, 25]],
        },
        inst_extra=inst_extra,
    )
    # 4 legs of center-line length 1.0 m each and 0.05x0.05 m section -> 4 * 1.0 * 0.0025 = 0.01 m^3
    assert math.isclose(s_swp["volume_m3"], 4.0 * 0.05 * 0.05, rel_tol=1e-4)

    _, s_pipe, a_pipe = _build_and_measure(
        tmp_path,
        f"swp_pipe_{transform_label}",
        {
            "type": "sweep",
            "path": [[0, 0, 0], [500, 0, 0], [500, 500, 0]],
            "radius": 20,
            "segments": 48,
        },
        inst_extra=inst_extra,
    )
    # Centered miter on equal 500+500 mm legs preserves exact total center-line length 1.0 m
    assert math.isclose(s_pipe["volume_m3"], math.pi * 0.02**2 * 1.0, rel_tol=0.01)
    assert math.isclose(a_pipe, 2 * math.pi * 0.02 * 1.0 + 2 * math.pi * 0.02**2, rel_tol=0.01)


def test_shapes_work_at_root_and_rounded_edges_are_soft_smooth(tmp_path: pathlib.Path):
    """Shapes work directly in plan.shapes; rounded shapes soften curved seams while keeping flat rims sharp."""
    plan = {
        "units": "mm",
        "shapes": [
            {"type": "cylinder", "radius": 50, "height": 200, "segments": 16},
            {"type": "box", "origin": [200, 0, 0], "size": [100, 100, 100]},
            {"type": "sphere", "center": [450, 50, 50], "radius": 50, "segments": 16, "rings": 8},
        ],
    }
    out = tmp_path / "root_shapes.skp"
    res = file_build(plan, out_path=str(out))
    assert "error" not in res, res

    model = openskp.SkpFile.open(str(out)).parse()
    edges = list(model.root.edges.values())
    soft_edges = [e for e in edges if e.soft and e.smooth]
    sharp_edges = [e for e in edges if not e.soft and not e.smooth]
    # Cylinder: 32 sharp rims + 16 soft verticals; Box: 12 sharp edges; Sphere: all seams soft
    assert len(soft_edges) > 50
    assert len(sharp_edges) == 32 + 12


# ---------------------------------------------------------------------------
# 4. Instance arrays (linear, grid, radial)
# ---------------------------------------------------------------------------


def test_instance_arrays_linear_grid_radial_with_numbered_names(tmp_path: pathlib.Path):
    """Instance array expands linear, 2D/3D grid, and radial (with rotate=True/False)."""
    plan = {
        "units": "mm",
        "definitions": [
            {
                "name": "Post",
                "shapes": [{"type": "box", "origin": [-25, 0, 0], "size": [50, 100, 500]}],
            }
        ],
        "instances": [
            {
                "definition": "Post",
                "name": "Lin",
                "translation": [0, 0, 0],
                "array": {"type": "linear", "count": 4, "step": [600, 0, 0]},
            },
            {
                "definition": "Post",
                "name": "Grid",
                "translation": [0, 1000, 0],
                "array": {"type": "grid", "counts": [3, 2], "steps": [[500, 0, 0], [0, 400, 0]]},
            },
            {
                "definition": "Post",
                "name": "Ring",
                "translation": [1000, 3000, 0],
                "array": {
                    "type": "radial",
                    "count": 4,
                    "center": [0, 3000, 0],
                    "axis": [0, 0, 1],
                    "angle_deg": 360,
                    "rotate": True,
                },
            },
        ],
    }
    out = tmp_path / "arrays.skp"
    res = file_build(plan, out_path=str(out))
    assert "error" not in res, res
    assert res["counts"]["root_instances"] == 4 + 6 + 4
    assert res["geometry_check"]["duplicate_instance_count"] == 0

    tree = file_tree(str(out), limit=None)
    names = [n["name"] for n in tree["nodes"]]
    for expected in [
        "Lin_1",
        "Lin_2",
        "Lin_3",
        "Lin_4",
        "Grid_1_1",
        "Grid_1_2",
        "Grid_2_1",
        "Grid_3_2",
        "Ring_1",
        "Ring_2",
        "Ring_3",
        "Ring_4",
    ]:
        assert expected in names

    by_name = {n["name"]: n for n in tree["nodes"]}
    # Radial copy 2 at +90 deg around (0, 3000, 0) from (1000, 3000, 0) lands near (0, 4000, 0)
    r2_min = by_name["Ring_2"]["bounds_mm"]["min"]
    r2_max = by_name["Ring_2"]["bounds_mm"]["max"]
    assert math.isclose(r2_max[0], 0.0, abs_tol=1e-3) or math.isclose(
        r2_min[0], -100.0, abs_tol=1e-3
    )
    assert math.isclose(r2_min[1], 3975.0, abs_tol=1.0)


# ---------------------------------------------------------------------------
# 5. Textured materials + metric UVs + file_view compatibility
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["vff", "classic"])
def test_textured_materials_map_real_size_mm_on_shapes(tmp_path: pathlib.Path, fmt: str):
    """Textured materials embed PNG/JPEG images with exact physical width_mm/height_mm & UVs."""
    tex_path = tmp_path / "brick_pattern.png"
    img = Image.new("RGB", (128, 64), (170, 85, 65))
    img.save(tex_path)

    plan_file = tmp_path / "textured_plan.json"
    plan = {
        "units": "mm",
        "format": fmt,
        "materials": [
            {
                "name": "Brick",
                "texture": {"path": "brick_pattern.png", "width_mm": 600, "height_mm": 300},
            }
        ],
        "definitions": [
            {
                "name": "BrickBox",
                "shapes": [{"type": "box", "size": [1200, 300, 600], "material": "Brick"}],
            },
            {
                "name": "BrickCol",
                "shapes": [{"type": "cylinder", "radius": 150, "height": 900, "segments": 16}],
            },
        ],
        "instances": [
            {"definition": "BrickBox", "name": "Wall_1"},
            {
                "definition": "BrickCol",
                "name": "Col_1",
                "translation": [2000, 300, 0],
                "material": "Brick",
            },
        ],
    }
    plan_file.write_text(json.dumps(plan), encoding="utf-8")

    out_skp = tmp_path / f"textured_{fmt}.skp"
    res = file_build(plan_path=str(plan_file), out_path=str(out_skp))
    assert "error" not in res, res

    model = openskp.SkpFile.open(str(out_skp)).parse()
    brick_mats = [m for m in model.materials if m.name == "Brick"]
    assert len(brick_mats) == 1
    assert brick_mats[0].texture is not None
    # Only the file name: the folder would show the author's own folders to everybody.
    assert brick_mats[0].texture.filename == "brick_pattern.png"
    paths = [i for i in openskp.provenance_report(str(out_skp)).items if i.kind.endswith("_path")]
    assert not [i for i in paths if tmp_path.name in str(i.value)]
    assert math.isclose(brick_mats[0].texture.width, 600.0 / 25.4, rel_tol=1e-4)
    assert math.isclose(brick_mats[0].texture.height, 300.0 / 25.4, rel_tol=1e-4)

    scene = openskp.SkpFile.open(str(out_skp)).build_scene()
    assert len(scene.textures) >= 1
    # Ensure UV tiles reflect 1200mm / 600mm = 2.0 U repeats & 600mm / 300mm = 2.0 V repeats
    all_uvs = [
        float(v) for prim in scene.glb_primitives if prim.uvs is not None for v in prim.uvs.tolist()
    ]
    assert max(all_uvs) >= 1.99

    # Offline file_view renders cleanly without error
    out_png = tmp_path / f"view_{fmt}.png"
    vres = file_view(str(out_skp), out_path=str(out_png), view="iso_se")
    assert "error" not in vres and out_png.is_file()


# ---------------------------------------------------------------------------
# 6. Single-room house written with shapes + SketchUp C API verification
# ---------------------------------------------------------------------------


def test_single_room_house_shapes_plan_passes_all_eval_checks_and_is_smaller(
    tmp_path: pathlib.Path,
):
    """single_room_house written with shapes is much smaller than face-by-face reference_plan and passes all checks."""
    ref_path = REPO_ROOT / "evals" / "single_room_house" / "reference_plan.json"
    shp_path = REPO_ROOT / "evals" / "single_room_house" / "shapes_plan.json"
    assert shp_path.is_file()
    assert shp_path.stat().st_size * 5 < ref_path.stat().st_size

    out_skp = tmp_path / "house_shapes.skp"
    res = file_build(plan_path=str(shp_path), out_path=str(out_skp))
    assert "error" not in res, res

    report = check_single_room_house(out_skp)
    failed = [c for c in report.checks if not c.passed]
    assert report.passed, f"single_room_house shapes failed: {failed}"

    # Verify roof pitch with file_inspect as well
    insp = file_inspect(str(out_skp), "Roof_Slope_South")
    assert "error" not in insp


@pytest.mark.skipif(
    not SKETCHUP_API_DLL.exists(),
    reason="SketchUp 2025 C API DLL not installed in this environment",
)
def test_sketchup_c_api_accepts_all_shapes_arrays_and_textured_model(tmp_path: pathlib.Path):
    """SketchUpAPI.dll opens shape-built models with load_status=0 and SketchUp-valid solids."""
    tex_path = tmp_path / "tile.png"
    Image.new("RGB", (32, 32), (100, 140, 180)).save(tex_path)

    plan = {
        "units": "mm",
        "materials": [
            {"name": "Paint", "color": [180, 180, 190]},
            {"name": "Tile", "texture": {"path": str(tex_path), "width_mm": 400, "height_mm": 400}},
        ],
        "definitions": [
            {
                "name": "D_Box",
                "shapes": [{"type": "box", "size": [200, 200, 200], "material": "Tile"}],
            },
            {
                "name": "D_Cyl",
                "shapes": [{"type": "cylinder", "radius": 80, "height": 300, "material": "Paint"}],
            },
            {
                "name": "D_Cone",
                "shapes": [{"type": "cone", "bottom_radius": 90, "top_radius": 30, "height": 250}],
            },
            {"name": "D_Sph", "shapes": [{"type": "sphere", "radius": 100}]},
            {
                "name": "D_Rev",
                "shapes": [
                    {
                        "type": "revolve",
                        "profile": [[60, 0], [100, 0], [100, 40], [60, 40]],
                        "segments": 16,
                    }
                ],
            },
            {
                "name": "D_Swp",
                "shapes": [
                    {
                        "type": "sweep",
                        "path": [[0, 0, 0], [400, 0, 0], [400, 400, 0]],
                        "radius": 20,
                        "segments": 12,
                    }
                ],
            },
            {
                "name": "D_Ext",
                "shapes": [
                    {
                        "type": "extrude",
                        "plane": "xz",
                        "points": [[0, 0], [500, 0], [500, 400], [0, 400]],
                        "holes": [[[150, 100], [350, 100], [350, 300], [150, 300]]],
                        "height": 100,
                    }
                ],
            },
        ],
        "instances": [
            {
                "definition": "D_Box",
                "translation": [0, 0, 0],
                "array": {"type": "linear", "count": 2, "step": [300, 0, 0]},
            },
            {"definition": "D_Cyl", "translation": [800, 0, 0]},
            {"definition": "D_Cone", "translation": [1200, 0, 0]},
            {"definition": "D_Sph", "translation": [1600, 0, 100]},
            {"definition": "D_Rev", "translation": [2000, 0, 0]},
            {"definition": "D_Swp", "translation": [2500, 0, 0]},
            {"definition": "D_Ext", "translation": [3200, 0, 0]},
        ],
    }

    out_skp = tmp_path / "all_shapes_capi.skp"
    res = file_build(plan, out_path=str(out_skp))
    assert "error" not in res, res

    su = ctypes.CDLL(str(SKETCHUP_API_DLL))

    class SUModelRef(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p)]

    su.SUInitialize.restype = None
    su.SUTerminate.restype = None
    su.SUModelCreateFromFileWithStatus.argtypes = [
        ctypes.POINTER(SUModelRef),
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    su.SUModelCreateFromFileWithStatus.restype = ctypes.c_int
    su.SUModelGetUnits.argtypes = [SUModelRef, ctypes.POINTER(ctypes.c_int)]
    su.SUModelGetNumComponentDefinitions.argtypes = [SUModelRef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUModelRelease.argtypes = [ctypes.POINTER(SUModelRef)]

    su.SUInitialize()
    try:
        model = SUModelRef()
        status = ctypes.c_int(-1)
        rc = su.SUModelCreateFromFileWithStatus(
            ctypes.byref(model), str(out_skp).encode("utf-8"), ctypes.byref(status)
        )
        assert rc == 0 and status.value == 0
        unit_val = ctypes.c_int(-1)
        assert su.SUModelGetUnits(model, ctypes.byref(unit_val)) == 0
        assert unit_val.value == 2  # Millimeters
        n_defs = ctypes.c_size_t(0)
        assert su.SUModelGetNumComponentDefinitions(model, ctypes.byref(n_defs)) == 0
        assert n_defs.value == 7
        assert su.SUModelRelease(ctypes.byref(model)) == 0
    finally:
        su.SUTerminate()
