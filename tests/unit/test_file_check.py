"""Overlapping and floating objects in a saved .skp file (file_check)."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import numpy as np
import pytest
import shapely

from su_mcp_bridge.core import file_check as module
from su_mcp_bridge.core.file_check import file_check
from su_mcp_bridge.core.file_mode import file_build


def _box(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> dict[str, Any]:
    return {"type": "box", "min": [x0, y0, z0], "max": [x1, y1, z1]}


def _model(
    tmp_path: pathlib.Path, objects: dict[str, list[dict[str, Any]]], **places: dict[str, Any]
) -> str:
    """One component per name; ``places`` overrides its instance (tag, rotation, translation)."""
    names = {n: n.replace("_", " ") for n in objects}
    plan = {
        "units": "mm",
        "tags": [{"name": t} for t in {p["tag"] for p in places.values() if "tag" in p}],
        "definitions": [{"name": names[n], "shapes": s} for n, s in objects.items()],
        "instances": [
            {"definition": names[n], "name": names[n], **places.get(n, {})} for n in objects
        ],
    }
    out = tmp_path / "model.skp"
    result = file_build(plan, str(out), overwrite=True)
    assert "error" not in result, result
    return str(out)


FLOOR = _box(0, 0, -200, 6000, 4000, 0)
WALL = _box(0, 0, 0, 6000, 100, 2700)


def test_clean_model(tmp_path: pathlib.Path):
    path = _model(
        tmp_path,
        {"floor": [FLOOR], "wall": [WALL], "cupboard": [_box(1000, 100, 0, 1600, 700, 2000)]},
    )
    result = file_check(path)
    assert (result["status"], result["objects_checked"]) == ("ok", 3)
    assert (result["clashes"], result["floating"]) == ([], [])


def test_cupboard_in_a_wall(tmp_path: pathlib.Path):
    path = _model(
        tmp_path,
        {"floor": [FLOOR], "wall": [WALL], "cupboard": [_box(1000, 70, 0, 1600, 700, 2000)]},
    )
    result = file_check(path)
    (clash,) = result["clashes"]
    assert {clash["a"], clash["b"]} == {"wall", "cupboard"}
    assert clash["depth_mm"] == pytest.approx(30, abs=0.5)
    assert clash["volume_l"] == pytest.approx(600 * 30 * 2000 / 1e6, rel=0.01)
    assert clash["bounds_mm"][0] == pytest.approx([1000, 70, 0], abs=0.5)
    assert clash["bounds_mm"][1] == pytest.approx([1600, 100, 2000], abs=0.5)
    assert file_check(path, tolerance_mm=31)["clash_count"] == 0


def test_boxes_overlap_but_solids_do_not(tmp_path: pathlib.Path):
    """A chair under a table, and a ring around a post."""
    table = [_box(0, 0, 700, 1600, 900, 740)]
    table += [_box(x, y, 0, x + 60, y + 60, 700) for x in (0, 1540) for y in (0, 840)]
    chair = [_box(500, 200, 0, 900, 600, 450)]
    path = _model(tmp_path, {"floor": [FLOOR], "table": table, "chair": chair})
    assert file_check(path)["status"] == "ok"


def test_rotated_object_in_a_wall(tmp_path: pathlib.Path):
    turned = {"rotation": {"axis": [0, 0, 1], "angle_deg": 45}, "translation": [3000, 100, 0]}
    path = _model(
        tmp_path, {"wall": [WALL], "crate": [_box(-200, -200, 0, 200, 200, 400)]}, crate=turned
    )
    (clash,) = file_check(path)["clashes"]
    assert clash["bounds_mm"][0][1] == pytest.approx(0, abs=0.5)
    assert clash["depth_mm"] > 90


def test_small_object_inside_a_large_one(tmp_path: pathlib.Path):
    path = _model(tmp_path, {"slab": [FLOOR], "stone": [_box(900, 900, -150, 1000, 1000, -50)]})
    (clash,) = file_check(path)["clashes"]
    assert clash["depth_mm"] == pytest.approx(100, abs=0.5)
    assert file_check(path)["floating_count"] == 0


def test_floating_object_and_its_gap(tmp_path: pathlib.Path):
    path = _model(
        tmp_path,
        {
            "floor": [FLOOR],
            "wall": [WALL],
            "car": [_box(2000, 2000, 112, 4000, 3000, 1500)],
            "box on the car": [_box(2500, 2200, 1500, 2900, 2600, 1800)],
        },
    )
    result = file_check(path)
    (group,) = result["floating"]
    assert sorted(group["objects"]) == ["box on the car", "car"]
    assert (group["gap_below_mm"], group["below"]) == (112, "floor")
    assert result["clash_count"] == 0
    assert file_check(path, tolerance_mm=113)["floating_count"] == 0


def test_gap_above_a_slope(tmp_path: pathlib.Path):
    ramp = {
        "type": "extrude",
        "points": [[0, 0, -100], [4000, 0, -100], [4000, 0, 400], [0, 0, 0]],
        "vector": [0, 2000, 0],
    }
    path = _model(
        tmp_path,
        {
            "ramp": [ramp],
            "kerb": [_box(4000, 0, -100, 4100, 2000, 400)],
            "bin": [_box(1000, 500, 300, 2000, 1000, 900)],
        },
    )
    (group,) = file_check(path)["floating"]
    assert group["gap_below_mm"] == pytest.approx(100, abs=1)


@pytest.mark.parametrize("crossing", [True, False])
def test_beams_that_cross_support_each_other(tmp_path: pathlib.Path, crossing: bool):
    """No corner of either lies on the other, only their faces meet."""
    lift = 0 if crossing else 20
    path = _model(
        tmp_path,
        {
            "post 1": [_box(0, 0, 0, 100, 100, 2000)],
            "post 2": [_box(3900, 0, 0, 4000, 100, 2000)],
            "beam": [_box(0, 0, 2000, 4000, 100, 2200)],
            "joist": [_box(1500, -1000, 2200 + lift, 1550, 1000, 2400 + lift)],
        },
    )
    assert file_check(path)["floating_count"] == (0 if crossing else 1)


def test_ground_that_is_not_modelled(tmp_path: pathlib.Path):
    path = _model(
        tmp_path,
        {
            "house wall": [WALL],
            "house floor": [_box(0, 100, 0, 6000, 4000, 100)],
            "shed": [_box(9000, 0, 0, 11000, 2000, 2200)],
        },
    )
    assert file_check(path)["status"] == "ok"


def test_parts_of_one_component_are_one_object(tmp_path: pathlib.Path):
    tap_in_basin = [_box(1000, 100, 0, 1500, 500, 850), _box(1200, 150, 800, 1230, 180, 1000)]
    path = _model(tmp_path, {"floor": [FLOOR], "wall": [WALL], "basin": tap_in_basin})
    assert file_check(path)["status"] == "ok"


def test_ignored_tags_still_support(tmp_path: pathlib.Path):
    path = _model(
        tmp_path,
        {
            "floor": [FLOOR],
            "shelf": [_box(1000, 0, 0, 2000, 400, 800)],
            "vase": [_box(1400, 100, 790, 1500, 200, 1000)],
        },
        shelf={"tag": "Joinery"},
        vase={"tag": "Decor"},
    )
    assert file_check(path)["clashes_by_tags"] == {"Decor / Joinery": 1}
    for tag in ("Joinery", "decor"):
        result = file_check(path, ignore_tags=[tag])
        assert (result["status"], result["clash_count"]) == ("issues_ignored", 0)
        assert result["floating_count"] == 0
    result = file_check(path, ignore_tags=["Joinry"])
    assert result["clash_count"] == 1
    assert "No such tag: joinry" in result["notes"]


def _villa(tmp_path: pathlib.Path) -> str:
    """A pool that cuts the floor and a lamp in the air, both with the same tag."""
    return _model(
        tmp_path,
        {
            "floor": [FLOOR],
            "wall": [WALL],
            "pool": [_box(1000, 1000, -150, 3000, 3000, -10)],
            "lamp": [_box(5000, 1000, 2000, 5200, 1200, 2300)],
        },
        pool={"tag": "Pool_Resort"},
        lamp={"tag": "Pool_Resort"},
    )


def test_the_reply_says_what_an_ignored_tag_hides(tmp_path: pathlib.Path):
    path = _villa(tmp_path)
    everything = file_check(path)
    assert (everything["status"], everything["objects_checked"]) == ("issues_found", 4)
    assert (everything["clash_count"], everything["floating_count"]) == (1, 1)
    assert "ignored" not in everything
    result = file_check(path, ignore_tags=["pool_resort"])
    assert (result["status"], result["objects_checked"]) == ("issues_ignored", 2)
    assert (result["clash_count"], result["floating_count"]) == (0, 0)
    assert result["ignored"] == {
        "tags": {"Pool_Resort": 2},
        "objects": 2,
        "findings": 2,
        "clash_count": 1,
        "clashes_by_tags": {"Layer0 / Pool_Resort": 1},
        "floating_count": 1,
        "hovering_count": 0,
    }
    (note,) = result["notes"]
    assert note == (
        "Ignored: 2 objects with the tag Pool_Resort. "
        "Left out of this result: 1 clash, 1 floating, 0 hovering."
    )


def test_other_findings_are_still_reported_beside_an_ignored_tag(tmp_path: pathlib.Path):
    path = _model(
        tmp_path,
        {
            "floor": [FLOOR],
            "wall": [WALL],
            "pool": [_box(1000, 1000, -150, 3000, 3000, -10)],
            "cupboard": [_box(1000, 70, 0, 1600, 700, 2000)],
        },
        pool={"tag": "Pool"},
    )
    result = file_check(path, ignore_tags=["Pool"])
    assert (result["status"], result["clash_count"]) == ("issues_found", 1)
    assert result["ignored"]["findings"] == 1


def test_an_ignored_tag_that_hides_nothing_is_still_named(tmp_path: pathlib.Path):
    path = _model(tmp_path, {"floor": [FLOOR], "wall": [WALL]}, wall={"tag": "Walls"})
    result = file_check(path, ignore_tags=["Walls"])
    # The wall was checked: nothing is wrong with it
    assert (result["status"], result["objects_checked"]) == ("ok", 1)
    assert (result["ignored"]["tags"], result["ignored"]["findings"]) == ({"Walls": 1}, 0)


def test_a_tag_that_no_object_has(tmp_path: pathlib.Path):
    """It is in the file, but only on a part inside an object."""
    plan = {
        "units": "mm",
        "tags": [{"name": "Handles"}],
        "definitions": [
            {"name": "handle", "shapes": [_box(0, 0, 0, 20, 20, 100)]},
            {
                "name": "door",
                "shapes": [_box(0, 0, 0, 900, 40, 2000)],
                "instances": [
                    {"definition": "handle", "tag": "Handles", "translation": [800, 40, 1000]}
                ],
            },
        ],
        "instances": [{"definition": "door", "name": "door"}],
    }
    out = tmp_path / "door.skp"
    assert "error" not in file_build(plan, str(out))
    result = file_check(str(out), ignore_tags=["Handles"])
    assert "ignored" not in result
    assert any("No object has the tag Handles" in n for n in result["notes"])


def test_what_was_not_looked_at_is_not_ok(tmp_path: pathlib.Path):
    path = _model(tmp_path, {"floor": [FLOOR], "wall": [WALL]}, wall={"hidden": True})
    result = file_check(path)
    assert (result["status"], result["objects_checked"]) == ("partly_checked", 1)
    assert result["notes"] == ["1 hidden object was not checked."]
    path = _model(tmp_path, {"floor": [FLOOR]}, floor={"hidden": True})
    assert file_check(path)["status"] == "nothing_checked"


def test_printed_and_mcp_replies_name_the_ignored_tag(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    from su_mcp_bridge.cli.sb import main
    from su_mcp_bridge.mcp_server import server

    path = _villa(tmp_path)
    reply = json.loads(server.file_check(path, ignore_tags=["Pool_Resort"]))
    assert (reply["status"], reply["ignored"]["findings"]) == ("issues_ignored", 2)
    monkeypatch.setattr("sys.argv", ["saie", "file", "check", path, "--ignore-tag", "Pool_Resort"])
    main()
    text = capsys.readouterr().out
    assert "Status:    issues_ignored" in text
    assert "Ignored: 2 objects with the tag Pool_Resort" in text


def test_counts_stay_complete_when_the_list_is_cut(tmp_path: pathlib.Path):
    boxes = {
        f"box {i}": [_box(500 * i + 100, 50 - i, 0, 500 * i + 400, 400, 500)] for i in range(5)
    }
    path = _model(tmp_path, {"floor": [FLOOR], "wall": [WALL], **boxes})
    result = file_check(path, max_results=2)
    assert (result["clash_count"], len(result["clashes"])) == (5, 2)
    assert [c["depth_mm"] for c in result["clashes"]] == pytest.approx([54, 53], abs=0.5)


@pytest.mark.parametrize(
    "bad",
    [{"tolerance_mm": 0}, {"tolerance_mm": "5"}, {"tolerance_mm": True}, {"max_results": 0}],
)
def test_wrong_values(tmp_path: pathlib.Path, bad: dict[str, Any]):
    assert "error" in file_check(str(tmp_path / "none.skp"), **bad)


def test_missing_file(tmp_path: pathlib.Path):
    assert "error" in file_check(str(tmp_path / "none.skp"))


def test_command_line(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], monkeypatch):
    from su_mcp_bridge.cli import sb

    path = _model(tmp_path, {"floor": [FLOOR], "lamp": [_box(100, 100, 300, 200, 200, 400)]})
    monkeypatch.setattr("sys.argv", ["saie", "file", "check", path])
    sb.main()
    out = capsys.readouterr().out
    assert "Floating:  1" in out and "300.0 mm  lamp" in out
    monkeypatch.setattr("sys.argv", ["saie", "file", "check", path, "--json"])
    sb.main()
    assert json.loads(capsys.readouterr().out)["floating"][0]["below"] == "floor"


WALLS = [_box(0, 0, 0, 6000, 200, 2700), _box(0, 200, 0, 200, 4000, 2700)]


def _upper(z: float) -> list[dict[str, Any]]:
    return [_box(0, 0, z, 6000, 200, z + 2700), _box(0, 200, z, 200, 4000, z + 2700)]


def test_a_storey_that_hovers(tmp_path: pathlib.Path):
    house = {
        "floor": [FLOOR],
        "walls": WALLS,
        "upper": _upper(3150),
        "pipe": [_box(3000, 200, 0, 3100, 300, 5000)],  # joins both, so nothing floats
        "ceiling": [_box(200, 150, 3140, 6000, 4000, 3150)],
    }
    result = file_check(_model(tmp_path, house))
    assert (result["status"], result["floating_count"]) == ("issues_found", 0)
    (wall,) = result["hovering"]
    assert (wall["object"], wall["above"], wall["gap_mm"]) == ("upper", "walls", 450)
    assert 0 < wall["carried_percent"] <= 20
    stands = file_check(_model(tmp_path, house | {"upper": _upper(2700)}))
    assert stands["hovering"] == []


def test_a_wall_on_a_slab_or_let_into_it_does_not_hover(tmp_path: pathlib.Path):
    slab = [_box(0, 0, 2700, 6000, 4000, 2900)]
    for z in (2900, 2850):
        house = {"floor": [FLOOR], "walls": WALLS, "slab": slab, "upper": _upper(z)}
        assert file_check(_model(tmp_path, house))["hovering"] == [], z


def test_what_hangs_on_purpose_does_not_hover(tmp_path: pathlib.Path):
    house = {
        "floor": [FLOOR],
        "wall": [WALL],
        "bench": [_box(1000, 100, 0, 4000, 700, 900)],
        "cupboard": [_box(1000, 100, 1400, 4000, 450, 2500)],
        "window": [_box(4500, 40, 1000, 5500, 60, 2200)],
    }
    result = file_check(_model(tmp_path, house))
    assert result["hovering"] == []
    ignored = {"floor": [FLOOR], "walls": WALLS, "upper": _upper(3150)}
    path = _model(tmp_path, ignored, upper={"tag": "Later"})
    assert file_check(path)["hovering_count"] == 1
    result = file_check(path, ignore_tags=["later"])
    assert (result["status"], result["hovering_count"]) == ("issues_ignored", 0)
    assert result["ignored"]["hovering_count"] == 1


SHEET_ROOF = {
    "type": "extrude",
    "points": [[0, 0, 2000], [4000, 0, 3500], [4000, 0, 3530], [0, 0, 2030]],
    "vector": [0, 3000, 0],
}


def _web(top: float) -> dict[str, Any]:
    """A 1.4 mm steel sheet on edge, from the floor up to a height."""
    return _box(1990, 1000, 0, 1991.4, 1200, top)


def test_thin_steel_through_a_roof(tmp_path: pathlib.Path):
    """The overlap is only 1.4 mm wide, but the steel comes out on the other side."""
    path = _model(tmp_path, {"floor": [FLOOR], "roof": [SHEET_ROOF], "truss": [_web(3000)]})
    (clash,) = file_check(path)["clashes"]
    assert {clash["a"], clash["b"]} == {"roof", "truss"}
    # The shortest way out is over the side of the roof, 1200 mm away
    assert clash["depth_mm"] == pytest.approx(1200, abs=1)
    assert clash["bounds_mm"][0][0] == pytest.approx(1990, abs=0.1)
    assert clash["bounds_mm"][1][0] == pytest.approx(1991.4, abs=0.1)


@pytest.mark.parametrize(("into", "count"), [(3, 0), (12, 1)])
def test_thin_steel_that_ends_in_a_sloping_roof(tmp_path: pathlib.Path, into: float, count: int):
    """The depth is measured square to the slope, not along it."""
    under = 2000 + 1500 * 1990 / 4000 + into
    path = _model(tmp_path, {"floor": [FLOOR], "roof": [SHEET_ROOF], "truss": [_web(under)]})
    clashes = file_check(path)["clashes"]
    assert len(clashes) == count
    if count:
        assert clashes[0]["depth_mm"] == pytest.approx(into * 0.936, abs=0.1)


def test_thin_parts_that_only_touch(tmp_path: pathlib.Path):
    """A sheet let into a face by its own thickness, and steel drawn inside a solid wall."""
    path = _model(
        tmp_path,
        {
            "floor": [FLOOR],
            "wall": [WALL],
            "sheet on the wall": [_box(1000, 98.6, 0, 2000, 100, 2000)],
            "stud in the wall": [_box(3000, 5, 0, 3001.4, 95, 2700)],
        },
    )
    assert file_check(path)["clashes"] == []


def test_screws_go_through_on_purpose(tmp_path: pathlib.Path):
    screw = [_box(1000, 50, 1000, 1004.2, 150, 1004.2)]
    plate = [_box(900, 100, 900, 1100, 102, 1100)]
    path = _model(tmp_path, {"floor": [FLOOR], "wall": [WALL], "plate": plate, "screw": screw})
    assert file_check(path)["clashes"] == []


def test_thin_steel_through_thin_steel(tmp_path: pathlib.Path):
    stud = [_box(1000, 0, 0, 1001.4, 90, 2700)]
    rail = [_box(0, 40, 1000, 3000, 41.4, 1090)]
    path = _model(tmp_path, {"floor": [FLOOR], "stud": stud, "rail": rail})
    (clash,) = file_check(path)["clashes"]
    assert clash["depth_mm"] == pytest.approx(41, abs=1)


def test_a_post_through_a_thin_sloping_roof(tmp_path: pathlib.Path):
    """It crosses the roof between the heights that are looked at first."""
    post = [_box(1950, 1000, 0, 2050, 1100, 3400)]
    path = _model(tmp_path, {"floor": [FLOOR], "roof": [SHEET_ROOF], "post": post})
    (clash,) = file_check(path)["clashes"]
    assert clash["depth_mm"] > 25
    assert clash["volume_l"] == pytest.approx(100 * 100 * 30 / 1e6, rel=0.5)


def test_two_equal_angles_in_the_same_place(tmp_path: pathlib.Path):
    """Lapped steel drawn without the lap: one step sideways of its own thickness clears it."""
    leg = [[0, 0], [90, 0], [90, 1.4], [1.4, 1.4], [1.4, 41], [0, 41]]
    track = {"type": "extrude", "points": [[0, y, z] for y, z in leg]}
    path = _model(
        tmp_path,
        {
            "floor": [_box(0, 0, -200, 6000, 4000, 0)],
            "track 1": [track | {"vector": [3000, 0, 0]}],
            "track 2": [track | {"vector": [3000, 0, 0]}],
        },
        **{"track 2": {"translation": [2900, 0, 0]}},
    )
    assert file_check(path)["clashes"] == []


def _count_calls(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> list[int]:
    calls, real = [0], getattr(owner, name)

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counted)
    return calls


def test_a_body_is_cut_once_at_each_height(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    """Forty posts of one height beside one wall ask for the same three cuts of it."""
    wall = [[0, 0], [20000, 0], [20000, 5000], [19900, 5000], [19900, 100], [0, 100]]
    posts = [_box(400 * n, 2000, 0, 400 * n + 90, 2090, 2700) for n in range(40)]
    objects = {"wall": [{"type": "extrude", "points": wall, "height": 2700}]}
    path = _model(tmp_path, objects | {f"post {n}": [post] for n, post in enumerate(posts)})
    calls = _count_calls(monkeypatch, module, "_outline")
    shapes = _count_calls(monkeypatch, shapely, "polygonize")
    assert file_check(path)["clash_count"] == 0
    assert calls[0] <= 3 * 41  # was 480
    assert shapes[0] == 0  # nothing is near enough for an exact comparison


def test_thin_steel_within_the_tolerance_is_soon_done(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """A stud in its rail, 0.6 mm into it: the first way out is short enough."""
    stud = [[0, 0], [40, 0], [40, 1.2], [1.2, 1.2], [1.2, 88.8], [40, 88.8], [40, 90], [0, 90]]
    rail = [[-0.6, -3], [90.6, -3], [90.6, 40], [89.4, 40], [89.4, 0], [0.6, 0], [0.6, 40]]
    rail = [[0, y, z] for y, z in [*rail, [-0.6, 40]]]
    path = _model(
        tmp_path,
        {
            "stud": [{"type": "extrude", "points": stud, "height": 2700}],
            "rail": [{"type": "extrude", "points": rail, "vector": [3000, 0, 0]}],
        },
        stud={"translation": [1000, 0, 0]},
    )
    circles = _count_calls(monkeypatch, shapely, "maximum_inscribed_circle")
    result = file_check(path)
    assert result["clash_count"] == result["floating_count"] == 0
    assert circles[0] == 0  # was 6


def test_cross_products_are_those_of_numpy():
    numbers = np.random.default_rng(1).normal(size=(2, 500, 3)) * 1e4
    assert (module._cross(*numbers) == np.cross(*numbers)).all()
    assert (module._cross(numbers[0, 0], numbers[1]) == np.cross(numbers[0, 0], numbers[1])).all()
