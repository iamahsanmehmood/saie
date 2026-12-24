"""Tests for stairs and railings."""

from __future__ import annotations

import itertools
import math

import pytest
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from su_mcp_bridge.core.file_mode import file_build, validate_build_plan
from su_mcp_bridge.core.stair_layout import LEFT, RIGHT, Turn, flights_and_turns

MM = 25.4
RISE = 2880  # 16 steps of 180
STEEL = [{"name": "Steel", "color": "#333333"}, {"name": "Oak", "color": "#C49A6C"}]
TURNS = {
    "straight": [],
    "left": [{"after": 8, "to": "left"}],
    "right": [{"after": 8, "to": "right"}],
    "back": [{"after": 8, "to": "back-left"}],
    "back, no gap": [{"after": 8, "to": "back-right", "gap": 0}],
    "long": [{"after": 4, "to": "straight", "length": 1500}],
    "short": [{"after": 4, "to": "straight", "length": 100}],
    "angles": [{"after": 4, "to": 45}, {"after": 9, "to": -120}],
    "winders": [{"after": 6, "to": "left", "winders": 3}],
    "even winders": [{"after": 6, "to": "right", "winders": 4}],
    "back winders": [{"after": 5, "to": "back-right", "winders": 6}],
    "first and last": [{"after": 1, "to": "left"}, {"after": 15, "to": "right"}],
    "all at once": [{"after": 1, "to": "left", "winders": 14}],
}


def _stair(**extra) -> dict:
    stair = {"type": "stair", "name": "S", "start": [0, 0], "direction": [1, 0], "rise": RISE}
    return {k: v for k, v in (stair | extra).items() if v is not None}


def _plan(*parts: dict, **extra) -> dict:
    return {"units": "mm", "parts": list(parts), "materials": STEEL, **extra}


def _ok(*parts: dict, **extra) -> dict:
    plan = _plan(*parts, **extra)
    normalized, errors = validate_build_plan(plan)
    assert not errors, errors
    check = file_build(plan=plan, dry_run=True)["geometry_check"]
    assert check["non_solid_count"] == 0, check
    assert check["doubled_face_count"] == 0
    for name, volume, _ in _solids(normalized):
        assert volume > 0, name
    return normalized


def _errors(*parts: dict) -> list[str]:
    normalized, errors = validate_build_plan(_plan(*parts))
    assert normalized is None
    return errors


def _reply(*parts: dict, **extra) -> dict:
    result = file_build(plan=_plan(*parts, **extra), dry_run=True)
    assert result.get("status") == "valid", result
    return result


def _solids(n: dict) -> list[tuple[str, float, list[tuple[float, float, float]]]]:
    """Name, volume (mm3) and corners (mm, in the model) of every placed solid."""
    out = []

    def visit(instances: list, move) -> None:
        for inst in instances:
            m = inst.get("matrix3x3") or (1, 0, 0, 0, 1, 0, 0, 0, 1)
            t = inst["translation"]

            def at(p, m=m, t=t, move=move):
                q = [sum(m[3 * i + j] * p[j] for j in range(3)) + t[i] for i in range(3)]
                return move(q)

            d = n["definitions_by_name"][inst["definition"]]
            if d["faces"]:
                volume = 0.0
                corners = []
                x = d["faces"][0]["points"][0]
                for ring in (r for f in d["faces"] for r in (f["points"], *f["holes"])):
                    pts = [tuple(a - b for a, b in zip(p, x, strict=True)) for p in ring]
                    for i in range(1, len(pts) - 1):
                        a, b, c = pts[0], pts[i], pts[i + 1]
                        volume += (
                            a[0] * (b[1] * c[2] - b[2] * c[1])
                            + a[1] * (b[2] * c[0] - b[0] * c[2])
                            + a[2] * (b[0] * c[1] - b[1] * c[0])
                        )
                    corners += [tuple(v * MM for v in at(p)) for p in ring]
                out.append((inst.get("name") or inst["definition"], volume / 6 * MM**3, corners))
            visit(d["instances"], at)

    visit(n["instances"], lambda p: p)
    return out


