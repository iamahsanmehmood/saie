"""Tests for ``parts`` in ``file_build`` plans: walls with doors, windows and openings."""

from __future__ import annotations

import copy
import json
import math
import pathlib

import openskp
import pytest
from shapely.geometry import Polygon

from su_mcp_bridge.core import plan_parts, stair_parts
from su_mcp_bridge.core.file_mode import file_build, file_quantities, validate_build_plan

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MM = 25.4
RECT = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]


def _wall(path: list, **extra) -> dict:
    return {"type": "wall", "path": path, "thickness": 200, "height": 2700, **extra}


def _plan(*parts: dict, **extra) -> dict:
    return {"units": "mm", "parts": list(parts), **extra}


def _ok(plan: dict) -> dict:
    normalized, errors = validate_build_plan(plan)
    assert not errors, errors
    result = file_build(plan=plan, dry_run=True)
    assert result["geometry_check"]["non_solid_count"] == 0, result["warnings"]
    assert result["geometry_check"]["doubled_face_count"] == 0
    return normalized


def _errors(plan: dict) -> list[str]:
    normalized, errors = validate_build_plan(plan)
    assert normalized is None
    return errors


def _volume_mm3(faces: list[dict]) -> float:
    """Signed volume from outward faces, so a reversed face is noticed too."""
    total = 0.0
    for face in faces:
        for ring in (face["points"], *face["holes"]):
            for i in range(1, len(ring) - 1):
                a, b, c = ring[0], ring[i], ring[i + 1]
                total += (
                    a[0] * (b[1] * c[2] - b[2] * c[1])
                    + a[1] * (b[2] * c[0] - b[0] * c[2])
                    + a[2] * (b[0] * c[1] - b[1] * c[0])
                )
    return total / 6 * MM**3


def _wall_def(normalized: dict, name: str = "Wall 1") -> dict:
    defs = normalized["definitions_by_name"]
    return defs.get(f"{name} body") or defs[name]


def _world(normalized: dict) -> list[tuple[str, list[tuple[float, float, float]]]]:
    """(top-level path of names, points in mm) of every definition with faces."""
    out: list = []

    def visit(insts: list, place, path: str) -> None:
        for inst in insts:
            m = inst["matrix3x3"] or (1, 0, 0, 0, 1, 0, 0, 0, 1)
            t = inst["translation"]

            def here(p, m=m, t=t):
                return place(
                    tuple(sum(m[3 * r + c] * p[c] for c in range(3)) + t[r] for r in range(3))
                )

            d = normalized["definitions_by_name"][inst["definition"]]
            where = f"{path}/{inst['name'] or d['name']}"
            pts = [here(p) for f in d["faces"] for p in f["points"]]
            if pts:
                out.append((where, [tuple(c * MM for c in p) for p in pts]))
            visit(d["instances"], here, where)

    visit(normalized["instances"], lambda p: p, "")
    return out


def _box(points: list) -> list[tuple[float, float]]:
    return [(min(p[i] for p in points), max(p[i] for p in points)) for i in range(3)]


def _part_box(normalized: dict, text: str) -> list[tuple[float, float]]:
    pts = [p for where, points in _world(normalized) if text in where for p in points]
    assert pts, [w for w, _ in _world(normalized)]
    return _box(pts)


# -- walls -------------------------------------------------------------------

OPENINGS = [
    {"kind": "door", "segment": 1, "at": 1000},
    {"kind": "window", "segment": 1, "at": 2500, "width": 1800},
    {"kind": "window", "segment": 1, "at": 1050, "width": 800, "height": 300, "sill": 2250},
    {"kind": "door", "segment": 3, "at": 600, "width": 1600},
    {"kind": "opening", "segment": 3, "at": 3000, "width": 1000, "height": 2200},
    {"kind": "opening", "segment": 4, "at": "center", "width": 700, "height": 500, "sill": 1000},
]
OPENING_AREA = 900 * 2100 + 1800 * 1200 + 800 * 300 + 1600 * 2100 + 1000 * 2200 + 700 * 500  # mm2


@pytest.mark.parametrize("reverse", [False, True], ids=["ccw", "cw"])
@pytest.mark.parametrize(
    ("line", "outer"), [("outside", 0), ("center", 100), ("inside", 200), (None, 100)]
)
@pytest.mark.parametrize("cover", [0, 150])
def test_closed_wall_is_one_solid_with_the_right_volume(reverse, line, outer, cover):
    path = RECT[::-1] if reverse else RECT
    wall = _wall(path, closed=True, openings=OPENINGS, cover_below=cover)
    if line:
        wall["line"] = line
    n = _ok(_plan(wall))
    size = (6000 + 2 * outer, 4000 + 2 * outer)
    area = size[0] * size[1] - (size[0] - 400) * (size[1] - 400)
    expected = area * (2700 + cover) - OPENING_AREA * 200
    assert _volume_mm3(_wall_def(n)["faces"]) == pytest.approx(expected, rel=1e-9)
    box = _part_box(n, "Wall 1 body")
    assert box[0] == pytest.approx((-outer, 6000 + outer))
    assert box[1] == pytest.approx((-outer, 4000 + outer))
    assert box[2] == pytest.approx((-cover, 2700))


@pytest.mark.parametrize("front", ["right", "left"])
@pytest.mark.parametrize(("line", "y"), [("center", 100), ("left", 0), ("right", 200)])
def test_open_wall_line_and_front(front, line, y):
    door = {"kind": "door", "at": 1000}
    n = _ok(_plan(_wall([[0, 0], [5000, 0]], line=line, front=front, openings=[door])))
    # Walking along +X: the line on the left face puts the wall on the right, towards -Y
    assert _part_box(n, "Wall 1 body")[1] == pytest.approx((y - 200, y))
    assert _volume_mm3(_wall_def(n)["faces"]) == pytest.approx(
        5000 * 200 * 2700 - 900 * 2100 * 200, rel=1e-9
    )


