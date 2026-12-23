"""Tests for named standard sections and the ``member`` plan shape."""

from __future__ import annotations

import json
import math
import pathlib
import subprocess
import sys

import openskp
import pytest

from su_mcp_bridge.core import sections
from su_mcp_bridge.core.file_mode import file_build, file_quantities, validate_build_plan
from su_mcp_bridge.core.plan_shapes import SHAPE_TYPES
from su_mcp_bridge.core.sections import resolve_section

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
STEEL_KG_PER_MM2_M = 7850e-6


def _net_area(section: sections.Section) -> float:
    return abs(sections._area(section.outline)) - sum(
        abs(sections._area(hole)) for hole in section.holes
    )


def _member_plan(section: str, units: str = "mm", **member) -> dict:
    shape = {"type": "member", "section": section, "start": [0, 0, 0], "end": [1000, 0, 0]}
    shape.update(member)
    return {
        "units": units,
        "definitions": [{"name": "Part", "shapes": [shape]}],
        "instances": [{"definition": "Part"}],
    }


def _faces(plan: dict) -> list[dict]:
    normalized, errors = validate_build_plan(plan)
    assert not errors, errors
    return normalized["definitions_by_name"]["Part"]["faces"]


def _bounds_mm(plan: dict) -> tuple[list[float], list[float]]:
    pts = [p for face in _faces(plan) for p in face["points"]]
    return (
        [min(p[i] for p in pts) * 25.4 for i in range(3)],
        [max(p[i] for p in pts) * 25.4 for i in range(3)],
    )


@pytest.mark.parametrize("name", sections._table_names())
def test_table_row_matches_its_published_mass(name: str):
    """A mistyped size would move the outline's own weight away from the published one."""
    section = resolve_section(name)
    assert section.name == name
    assert _net_area(section) * STEEL_KG_PER_MM2_M == pytest.approx(section.kg_per_m, rel=0.015)


@pytest.mark.parametrize(
    ("name", "kg_per_m"),
    [("SHS 100x5", 14.7), ("RHS 200x100x8", 35.1), ("CHS 114.3x5", 13.5), ("SHS 200x10", 58.8)],
)
def test_metric_tubes_match_published_mass(name: str, kg_per_m: float):
    assert resolve_section(name).kg_per_m == pytest.approx(kg_per_m, rel=0.005)


@pytest.mark.parametrize(
    ("name", "area_in2"),
    [
        ("HSS6x6x1/4", 5.24),
        ("HSS8x4x3/8", 7.58),
        ("HSS6.625x0.280", 5.20),
        ("L4x4x1/4", 1.93),
        ("L6x6x1/2", 5.77),
        ("600S162-54", 0.556),
        ("362S162-33", 0.262),
    ],
)
def test_us_parametric_sections_match_published_area(name: str, area_in2: float):
    assert _net_area(resolve_section(name)) / 645.16 == pytest.approx(area_in2, rel=0.01)


@pytest.mark.parametrize(
    ("spelling", "name", "width_mm", "depth_mm"),
    [
        ("IPE-200", "IPE 200", 100, 200),
        ("he 200 a", "HEA 200", 200, 190),
        ("W 8 x 31", "W8x31", 203.2, 203.2),
        ("L 100\u00d7100\u00d710", "L 100x100x10", 100, 100),
        ("SHS 100x100x5", "SHS 100x100x5", 100, 100),
        ("RHS 200x100x8", "RHS 200x100x8", 100, 200),
        ("HSS 3 1/2x3-1/2x1/4", "HSS3-1/2x3-1/2x1/4", 88.9, 88.9),
        ("2 x 6", "2x6", 38.1, 139.7),
        ("362s162-43", "362S162-43", 41.275, 92.075),
        ("RECT 45x195", "RECT 45x195", 45, 195),
        ("C 150x50x15x1.5", "C 150x50x15x1.5", 50, 150),
    ],
)
def test_spellings_and_sizes(spelling: str, name: str, width_mm: float, depth_mm: float):
    section = resolve_section(spelling)
    assert section.name == name
    assert section.width_mm == pytest.approx(width_mm)
    assert section.depth_mm == pytest.approx(depth_mm)
    us = [p[0] for p in section.outline]
    vs = [p[1] for p in section.outline]
    assert (min(us), max(us)) == pytest.approx((-width_mm / 2, width_mm / 2), abs=1e-6)
    assert (min(vs), max(vs)) == pytest.approx((-depth_mm / 2, depth_mm / 2), abs=1e-6)