def _named(n: dict, word: str) -> list[tuple[str, float, list]]:
    return [s for s in _solids(n) if word in s[0]]


def _box(corners: list) -> tuple:
    return tuple((min(c), max(c)) for c in zip(*corners, strict=True))


# -- shape and size -----------------------------------------------------------


def test_straight_stair_is_one_flight_of_the_right_volume():
    n = _ok(_stair(width=1000, going=270, thickness=150))
    ((_, volume, corners),) = _solids(n)
    x, y, z = _box(corners)
    assert x == pytest.approx((0, 15 * 270)) and y == pytest.approx((-500, 500))
    assert z == pytest.approx((0, 15 * 180), abs=1e-6)
    waist = 150 * math.hypot(1, 180 / 270)
    cut = waist * 270 / 180  # where the underside meets the floor
    side = 15 * 270 * 180 / 2 + 15 * 270 * waist - cut * waist / 2
    assert volume == pytest.approx(side * 1000, rel=1e-9)


def test_solid_stair_fills_down_to_the_floor():
    ((_, volume, _),) = _solids(_ok(_stair(form="solid")))
    assert volume == pytest.approx(sum(180 * k for k in range(1, 16)) * 270 * 1000)


@pytest.mark.parametrize("form", ["slab", "solid", "open"])
@pytest.mark.parametrize("turns", TURNS)
def test_every_layout_is_closed_and_ends_one_step_below_the_floor(turns: str, form: str):
    extra = {"risers": True} if form == "open" else {}
    n = _ok(_stair(turns=TURNS[turns], form=form, railing=True, direction=[3, 1], **extra))
    steps = [s for s in _solids(n) if not any(w in s[0] for w in ("Post", "rail", "Bal", "Str"))]
    assert max(_box(c)[2][1] for _, _, c in steps) == pytest.approx(RISE - 180)
    assert min(_box(c)[2][0] for _, _, c in steps) == pytest.approx(0, abs=1e-6)


@pytest.mark.parametrize("turns", TURNS)
def test_pieces_lie_side_by_side_and_climb_one_by_one(turns: str):
    words = {"left": 90, "right": -90, "straight": 0, "back-left": 90, "back-right": -90}
    given = [
        Turn(
            t["after"],
            words.get(t["to"], t["to"]),
            t.get("winders", 1),
            t.get("length", 1000),
            t.get("gap", 100) if str(t["to"]).startswith("back") else None,
        )
        for t in TURNS[turns]
    ]
    lay = flights_and_turns((1.0, 0.0), 1000, 270, 180, 16, given, 50, 0.01)
    assert [p.level for p in lay.pieces] == list(range(1, 16))
    areas = [Polygon(p.outline) for p in lay.pieces]
    assert all(a.is_valid for a in areas)
    # The stairs that turn twice cross nowhere
    assert unary_union(areas).area == pytest.approx(sum(a.area for a in areas), rel=1e-6)
    for a, b in itertools.pairwise(areas):
        assert a.buffer(0.01).intersection(b.buffer(0.01)).length > 200
    # You step onto every piece over its first edge
    for before, piece in zip(areas, lay.pieces[1:], strict=False):
        a, b = piece.outline[:2]
        middle = Point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        assert before.distance(middle) < 0.01
    assert areas[-1].distance(Point(lay.end)) < 0.01
    for side in (LEFT, RIGHT):
        line = lay.rails[side]
        for a, b in itertools.pairwise(line):
            # It climbs all the way; only at a post on an inner corner it steps back a little
            back = 50 * 180 / 270 if math.dist(a[:2], b[:2]) < 0.01 else 0
            assert b[2] >= a[2] - back - 1e-6, line
        shape = unary_union(areas).buffer(0.1)
        assert all(shape.covers(Point(p[:2])) for p in line)
        for a, b in itertools.pairwise(line):
            assert math.dist(a[:2], b[:2]) > 1 or abs(b[2] - a[2]) > 1