def test_angled_and_straight_on_corners_are_mitred():
    path = [[0, 0], [3000, 0], [6000, 0], [8000, 2000], [8000, 5000]]
    windows = [{"kind": "window", "segment": s, "at": "center"} for s in (1, 2, 3, 4)]
    n = _ok(_plan(_wall(path, base=3000, openings=windows)))
    length = 6000 + math.hypot(2000, 2000) + 3000
    # A mitred wall on its centre line has exactly centre length x thickness
    assert _volume_mm3(_wall_def(n)["faces"]) == pytest.approx(
        200 * (length * 2700 - 4 * 1200 * 1200), rel=1e-9
    )
    assert _part_box(n, "Wall 1 body")[2] == pytest.approx((3000, 5700))


def test_single_door_in_a_closed_wall_keeps_one_bottom_strip():
    for seg in (1, 2, 3, 4):
        n = _ok(
            _plan(_wall(RECT, closed=True, openings=[{"kind": "door", "segment": seg, "at": 1000}]))
        )
        level = [f for f in _wall_def(n)["faces"] if all(abs(p[2]) < 1e-9 for p in f["points"])]
        assert len(level) == 1


def test_inch_plan_gives_the_same_wall():
    mm = _ok(_plan(_wall([[0, 0], [5080, 0]], openings=[{"kind": "door", "at": 508}])))
    inch = _ok(
        {
            "units": "in",
            "parts": [
                {
                    "type": "wall",
                    "path": [[0, 0], [200, 0]],
                    "thickness": 200 / MM,
                    "height": 2700 / MM,
                    "openings": [{"kind": "door", "at": 20}],
                }
            ],
        }
    )
    a, b = ([p for _, pts in _world(n) for p in pts] for n in (mm, inch))
    assert len(a) == len(b)
    for p, q in zip(a, b, strict=True):
        assert p == pytest.approx(q, abs=1e-6)


# -- walls meeting -----------------------------------------------------------


def test_inside_wall_stops_at_the_face_of_the_outside_wall():
    outside = _wall(RECT, closed=True, name="Out")  # on centre lines: inner faces at 100
    inside = _wall([[3000, 0], [3000, 4000]], name="In", thickness=100)
    for parts in ([outside, inside], [inside, outside]):
        plan = _plan(*parts)
        n = _ok(plan)
        assert _part_box(n, "/In")[1] == pytest.approx((100, 3900))
        result = file_build(plan=plan, dry_run=True)
        assert len([x for x in result["notes"] if "shortened by 100 mm" in x]) == 2
        assert result["warnings"] == []


def test_slanted_wall_is_cut_along_the_face_it_meets():
    outside = _wall(RECT, closed=True, name="Out")
    slanted = _wall([[2000, 0], [4000, 4000]], name="Slanted", thickness=100)
    n = _ok(_plan(outside, slanted))
    pts = [p for where, points in _world(n) if "/Slanted" in where for p in points]
    ends = sorted({round(p[1], 6) for p in pts})
    assert ends == [100, 3900]


def test_tee_between_open_walls_trims_only_the_stem():
    bar = _wall([[0, 0], [5000, 0]], name="Bar", thickness=100)
    stem = _wall([[2000, 0], [2000, 3000]], name="Stem", thickness=100)
    for parts in ([bar, stem], [stem, bar]):
        n = _ok(_plan(*parts))
        assert _part_box(n, "/Bar")[0] == pytest.approx((0, 5000))
        assert _part_box(n, "/Stem")[1] == pytest.approx((50, 3000))


def test_walls_are_not_trimmed_where_that_would_leave_a_gap():
    low = _wall([[0, 0], [5000, 0]], name="Low", height=1000)
    tall = _wall([[2000, 0], [2000, 3000]], name="Tall")
    result = file_build(plan=_plan(low, tall), dry_run=True)
    assert "notes" not in result
    assert any('overlaps "Low"' in w for w in result["warnings"])
    # Another storey is no neighbour
    result = file_build(plan=_plan(low, {**tall, "base": 1000}), dry_run=True)
    assert result["warnings"] == []


# -- doors and windows -------------------------------------------------------


@pytest.mark.parametrize(
    ("hinge", "swing", "x", "y"),
    [
        # Wall 200 thick on y 0..200, front at y 0; door frame from x 1000 to 1900.
        # At 90 degrees the leaf stands beside its hinge, on the side it opens to
        ("left", "in", (1053, 1093), (200, 994)),
        ("right", "in", (1807, 1847), (200, 994)),
        ("left", "out", (1053, 1093), (-794, 0)),
        ("right", "out", (1807, 1847), (-794, 0)),
    ],
)
def test_open_leaf_stands_on_the_side_it_opens_to(hinge, swing, x, y):
    door = {"kind": "door", "at": 1000, "hinge": hinge, "swing": swing, "open_deg": 90}
    door["handle"] = False
    n = _ok(_plan(_wall([[0, 0], [4000, 0]], line="right", openings=[door])))
    box = _part_box(n, "/Leaf")
    assert box[0] == pytest.approx(x)
    assert box[1] == pytest.approx(y)
    assert box[2] == pytest.approx((5, 2047))


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
def test_doors_open_into_a_closed_wall_by_default(path):
    door = {"kind": "door", "segment": 1, "at": "center", "open_deg": 90}
    n = _ok(_plan(_wall(path, closed=True, openings=[door])))
    box = _part_box(n, "/Leaf")
    assert box[0][0] > 0 and box[0][1] < 6000 and box[1][0] > 0 and box[1][1] < 4000