def test_stud_fits_inside_its_track():
    stud, track = resolve_section("600S162-54"), resolve_section("600T125-54")
    wall = 0.0566 * 25.4
    assert track.depth_mm - 2 * wall == pytest.approx(stud.depth_mm)


@pytest.mark.parametrize(
    ("name", "hint"),
    [
        ("IPE 210", "IPE 180, IPE 200, IPE 220"),
        ("W8x35", "W8x31"),
        ("IPN 200", "IPE 200"),
        ("2x5", "RECT"),
        ("SHS 10x6", "too thick"),
        ("SHS 100x50x5", "RHS"),
        ("HSS4x4x1/0", "zero denominator"),
        ("600S162-55", "54"),
        ("C 50x40x30x2", "lip"),
        ("concrete", "IPE 80-600"),
    ],
)
def test_unknown_or_impossible_names_say_what_to_use(name: str, hint: str):
    with pytest.raises(ValueError, match="section") as exc:
        resolve_section(name)
    assert hint in str(exc.value)


def test_every_family_builds_closed_solids_with_the_right_volume(tmp_path: pathlib.Path):
    names = ["IPE 200", "UPN 200", "UPE 200", "L 100x100x10", "RHS 200x100x8", "CHS 114.3x5"]
    names += ["W8x31", "HSS6x6x1/4", "600S162-54", "600T125-54", "2x6"]
    plan = {
        "units": "mm",
        "definitions": [
            {
                "name": f"P{i}",
                "shapes": [
                    {"type": "member", "section": n, "start": [0, 0, 0], "end": [300, 400, 1200]}
                ],
            }
            for i, n in enumerate(names)
        ],
        "instances": [
            {"definition": f"P{i}", "translation": [i * 1000, 0, 0]} for i in range(len(names))
        ],
    }
    out = tmp_path / "members.skp"
    result = file_build(plan=plan, out_path=str(out))
    assert result.get("status") == "built", result
    assert result["geometry_check"]["non_solid_count"] == 0
    volumes = {
        v["definition_name"]: v["volume_mm3"]
        for v in file_quantities(str(out), include_hidden=False, limit=None)["solid_volumes"]
    }
    for i, name in enumerate(names):
        expected = _net_area(resolve_section(name)) * 1300.0
        assert volumes[f"P{i}"] == pytest.approx(expected, rel=1e-4), name


@pytest.mark.parametrize(
    ("align", "y", "z"),
    [
        ("center", (-50, 50), (-100, 100)),
        ("top", (-50, 50), (-200, 0)),
        ("bottom", (-50, 50), (0, 200)),
        # Looking along +X with Z up, the right-hand side is -Y
        ("left", (-100, 0), (-100, 100)),
        ("top-right", (0, 100), (-200, 0)),
    ],
)
def test_align_moves_the_section_against_the_line(align: str, y: tuple, z: tuple):
    low, high = _bounds_mm(_member_plan("IPE 200", align=align))
    assert (low[0], high[0]) == pytest.approx((0, 1000), abs=1e-6)
    assert (low[1], high[1]) == pytest.approx(y, abs=1e-6)
    assert (low[2], high[2]) == pytest.approx(z, abs=1e-6)


def test_roll_up_and_vertical_members():
    low, high = _bounds_mm(_member_plan("IPE 200", roll_deg=90))
    assert (high[1] - low[1], high[2] - low[2]) == pytest.approx((200, 100))
    low, high = _bounds_mm(_member_plan("IPE 200", up=[0, 1, 0]))
    assert (high[1] - low[1], high[2] - low[2]) == pytest.approx((200, 100))
    low, high = _bounds_mm(_member_plan("IPE 200", end=[0, 0, 3000]))
    assert [h - lo for lo, h in zip(low, high, strict=True)] == pytest.approx([100, 200, 3000])


def test_section_size_does_not_depend_on_plan_units():
    mm = _bounds_mm(_member_plan("W8x31", end=[2540, 0, 0]))
    inch = _bounds_mm(_member_plan("W8x31", units="in", end=[100, 0, 0]))
    for a, b in zip(mm, inch, strict=True):
        assert a == pytest.approx(b, abs=1e-6)