@pytest.mark.parametrize("form", ["slab", "solid"])
@pytest.mark.parametrize("turns", ["left", "back", "winders", "angles", "long"])
def test_solids_of_a_stair_do_not_overlap(turns: str, form: str):
    """Sampled: no point lies in two of its solids."""
    n = _ok(_stair(turns=TURNS[turns], form=form))
    faces = []
    for inst in n["definitions_by_name"][n["instances"][0]["definition"]]["instances"]:
        d = n["definitions_by_name"][inst["definition"]]
        m = inst.get("matrix3x3") or (1, 0, 0, 0, 1, 0, 0, 0, 1)
        t = inst["translation"]
        faces.append(
            [
                [
                    [sum(m[3 * i + j] * p[j] for j in range(3)) + t[i] for i in range(3)]
                    for p in f["points"]
                ]
                for f in d["faces"]
            ]
        )

    def spans(solid: list, x: float, y: float) -> list[tuple[float, float]]:
        heights = []
        for ring in solid:
            flat = Polygon([p[:2] for p in ring])
            if flat.area < 1e-6 or not flat.contains(Point(x, y)):
                continue
            nx = ny = nz = 0.0
            for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
                nx += (a[1] - b[1]) * (a[2] + b[2])
                ny += (a[2] - b[2]) * (a[0] + b[0])
                nz += (a[0] - b[0]) * (a[1] + b[1])
            p = ring[0]
            heights.append(p[2] - (nx * (x - p[0]) + ny * (y - p[1])) / nz)
        heights.sort()
        assert len(heights) % 2 == 0
        return list(zip(heights[::2], heights[1::2], strict=True))

    xs = [p[0] for s in faces for r in s for p in r]
    ys = [p[1] for s in faces for r in s for p in r]
    hits = 0
    for i, j in itertools.product(range(25), range(25)):
        x = min(xs) + (max(xs) - min(xs)) * (i + 0.413) / 25
        y = min(ys) + (max(ys) - min(ys)) * (j + 0.587) / 25
        found = sorted(s for solid in faces for s in spans(solid, x, y))
        hits += len(found)
        for a, b in itertools.pairwise(found):
            assert a[1] <= b[0] + 1e-6
    assert hits > 100


def test_direction_does_not_change_the_size():
    parts = {"turns": TURNS["winders"], "railing": True}
    a = sum(v for _, v, _ in _solids(_ok(_stair(**parts))))
    b = sum(v for _, v, _ in _solids(_ok(_stair(**parts, direction=[-0.3, 0.7]))))
    assert a == pytest.approx(b, rel=1e-9)


def test_inches_give_the_same_stair():
    a = sum(v for _, v, _ in _solids(_ok(_stair(width=1016, going=254, railing=True))))
    stair = _stair(width=40, going=10, rise=RISE / MM, railing=True)
    b = sum(v for _, v, _ in _solids(_ok(stair, units="in")))
    assert a == pytest.approx(b, rel=1e-6)


@pytest.mark.parametrize("line", ["center", "left", "right"])
def test_start_and_end_place_the_same_stair(line: str):
    turns = TURNS["left"]
    n = _ok(_stair(start=[500, 700], line=line, turns=turns))
    x, y, _ = _box([p for s in _solids(n) for p in s[2]])
    left = {"center": 500, "left": 0, "right": 1000}[line]
    assert y[0] == pytest.approx(700 - 1000 + left)
    # 7 goings, then the middle of the second flight; 7 goings up from the landing
    corner = (500 + 7 * 270 + 500, 700 - 500 + left + 500 + 7 * 270)
    side = {"center": 0, "left": -500, "right": 500}[line]
    m = _ok(_stair(start=None, end=[corner[0] + side, corner[1]], line=line, turns=turns))
    x2, y2, _ = _box([p for s in _solids(m) for p in s[2]])
    assert x2 == pytest.approx(x) and y2 == pytest.approx(y)