def test_closed_doors_and_windows_stay_in_their_opening():
    for swing in ("in", "out"):
        for leaves in (1, 2):
            door = {"kind": "door", "at": 1000, "width": 1500, "leaves": leaves, "swing": swing}
            window = {"kind": "window", "at": 3000, "panes": 2, "handle": False}
            wall = _wall(
                [[0, 0], [5000, 0]], line="right", openings=[{**door, "handle": False}, window]
            )
            n = _ok(_plan(wall))
            box = _part_box(n, "/Door 1")
            assert box[0] == pytest.approx((1000, 2500)) and box[2] == pytest.approx((0, 2100))
            assert box[1][0] >= -1e-6 and box[1][1] <= 200 + 1e-6
            assert _part_box(n, "/Window 1") == [
                pytest.approx((3000, 4200)),
                pytest.approx((65, 135)),
                pytest.approx((900, 2100)),
            ]


def test_equal_doors_share_one_component_and_others_do_not():
    doors = [
        {"kind": "door", "at": 500},
        {"kind": "door", "at": 1800, "name": "Bath door"},
        {"kind": "door", "at": 3100, "hinge": "right"},
    ]
    n = _ok(_plan(_wall([[0, 0], [5000, 0]], openings=doors)))
    used = [i["definition"] for i in n["definitions_by_name"]["Wall 1"]["instances"][1:]]
    assert used == ["Door 900x2100", "Door 900x2100", "Door 900x2100 (2)"]
    names = [i["name"] for i in n["definitions_by_name"]["Wall 1"]["instances"][1:]]
    assert names == ["Door 1", "Bath door", "Door 3"]


def test_counts_notes_tags_and_materials():
    wall = _wall(RECT, closed=True, openings=OPENINGS)
    result = file_build(plan=_plan(wall), dry_run=True)
    assert result["counts"]["parts"] == {"wall": 1, "door": 2, "window": 2}
    assert any("door width 900 mm (1x)" in x for x in result["notes"])
    n = _ok(_plan(wall))
    assert sorted(t["name"] for t in n["tags"]) == ["Doors", "Walls", "Windows"]
    assert {m["name"] for m in n["materials"]} >= {"Glass", "Door Leaf", "Window Frame", "Handle"}

    own = _plan(
        {**wall, "tag": "Shell", "material": "Render", "inside_material": "Paint"},
        tags=[{"name": "Shell"}, {"name": "Doors", "color": [1, 2, 3]}],
        materials=[{"name": m, "color": "#ffffff"} for m in ("Render", "Paint", "Glass")],
    )
    n = _ok(own)
    assert [t["name"] for t in n["tags"]].count("Doors") == 1
    assert [m["name"] for m in n["materials"]].count("Glass") == 1
    used = {f["material"] for f in _wall_def(n)["faces"]}
    assert used == {"Render", "Paint"}


def test_only_the_far_side_of_a_wall_has_the_inside_material():
    mats = [{"name": m, "color": "#ffffff"} for m in ("Render", "Paint")]
    for path in (RECT, RECT[::-1]):
        n = _ok(
            _plan(
                _wall(
                    path, closed=True, line="outside", material="Render", inside_material="Paint"
                ),
                materials=mats,
            )
        )
        origin = path[0]
        for f in _wall_def(n)["faces"]:
            pts = [(p[0] * MM + origin[0], p[1] * MM + origin[1]) for p in f["points"]]
            inner = all(199 < x < 5801 and 199 < y < 3801 for x, y in pts)
            assert (f["material"] == "Paint") == inner


def test_textured_wall_gets_upright_real_size_pins(tmp_path: pathlib.Path):
    from PIL import Image

    Image.new("RGB", (8, 8), (180, 90, 60)).save(tmp_path / "brick.png")
    plan = _plan(
        _wall([[0, 0], [3000, 4000]], material="Brick"),
        materials=[
            {"name": "Brick", "texture": {"path": "brick.png", "width_mm": 500, "height_mm": 250}}
        ],
    )
    n, errors = validate_build_plan(plan, plan_dir=tmp_path)
    assert not errors
    sides = [f for f in _wall_def(n)["faces"] if len({round(p[2], 6) for p in f["points"]}) == 2]
    assert len(sides) == 4
    for f in sides:
        (p, a), (q, b), (r, c) = f["front_uv"]
        for (p1, uv1), (p2, uv2) in (((p, a), (q, b)), ((q, b), (r, c))):
            run = math.dist(p1[:2], p2[:2]) * MM
            assert abs(uv2[0] - uv1[0]) * 500 == pytest.approx(run, abs=1e-6)
            assert (uv2[1] - uv1[1]) * 250 == pytest.approx((p2[2] - p1[2]) * MM, abs=1e-6)


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
@pytest.mark.parametrize("cover", [0, 150])
def test_reveals_have_the_inside_material_behind_the_frame(path, cover):
    openings = [
        {"kind": "window", "at": [2000, 0], "sill": 0},
        {"kind": "window", "at": [6000, 2000]},
        {"kind": "door", "at": [4000, 4000], "swing": "out"},
        {"kind": "door", "at": [4500, 0]},
    ]
    wall = _wall(path, closed=True, line="outside", material="Render", inside_material="Paint")
    n = _ok(
        _plan(
            {**wall, "openings": openings, "cover_below": cover},
            materials=[{"name": m, "color": "#ffffff"} for m in ("Render", "Paint")],
        )
    )
    faces = _wall_def(n)["faces"]
    area = 6000 * 4000 - 5600 * 3600
    holes = (1200 * 1200 * 2 + 900 * 2100 * 2) * 200
    assert _volume_mm3(faces) == pytest.approx(area * (2700 + cover) - holes, rel=1e-9)

    def heads(x: tuple, y: tuple, z: float) -> list:
        """Material and depth of the reveal faces above an opening."""
        out = []
        for f in faces:
            pts = [(p[0] * MM + path[0][0], p[1] * MM + path[0][1], p[2] * MM) for p in f["points"]]
            box = _box(pts)
            in_plan = all(
                r[0] <= b[0] and b[1] <= r[1] for r, b in zip((x, y), box[:2], strict=True)
            )
            if in_plan and box[2] == pytest.approx((z, z)):
                out.append((f["material"], tuple(round(v) for v in (*box[0], *box[1]))))
        return sorted(out)

    assert heads((1300, 2700), (-1, 201), 1200) == [
        ("Paint", (1400, 2600, 100, 200)),
        ("Render", (1400, 2600, 0, 100)),
    ]
    assert heads((5799, 6001), (1300, 2700), 2100) == [
        ("Paint", (5800, 5900, 1400, 2600)),
        ("Render", (5900, 6000, 1400, 2600)),
    ]
    assert heads((3500, 4500), (3799, 4001), 2100) == [("Paint", (3550, 4450, 3800, 4000))]
    assert heads((4000, 5000), (-1, 201), 2100) == [("Render", (4050, 4950, 0, 200))]


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
@pytest.mark.parametrize("line", ["outside", "center", "inside"])
def test_openings_can_be_placed_by_a_plan_point(path, line):
    points = [[1500, 0], [6000, 3000], [4500, 4000], [0, 1200]]
    windows = [{"kind": "window", "at": p, "width": 800} for p in points]
    n = _ok(_plan(_wall(path, closed=True, line=line, openings=windows)))
    for i, (x, y) in enumerate(points):
        box = _part_box(n, f"/Window {i + 1}/Window frame")
        along = 0 if y in (0, 4000) else 1
        assert sum(box[along]) / 2 == pytest.approx((x, y)[along])
        assert box[along][1] - box[along][0] == pytest.approx(800)