@pytest.mark.parametrize("fmt", ["vff", "classic"])
def test_single_member_definition_carries_its_section(tmp_path: pathlib.Path, fmt: str):
    plan = _member_plan("IPE 200", end=[4000, 0, 0]) | {"format": fmt}
    out = tmp_path / "beam.skp"
    result = file_build(plan=plan, out_path=str(out))
    assert result.get("status") == "built", result
    model = openskp.SkpFile.open(out).parse()
    part = next(d for d in model.definitions.values() if d.name == "Part")
    data = part.attribute_dictionaries["saie_member"]
    assert data["section"] == "IPE 200"
    assert float(data["length_mm"]) == pytest.approx(4000)
    assert float(data["kg_per_m"]) == pytest.approx(22.4)
    assert float(data["mass_kg"]) == pytest.approx(89.6)


def test_member_data_is_not_added_where_it_would_be_wrong():
    def dicts(plan: dict) -> dict:
        normalized, errors = validate_build_plan(plan)
        assert not errors, errors
        return dict(normalized["definitions_by_name"]["Part"]["attribute_dicts"])

    assert "mass_kg" not in dicts(_member_plan("2x6"))["saie_member"]

    two = _member_plan("IPE 200")
    two["definitions"][0]["shapes"].append({"type": "box", "size": [10, 10, 10]})
    assert "saie_member" not in dicts(two)

    own = _member_plan("IPE 200")
    own["definitions"][0]["attributes"] = {"saie_member": {"section": "mine"}}
    assert dicts(own) == {"saie_member": {"section": "mine"}}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"section": "IPE 210"}, "shapes[0].section: section 'IPE 210': no such size"),
        ({"section": 200}, "shapes[0].section: required section name"),
        ({"end": [0, 0, 0]}, "'start' and 'end' must differ"),
        ({"end": None}, "shapes[0].end"),
        ({"align": "middle"}, "shapes[0].align: expected one of"),
        ({"up": [1, 0, 0]}, "must not be parallel to the member"),
        ({"roll_deg": "90"}, "shapes[0].roll_deg: expected a finite number"),
        ({"lenght": 5}, "unknown key(s) for member: 'lenght'"),
    ],
)
def test_member_errors_name_the_place(change: dict, message: str):
    plan = _member_plan("IPE 200")
    plan["definitions"][0]["shapes"][0].update(change)
    _, errors = validate_build_plan(plan)
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize(
    ("end", "up", "axis", "open_side"),
    [
        # axis: the direction the track opens in (Z); open_side: +1 up, -1 down
        ([0, 1000, 0], [-1, 0, 0], 2, 1),
        ([0, 1000, 0], [1, 0, 0], 2, -1),
        ([1000, 0, 0], [0, 1, 0], 2, 1),
        ([1000, 0, 0], [0, -1, 0], 2, -1),
    ],
)
def test_documented_track_directions(end: list, up: list, axis: int, open_side: int):
    """Most of a track's corner points are at its web, away from the opening."""
    pts = [
        p[axis] * open_side
        for face in _faces(_member_plan("600T125-54", end=end, up=up))[:1]
        for p in face["points"]
    ]
    middle = (min(pts) + max(pts)) / 2
    assert sum(p < middle for p in pts) > 2 * sum(p > middle for p in pts)


def test_positive_roll_is_clockwise_seen_from_the_start():
    """Looking along +X, up turns to the right (-Y) and right turns to down (-Z)."""
    low, high = _bounds_mm(_member_plan("L 100x50x5", align="bottom-left", roll_deg=90))
    assert (low[1], high[1]) == pytest.approx((-100, 0), abs=1e-6)
    assert (low[2], high[2]) == pytest.approx((-50, 0), abs=1e-6)


def test_cli_prints_every_plan_error(tmp_path: pathlib.Path):
    plan = _member_plan("IPE 210", end=[1000, 0, 0])
    plan["definitions"][0]["shapes"].append({"type": "box", "size": [0, 1, 1]})
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "-m", "su_mcp_bridge.cli.sb", "file", "build", str(path), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode != 0
    assert "IPE 210" in run.stdout + run.stderr and "shapes[1]" in run.stdout + run.stderr


def test_plan_schema_lists_every_shape_type():
    schema = json.loads((REPO_ROOT / "docs/file_build_plan.schema.json").read_text("utf-8"))
    enum = schema["$defs"]["shape"]["properties"]["type"]["enum"]
    assert set(enum) == SHAPE_TYPES


def test_fillets_are_true_arcs():
    """Every rounded web corner of an IPE 200 lies on its 12 mm root radius."""
    outline = resolve_section("IPE 200").outline
    centre = (5.6 / 2 + 12, 100 - 8.5 - 12)
    on_arc = [p for p in outline if math.isclose(math.dist(p, centre), 12, abs_tol=1e-6)]
    assert len(on_arc) == 5