def test_steps_follow_from_the_height():
    for rise, steps in ((2880, 16), (2881, 17), (2700, 15), (190, 2)):
        assert f" {steps} steps of" in " ".join(_reply(_stair(rise=rise))["notes"])


def test_open_stair_has_boards_stringers_and_risers():
    n = _ok(_stair(form="open", risers=True))
    assert len(_named(n, "Tread")) == 15 and len(_named(n, "Riser")) == 15
    assert len(_named(n, "Stringer")) == 2
    assert not _named(_ok(_stair(form="open", stringers=False)), "Stringer")
    tread = _box(_named(n, "Tread 3")[0][2])
    assert tread[0] == pytest.approx((2 * 270 - 20, 3 * 270))
    assert tread[2] == pytest.approx((3 * 180 - 40, 3 * 180))


def test_materials_reach_treads_and_risers():
    n = _ok(_stair(material="Steel", tread_material="Oak", turns=TURNS["winders"]))
    for d in n["definitions_by_name"].values():
        for f in d["faces"]:
            level = len({round(p[2], 6) for p in f["points"]}) == 1
            up = level and f["points"][0][2] == max(p[2] for g in d["faces"] for p in g["points"])
            if up:
                assert f["material"] == "Oak"


# -- spiral and free stairs ----------------------------------------------------


@pytest.mark.parametrize("turn", [330, -400])
@pytest.mark.parametrize("inner", [0, 50, 600])
def test_spiral(turn: float, inner: float):
    spiral = {"center": [2000, 1000], "radius": 1200, "inner_radius": inner, "turn_deg": turn}
    stair = {"type": "stair", "name": "S", "rise": RISE, "spiral": spiral, "railing": True}
    n = _ok(stair)
    assert len(_named(n, "S step")) == 15
    assert len(_named(n, "S pole")) == (inner == 50)
    x, y, _ = _box([p for s in _named(n, "S step") for p in s[2]])
    assert 3190 < x[1] <= 3200.001 and y[1] <= 2200.001
    names = [i["name"] for i in n["definitions_by_name"]["S"]["instances"]]
    outer = "right" if turn > 0 else "left"
    assert f"S railing {outer}" in names
    assert len(names) == (3 if inner == 600 else 2)


def test_free_outlines_make_any_stair():
    fan = [
        [[0, 250 * i], [2400 - 120 * i, 250 * i], [2300 - 120 * i, 250 * i + 250]]
        + [[0, 250 * i + 250]]
        for i in range(9)
    ]
    n = _ok({"type": "stair", "name": "S", "rise": 1700, "step_outlines": fan, "form": "solid"})
    tops = sorted(round(_box(s[2])[2][1], 3) for s in _solids(n))
    assert tops == [170 * k for k in range(1, 10)]
    level = {"type": "stair", "name": "S", "rise": 1620, "steps": 9, "step_outlines": fan}
    assert max(_box(s[2])[2][1] for s in _solids(_ok(level))) == pytest.approx(1620)


# -- floors, walls and warnings ------------------------------------------------

WALL = {"type": "wall", "name": "W", "path": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]]}
WALL |= {"closed": True, "line": "outside", "thickness": 300, "height": 2680}
UPPER = {"type": "floor", "name": "Upper", "outline": "W", "top": RISE, "thickness": 200}
UP = {"rise": None, "up_to": "Upper"}


@pytest.mark.parametrize("y, holes", [(2000, 1), (300, 0)])
def test_floor_opens_above_a_named_stair(y: float, holes: int):
    """In the middle a hole; against the wall a notch in the edge."""
    stair = _stair(start=[1000, y], line="right", **UP)
    n = _ok(WALL, UPPER | {"holes": ["S"]}, stair)
    slab = n["definitions_by_name"]["Upper"]
    top = [f for f in slab["faces"] if len({round(p[2], 6) for p in f["points"]}) == 1]
    assert [len(f["holes"]) for f in top] == [holes, holes]
    reply = _reply(WALL, UPPER | {"holes": ["S"]}, stair)
    assert reply["warnings"] == []


