"""A building laid over its frame (frame_check): walls, openings, floors, the roof."""

from __future__ import annotations

import copy
import functools
import json
import pathlib
import sys
from typing import Any

import pytest

from su_mcp_bridge.cli import sb
from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.frame_check import frame_check
from su_mcp_bridge.mcp_server import server

L, W, H, FLOOR = 8000, 6000, 2600, 250
UP = H + FLOOR  # the floor of the upper storey
OUTLINE = [[0, 0], [L, 0], [L, W], [0, W]]
# (start, end) of the middle line of every wall of a storey
SIDES = {
    "south": ((0, 100), (L, 100)),
    "east": ((L - 100, 200), (L - 100, W - 200)),
    "north": ((0, W - 100), (L, W - 100)),
    "west": ((100, 200), (100, W - 200)),
}
# start of the opening along the wall, width, sill, head
OPENINGS = {
    "south": [(1000, 1000, 0, 2100), (4500, 1800, 900, 2100)],
    "north": [(3000, 1200, 900, 2100)],
}


def _box(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> dict[str, Any]:
    return {"type": "box", "min": [x0, y0, z0], "max": [x1, y1, z1]}


def _house() -> list[dict[str, Any]]:
    """Two storeys, a wall inside, a stair and a gable roof, out of ready-made parts."""
    outside = {"path": OUTLINE, "closed": True, "line": "outside", "thickness": 200}
    openings = [
        {"kind": "door", "segment": 1, "at": 1000, "width": 1000, "height": 2100},
        {"kind": "window", "segment": 1, "at": 4500, "width": 1800, "height": 1200, "sill": 900},
        {"kind": "window", "at": [3600, W], "width": 1200, "height": 1200, "sill": 900},
    ]
    return [
        {"type": "wall", "name": "Below", **outside, "height": H, "openings": openings},
        {"type": "wall", "name": "Above", **outside, "base": UP, "height": H, "cover_below": FLOOR},
        {"type": "wall", "name": "Inside", "path": [[5000, 2000], [5000, W]], "thickness": 120, "height": H},
        {"type": "floor", "name": "Ground", "outline": "Below"},
        {"type": "floor", "name": "Upper", "outline": "Above", "top": UP, "thickness": FLOOR, "holes": ["Stair"]},
        {"type": "stair", "name": "Stair", "up_to": "Upper", "start": [400, 4000], "direction": [1, 0]},
        {"type": "roof", "name": "Roof", "form": "gable", "outline": "Above", "pitch_deg": 30, "overhang": 500},
    ]  # fmt: skip


def _studs(
    line: tuple[tuple[float, float], tuple[float, float]], base: float, openings: Any = ()
) -> dict[str, dict[str, Any]]:
    """Plates, studs and headers of a wall along X or Y, 45 x 140 mm."""
    (x0, y0), (x1, y1) = line
    along_x = y0 == y1
    length = x1 - x0 if along_x else y1 - y0

    def part(a: float, b: float, low: float, high: float) -> dict[str, Any]:
        if along_x:
            return _box(x0 + a, y0 - 70, base + low, x0 + b, y0 + 70, base + high)
        return _box(x0 - 70, y0 + a, base + low, x0 + 70, y0 + b, base + high)

    out = {"plate": part(0, length, H - 45, H)}
    places = [*range(0, int(length) - 45, 600), length - 45]
    for at in places:
        if not any(a - 45 < at < a + w for a, w, _s, _h in openings):
            out[f"stud {at:g}"] = part(at, at + 45, 45, H - 45)
    for n, (at, width, sill, head) in enumerate(openings):
        out[f"king {n}"] = part(at - 45, at, 45, H - 45)
        out[f"king right {n}"] = part(at + width, at + width + 45, 45, H - 45)
        out[f"header {n}"] = part(at - 45, at + width + 45, head, head + 200)
        if sill:
            out[f"sill {n}"] = part(at, at + width, sill - 45, sill)
    return out


@functools.cache
def _good_frame() -> dict[str, dict[str, Any]]:
    """Every part of the frame that belongs to the house, by name."""
    parts = {}
    for side, line in SIDES.items():
        for name, shape in _studs(line, 0, OPENINGS.get(side, ())).items():
            parts[f"{side} {name}"] = shape
        for name, shape in _studs(line, UP).items():
            parts[f"{side} up {name}"] = shape
    for name, shape in _studs(((5000, 2000), (5000, W - 200)), 0).items():
        parts[f"inside {name}"] = shape
    return parts


def _frame(**changes: Any) -> dict[str, dict[str, Any]]:
    """The good frame without the parts that start with a name in *without*, and with *more*."""
    without = tuple(changes.get("without", ()))
    parts = {n: s for n, s in _good_frame().items() if not (without and n.startswith(without))}
    return copy.deepcopy(parts) | changes.get("more", {})


def _save(path: pathlib.Path, house: list | None, frame: dict | None, tag: str = "Framing") -> str:
    plan: dict[str, Any] = {"units": "mm", "parts": house or []}
    if frame:
        plan["tags"] = [{"name": tag}]
        plan["definitions"] = [{"name": n, "shapes": [s]} for n, s in frame.items()]
        plan["instances"] = [{"definition": n, "name": n, "tag": tag} for n in frame]
    result = file_build(plan, str(path), overwrite=True)
    assert "error" not in result, result
    return str(path)


@pytest.fixture(scope="module")
def house(tmp_path_factory: pytest.TempPathFactory) -> str:
    return _save(tmp_path_factory.mktemp("house") / "house.skp", _house(), None)


def _check(tmp_path: pathlib.Path, house: str, options: Any = None, **changes: Any) -> dict:
    frame = _save(tmp_path / "frame.skp", None, _frame(**changes))
    result = frame_check(house, frame, **(options or {}))
    assert "error" not in result, result
    return result


FAULTS = (
    "walls_without_frame",
    "frame_outside",
    "openings_without_header",
    "openings_with_frame_in_them",
    "covered_floor_openings",
)


def _found(result: dict[str, Any]) -> dict[str, int]:
    assert all(len(result[f]) == min(result[f"{f}_count"], 50) for f in FAULTS)
    return {f: result[f"{f}_count"] for f in FAULTS if result[f"{f}_count"]}


def test_a_frame_that_fits(tmp_path: pathlib.Path, house: str):
    result = _check(tmp_path, house)
    assert (_found(result), result["status"]) == ({}, "ok"), result
    assert "not_checked" not in result
    compared = result["compared"]
    assert (compared["walls"], compared["openings"], compared["stairs"]) == (3, 3, 1)
    assert (compared["floor_holes"], compared["roof"]) == (1, True)
    assert any("strong" in n for n in result["notes"])


def test_both_in_one_file(tmp_path: pathlib.Path):
    path = _save(tmp_path / "one.skp", _house(), _frame(without=["inside"]), "LGS frame")
    result = frame_check(path)
    assert _found(result) == {"walls_without_frame": 1}
    other = _save(tmp_path / "two.skp", _house(), _frame(), "Carcass")
    assert "Carcass" in frame_check(other)["error"]
    assert frame_check(other, frame_tags=["carcass"])["status"] == "ok"


def test_an_inside_wall_without_a_frame(tmp_path: pathlib.Path, house: str):
    result = _check(tmp_path, house, without=["inside"])
    assert _found(result) == {"walls_without_frame": 1}
    (wall,) = result["walls_without_frame"]
    assert (wall["object"], wall["frame"]) == ("Inside/Wall", "none") or "Inside" in wall["object"]
    assert wall["length_mm"] == wall["without_frame_mm"] == 3800  # up to the face of the outer wall


def test_a_stretch_without_studs(tmp_path: pathlib.Path, house: str):
    gone = [f"west stud {n}" for n in (1800, 2400, 3000, 3600)]
    result = _check(tmp_path, house, without=gone)
    assert _found(result) == {"walls_without_frame": 1}
    (wall,) = result["walls_without_frame"]
    assert wall["frame"] == "partly"
    (place,) = wall["places"]
    assert place["line"][0][0] == pytest.approx(100, abs=1)
    assert place["length_mm"] == 3000 - 45  # from the stud at 1200 to the one at 4200
    # A single stud that is missing is not worth a word, unless somebody asks for it
    one = {"without": ["west stud 1800"]}
    assert _found(_check(tmp_path, house, **one)) == {}
    assert _found(_check(tmp_path, house, {"stud_gap_mm": 700}, **one)) == {
        "walls_without_frame": 1
    }


def test_parts_outside_the_building(tmp_path: pathlib.Path, house: str):
    more = {
        "stud outside": _box(3000, -400, 45, 3045, -260, 2500),
        "through the roof": _box(4000, 2900, UP + H, 4045, 3040, UP + H + 2600),
        "post in the room": _box(3000, 3000, 45, 3045, 3140, 2500),
        "rafter end": _box(2000, -400, UP + H - 250, 2045, 200, UP + H - 100),
    }
    result = _check(tmp_path, house, more=more)
    assert _found(result) == {"frame_outside": 3}, result["frame_outside"]
    kinds = {f["object"]: (f["kind"], f["distance_mm"]) for f in result["frame_outside"]}
    assert kinds["stud outside"] == ("outside the walls", pytest.approx(400, abs=2))
    assert kinds["post in the room"][0] == "in a room, not in a wall"
    assert kinds["through the roof"][0] == "above the roof"


def test_openings(tmp_path: pathlib.Path, house: str):
    more = {"cripple": _box(5400, 30, 945, 5445, 170, 2100)}
    result = _check(tmp_path, house, without=["south header 1"], more=more)
    assert _found(result) == {"openings_without_header": 1, "openings_with_frame_in_them": 1}
    (opening,) = result["openings_without_header"]
    assert (opening["width_mm"], opening["sill_z"], opening["head_z"]) == (1800, 900, 2100)
    assert opening["line"] == [[4500, 100], [6300, 100]]
    assert result["openings_with_frame_in_them"][0]["parts"] == ["cripple"]


def test_a_header_in_two_pieces(tmp_path: pathlib.Path, house: str):
    halves = {
        "left half": _box(4455, 30, 2100, 5400, 170, 2300),
        "right half": _box(5400, 30, 2100, 6345, 170, 2300),
    }
    assert _found(_check(tmp_path, house, without=["south header 1"], more=halves)) == {}
    halves["right half"] = _box(5600, 30, 2100, 6345, 170, 2300)  # 200 mm of nothing between
    result = _check(tmp_path, house, without=["south header 1"], more=halves)
    assert _found(result) == {"openings_without_header": 1}


@pytest.mark.parametrize("angle", [30, -47.3])
def test_a_turned_building(tmp_path: pathlib.Path, angle: float):
    """The same answer, whichever way the building looks."""

    def check(frame: dict[str, dict[str, Any]]) -> dict[str, int]:
        turn = {
            "rotation": {"axis": [0, 0, 1], "angle_deg": angle},
            "translation": [5000, -3000, 0],
        }
        plan = {
            "units": "mm",
            "tags": [{"name": "Framing"}],
            "definitions": [{"name": "House", "parts": _house()}]
            + [{"name": name, "shapes": [shape]} for name, shape in frame.items()],
            "instances": [{"definition": "House", "name": "House", **turn}]
            + [{"definition": name, "name": name, "tag": "Framing", **turn} for name in frame],
        }
        built = file_build(plan, str(tmp_path / "turned.skp"), overwrite=True)
        assert "error" not in built, built
        return _found(frame_check(str(tmp_path / "turned.skp")))

    assert check(_frame()) == {}
    assert check(_frame(without=["inside"])) == {"walls_without_frame": 1}
    assert check(_frame(without=["south header 1"])) == {"openings_without_header": 1}
    outside = {"lost": _box(3000, -400, 45, 3045, -260, 2500)}
    assert check(_frame(more=outside)) == {"frame_outside": 1}


def test_a_wall_with_a_thick_pier(tmp_path: pathlib.Path):
    """One thick place does not take the whole wall out of the comparison."""
    outline = [[0, 0], [4000, 0], [4000, 900], [3200, 900], [3200, 120], [0, 120]]
    shape = {"type": "extrude", "points": outline, "height": 2700}
    plan = {
        "units": "mm",
        "tags": [{"name": "Walls"}, {"name": "Framing"}],
        "definitions": [
            {"name": "Wall", "shapes": [shape]},
            {"name": "Stud", "shapes": [_box(100, 20, 0, 145, 110, 2700)]},
        ],
        "instances": [
            {"definition": "Wall", "name": "Wall", "tag": "Walls"},
            {"definition": "Stud", "name": "Stud", "tag": "Framing"},
        ],
    }
    built = file_build(plan, str(tmp_path / "pier.skp"), overwrite=True)
    assert "error" not in built, built
    result = frame_check(str(tmp_path / "pier.skp"))
    assert result["compared"]["walls"] == 1
    assert [w["frame"] for w in result["walls_without_frame"]] == ["partly"]


def test_a_sheet_over_the_stair(tmp_path: pathlib.Path, house: str):
    sheets = {"sheet": _box(200, 2600, UP - 22, 4800, 5000, UP)}
    result = _check(tmp_path, house, more=sheets)
    assert _found(result) == {"covered_floor_openings": 2}
    hole, stair = result["covered_floor_openings"]
    assert (hole["kind"], hole["covered_percent"], hole["parts"]) == (
        "hole in the floor",
        100,
        ["sheet"],
    )
    assert (stair["kind"], stair["parts"]) == ("stair", ["sheet"])
    beside = {"sheet": _box(200, 200, UP - 22, 4800, 3400, UP)}
    assert _found(_check(tmp_path, house, more=beside)) == {}


def test_what_was_not_checked_is_said(tmp_path: pathlib.Path, house: str):
    bare = [p for p in _house() if p["type"] in ("wall", "floor") and p["name"] != "Upper"]
    del bare[0]["openings"]
    path = _save(tmp_path / "bare.skp", bare, None)
    result = _check(tmp_path, path)
    assert result["status"] == "partly_checked"
    assert set(result["not_checked"]) == {"openings", "roof", "floor_openings"}
    result = _check(tmp_path, house, {"wall_tags": ["Party walls"]})
    assert result["status"] == "nothing_checked"
    assert "No wall was found in the building with the tag Party walls." in result["notes"]
    result = _check(tmp_path, house, {"ignore_tags": ["Roof"]})
    assert result["status"] == "partly_checked"
    assert result["ignored"]["tags"] == {"Roof": 1}


def test_a_frame_in_another_place(tmp_path: pathlib.Path, house: str):
    moved = frame_check(
        house, _save(tmp_path / "f.skp", None, _frame()), frame_offset_mm=[30000, 0, 0]
    )
    assert moved["status"] == "nothing_checked"
    assert moved["frame_bounds_mm"][0][0] == 30000
    assert any("frame_offset_mm" in n for n in moved["notes"])


def test_command_line_and_tool(
    tmp_path: pathlib.Path,
    house: str,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    frame = _save(tmp_path / "frame.skp", None, _frame(without=["inside", "south header 1"]))
    monkeypatch.setattr("sys.argv", ["saie", "file", "frame", house, frame])
    sb.main()
    text = capsys.readouterr().out
    assert "Walls without a frame: 1" in text and "3800 of 3800 mm" in text
    assert "Openings without a header: 1" in text and "1800 mm wide at [4500.0, 100.0]" in text
    monkeypatch.setattr("sys.argv", [*sys.argv, "--json", "--max-results", "1"])
    sb.main()
    told = json.loads(capsys.readouterr().out)
    assert told == json.loads(server.frame_check(house, frame, max_results=1))
    assert _found(told) == {"walls_without_frame": 1, "openings_without_header": 1}


def test_wrong_values(tmp_path: pathlib.Path, house: str):
    assert "stud_gap_mm" in frame_check(house, house, stud_gap_mm=0)["error"]
    assert "frame_offset_mm" in frame_check(house, house, frame_offset_mm=[1, 2])["error"]
    assert "error" in frame_check(str(tmp_path / "none.skp"))