def test_point_on_a_slanted_wall():
    door = {"kind": "door", "at": [2000, 2000], "handle": False}
    n = _ok(_plan(_wall([[0, 0], [4000, 4000]], openings=[door])))
    box = _part_box(n, "/Door frame")
    assert sum(box[0]) / 2 + sum(box[1]) / 2 == pytest.approx(4000)


# -- any shape ---------------------------------------------------------------


def _arc(cx: float, cz: float, r: float, start: float, end: float, n: int = 24) -> list:
    angles = [math.radians(start + (end - start) * k / n) for k in range(n + 1)]
    return [[cx + r * math.cos(a), cz + r * math.sin(a)] for a in angles]


ROUND = _arc(500, 500, 500, 0, 360)[:-1]
ARCHED = [[0, 0], [1200, 0], *_arc(600, 1800, 600, 0, 180)]
SKEW = [[0, 0], [900, 0], [1500, 1400], [200, 1000]]


def _area(outline: list) -> float:
    return Polygon(outline).area


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("cover", [0, 150])
def test_openings_of_any_shape(path, turned, cover):
    round_, arched, skew = (o[::-1] if turned else o for o in (ROUND, ARCHED, SKEW))
    openings = [
        {"kind": "window", "at": [1500, 0], "outline": round_, "sill": 900},
        {"kind": "opening", "at": [3500, 0], "outline": arched},
        {"kind": "opening", "at": [6000, 2000], "outline": skew},
        {"kind": "window", "at": [3000, 4000], "outline": skew, "sill": 500},
    ]
    n = _ok(_plan(_wall(path, closed=True, openings=openings, cover_below=cover)))
    ring = 6200 * 4200 - 5800 * 3800
    cut = _area(ROUND) + _area(ARCHED) + 2 * _area(SKEW)
    assert _volume_mm3(_wall_def(n)["faces"]) == pytest.approx(
        ring * (2700 + cover) - cut * 200, rel=1e-9
    )
    frame = _part_box(n, "/Window 1/Window frame")
    assert frame[0] == pytest.approx((1000, 2000), abs=1e-6)
    assert frame[2] == pytest.approx((900, 1900), abs=1e-6)


def test_outline_is_seen_from_the_front():
    # The slanted shape leans to its right; from the south that is +X, from the north -X
    for y, high_side in ((0, 1), (4000, 0)):
        window = {"kind": "window", "at": [3000, y], "outline": SKEW, "sill": 500}
        n = _ok(_plan(_wall(RECT, closed=True, openings=[window])))
        pts = [p for where, points in _world(n) if "Window frame" in where for p in points]
        top = max(pts, key=lambda p: p[2])
        assert (top[0] > 3000) == bool(high_side)


def test_own_component_in_an_opening():
    own = {"name": "Mine", "shapes": [{"type": "box", "size": [1200, 60, 2400]}]}
    door = {"kind": "door", "at": [2000, 0], "width": 1200, "height": 2400, "component": "Mine"}
    hole = {"kind": "opening", "at": [2000, 4000], "outline": ARCHED, "component": "Mine"}
    n = _ok(
        _plan(_wall(RECT, closed=True, line="outside", openings=[door, hole]), definitions=[own])
    )
    assert _part_box(n, "/Door 1") == [
        pytest.approx((1400, 2600)),
        pytest.approx((0, 60)),
        pytest.approx((0, 2400)),
    ]
    assert _part_box(n, "/Opening 1")[1] == pytest.approx((3940, 4000))
    assert not [d for d in n["definitions_by_name"] if d.startswith("Door ")]