def test_missing_opening_is_reported_with_the_fix():
    (warning,) = _reply(WALL, UPPER, _stair(start=[1000, 3000], **UP))["warnings"]
    assert "goes through" in warning and '"holes": ["S"]' in warning


def test_stair_that_ends_beside_the_floor():
    small = UPPER | {"outline": [[0, 0], [8000, 0], [8000, 1000], [0, 1000]]}
    (warning,) = _reply(small, _stair(start=[1000, 3000], **UP))["warnings"]
    assert "no floor to step onto" in warning


def test_stair_in_a_wall_and_in_front_of_a_door():
    door = WALL | {"openings": [{"kind": "door", "at": [4000, 0]}]}
    (warning,) = _reply(door, _stair(start=[2500, 800]))["warnings"]
    assert "stand in front" in warning
    (warning,) = _reply(WALL, _stair(start=[1000, 700]))["warnings"]
    assert 'runs into "W"' in warning


def test_low_head_room_under_its_own_steps_and_a_roof():
    round_and_round = [{"after": a, "to": "left"} for a in (3, 6, 9, 12)]
    (warning,) = _reply(_stair(turns=round_and_round))["warnings"]
    assert "its own steps" in warning
    outline = [[0, -1000], [8000, -1000], [8000, 1000], [0, 1000]]
    roof = {"type": "roof", "name": "R", "form": "flat", "outline": outline, "base": 3000}
    (warning,) = _reply(roof, _stair(start=[500, 0]))["warnings"]
    assert '"R"' in warning


def test_hole_that_cuts_the_floor_in_two_is_refused():
    across = _stair(start=[300, 3000], going=7400 / 15, up_to="Upper", rise=None)
    (error,) = _errors(WALL, UPPER | {"holes": ["S"]}, across | {"width": 1000})
    assert "into pieces" in error
    (error,) = _errors(WALL, UPPER | {"holes": ["T"]}, across)
    assert "no stair named 'T'" in error


# -- railings -------------------------------------------------------------------


def test_level_railing_measures():
    n = _ok({"type": "railing", "name": "R", "path": [[0, 0], [3000, 0]], "base": 500})
    rail = _box(_named(n, "Handrail")[0][2])
    assert rail[0] == pytest.approx((-20, 3020)) and rail[1] == pytest.approx((-25, 25))
    assert rail[2] == pytest.approx((1460, 1500))
    posts = sorted(_box(s[2])[0] for s in _named(n, "Post"))
    assert [sum(p) / 2 for p in posts] == pytest.approx([0, 1000, 2000, 3000], abs=1e-6)
    solid = sorted(posts + [_box(s[2])[0] for s in _named(n, "Baluster")])
    gaps = [b[0] - a[1] for a, b in itertools.pairwise(solid)]
    assert max(gaps) <= 100 + 1e-6 and min(gaps) > 60


@pytest.mark.parametrize("infill", ["bars", "rails", "glass", "none"])
def test_pieces_of_a_sloping_railing_meet_the_handrail(infill: str):
    path = [[0, 0, 0], [2000, 0, 1000], [3000, 0, 1000], [3000, 2000, 1000]]
    n = _ok({"type": "railing", "path": path, "infill": infill})
    lines = [((0, 0), 0.5, 2000), ((2000, 1000), 0.0, 1025)]
    for word in ("Post", "Baluster", "Glass"):
        for _, _, corners in _named(n, word):
            x = _box(corners)[0]
            if _box(corners)[1][1] > 26 or not (x[1] < 1970 or x[0] > 2030):
                continue
            (x0, z0), slope, _ = lines[x[0] > 2000]
            tops = [z - (z0 + (px - x0) * slope) for px, _, z in corners]
            assert max(tops) == pytest.approx(960, abs=0.01), word


