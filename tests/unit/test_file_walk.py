"""A walk through a saved .skp file (file_walk): stairs, floors, headroom."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest

from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.file_walk import file_walk


def _box(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> dict[str, Any]:
    return {"type": "box", "min": [x0, y0, z0], "max": [x1, y1, z1]}


def _steps(count: int = 16, rise: float = 175, going: float = 280, x: float = 2000) -> list:
    """Separate treads from (x, 0) towards +x, 1 m wide; the floor above is the last step."""
    return [
        _box(x + going * i, 0, rise * (i + 1) - 40, x + going * (i + 1), 1000, rise * (i + 1))
        for i in range(count - 1)
    ]


TOP = 16 * 175
END = 2000 + 15 * 280
HOUSE = {
    "ground": [_box(0, -1000, -200, 9000, 3000, 0)],
    "stair": _steps(),
    "upper": [_box(END, -1000, TOP - 200, 9000, 3000, TOP)],
}


def _model(tmp_path: pathlib.Path, parts: dict[str, list], **tags: str) -> str:
    plan = {
        "units": "mm",
        "tags": [{"name": t} for t in set(tags.values())],
        "definitions": [{"name": n, "shapes": s} for n, s in parts.items()],
        "instances": [
            {"definition": n, "name": n, **({"tag": tags[n]} if n in tags else {})} for n in parts
        ],
    }
    out = tmp_path / "model.skp"
    result = file_build(plan, str(out), overwrite=True)
    assert "error" not in result, result
    return str(out)


def _faults(result: dict[str, Any]) -> list[tuple[str, str]]:
    (stair,) = result["stairs"]
    return [(f["kind"], f["place"]) for f in stair["faults"]]


def test_a_good_stair(tmp_path: pathlib.Path):
    result = file_walk(_model(tmp_path, HOUSE))
    assert (result["status"], result["count"], result["with_faults"]) == ("ok", 1, 0)
    (stair,) = result["stairs"]
    assert (stair["name"], stair["rises"], stair["going_mm"]) == ("stair", 16, 280)
    assert stair["rise_mm"] == [175, 175]
    assert (stair["from"][2], stair["to"][2]) == (0, TOP)
    assert stair["least_headroom"] is None


def test_a_hole_where_the_stair_arrives(tmp_path: pathlib.Path):
    house = HOUSE | {"upper": [_box(END + 800, -1000, TOP - 200, 9000, 3000, TOP)]}
    result = file_walk(_model(tmp_path, house))
    assert (result["status"], _faults(result)) == ("issues_found", [("no_floor", "top")])
    (fault,) = result["stairs"][0]["faults"]
    assert fault["drop_mm"] == TOP - 175  # down to the ground


def test_a_beam_at_head_height(tmp_path: pathlib.Path):
    beam = [_box(4240, -200, 3000, 4440, 1200, 3300)]  # over steps 9 and 10
    result = file_walk(_model(tmp_path, HOUSE | {"beam": beam}))
    assert _faults(result) == [("low", "steps")]
    (stair,) = result["stairs"]
    assert stair["least_headroom"]["headroom_mm"] == 3000 - 9 * 175
    assert stair["least_headroom"]["object"] == stair["faults"][0]["object"] == "beam"
    path = _model(tmp_path, HOUSE | {"beam": beam})
    assert file_walk(path, headroom_mm=1400)["status"] == "ok"


def test_a_wall_in_the_steps(tmp_path: pathlib.Path):
    wall = [_box(3700, -200, 0, 3800, 1200, 4000)]
    result = file_walk(_model(tmp_path, HOUSE | {"wall": wall}))
    faults = [f for s in result["stairs"] for f in s["faults"]]
    assert {(f["kind"], f["object"]) for f in faults} == {("blocked", "wall")}


def test_a_wall_across_the_way_out_leaves_the_sides(tmp_path: pathlib.Path):
    house = HOUSE | {"wall": [_box(END + 700, -1000, TOP, END + 800, 3000, TOP + 2700)]}
    assert file_walk(_model(tmp_path, house))["status"] == "ok"
    close = [_box(END + 100, -1000, TOP, END + 200, 3000, TOP + 2700)]
    result = file_walk(_model(tmp_path, house | {"close": close}, close="Doors"))
    assert _faults(result) == [("blocked", "top")]
    result = file_walk(str(tmp_path / "model.skp"), ignore_tags=["doors", "None"])
    # The way is free without the door, and the reply says that a closed one is in the way
    assert (result["status"], result["with_faults"]) == ("issues_ignored", 0)
    assert result["ignored"] == {
        "tags": {"Doors": 1},
        "objects": 1,
        "faults": 1,
        "stairs_not_walked": [],
    }
    assert result["notes"] == [
        "Ignored: 1 object with the tag Doors. Left out of this result: 1 fault.",
        "No such tag: none",
    ]


def test_an_ignored_door_beside_the_way_hides_nothing(tmp_path: pathlib.Path):
    house = HOUSE | {"door": [_box(8000, 2000, TOP, 8900, 2040, TOP + 2000)]}
    result = file_walk(_model(tmp_path, house, door="Doors"), ignore_tags=["Doors"])
    assert (result["status"], result["ignored"]["faults"]) == ("ok", 0)
    assert result["ignored"]["tags"] == {"Doors": 1}


def test_a_stair_with_an_ignored_tag_is_named(tmp_path: pathlib.Path):
    house = HOUSE | {"upper": [_box(END + 800, -1000, TOP - 200, 9000, 3000, TOP)]}
    result = file_walk(_model(tmp_path, house, stair="Stairs"), ignore_tags=["Stairs"])
    assert (result["status"], result["count"]) == ("issues_ignored", 0)
    (stair,) = result["ignored"]["stairs_not_walked"]
    assert (stair["name"], result["ignored"]["faults"]) == ("stair", 1)
    # The same stair without a fault: it was not walked, so there is nothing to call "ok"
    result = file_walk(_model(tmp_path, HOUSE, stair="Stairs"), ignore_tags=["Stairs"])
    assert result["status"] == "nothing_checked"
    assert "1 stair that then could not be found" in result["notes"][0]


def test_own_lines_through_an_ignored_door(tmp_path: pathlib.Path):
    parts = {"floor": HOUSE["ground"], "door": [_box(4000, -500, 0, 4040, 2500, 2000)]}
    path = _model(tmp_path, parts, door="Doors")
    walks = [{"name": "hall", "points": [[1000, 500], [7000, 500]]}]
    assert file_walk(path, walks=walks)["status"] == "issues_found"
    result = file_walk(path, walks=walks, ignore_tags=["Doors"])
    assert (result["status"], result["with_faults"]) == ("issues_ignored", 0)
    assert result["ignored"]["faults"] == 1


def test_hidden_objects_are_named(tmp_path: pathlib.Path):
    plan = {
        "units": "mm",
        "definitions": [{"name": n, "shapes": s} for n, s in HOUSE.items()]
        + [{"name": "box", "shapes": [_box(8000, 2000, 0, 8500, 2500, 500)]}],
        "instances": [{"definition": n} for n in HOUSE] + [{"definition": "box", "hidden": True}],
    }
    out = tmp_path / "hidden.skp"
    assert "error" not in file_build(plan, str(out))
    result = file_walk(str(out))
    assert result["status"] == "partly_checked"
    assert result["notes"] == ["1 hidden object was left out."]


def test_one_step_higher_than_the_others(tmp_path: pathlib.Path):
    steps = _steps()
    steps[4] = _box(3120, 0, 865, 3400, 1000, 895)  # 20 mm too high
    result = file_walk(_model(tmp_path, HOUSE | {"stair": steps}))
    assert _faults(result) == [("uneven", "steps")]
    assert result["stairs"][0]["rise_mm"] == [155, 195]


@pytest.mark.parametrize("form", ["treads", "solid"])
@pytest.mark.parametrize(
    "turns",
    [
        [],
        [{"after": 8, "to": "left"}],
        [{"after": 8, "to": "back-right"}],
        [{"after": 6, "to": "left", "winders": 3}],
        [{"after": 4, "to": "straight", "length": 1500}],
    ],
)
def test_the_stairs_that_file_build_makes(tmp_path: pathlib.Path, form: str, turns: list):
    part = {"type": "stair", "name": "S", "start": [0, 0], "direction": [1, 0], "rise": 2880}
    part |= {"turns": turns} | ({"form": "solid"} if form == "solid" else {})
    out = tmp_path / "s.skp"
    assert "error" not in file_build({"units": "mm", "parts": [part]}, str(out))
    result = file_walk(str(out))
    # Neither floor is there: below is only ground, above is a hole
    assert _faults(result) == [("no_floor", "top")]
    assert result["stairs"][0]["rises"] == 14
    assert result["stairs"][0]["rise_mm"] == pytest.approx([180, 180], abs=0.2)


def test_round_a_wall_in_the_middle_of_a_turn(tmp_path: pathlib.Path):
    part = {"type": "stair", "name": "S", "start": [0, 0], "direction": [1, 0], "rise": 2880}
    part["turns"] = [{"after": 8, "to": "back-left", "gap": 200}]
    core = {"name": "core", "shapes": [_box(0, 505, 0, 2150, 695, 4000)]}
    out = tmp_path / "s.skp"
    plan = {"units": "mm", "parts": [part], "definitions": [core]}
    plan["instances"] = [{"definition": "core", "name": "core"}]
    assert "error" not in file_build(plan, str(out))
    assert _faults(file_walk(str(out))) == [("no_floor", "top")]


@pytest.mark.parametrize("under", [0, 1], ids=["beside the landing", "on the landing"])
def test_a_landing_round_a_chimney(tmp_path: pathlib.Path, under: int):
    corner = [[3960, 1000], [4560, 1000], [4560, 2400]]
    outline = [[3960, 0], [5560, 0], [5560, 2400], *(corner[::-1] if not under else [[3960, 2400]])]
    house = {
        "ground": HOUSE["ground"],
        "stair": _steps(8),  # up to 1225 at x = 3960
        "landing": [
            {"type": "extrude", "points": [[x, y, 1360] for x, y in outline], "height": 40}
        ],
        "chimney": [_box(3700, 1010, 1400 if under else 0, 4550, 2400, 5000)],
        "second": [
            _box(4560, 2400 + 280 * i, 1535 + 175 * i, 5560, 2680 + 280 * i, 1575 + 175 * i)
            for i in range(4)
        ],
        "upper": [_box(4000, 3520, 2200, 9000, 9000, 2275)],
    }
    result = file_walk(_model(tmp_path, house))
    assert (result["status"], result["count"]) == ("ok", 1), result
    assert result["stairs"][0]["rises"] == 13


def test_a_finish_on_the_slab_of_a_landing(tmp_path: pathlib.Path):
    slab, finish = _box(3960, -100, 1200, 5560, 1100, 1344), _box(3960, 0, 1344, 5400, 1000, 1400)
    house = {
        "ground": HOUSE["ground"],
        "stair": _steps(8),
        "landing": [slab],
        "finish": [finish],
        "second": [
            _box(5400 + 280 * i, 0, 1535 + 175 * i, 5680 + 280 * i, 1000, 1575 + 175 * i)
            for i in range(4)
        ],
    }
    result = file_walk(_model(tmp_path, house))
    assert [s["rise_mm"] for s in result["stairs"]] == [[175, 175]]


def test_a_wall_across_a_landing(tmp_path: pathlib.Path):
    part = {"type": "stair", "name": "S", "start": [0, 0], "direction": [1, 0], "rise": 2880}
    part["turns"] = [{"after": 8, "to": "back-left", "gap": 200}]
    nib = {"name": "nib", "shapes": [_box(1800, 500, 0, 3000, 700, 2000)]}
    out = tmp_path / "s.skp"
    plan = {"units": "mm", "parts": [part], "definitions": [nib]}
    plan["instances"] = [{"definition": "nib", "name": "nib"}]
    assert "error" not in file_build(plan, str(out))
    (stair,) = file_walk(str(out))["stairs"]
    assert [(f["kind"], f["object"]) for f in stair["faults"]] == [
        ("blocked", "nib"),
        ("no_floor", None),
    ]
    assert stair["faults"][0]["rise_mm"] == 2000 - 1440


def test_a_spiral(tmp_path: pathlib.Path):
    spiral = {"center": [0, 0], "radius": 1000, "inner_radius": 50, "turn_deg": 330}
    out = tmp_path / "s.skp"
    part = {"type": "stair", "name": "S", "rise": 2880, "spiral": spiral}
    assert "error" not in file_build({"units": "mm", "parts": [part]}, str(out))
    assert _faults(file_walk(str(out))) == [("no_floor", "top")]


def test_shelves_and_boxes_are_no_stairs(tmp_path: pathlib.Path):
    shelves = [_box(0, 0, 200 * i, 1000, 300, 200 * i + 20) for i in range(1, 8)]
    result = file_walk(_model(tmp_path, {"floor": HOUSE["ground"], "shelves": shelves}))
    assert (result["status"], result["count"]) == ("nothing_checked", 0)
    assert "walks" in result["notes"][0]


def test_a_line_of_your_own(tmp_path: pathlib.Path):
    house = {
        "ground": [_box(0, 0, -200, 9000, 3000, 0)],
        "wall": [_box(4000, 0, 0, 4100, 1000, 2700), _box(4000, 1600, 0, 4100, 3000, 2700)],
        "sill": [_box(6000, 0, 0, 6100, 3000, 300)],
    }
    path = _model(tmp_path, house)
    line = {"name": "hall", "points": [[500, 1300], [5500, 1300]], "start_z": 0}
    result = file_walk(path, walks=[line])
    assert (result["checked"], result["status"]) == ("walks", "ok")
    assert result["walks"][0]["length_m"] == 5
    # A door of 600 mm is too narrow for a person 700 mm wide, and nobody walks through a wall
    (narrow,) = file_walk(path, walks=[line], width_mm=700)["walks"][0]["faults"]
    assert (narrow["kind"], narrow["object"]) == ("narrow", "wall")
    through = {"points": [[500, 500], [5500, 500]]}
    (blocked,) = file_walk(path, walks=[through], width_mm=0)["walks"][0]["faults"]
    assert (blocked["kind"], blocked["object"], blocked["rise_mm"]) == ("blocked", "wall", 2700)
    assert 3950 <= blocked["from"][0] <= 4050 and 4050 <= blocked["to"][0] <= 4150
    over = {"points": [[5500, 1300], [7000, 1300]]}
    (step,) = file_walk(path, walks=[over])["walks"][0]["faults"]
    assert (step["kind"], step["object"], step["rise_mm"]) == ("blocked", "sill", 300)
    assert file_walk(path, walks=[over], step_mm=310)["status"] == "ok"
    out = {"points": [[8500, 1300], [9500, 1300]]}
    (hole,) = file_walk(path, walks=[out], width_mm=0)["walks"][0]["faults"]
    assert (hole["kind"], hole["drop_mm"]) == ("no_floor", None)


def test_wrong_arguments(tmp_path: pathlib.Path):
    path = _model(tmp_path, HOUSE)
    line = [[0, 0], [1, 1000]]
    for more in (
        {"headroom_mm": 0},
        {"step_mm": "a"},
        {"width_mm": -1},
        {"max_results": True},
        {"walks": "x"},
        {"walks": ["x"]},
        {"walks": [{"points": [[0, 0]]}]},
        {"walks": [{"points": [[0, 0], [0, 0]]}]},
        {"walks": [{"points": [[0, 0], [1, float("nan")]]}]},
        {"walks": [{"points": line, "start_z": "low"}]},
        {"walks": [{"points": line, "z": 1}]},
    ):
        assert "error" in file_walk(path, **more), more
    assert "error" in file_walk(str(tmp_path / "no.skp"))