@pytest.mark.parametrize(
    ("opening", "message"),
    [
        ({"kind": "opening", "outline": ROUND}, "needs one straight bottom edge"),
        ({"outline": SKEW, "width": 900}, "not together with 'outline'"),
        ({"outline": [[0, 0], [900, 900], [900, 0], [0, 900]]}, "not a simple shape"),
        ({"outline": [[0, 0], [900, 0]]}, "at least 3 [x, z] points"),
        ({"outline": [[0, 0], [900, 0], [900, 60], [0, 60]]}, "too narrow for a 50 mm frame"),
        ({"outline": SKEW, "panes": 2}, "has one pane"),
        ({"component": "Mine"}, "unknown definition 'Mine'"),
        ({"component": "Box", "panes": 2}, "'component' takes its place"),
        ({"kind": "door", "outline": SKEW}, "unknown key 'outline' for door"),
        ({"kind": "opening", "width": 900, "height": 900, "tag": "Doors"}, "nothing to tag"),
    ],
)
def test_free_opening_mistakes_are_explained(opening: dict, message: str):
    plan = _plan(
        _wall(RECT, closed=True, openings=[{"kind": "window", "at": [3000, 0]} | opening]),
        definitions=[{"name": "Box", "shapes": [{"type": "box", "size": [1, 1, 1]}]}],
        instances=[{"definition": "Box"}],
        tags=["Doors"],
    )
    errors = _errors(plan)
    assert any(message in e for e in errors), errors


def test_parts_and_free_shapes_mix():
    curved = {"type": "extrude", "points": _arc(3000, 0, 2000, 200, 340), "height": 2700}
    plan = _plan(
        _wall(RECT, closed=True),
        definitions=[{"name": "Curved screen", "shapes": [curved]}],
        instances=[{"definition": "Curved screen", "translation": [0, -200, 0]}],
        shapes=[{"type": "sphere", "radius": 300, "center": [8000, 0, 300]}],
    )
    assert len(_ok(plan)["instances"]) == 2


# -- clashes -----------------------------------------------------------------


def _reply(*parts: dict) -> tuple[list[str], list[str]]:
    result = file_build(plan=_plan(*parts), dry_run=True)
    assert result.get("status") == "valid", result
    return result["warnings"], [x for x in result.get("notes", []) if "Default" not in x]


def test_leaves_that_hit_each_other():
    # Two doors in walls at a right angle, both opening into the same corner
    south = _wall([[0, 0], [4000, 0]], name="South", line="right", thickness=100)
    west = _wall([[0, 4000], [0, 100]], name="West", line="right", thickness=100)
    door = {"kind": "door", "open_deg": 45}
    south["openings"] = [{**door, "at": [700, 0], "hinge": "right"}]
    west["openings"] = [{**door, "at": [0, 700], "hinge": "left"}]
    warnings, _ = _reply(south, west)
    assert any('its leaf hits "Door 1"' in w for w in warnings), warnings
    for w in (south, west):
        w["openings"][0]["open_deg"] = 0
    warnings, notes = _reply(south, west)
    assert warnings == []
    assert any("can hit each other when both open" in x for x in notes)


def test_neighbouring_doors_that_open_apart_are_fine():
    a = {"kind": "door", "at": 1000, "hinge": "left", "open_deg": 90}
    b = {"kind": "door", "at": 2000, "hinge": "right", "open_deg": 90}
    assert _reply(_wall([[0, 0], [5000, 0]], openings=[a, b])) == ([], [])


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
def test_leaf_in_a_wall_is_reported_also_in_its_own(path):
    near = {"kind": "door", "at": [700, 0], "open_deg": 170}
    for hinge, clash in (("left", True), ("right", False)):
        door = near | {"hinge": hinge}
        warnings, _ = _reply(_wall(path, closed=True, name="Out", openings=[door]))
        assert any('its open leaf stands in "Out"' in w for w in warnings) == clash, (
            hinge,
            warnings,
        )
    inside = _wall([[2000, 0], [2000, 4000]], name="In", thickness=100)
    door = {"kind": "door", "at": [1400, 0], "hinge": "right", "open_deg": 170}
    warnings, _ = _reply(_wall(path, closed=True, name="Out", openings=[door]), inside)
    assert any('its open leaf stands in "In"' in w for w in warnings), warnings


def test_wall_that_ends_at_a_window_is_reported():
    inside = _wall([[3000, 0], [3000, 4000]], name="In", thickness=100)
    outside = _wall(RECT, closed=True, openings=[{"kind": "window", "at": [3200, 0]}])
    warnings, _ = _reply(outside, inside)
    assert any('"Window 1": "In" runs into it' in w for w in warnings), warnings
    outside["openings"][0]["at"] = [4500, 0]
    assert _reply(outside, inside)[0] == []
    # A low wall under the sill is no clash
    outside["openings"][0]["at"] = [3200, 0]
    assert not any("runs into it" in w for w in _reply(outside, {**inside, "height": 800})[0])


# -- parts inside definitions, files -----------------------------------------


def test_one_storey_definition_can_be_placed_many_times(tmp_path: pathlib.Path):
    plan = {
        "units": "mm",
        "definitions": [
            {
                "name": "Storey",
                "parts": [
                    _wall(RECT, closed=True, name="Outside", openings=OPENINGS),
                    _wall([[3000, 0], [3000, 4000]], name="Inside", thickness=100),
                ],
            }
        ],
        "instances": [
            {
                "definition": "Storey",
                "array": {"type": "linear", "count": 3, "step": [0, 0, 3000]},
            }
        ],
    }
    out = tmp_path / "tower.skp"
    result = file_build(plan=plan, out_path=str(out))
    assert result.get("status") == "built", result
    assert result["counts"]["parts"]["wall"] == 2
    solids = file_quantities(str(out), include_hidden=False, limit=None)["solid_volumes"]
    assert len([v for v in solids if v["definition_name"] == "Outside body"]) == 3