def test_closed_railing_has_a_post_at_every_corner_once():
    square = [[0, 0], [1000, 0], [1000, 1000], [0, 1000]]
    n = _ok({"type": "railing", "path": square, "closed": True, "infill": "none"})
    assert len(_named(n, "Post")) == 4 and len(_named(n, "Handrail")) == 4
    ring = [
        [1000 * math.cos(a / 18 * math.pi), 1000 * math.sin(a / 18 * math.pi)] for a in range(36)
    ]
    n = _ok({"type": "railing", "path": ring, "closed": True, "infill": "glass"})
    assert len(_named(n, "Post")) == 6


def test_stair_posts_stand_on_the_steps():
    n = _ok(_stair(railing={"infill": "none"}))
    for _, _, corners in _named(n, "Post"):
        x, _, z = _box(corners)
        step = math.floor(sum(x) / 2 / 270)
        assert z[0] == pytest.approx(180 * (step + 1), abs=1e-6)
        assert x[0] >= 270 * step and x[1] <= 270 * (step + 1)


def test_own_post_and_no_handrail():
    newel = {"name": "Newel", "shapes": [{"type": "cylinder", "radius": 45, "height": 1100}]}
    rail = {"type": "railing", "path": [[0, 0], [2000, 0]], "post_component": "Newel"}
    n = _ok(rail | {"handrail": False, "infill": "none"}, definitions=[newel])
    assert [s[0] for s in _solids(n)] == ["Post"] * 3
    assert {i["definition"] for i in n["definitions_by_name"]["Railing 1"]["instances"]} == {
        "Newel"
    }
    wall_rail = {"type": "railing", "path": [[0, 0], [2000, 0]], "posts": False, "infill": "none"}
    assert [s[0] for s in _solids(_ok(wall_rail))] == ["Handrail"]


def test_equal_pieces_share_one_component():
    n = _ok({"type": "railing", "path": [[0, 0], [6000, 0], [6000, 6000]]})
    assert len(_named(n, "Baluster")) > 90
    assert sum(name.startswith("Baluster") for name in n["definitions_by_name"]) == 1


def test_tags_counts_and_attributes():
    n = _ok(_stair(railing=True), {"type": "railing", "path": [[0, 2000], [1000, 2000]]})
    assert n["part_counts"] == {"stair": 1, "railing": 3}
    names = {t if isinstance(t, str) else t["name"] for t in n["tags"]}
    assert {"Stairs", "Railings"} <= names
    info = n["definitions_by_name"]["S"]["attribute_dicts"]
    values = {name: dict(items) for name, items in info}["saie_part"]
    assert "16" in str(values["steps"]) and "270" in str(values["going_mm"])


# -- found by a first user ------------------------------------------------------------


@pytest.mark.parametrize("turn", [390, -700])
def test_posts_of_a_long_spiral_stand_on_their_own_turn(turn: float):
    spiral = {"center": [0, 0], "radius": 1000, "turn_deg": turn}
    stair = {"type": "stair", "rise": 4000, "spiral": spiral, "railing": True}
    heights = [_box(s[2])[2] for s in _named(_ok(stair), "Post")]
    assert max(z[1] - z[0] for z in heights) < 1200


@pytest.mark.parametrize("turns", ["winders", "even winders", "back winders", "all at once"])
def test_underside_runs_on_below_tapered_steps(turns: str):
    """Every piece starts below where the piece before it ended."""
    n = _ok(_stair(turns=TURNS[turns], thickness=150))
    waist = 150 * math.hypot(1, 180 / 270)
    steps = _named(n, "winder")
    assert len(steps) == TURNS[turns][0]["winders"]
    for k, (_, _, corners) in enumerate(steps):
        level = TURNS[turns][0]["after"] + k
        low = {round(z, 3) for _, _, z in corners if z < level * 180 - 1}
        assert min(low) == pytest.approx(max(0, (level - 1) * 180 - waist), abs=0.01)
        assert max(low) == pytest.approx(max(0, level * 180 - waist), abs=0.01)


