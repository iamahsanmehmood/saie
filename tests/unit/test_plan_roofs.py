"""Tests for floors, roofs and walls that run up to a roof."""

from __future__ import annotations

import json
import math
import pathlib
import random
import re

import pytest
from shapely.geometry import Point, Polygon

from su_mcp_bridge.core.file_mode import file_build, file_quantities, validate_build_plan
from su_mcp_bridge.core.roof_surfaces import (
    Facet,
    Mesh,
    SurfaceError,
    height_at,
    make_surface,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MM = 25.4
R = [[0, 0], [9000, 0], [9000, 6000], [0, 6000]]
L = [[0, 0], [9000, 0], [9000, 4000], [5000, 4000], [5000, 7000], [0, 7000]]
T = [[0, 0], [9000, 0], [9000, 4000], [6000, 4000], [6000, 8000], [3000, 8000], [3000, 4000]]
T += [[0, 4000]]
U = [[0, 0], [12000, 0], [12000, 8000], [8000, 8000], [8000, 4000], [4000, 4000], [4000, 8000]]
U += [[0, 8000]]
FIVE = [[0, 0], [7000, 0], [8500, 2500], [7000, 5000], [0, 5000]]
OUTLINES = {"R": R, "L": L, "T": T, "U": U, "five": FIVE}
TAN30 = math.tan(math.radians(30))


def _turned(points: list, degrees: float) -> list:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [[x * c - y * s + 1234.5, x * s + y * c - 777.7] for x, y in points]


def _wall(path: list, **extra) -> dict:
    wall = {"type": "wall", "name": "W", "path": path, "closed": True, "line": "outside"}
    return wall | {"thickness": 250, "up_to": "Roof"} | extra


def _roof(form: str, **extra) -> dict:
    return {"type": "roof", "name": "Roof", "form": form} | extra


def _plan(*parts: dict, **extra) -> dict:
    return {"units": "mm", "parts": list(parts), **extra}


def _ok(plan: dict) -> dict:
    normalized, errors = validate_build_plan(plan)
    assert not errors, errors
    check = file_build(plan=plan, dry_run=True)["geometry_check"]
    assert check["non_solid_count"] == 0, check
    assert check["doubled_face_count"] == 0
    return normalized


def _errors(plan: dict) -> list[str]:
    normalized, errors = validate_build_plan(plan)
    assert normalized is None
    return errors


def _reply(*parts: dict) -> dict:
    result = file_build(plan=_plan(*parts), dry_run=True)
    assert result.get("status") == "valid", result
    return result


def _faces(n: dict, name: str) -> list[dict]:
    """Faces of a part in model coordinates, in mm."""
    inst = next(i for i in n["instances"] if i["name"] == name)
    definition = n["definitions_by_name"][inst["definition"]]
    if not definition["faces"]:
        definition = n["definitions_by_name"][definition["instances"][0]["definition"]]
    move = [c * MM for c in inst["translation"]]

    def ring(points: list) -> list:
        return [tuple(c * MM + d for c, d in zip(p, move, strict=True)) for p in points]

    return [
        f | {"points": ring(f["points"]), "holes": [ring(h) for h in f["holes"]]}
        for f in definition["faces"]
    ]


def _volume(faces: list[dict]) -> float:
    total = 0.0
    x0, y0, z0 = faces[0]["points"][0]
    for f in faces:
        for ring in (f["points"], *f["holes"]):
            pts = [(x - x0, y - y0, z - z0) for x, y, z in ring]
            for i in range(1, len(pts) - 1):
                a, b, c = pts[0], pts[i], pts[i + 1]
                total += (
                    a[0] * (b[1] * c[2] - b[2] * c[1])
                    + a[1] * (b[2] * c[0] - b[0] * c[2])
                    + a[2] * (b[0] * c[1] - b[1] * c[0])
                )
    return total / 6


def _z(faces: list[dict]) -> tuple[float, float]:
    zs = [p[2] for f in faces for p in f["points"]]
    return min(zs), max(zs)


# -- the surfaces ------------------------------------------------------------


def _inside_points(shape: Polygon) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = shape.bounds
    grid = [
        (x0 + (x1 - x0) * (i + 0.37) / 23, y0 + (y1 - y0) * (j + 0.61) / 23)
        for i in range(23)
        for j in range(23)
    ]
    return [p for p in grid if shape.contains(Point(p))]


@pytest.mark.parametrize("turn", [0, 23.7, 45])
@pytest.mark.parametrize("name", ["R", "L", "T", "U"])
def test_hip_height_is_the_distance_to_the_nearest_eave(name: str, turn: float):
    """On right-angled outlines, measured square to the sides, also in the valleys."""
    points = _turned(OUTLINES[name], turn)
    surface = make_surface("hip", points, 0.5, 1000, 0, None, None, 1e-4)
    square = Polygon(OUTLINES[name])
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    for x, y in _inside_points(square):
        reach = 0.0
        step = 4096.0
        while step > 0.01:
            r = reach + step
            box = Polygon([(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)])
            if square.covers(box):
                reach = r
            step /= 2
        p = (x * c - y * s + 1234.5, x * s + y * c - 777.7)
        got = [
            height_at(f.plane, p) for f in surface.facets if f.area.buffer(0.01).covers(Point(p))
        ]
        assert got
        assert got == pytest.approx([1000 + 0.5 * reach] * len(got), abs=0.05)


@pytest.mark.parametrize("form", ["shed", "gable", "hip"])
@pytest.mark.parametrize("name", list(OUTLINES))
@pytest.mark.parametrize("turn", [0, 11, 37.3, 60, 83.9])
def test_surfaces_cover_the_outline_with_overhang(form: str, name: str, turn: float):
    points = _turned(OUTLINES[name], turn)
    surface = make_surface(form, points, TAN30, 2700, 450, None, None, 1e-4)
    mesh = surface.mesh()
    area = sum(Polygon(f.outer, f.holes).area for f in mesh.faces)
    assert area == pytest.approx(Polygon(points).buffer(450, join_style="mitre").area, rel=1e-6)
    if form != "shed":  # every eave of these is level
        assert min(mesh.heights) == pytest.approx(2700 - 450 * TAN30, abs=0.01)


def test_gable_over_an_l_has_two_ridges_and_a_valley():
    surface = make_surface("gable", L, TAN30, 0, 0, None, None, 1e-4)
    mesh = surface.mesh()
    assert mesh.height((9000.0, 2000.0)) == pytest.approx(2000 * TAN30)
    assert mesh.height((2500.0, 7000.0)) == pytest.approx(2500 * TAN30)
    assert max(mesh.heights) == pytest.approx(2500 * TAN30)


def test_offset_ridge_and_direction():
    surface = make_surface("gable", R, 0.5, 0, 0, (0.0, 1.0), (3000, 0), 1e-4)
    mesh = surface.mesh()
    assert mesh.height((3000.0, 0.0)) == pytest.approx(3000)
    assert mesh.height((9000.0, 0.0)) == pytest.approx(0)
    assert mesh.height((0.0, 0.0)) == pytest.approx(1500)
    down = make_surface("shed", R, 0.5, 100, 0, (1.0, 0.0), None, 1e-4).mesh()
    assert down.height((9000.0, 0.0)) == pytest.approx(100)
    assert down.height((0.0, 6000.0)) == pytest.approx(4600)


def test_forms_that_do_not_work_out_are_refused():
    arrow = [[0, 0], [5000, 2000], [10000, 0], [5000, 9000]]
    with pytest.raises(SurfaceError, match="right angles"):
        make_surface("hip", arrow, 0.5, 0, 0, None, None, 1e-4)
    z = [[0, 0], [6000, 0], [6000, 3000], [10000, 3000], [10000, 7000], [4000, 7000]]
    with pytest.raises(SurfaceError, match="do not run into each other"):
        make_surface("gable", [*z, [4000, 4000], [0, 4000]], 0.5, 0, 0, None, None, 1e-4)


def test_facet_that_touches_itself_is_cut_in_two():
    """A hole whose corner lies on the fold between two facets."""
    hole = [(2000, 1500), (3000, 2000), (2000, 2500), (1000, 2000)]
    left = Facet(Polygon([(0, 0), (3000, 0), (3000, 4000), (0, 4000)], [hole]), (0.1, 0.0, 0.0))
    right = Facet(Polygon([(3000, 0), (6000, 0), (6000, 4000), (3000, 4000)]), (0.0, 0.0, 300.0))
    mesh = Mesh([left, right], 1e-4)
    assert len(mesh.faces) == 3
    area = sum(Polygon(f.outer, f.holes).area for f in mesh.faces)
    assert area == pytest.approx(6000 * 4000 - 1_000_000)
    corners = [
        Facet(Polygon([(i, i), (i + 9, i), (i + 9, i + 9), (i, i + 9)]), (0, 0, 0)) for i in (0, 9)
    ]
    with pytest.raises(SurfaceError, match="touches itself"):
        Mesh(corners, 1e-4)


@pytest.mark.parametrize("seed", range(40))
def test_random_houses_are_closed(seed: int):
    """Any outline without inward corners, any pitch, in metres and millimetres."""
    r = random.Random(seed)
    angles = sorted(r.uniform(0, 2 * math.pi) for _ in range(r.randint(4, 9)))
    size, scale = r.uniform(4000, 9000), r.choice([1, 0.001])
    hull = Polygon([(size * math.cos(t), size * math.sin(t)) for t in angles]).convex_hull
    points = [[x * scale, y * scale] for x, y in hull.exterior.coords[:-1]]
    roof = _roof("hip", outline=points, base=3 * 1000 * scale, pitch_deg=r.choice([5, 30, 45, 70]))
    plan = _plan(roof | {"overhang": r.choice([0, 350, 600]) * scale})
    _ok(plan | {"units": "mm" if scale == 1 else "m"})


# -- roofs and walls as solids -----------------------------------------------


@pytest.mark.parametrize("turn", [0, 31.4])
@pytest.mark.parametrize("name", list(OUTLINES))
@pytest.mark.parametrize("form", ["flat", "shed", "gable", "hip"])
def test_walls_run_up_to_every_roof(form: str, name: str, turn: float):
    points = _turned(OUTLINES[name], turn)
    windows = [{"kind": "window", "segment": 1, "at": "center"}]
    plan = _plan(
        _wall(points, openings=windows, cover_below=200),
        {"type": "floor", "name": "Floor", "outline": "W"},
        _roof(form, outline="W", base=2700, overhang=400),
        {
            "type": "wall",
            "name": "In",
            "path": _turned([[0, 0], [2500, 3500]], turn),
            "thickness": 100,
        }
        | {"up_to": "Roof"},
    )
    n = _ok(plan)
    # The wall is the ring under the roof: compare with the surface itself
    surface = make_surface(
        form, points, 0 if form == "flat" else TAN30, 2700, 400, None, None, 1e-4
    )
    inner = Polygon(points).buffer(-250, join_style="mitre")
    ring = Polygon(points).difference(inner)
    expected = -(1200 * 1200) * 250.0
    for f in surface.facets:
        part = f.area.intersection(ring)
        for g in getattr(part, "geoms", [part]):
            if g.area > 1:
                expected += g.area * (height_at(f.plane, g.centroid.coords[0]) + 200)
    assert _volume(_faces(n, "W")) == pytest.approx(expected, rel=1e-6)
    roof = _faces(n, "Roof")
    slope = 1 if form == "flat" else math.hypot(1, TAN30)
    area = Polygon(points).buffer(400, join_style="mitre").area
    assert _volume(roof) == pytest.approx(area * 200 * slope, rel=1e-6)
    assert _volume(_faces(n, "Floor")) == pytest.approx(inner.area * 200, rel=1e-6)


def test_open_wall_across_the_ridge_has_a_pointed_end():
    end = {"type": "wall", "name": "End", "path": [[4000, 0], [4000, 6000]], "thickness": 100}
    along = {"type": "wall", "name": "Along", "path": [[0, 3000], [9000, 3000]], "thickness": 400}
    roof = _roof("gable", outline=R, base=2500)
    n = _ok(_plan(end | {"up_to": "Roof"}, roof))
    assert _z(_faces(n, "End")) == pytest.approx((0, 2500 + 3000 * TAN30))
    assert _volume(_faces(n, "End")) == pytest.approx(100 * 6000 * (2500 + 1500 * TAN30))
    # A wall under the ridge gets a pointed top along its whole length
    n = _ok(_plan(along | {"up_to": "Roof"}, roof))
    assert _volume(_faces(n, "Along")) == pytest.approx(400 * 9000 * (2500 + 2900 * TAN30))


BUTTERFLY = [
    [[-500, -500, 4200], [4000, -500, 2900], [4000, 6500, 2900], [-500, 6500, 4200]],
    [[4000, -500, 2900], [9500, -500, 4800], [9500, 6500, 4800], [4000, 6500, 2900]],
]


@pytest.mark.parametrize("flipped", [False, True])
def test_free_roof(flipped: bool):
    facets = [f[::-1] for f in BUTTERFLY] if flipped else BUTTERFLY
    n = _ok(_plan(_wall(R), _roof("free", facets=facets, thickness=180)))
    roof = _faces(n, "Roof")
    assert _volume(roof) == pytest.approx(10000 * 7000 * 180)
    assert _z(roof) == pytest.approx((2900, 4980))
    assert _z(_faces(n, "W"))[1] == pytest.approx(4800 - 500 * 1900 / 5500)


def test_folded_free_roof_with_facets_of_different_length():
    """A long edge against two short ones (a T-shaped joint) still gives a closed solid."""
    facets = [
        [[0, 0, 3000], [8000, 0, 3000], [8000, 3000, 4000], [0, 3000, 4000]],
        [[0, 3000, 4000], [4000, 3000, 4000], [4000, 6000, 3500], [0, 6000, 3500]],
        [[4000, 3000, 4000], [8000, 3000, 4000], [8000, 6000, 3500], [4000, 6000, 3500]],
    ]
    assert _volume(_faces(_ok(_plan(_roof("free", facets=facets))), "Roof")) == pytest.approx(
        8000 * 6000 * 200
    )


def test_roof_window_and_stair_hole():
    hole = [[2000, 500], [3000, 500], [3000, 1700], [2000, 1700]]
    over_ridge = [[6000, 2500], [7000, 2500], [7000, 3500], [6000, 3500]]
    n = _ok(
        _plan(
            _roof("gable", outline=R, base=2700, holes=[hole, over_ridge]),
            {"type": "floor", "name": "Floor", "outline": R, "holes": [hole], "top": 3000},
        )
    )
    slope = math.hypot(1, TAN30)
    assert _volume(_faces(n, "Roof")) == pytest.approx(
        (9000 * 6000 - 1000 * 1200 - 1000 * 1000) * 200 * slope, rel=1e-6
    )
    floor = _faces(n, "Floor")
    assert _volume(floor) == pytest.approx((9000 * 6000 - 1000 * 1200) * 200)
    assert _z(floor) == pytest.approx((2800, 3000))


def test_flat_roof_with_parapet_on_a_wall():
    wall = _wall(FIVE, height=3000)
    del wall["up_to"]
    roof = _roof("flat", outline="W", thickness=300, parapet={"height": 400, "thickness": 200})
    n = _ok(_plan(wall, roof))
    assert _z(_faces(n, "Roof")) == pytest.approx((3000, 3300))
    assert _z(_faces(n, "Roof parapet")) == pytest.approx((3300, 3700))
    assert {i["name"]: i["tag"] for i in n["instances"]} == {
        "W": "Walls",
        "Roof": "Roof",
        "Roof parapet": "Roof",
    }


def test_roof_sits_on_the_named_wall_and_sizes_are_kept(tmp_path: pathlib.Path):
    wall = _wall(R, height=2500, base=3000)
    del wall["up_to"]
    plan = _plan(
        {"type": "floor", "name": "Floor", "outline": "W"},  # may stand before its wall
        _roof("hip", outline="W", pitch_deg=45, material="Tiles", underside_material="Pine"),
        wall,
        materials=[{"name": m, "color": "#aabbcc"} for m in ("Tiles", "Pine")],
    )
    n = _ok(plan)
    assert _z(_faces(n, "Roof"))[0] == pytest.approx(5500)
    assert _z(_faces(n, "Floor")) == pytest.approx((2800, 3000))
    info = dict(n["definitions_by_name"]["Roof"]["attribute_dicts"])["saie_part"]
    assert info["area_m2"] == pytest.approx(54 * math.sqrt(2), rel=1e-4)
    assert (info["form"], info["pitch_deg"]) == ("hip", 45)
    under = [f for f in _faces(n, "Roof") if f["material"] == "Pine"]
    assert len(under) == 4
    out = tmp_path / "house.skp"
    assert file_build(plan=plan, out_path=str(out))["status"] == "built"
    solids = file_quantities(str(out), include_hidden=False, limit=None)["solid_volumes"]
    assert {v["definition_name"] for v in solids} == {"W", "Roof", "Floor"}


def test_tall_opening_under_a_slope():
    door = {"kind": "door", "at": [1500, 0], "width": 1000, "height": 2600}
    roof = _roof("shed", outline=R, base=2500, direction=[-1, 0])
    assert any(
        re.search(r"reaches \d+(\.\d)? mm too high for the roof \"Roof\"", e)
        for e in _errors(_plan(_wall(R, openings=[door | {"at": [900, 0], "height": 2800}]), roof))
    )
    _ok(_plan(_wall(R, openings=[door]), roof))
    # A slanted window fits where a square one of the same height does not
    slanted = {"kind": "window", "at": [2000, 0], "sill": 1000}
    points = [[0, 0], [2000, 0], [2000, 2700], [0, 1600]]
    _ok(_plan(_wall(R, openings=[slanted | {"outline": points}]), roof))
    square = slanted | {"width": 2000, "height": 2700}
    assert any("too high" in e for e in _errors(_plan(_wall(R, openings=[square]), roof)))


# -- messages ----------------------------------------------------------------


def test_warnings_for_floors_and_roofs():
    low = _wall(R, height=2700)
    del low["up_to"]
    result = _reply(low, {"type": "floor", "name": "Slab", "outline": R, "top": 100})
    assert any('"Slab" runs into "W"' in w for w in result["warnings"])
    assert _reply(low, {"type": "floor", "outline": R})["warnings"] == []
    tall = {"type": "wall", "name": "Tall", "path": [[4000, 1000], [4000, 5000]]}
    tall |= {"thickness": 100, "height": 5000}
    result = _reply(tall, _roof("gable", outline=R, base=2700))
    assert any('"Tall" goes through "Roof"; "up_to": "Roof"' in w for w in result["warnings"])
    # An upper storey above a flat roof is no clash
    upper = low | {"base": 2900}
    assert _reply(upper, _roof("flat", outline=R, base=2700))["warnings"] == []
    assert any("pitch_deg 30 (1x)" in x for x in _reply(_roof("hip", outline=R, base=0))["notes"])


@pytest.mark.parametrize(
    ("parts", "message"),
    [
        ([{"type": "floor"}], "or the name of a closed wall"),
        ([{"type": "floor", "outline": "X"}], "there is no wall named 'X'"),
        ([{"type": "floor", "outline": R, "edge": "inside"}], "only when 'outline' is the name"),
        ([{"type": "floor", "outline": R, "holes": [R]}], "reaches the edge or lies outside"),
        ([{"type": "floor", "outline": [[0, 0], [1, 1], [1, 0], [0, 1]]}], "not a simple outline"),
        ([_roof("dome")], "expected one of 'flat', 'shed', 'gable', 'hip', 'free'"),
        ([_roof("gable", outline=R)], "height of the underside at the outline"),
        ([_roof("gable", outline=R, base=0, pitch_deg=85)], "expected 0.1 to 80"),
        ([_roof("hip", outline=R, base=0, direction=[1, 0])], "unknown key 'direction'"),
        ([_roof("shed", outline=R, base=0, direction=[0, 0])], "must not be [0, 0]"),
        ([_roof("hip", outline=[*R[:2], [4000, 3000], R[3]], base=0)], '"form": "free"'),
        ([_roof("free")], "a list of flat polygons"),
        (
            [_roof("free", facets=[[[0, 0, 0], [1000, 0, 0], [1000, 1000, 50], [0, 1000, 0]]])],
            "not flat",
        ),
        ([_roof("free", facets=[BUTTERFLY[0], BUTTERFLY[0]])], "lies over another facet"),
        (
            [_roof("free", facets=[BUTTERFLY[0], [[x, y, z + 100] for x, y, z in BUTTERFLY[1]]])],
            "do not meet",
        ),
        ([_wall(R), _roof("hip", outline="W")], "runs up to a roof and has no height"),
        ([_wall(R)], "there is no roof named 'Roof'"),
        ([_wall(R, height=1)], "give 'height' or 'up_to', not both"),
        ([_wall(R), _roof("flat", outline=L, base=2700)], "does not cover the whole wall"),
        ([_wall(R), _roof("hip", outline=R, base=-9)], "comes down below the foot"),
        ([_roof("flat", outline=R, base=0, parapet={"height": 300})], "parapet"),
    ],
)
def test_mistakes_are_explained(parts: list, message: str):
    errors = _errors(_plan(*parts))
    assert any(message in e for e in errors), errors


def test_examples_in_the_docs_build():
    text = (REPO_ROOT / "docs/FILE_BUILD_SCHEMA.md").read_text("utf-8")
    plans = [
        json.loads(b)
        for b in re.findall(r"```json\n(\{.*?\n\s*\]? ?\})\n```", text, re.S)
        if '"parts"' in b
    ]
    assert len(plans) == 3
    for plan in plans:
        _ok(plan)
        assert file_build(plan=plan, dry_run=True)["warnings"] == []


# -- gables, wings and eaves -------------------------------------------------

WINGED = [[0, 0], [12000, 0], [12000, 6000], [8500, 6000], [8500, 10000], [3500, 10000]]
WINGED += [[3500, 6000], [0, 6000]]


@pytest.mark.parametrize("turn", [0, 28.3])
def test_narrow_wing_ends_against_the_main_roof(turn: float):
    """No gable of the wing on the far side of the main roof."""
    points = _turned(WINGED, turn)
    surface = make_surface("gable", points, 1.0, 0, 500, None, None, 1e-4)
    mesh = surface.mesh()
    assert len(mesh.faces) == 4
    front, ridge, wing = _turned([[6000, -500], [6000, 3000], [6000, 10500]], turn)
    for p, height in ((front, -500), (ridge, 3000), (wing, 2500)):
        assert [
            height_at(f.plane, p) for f in surface.facets if f.area.buffer(0.01).covers(Point(p))
        ] == pytest.approx(
            [height] * sum(f.area.buffer(0.01).covers(Point(p)) for f in surface.facets), abs=0.05
        )


@pytest.mark.parametrize("outline", ["R", "L", "five"])
@pytest.mark.parametrize("form", ["gable", "hip", "shed"])
def test_upper_wall_tapers_to_nothing_at_the_eave(form: str, outline: str):
    points = OUTLINES[outline]
    lower = _wall(points, name="Lower", height=2600)
    del lower["up_to"]
    upper = _wall(points, name="Upper", base=2600)
    inside = {
        "type": "wall",
        "name": "In",
        "path": [[2500, 0], [2500, 5000 if outline == "five" else 6000]],
    }
    inside |= {"thickness": 100, "up_to": "Roof"}
    parts = [lower, upper, _roof(form, outline=points, base=2600, overhang=300), inside]
    n = _ok(_plan(*parts))
    assert _z(_faces(n, "Upper"))[0] == pytest.approx(2600)
    result = _reply(*parts)
    if outline != "L":  # there the inside wall ends in the middle of the house
        assert result["warnings"] == []
        assert sum('to meet "Lower" and "Upper"' in x for x in result["notes"]) == 2


def test_brick_gable_as_a_wall_of_its_own():
    gable = {"type": "wall", "name": "Gable", "path": [[9000, 0], [9000, 6000]], "line": "right"}
    gable |= {"thickness": 300, "base": 2600, "up_to": "Roof"}
    n = _ok(_plan(gable, _roof("gable", outline=R, base=2600, overhang=300)))
    assert _volume(_faces(n, "Gable")) == pytest.approx(300 * 3000 * 3000 * TAN30)
    low = _errors(_plan(gable | {"base": 2700}, _roof("gable", outline=R, base=2600)))
    assert any("comes down below the foot of the wall, by up to 100 mm" in e for e in low)


def test_roof_that_touches_the_foot_half_way_is_refused():
    facets = [
        [[0, 0, 4000], [4000, 0, 3000], [4000, 6000, 3000], [0, 6000, 4000]],
        [[4000, 0, 3000], [9000, 0, 4000], [9000, 6000, 4000], [4000, 6000, 3000]],
    ]
    wall = {"type": "wall", "name": "X", "path": [[1000, 3000], [8000, 3000]], "thickness": 200}
    errors = _errors(_plan(wall | {"base": 3000, "up_to": "Roof"}, _roof("free", facets=facets)))
    assert any("split the wall there" in e for e in errors)


def test_scene_hides_a_tag_that_a_part_brings():
    scene = {"name": "Plan", "eye": [0, 0, 9000], "target": [0, 1, 0], "hidden_tags": ["Roof"]}
    _ok(_plan(_roof("flat", outline=R, base=0), scenes=[scene]))
    errors = _errors(_plan(_roof("flat", outline=R), scenes=[scene]))
    assert len(errors) == 1  # only the missing base, nothing about the scene


def test_gable_eave_gable_along_one_straight_side():
    """The upper wall is there in two parts, with the eave between them."""
    u = [[0, 0], [14000, 0], [14000, 9000], [9000, 9000], [9000, 4000], [5000, 4000], [5000, 9000]]
    u += [[0, 9000]]
    window = {"kind": "window", "width": 600, "height": 500, "sill": 300}
    door = {"kind": "door", "at": [2500, 0], "height": 1000, "width": 700}
    openings = [window | {"at": [11500, 0]}, door]
    for points, holes in ((u, openings), (u[::-1], openings)):
        upper = _wall(points, name="Upper", base=2600, openings=holes)
        n = _ok(_plan(upper, _roof("gable", outline=points, base=2600, overhang=300, pitch_deg=45)))
        front = [f for f in _faces(n, "Upper") if all(abs(p[1]) < 1e-6 for p in f["points"])]
        assert len(front) == 2
        assert sorted(round(max(p[0] for p in f["points"])) for f in front) == [5000, 14000]