@pytest.mark.parametrize("fmt", ["vff", "classic"])
def test_saved_file_has_the_part_sizes(tmp_path: pathlib.Path, fmt: str):
    out = tmp_path / "wall.skp"
    wall = _wall(RECT, closed=True, name="Outside", openings=OPENINGS)
    wall["attributes"] = {"bim": {"fire": "REI 60"}}
    result = file_build(plan=_plan(wall, format=fmt), out_path=str(out))
    assert result.get("status") == "built", result
    model = openskp.SkpFile.open(out).parse()
    defs = {d.name: d for d in model.definitions.values()}
    data = defs["Outside body"].attribute_dictionaries
    assert data["saie_part"]["type"] == "wall"
    assert float(data["saie_part"]["thickness_mm"]) == pytest.approx(200)
    assert float(data["saie_part"]["path_length_mm"]) == pytest.approx(20000)
    assert data["bim"]["fire"] == "REI 60"
    door = defs["Door 900x2100"].attribute_dictionaries["saie_part"]
    assert (door["type"], door["hinge"], door["swing"]) == ("door", "left", "in")


# -- rounded corners, openings around corners, loose windows and doors --------


def _rounded(radii: list[float]) -> Polygon:
    """RECT with an arc of 10 degree steps at each corner."""
    pts = []
    for i, (x, y) in enumerate(RECT):
        r = radii[i]
        cx, cy = x + (r if x == 0 else -r), y + (r if y == 0 else -r)
        for k in range(10 if r else 1):
            t = math.radians(180 + 90 * i + 10 * k)
            pts.append((cx + r * math.cos(t), cy + r * math.sin(t)))
    return Polygon(pts)


def _band_area(outline: Polygon, out: float, inn: float) -> Polygon:
    """The wall in plan: from ``out`` outside the outline to ``inn`` inside it."""
    return outline.buffer(out, join_style="mitre").difference(
        outline.buffer(-inn, join_style="mitre")
    )


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
@pytest.mark.parametrize(("line", "outer"), [("outside", 0), ("center", 100), ("inside", 200)])
def test_rounded_corners(path, line, outer):
    wall = _wall(path, closed=True, line=line, corner_radius=1000)
    faces = _wall_def(_ok(_plan(wall)))["faces"]
    ring = _band_area(_rounded([1000] * 4), outer, 200 - outer)
    assert _volume_mm3(faces) == pytest.approx(ring.area * 2700)
    assert sum(bool(f.get("smooth_edges")) for f in faces) == 4 * 9 * 2


def test_a_radius_for_each_corner_and_a_sharp_inner_side():
    wall = _wall(RECT, closed=True, line="outside", corner_radius=[150, 0, 0, 0])
    faces = _wall_def(_ok(_plan(wall)))["faces"]
    ring = _rounded([150, 0, 0, 0]).area - 5600 * 3600
    assert _volume_mm3(faces) == pytest.approx(ring * 2700)


@pytest.mark.parametrize("radius", [0, 800])
def test_openings_keep_their_place_when_corners_are_rounded(radius):
    openings = [
        {"kind": "window", "segment": 2, "at": 1200, "width": 900},
        {"kind": "window", "at": [3000, 4000], "width": 1000},
    ]
    n = _ok(_plan(_wall(RECT, closed=True, corner_radius=radius, openings=openings)))
    assert _part_box(n, "Window 1")[1] == pytest.approx((1200, 2100), abs=0.01)
    assert _part_box(n, "Window 2")[0] == pytest.approx((2500, 3500), abs=0.01)


@pytest.mark.parametrize("mirror", [False, True], ids=["ccw", "cw"])
@pytest.mark.parametrize("radius", [0, 600])
def test_opening_around_a_corner(mirror, radius):
    ends = [[5000, 0], [6000, 1500]]
    band = {"kind": "opening", "height": 1500, "sill": 600}
    band |= {"at": ends[mirror], "to": ends[not mirror]}
    wall = _wall(RECT[::-1] if mirror else RECT, closed=True, line="outside", corner_radius=radius)
    full = _volume_mm3(_wall_def(_ok(_plan(wall)))["faces"])
    left = _volume_mm3(_wall_def(_ok(_plan(wall | {"openings": [band]})))["faces"])
    ring = _band_area(_rounded([radius] * 4), 0, 200)
    cut = ring.intersection(Polygon([(5000, 0), (6000, 0), (6000, 1500), (5000, 1500)]))
    assert full - left == pytest.approx(cut.area * 1500)


def test_opening_around_the_corner_at_the_first_point():
    band = {"kind": "opening", "at": [0, 1000], "to": [900, 0], "height": 1000, "sill": 500}
    wall = _wall(RECT, closed=True, line="outside")
    full = _volume_mm3(_wall_def(_ok(_plan(wall)))["faces"])
    left = _volume_mm3(_wall_def(_ok(_plan(wall | {"openings": [band]})))["faces"])
    assert full - left == pytest.approx((1000 + 900 - 200) * 200 * 1000)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"corner_radius": 2500}, "corner_radius: too large for segment"),
        ({"corner_radius": [100, 0]}, "or a list of 4, one for each point"),
        ({"corner_radius": -1}, "corner_radius"),
        ({"openings": [{"to": [5500, 0]}]}, "'to' has to lie past a corner after 'at'"),
        ({"openings": [{"to": [6000, 2000], "sill": 0}]}, "needs wall below and above it"),
        ({"openings": [{"to": [6000, 2000], "height": 2100}]}, "needs wall below and above it"),
        ({"openings": [{"to": [6000, 2000], "width": 900}]}, "width"),
        ({"openings": [{"to": [6000, 2900]}, {}]}, "overlaps"),
    ],
)
def test_corner_mistakes_are_explained(extra: dict, message: str):
    band = {"kind": "opening", "at": [5000, 0], "to": [6000, 1500], "height": 900, "sill": 600}
    if "openings" in extra:
        extra = {"openings": [band | o for o in extra["openings"]]}
    errors = _errors(_plan(_wall(RECT, closed=True, line="outside") | extra))
    assert any(message in e for e in errors), errors