def test_curved_step_fronts_are_smooth_and_corners_sharp():
    arc = [
        [1000 * math.cos(a / 12 * math.pi), 1000 * math.sin(a / 12 * math.pi)] for a in range(13)
    ]
    n = _ok({"type": "stair", "rise": 340, "step_outlines": [arc], "form": "solid"})
    (d,) = [d for d in n["definitions_by_name"].values() if d["faces"]]
    soft = [f for f in d["faces"] if f["soft_edges"]]
    assert len(soft) == 12 and len(d["faces"]) == 15
    assert d["faces"][-1] is soft[-1] and d["faces"][0] not in soft


FAN = [
    [[-900 + 100 * i, 280 * i], [900 - 100 * i, 280 * i]]
    + [[900 - 100 * i, 280 * i + 280], [-900 + 100 * i, 280 * i + 280]]
    for i in range(5)
]


@pytest.mark.parametrize("way", [1, -1])
def test_railing_climbs_on_any_stair(way: int):
    fan = {"type": "stair", "name": "F", "rise": 900, "base": 100, "step_outlines": FAN}
    path = [[0, 0], [0, 1400]][::way]
    n = _ok(fan, {"type": "railing", "on": "F", "path": path, "post_spacing": 300})
    posts = [_box(s[2]) for s in _named(n, "Post")]
    assert len(posts) == 6
    for _, y, z in posts:
        middle = min(max(sum(y) / 2, 1), 1399)
        step = math.floor(middle / 280)
        assert z[0] == pytest.approx(100 + 150 * (step + 1), abs=0.01)
        edge = 100 + 150 * (1 + middle / 280)  # the line over the step edges
        assert z[1] == pytest.approx(edge + 860, abs=12)


def test_railing_on_a_stair_says_where_it_can_go():
    fan = {"type": "stair", "name": "F", "rise": 900, "step_outlines": FAN}
    (error,) = _errors(fan, {"type": "railing", "on": "F", "path": [[0, -500], [0, 1000]]})
    assert "start and end on the steps" in error and "[-900, 0]" in error
    errors = _errors(fan, {"type": "railing", "on": "F", "path": [[0, 0, 5], [0, 1000]]})
    assert any("path[0]" in e for e in errors)
    (error,) = _errors(fan, {"type": "railing", "on": "G", "path": [[0, 0], [0, 1000]]})
    assert "no floor or stair named 'G'" in error


def test_railing_on_a_floor_and_at_the_wrong_height():
    rail = {"type": "railing", "name": "R", "path": [[1000, 1000], [3000, 1000]]}
    n = _ok(WALL, UPPER, rail | {"on": "Upper"})
    assert _box(_named(n, "Handrail")[0][2])[2][1] == pytest.approx(RISE + 1000)
    assert _reply(WALL, UPPER, rail | {"on": "Upper"})["warnings"] == []
    (warning,) = _reply(WALL, UPPER, rail)["warnings"]
    assert "stands at height 0 mm" in warning and '"on": "Upper"' in warning
    # On the edge of an opening, with another floor below it
    ground = UPPER | {"name": "Ground", "top": 0}
    hole = UPPER | {"holes": [[[1000, 1000], [3000, 1000], [3000, 2000], [1000, 2000]]]}
    assert _reply(WALL, ground, hole, rail | {"on": "Upper"})["warnings"] == []


def test_railing_through_a_stair():
    rail = {"type": "railing", "name": "R", "path": [[1500, -2000], [1500, 2000]]}
    (warning,) = _reply(_stair(), rail)["warnings"]
    assert 'through the steps of "S"' in warning