def test_window_beside_a_corner_opening_needs_wall_between():
    band = {"kind": "opening", "at": [5000, 0], "to": [6000, 1500], "height": 900, "sill": 900}
    window = {"kind": "window", "segment": 1, "at": 4000, "width": 1200}
    wall = _wall(RECT, closed=True, line="outside", openings=[band, window])
    assert any("overlaps the opening around a corner" in e for e in _errors(_plan(wall)))
    wall["openings"][1]["at"] = 3700
    _ok(_plan(wall))


@pytest.mark.parametrize("path", [RECT, RECT[::-1]], ids=["ccw", "cw"])
@pytest.mark.parametrize("kind", ["door", "window"])
def test_setback_from_the_front(path, kind):
    number = 1 if path is RECT else 3
    opening = {"kind": kind, "segment": number, "at": 2000, "setback": 30, "handle": False}
    n = _ok(_plan(_wall(path, closed=True, line="outside", openings=[opening])))
    assert _part_box(n, f"{kind.capitalize()} 1")[1][0] == pytest.approx(30, abs=0.01)
    bad = _wall(path, closed=True, line="outside", openings=[opening | {"setback": 180}])
    assert any("setback: the frame can stand at most" in e for e in _errors(_plan(bad)))


@pytest.mark.parametrize(("kind", "inner"), [("window", "glass"), ("door", "Leaf")])
def test_frame_width(kind, inner):
    openings = [{"kind": kind, "at": 1000, "width": 900, "height": 2100, "sill": 0}]
    openings.append(openings[0] | {"at": 3000, "frame_width": 25})
    openings = [o | {"handle": False} for o in openings]
    n = _ok(_plan(_wall([[0, 0], [5000, 0]], openings=openings)))
    boxes = []
    for i in (1, 2):
        pts = [p for w, ps in _world(n) if f"{kind.capitalize()} {i}" in w for p in ps]
        assert _box(pts)[0][1] - _box(pts)[0][0] == pytest.approx(900, abs=0.01)
        pts = [p for w, ps in _world(n) if f"{kind.capitalize()} {i}/" in w and inner in w for p in ps]
        boxes.append(_box(pts)[0][1] - _box(pts)[0][0])
    assert boxes[1] - boxes[0] == pytest.approx(50, abs=0.01)
    bad = _wall([[0, 0], [5000, 0]], openings=[openings[1] | {"frame_width": 0}])
    assert any("frame_width" in e for e in _errors(_plan(bad)))


@pytest.mark.parametrize(("front", "y"), [("right", (0, 60)), ("left", (-60, 0))])
@pytest.mark.parametrize("kind", ["window", "door"])
def test_window_and_door_without_a_wall(front, y, kind):
    part = {"type": kind, "from": [1000, 0], "to": [1900, 0], "height": 2100, "base": 300}
    n = _ok(_plan(part | {"depth": 60, "front": front, "handle": False}))
    box = _part_box(n, f"{kind.capitalize()} 1")
    assert box[0] == pytest.approx((1000, 1900), abs=0.01)
    assert box[1] == pytest.approx(y, abs=0.01)
    assert box[2] == pytest.approx((300, 2400), abs=0.01)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"to": [0, 0]}, "'from' and 'to' are the same point"),
        ({"height": None}, "height"),
        ({"width": 900}, "unknown key 'width' for window"),
        ({"front": "inside"}, "front"),
        ({"panes": 0}, "panes"),
    ],
)
def test_loose_window_mistakes_are_explained(change: dict, message: str):
    part = {"type": "window", "from": [0, 0], "to": [2000, 0], "height": 1200}
    assert any(message in e for e in _errors(_plan(part | change)))


def test_lining_along_another_wall_keeps_its_length():
    lining = {"type": "wall", "name": "Lining", "thickness": 20, "height": 2700, "line": "right"}
    lining["path"] = [[5800, 200], [5800, 3800]]
    n = _ok(_plan(_wall(RECT, closed=True, line="outside"), lining))
    assert _part_box(n, "Lining")[1] == pytest.approx((200, 3800), abs=0.01)


# -- mistakes ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"type": "walls"}, "parts[0].type: expected one of 'door', 'floor', 'railing', 'roof'"),
        ({"path": [[0, 0]]}, "at least 2 [x, y] points"),
        ({"path": [[0, 0], [0, 0]]}, "points 0 and 1 are the same"),
        ({"path": [[0, 0], [5000, 0], [100, 100]]}, "the corner at point 1 is"),
        ({"path": [[0, 0], [5000, 0], [5000, 50], [9000, 50]]}, "segment 2 is too short"),
        ({"path": [[0, 0], [5000, 0], [5000, 3000], [2000, 3000], [2000, -3000]]}, "crosses"),
        ({"path": [*RECT, [0, 0]], "closed": True}, "do not repeat the first point"),
        ({"thickness": 0}, "thickness"),
        ({"height": None}, "height"),
        ({"line": "outside"}, "'center', 'left', 'right'"),
        ({"closed": True, "path": RECT, "front": "left"}, "only for an open wall"),
        ({"material": "Brik"}, "unknown material 'Brik'"),
        ({"tag": "Shell"}, "unknown tag 'Shell'"),
        ({"widht": 3}, "unknown key 'widht' for wall"),
        ({"opening": []}, "did you mean 'openings'?"),
        ({"attributes": 3}, "attributes: expected an object"),
    ],
)
def test_wall_mistakes_are_explained(change: dict, message: str):
    errors = _errors(_plan(_wall([[0, 0], [5000, 0]]) | change))
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize(
    ("opening", "message"),
    [
        ({"kind": "gate"}, "kind: expected one of 'door', 'window', 'opening'"),
        ({"segment": 5}, "expected a number from 1 to 4"),
        ({"at": None}, "'center', or a point [x, y]"),
        ({"at": [3000, 700]}, "the point is 600 mm away from segment 1"),
        ({"at": [3000, 1000], "segment": None}, "is 900 mm away from the wall"),
        ({"at": [3000]}, ".at"),
        ({"segment": None}, "or 'at' as a point [x, y]"),
        ({"at": 50}, "'at' can be 110 mm to 4990 mm"),
        ({"at": 5500}, "'at' can be 110 mm to 4990 mm"),
        ({"width": 7000}, "the widest that fits is 5780 mm"),
        ({"height": 2700}, "its top is at 2700 mm (sill + height), but the wall is 2700 mm high"),
        ({"at": 2700}, 'overlaps "Window 1" (openings[0])'),
        ({"at": 1295}, "less than 10 mm of wall"),
        ({"open_deg": 200}, "expected 0 (closed) to 170"),
        ({"width": 300}, "is too small for a door"),
        ({"width": 1600, "hinge": "left"}, "hinges on both sides"),
        ({"glass_material": "Glass"}, "only for a door with"),
        ({"material": "Oak"}, "unknown material 'Oak'"),
        ({"sill": 5}, "use 0 or at least 10 mm"),
        ({"pane": 2}, "unknown key 'pane' for door"),
    ],
)
def test_opening_mistakes_are_explained(opening: dict, message: str):
    window = {"kind": "window", "segment": 1, "at": 2200}
    door = {"kind": "door", "segment": 1, "at": 1000} | opening
    errors = _errors(_plan(_wall(RECT, closed=True, name="Out", openings=[window, door])))
    assert any(message in e for e in errors), errors
    assert all(e.startswith('parts[0] "Out".openings[1]') for e in errors), errors


def test_all_mistakes_are_reported_at_once():
    bad = _wall(
        [[0, 0], [5000, 0]],
        openings=[{"kind": "door", "at": 4500}, {"kind": "window", "at": 1000, "panes": 0}],
    )
    errors = _errors(_plan(bad, _wall([[0, 0], [0, 0]])))
    assert len(errors) == 3, errors


def test_expanding_does_not_change_the_plan():
    plan = _plan(_wall(RECT, closed=True, openings=OPENINGS))
    before = copy.deepcopy(plan)
    _ok(plan)
    assert plan == before


def test_name_clashes_with_own_definitions_are_avoided():
    plan = _plan(
        _wall([[0, 0], [5000, 0]], name="Post", openings=[{"kind": "door", "at": 500}]),
        definitions=[{"name": "Post", "shapes": [{"type": "box", "size": [1, 1, 1]}]}],
        instances=[{"definition": "Post"}],
    )
    assert "Post (2)" in _ok(plan)["definitions_by_name"]


def test_plan_schema_matches_the_part_keys():
    schema = json.loads((REPO_ROOT / "docs/file_build_plan.schema.json").read_text("utf-8"))
    defs = schema["$defs"]
    assert set(defs["wall"]["properties"]) == plan_parts.WALL_KEYS
    assert set(defs["opening"]["properties"]) == set().union(*plan_parts.OPENING_KEYS.values())
    for kind, keys in plan_parts.LOOSE_KEYS.items():
        assert set(defs[kind]["properties"]) == keys
    assert set(defs["opening"]["properties"]["kind"]["enum"]) == set(plan_parts.OPENING_KINDS)
    assert set(defs["floor"]["properties"]) == plan_parts.FLOOR_KEYS
    assert set(defs["roof"]["properties"]) == set().union(*plan_parts.ROOF_KEYS.values())
    assert set(defs["roof"]["properties"]["form"]["enum"]) == set(plan_parts.ROOF_FORMS)
    assert set(defs["stair"]["properties"]) == set().union(*stair_parts.STAIR_KEYS.values())
    assert set(defs["stair"]["properties"]["form"]["enum"]) == set(stair_parts.STAIR_FORMS)
    assert set(defs["stair"]["properties"]["spiral"]["properties"]) == stair_parts.SPIRAL_KEYS
    assert set(defs["stairRailing"]["properties"]) == stair_parts.STAIR_RAILING_KEYS
    assert set(defs["railing"]["properties"]) == stair_parts.RAILING_KEYS
    assert set(defs["railing"]["properties"]["infill"]["enum"]) == set(stair_parts.INFILLS)
    assert set(defs["turn"]["properties"]) == stair_parts.TURN_KEYS
    assert set(defs["turn"]["properties"]["to"]["oneOf"][0]["enum"]) == set(stair_parts.TURN_WORDS)
    assert len(defs["part"]["oneOf"]) == len(plan_parts.PART_TYPES)
    assert "parts" in schema["properties"] and "parts" in defs["definition"]["properties"]


def test_footprint_of_a_closed_wall_is_a_ring():
    expander = plan_parts._PartExpander(1 / MM, "mm", set(), set(), set(), [])
    wall = expander.read_wall(_wall(RECT, closed=True), "parts[0]", 0)
    assert wall is not None
    assert wall.footprint().area == pytest.approx(
        Polygon([(-100, -100), (6100, -100), (6100, 4100), (-100, 4100)]).area - 5800 * 3800
    )