def test_floor_with_another_ceiling():
    n = _ok(
        WALL,
        UPPER | {"material": "Oak", "underside_material": "Steel", "holes": ["S"]},
        _stair(**UP, start=[1000, 2000]),
    )
    faces = n["definitions_by_name"]["Upper"]["faces"]
    level = [f for f in faces if len({round(p[2], 6) for p in f["points"]}) == 1]
    looks = {round(f["points"][0][2] * MM): f["material"] for f in level}
    assert looks == {0: "Oak", -200: "Steel"}
    assert {f["material"] for f in faces if f not in level} == {"Oak"}


# -- wrong plans ------------------------------------------------------------------

OUTLINE = [[[0, 0], [1000, 0], [1000, 300], [0, 300]]]
SPIRAL = {"center": [0, 0], "radius": 1000}


@pytest.mark.parametrize(
    "part, words",
    [
        ({"type": "stair"}, ["rise", "direction", "start"]),
        (_stair(end=[1, 1]), ["not both"]),
        (_stair(up_to="Upper"), ["'rise' or 'up_to'", "no floor named 'Upper'"]),
        (_stair(steps=1.5), ["whole number"]),
        (_stair(steps=500), ["check the units"]),
        (_stair(rise=170), ["use 2 or more"]),
        (_stair(width=100), ["too narrow"]),
        (_stair(going=0), ["going"]),
        (_stair(nosing=20), ["only for form 'open'"]),
        (_stair(form="open", nosing=300), ["nosing"]),
        (_stair(form="open", thickness=200), ["use form 'slab'"]),
        (_stair(form="solid", thickness=200), ["thickness"]),
        (_stair(turns=[{"after": 16, "to": "left"}]), ["too many"]),
        (_stair(turns=[{"after": 14, "to": "left", "winders": 3}]), ["takes 2 of them"]),
        (_stair(turns=[{"after": 8, "to": "up"}]), ["'back-left'"]),
        (_stair(turns=[{"after": 8, "to": "left"}] * 2), ["back-left"]),
        (_stair(turns=[{"after": 8, "to": "back-left", "winders": 3}]), ["even number"]),
        (_stair(turns=[{"after": 8, "to": "left", "gap": 3}]), ["gap"]),
        (_stair(turns=[{"after": 8, "to": "left", "length": 3}]), ["length"]),
        (_stair(turns=[{"after": 8, "to": "straight", "winders": 3}]), ["winders"]),
        (_stair(railing=3), ["true or an object"]),
        (_stair(railing={"infil": "bars"}), ["did you mean 'infill'"]),
        ({"type": "stair", "rise": 2000, "spiral": SPIRAL, "width": 900}, ["'width'"]),
        ({"type": "stair", "rise": 2000, "spiral": SPIRAL | {"radius": 90}}, ["too close"]),
        ({"type": "stair", "rise": 2000, "spiral": SPIRAL | {"turn_deg": 5}}, ["for each"]),
        ({"type": "stair", "rise": 300, "step_outlines": OUTLINE, "steps": 5}, ["make 2 steps"]),
        ({"type": "stair", "rise": 300, "step_outlines": OUTLINE, "railing": True}, ['"on"']),
        ({"type": "railing", "path": [[0, 0]]}, ["at least 2 points"]),
        ({"type": "railing", "path": [[0, 0], [0, 0]]}, ["the same"]),
        ({"type": "railing", "path": [[0, 0], [900, 0]], "post_component": "x"}, ["unknown"]),
        ({"type": "railing", "path": [[0, 0], [900, 0]], "height": 50}, ["too low"]),
        (
            {"type": "railing", "path": [[0, 0], [900, 0]], "posts": False, "infill": "none"}
            | {"handrail": False},
            ["nothing to draw"],
        ),
    ],
)
def test_wrong_input_is_explained(part: dict, words: list[str]):
    text = "\n".join(_errors(part))
    for word in words:
        assert word in text, text
