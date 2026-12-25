"""drawing_view and drawing_compare: sheets drawn here, so every position is known."""

from __future__ import annotations

import io
import json
import math
import pathlib
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw

from su_mcp_bridge.core.drawing_compare import drawing_compare
from su_mcp_bridge.core.drawing_view import Calibration, Sheet, drawing_view
from su_mcp_bridge.core.file_mode import file_build

DPI = 400
# A house of 8 x 6 m with walls of 300, a cross wall at x = 5000 and a door in it
WALLS = [
    [(0, 0), (8000, 0), (8000, 6000), (0, 6000)],
    [(300, 300), (4900, 300), (4900, 2000), (5100, 2000), (5100, 300), (7700, 300)]
    + [(7700, 5700), (5100, 5700), (5100, 2900), (4900, 2900), (4900, 5700), (300, 5700)],
]
SOLIDS = {
    "south": [0, 0, 8000, 300],
    "north": [0, 5700, 8000, 6000],
    "west": [0, 300, 300, 5700],
    "east": [7700, 300, 8000, 5700],
    "cross 1": [4900, 300, 5100, 2000],
    "cross 2": [4900, 2900, 5100, 5700],
}


def _place(point: tuple[float, float], turn: float = 0.0, stretch: float = 1.0) -> list[float]:
    """Where a point of the house is on the sheet, in mm of paper, at 1:50."""
    x, y = point[0] / 50 * stretch, -point[1] / 50
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    return [40 + c * x + s * y, 190 - s * x + c * y]


def _sheet(
    tmp_path: pathlib.Path, *, turn: float = 0.0, stretch: float = 1.0, fill: bool = False
) -> str:
    image = Image.new("L", (round(260 / 25.4 * DPI), round(220 / 25.4 * DPI)), 255)
    draw = ImageDraw.Draw(image)

    def pixel(point: tuple[float, float]) -> tuple[float, float]:
        x, y = _place(point, turn, stretch)
        return x / 25.4 * DPI, y / 25.4 * DPI

    rings = [[pixel(p) for p in ring] for ring in WALLS]
    if fill:
        draw.polygon(rings[0], fill=0)
        draw.polygon(rings[1], fill=255)
    else:
        for ring in rings:
            draw.line([*ring, ring[0]], fill=0, width=4)
    path = tmp_path / "plan.tif"
    image.convert("1").save(path, dpi=(DPI, DPI), compression="group4")
    return str(path)


def _model(tmp_path: pathlib.Path, move_cross: float = 0.0) -> str:
    definitions = []
    for name, (x0, y0, x1, y1) in SOLIDS.items():
        shift = move_cross if name.startswith("cross") else 0
        box = {"type": "box", "min": [x0 + shift, y0, 0], "max": [x1 + shift, y1, 2700]}
        definitions.append({"name": name, "shapes": [box]})
    plan = {
        "units": "mm",
        "tags": [{"name": "Walls"}, {"name": "Cross"}],
        "definitions": definitions,
        "instances": [
            {"definition": n, "name": n, "tag": "Cross" if n.startswith("cross") else "Walls"}
            for n in SOLIDS
        ],
    }
    out = tmp_path / "house.skp"
    result = file_build(plan, str(out), overwrite=True)
    assert "error" not in result, result
    return str(out)


def _known(*points: tuple[float, float], **how: float) -> dict[str, Any]:
    return {"points": [{"sheet": _place(p, **how), "model": list(p)} for p in points]}


CORNERS = ((0, 0), (8000, 0), (8000, 6000), (0, 6000))


def test_sheet_size_and_region(tmp_path: pathlib.Path):
    path = _sheet(tmp_path)
    result = drawing_view(path, region=[30, 60, 130, 110], width=1000)
    assert result["sheet_mm"] == pytest.approx([260, 220], abs=0.1)
    assert Image.open(io.BytesIO(result["png_bytes"])).size == (1000, 500)
    assert result["grid"]["unit"].startswith("mm of paper")


def test_lines_have_exact_positions(tmp_path: pathlib.Path):
    result = drawing_view(
        _sheet(tmp_path), lines=True, calibration=_known((0, 0), (8000, 6000)), min_line_mm=20
    )
    assert result["calibration"]["scale"] == pytest.approx(50, abs=0.01)
    levels = sorted({x["model_from"][1] for x in result["lines"] if x["direction"] == "h"})
    places = sorted({x["model_from"][0] for x in result["lines"] if x["direction"] == "v"})
    assert levels == pytest.approx([0, 300, 5700, 6000], abs=4)
    assert places == pytest.approx([0, 300, 4900, 5100, 7700, 8000], abs=4)
    south = min(result["lines"], key=lambda x: (x["direction"], abs(x["model_from"][1])))
    assert south["model_to"][0] - south["model_from"][0] == pytest.approx(8000, abs=15)
    assert south["thick_mm"] == pytest.approx(4 / DPI * 25.4, abs=0.08)


def test_lines_of_a_crooked_scan(tmp_path: pathlib.Path):
    result = drawing_view(_sheet(tmp_path, turn=0.6), lines=True, min_line_mm=100)
    longest = result["lines"][0]
    assert longest["direction"] == "h"
    (x0, y0), (x1, y1) = longest["from"], longest["to"]
    assert math.degrees(math.atan2(y0 - y1, x1 - x0)) == pytest.approx(0.6, abs=0.03)
    assert x1 - x0 == pytest.approx(160, abs=0.5)


def test_calibration_takes_out_turn_and_stretch():
    how = {"turn": 1.5, "stretch": 1.02}
    fit = Calibration(_known(*CORNERS, **how))
    assert fit.describe()["largest_point_error_mm"] == 0
    assert fit.describe()["stretch_percent"] == pytest.approx(2, abs=0.1)
    there = fit.to_view(np.array([_place((3000, 1234), **how)]))
    assert there[0] == pytest.approx([3000, 1234], abs=0.01)
    assert fit.to_sheet(there)[0] == pytest.approx(_place((3000, 1234), **how), abs=1e-6)


def test_calibration_shows_a_wrong_point():
    spec = _known(*CORNERS)
    spec["points"][2]["model"][0] += 500
    found = Calibration(spec).describe()
    assert found["largest_point_error_mm"] == max(found["point_errors_mm"]) > 100


def test_a_hatched_sheet_is_said_to_prove_little(tmp_path: pathlib.Path):
    path, model, spec = _sheet(tmp_path), _model(tmp_path), _known(*CORNERS)
    assert not drawing_compare(path, model, spec, cut_mm=1200).get("notes")
    image = Image.open(path).convert("L")
    draw = ImageDraw.Draw(image)
    for k in range(0, max(image.size), 24):
        draw.line([(0, k), (image.width, k)], fill=0, width=2)
        draw.line([(k, 0), (k, image.height)], fill=0, width=2)
    path = str(tmp_path / "hatched.png")
    image.save(path, dpi=(DPI, DPI))
    (note,) = drawing_compare(path, model, spec, cut_mm=1200)["notes"]
    assert "lines nearly everywhere" in note


def test_calibration_of_one_point_with_scale():
    fit = Calibration({**_known((0, 0)), "scale": 50})
    assert fit.to_view(np.array([_place((8000, 6000))]))[0] == pytest.approx([8000, 6000])


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"points": []},
        {"points": [{"sheet": [0, 0], "model": [0, 0]}]},
        {"points": [{"sheet": [0, 0]}, {"sheet": [9, 9], "model": [0, 0]}]},
        {"points": [{"sheet": [5, 5], "model": [0, 0]}, {"sheet": [5, 5], "model": [9, 0]}]},
        {"points": [{"sheet": s, "model": s} for s in ([0, 0], [90, 0], [0, 90])]},
    ],
)
def test_calibration_that_cannot_be(bad: dict[str, Any], tmp_path: pathlib.Path):
    assert "error" in drawing_view(_sheet(tmp_path), calibration=bad)


@pytest.mark.parametrize("how", [{}, {"turn": 0.8, "stretch": 1.01}])
@pytest.mark.parametrize("fill", [False, True])
def test_a_right_model_fits(tmp_path: pathlib.Path, how: dict[str, float], fill: bool):
    result = drawing_compare(
        _sheet(tmp_path, fill=fill, **how), _model(tmp_path), _known(*CORNERS, **how), cut_mm=1200
    )
    assert result["on_a_line_percent"] >= 96
    # no line is drawn where the cross wall meets the outer walls, twice 200 mm of 63 m
    assert result["within_mm_percent"]["10"] == 99.4
    assert [e["tag"] for e in result["off"]] == ["Cross", "Cross"]
    assert result["by_chance_percent"]["on_a_line"] < 25
    assert result["edge_length_m"] == pytest.approx(28 + 25.2 - 2 * 0.2 + 2 * 4.5 + 0.4, abs=1.5)


def test_a_misplaced_wall_is_found_with_its_move(tmp_path: pathlib.Path):
    result = drawing_compare(
        _sheet(tmp_path), _model(tmp_path, move_cross=60), _known(*CORNERS), cut_mm=1200
    )
    shares = {t["tag"]: t["within_mm_percent"]["20"] for t in result["by_tag"]}
    assert shares["Walls"] > 95 and shares["Cross"] < 15
    long = [e for e in result["off"] if e["tag"] == "Cross" and e["distance_mm"]]
    assert long and all(e["move_mm"] == pytest.approx([-60, 0], abs=4) for e in long)


def _with_lines(path: str, tmp_path: pathlib.Path, *lines: tuple) -> str:
    image = Image.open(path).convert("L")
    draw = ImageDraw.Draw(image)
    for line in lines:
        draw.line([tuple(v / 25.4 * DPI for v in _place(p)) for p in line], fill=0, width=4)
    out = tmp_path / "more.png"
    image.save(out, dpi=(DPI, DPI))
    return str(out)


def test_what_the_model_leaves_out(tmp_path: pathlib.Path):
    sheet, model, spec = _sheet(tmp_path), _model(tmp_path), _known(*CORNERS)
    whole = drawing_compare(sheet, model, spec, cut_mm=1200)
    assert (whole["not_in_model"], whole["not_in_model_percent"]) == ([], 0)
    assert whole["drawn_line_m"] == pytest.approx(whole["edge_length_m"], abs=1)
    # Without the cross wall what is left still fits, but its lines are missing
    less = drawing_compare(sheet, model, spec, cut_mm=1200, hide_tags=["Cross"])
    assert less["within_mm_percent"]["10"] > 98
    assert less["not_in_model_percent"] > 10
    (first, second) = less["not_in_model"]
    assert first["length_m"] > second["length_m"]
    assert first["from"] == pytest.approx([4900, 2900], abs=10)
    assert first["to"] == pytest.approx([5100, 5700], abs=10)


def test_steps_below_the_cut_and_lines_outside_are_not_missing(tmp_path: pathlib.Path):
    model, spec = _model(tmp_path), _known(*CORNERS)
    outside = [((0, -900), (8000, -900)), ((9000, 0), (9000, 6000))]
    steps = [((1000, 1000 + 250 * i), (2000, 1000 + 250 * i)) for i in range(6)]
    sheet = _with_lines(_sheet(tmp_path), tmp_path, *outside, *steps)
    (found,) = drawing_compare(sheet, model, spec, cut_mm=1200)["not_in_model"]
    assert (found["lines"], found["length_m"]) == (6, pytest.approx(6, abs=0.1))
    assert [*found["from"], *found["to"]] == pytest.approx([1000, 1000, 2000, 2250], abs=10)
    # A stair that goes down from the floor, through a hole in it
    down = [
        {"type": "box", "min": [1000, 1000 + 250 * i, -2700], "max": [2000, 1250 + 250 * i, z]}
        for i, z in enumerate(range(-1000, -2000, -200))
    ]
    plan = {
        "units": "mm",
        "definitions": [
            {"name": n, "shapes": [{"type": "box", "min": [a, b, 0], "max": [c, d, 2700]}]}
            for n, (a, b, c, d) in SOLIDS.items()
        ]
        + [{"name": "down", "shapes": down}],
        "instances": [{"definition": n, "name": n} for n in (*SOLIDS, "down")],
    }
    out = tmp_path / "stairs.skp"
    assert "error" not in file_build(plan, str(out))
    assert drawing_compare(sheet, str(out), spec, cut_mm=1200)["not_in_model"] == []


def test_a_window_missing_in_an_elevation(tmp_path: pathlib.Path):
    def place(u: float, z: float) -> list[float]:
        return [40 + u / 50, 190 - z / 50]

    image = Image.new("L", (round(260 / 25.4 * DPI), round(220 / 25.4 * DPI)), 255)
    draw = ImageDraw.Draw(image)
    for x0, z0, x1, z1 in ((0, 0, 8000, 2700), (2000, 900, 3000, 2100)):
        ring = [place(x0, z0), place(x1, z0), place(x1, z1), place(x0, z1), place(x0, z0)]
        draw.line([(x / 25.4 * DPI, y / 25.4 * DPI) for x, y in ring], fill=0, width=4)
    path = tmp_path / "elevation.png"
    image.save(path, dpi=(DPI, DPI))
    points = [(0, 0), (8000, 0), (8000, 2700)]
    spec = {"points": [{"sheet": place(*p), "model": list(p)} for p in points]}
    result = drawing_compare(str(path), _model(tmp_path), spec, view="front")
    (window,) = result["not_in_model"]
    assert window["lines"] == 4
    assert [*window["from"], *window["to"]] == pytest.approx([2000, 900, 3000, 2100], abs=10)
    only = drawing_compare(str(path), _model(tmp_path), spec, view="front", tags=["Walls"])
    assert "not_in_model" not in only


def test_a_wrong_calibration_is_no_better_than_chance(tmp_path: pathlib.Path):
    spec = _known(*CORNERS)
    for point in spec["points"]:
        point["sheet"] = [point["sheet"][0] + 1.6, point["sheet"][1] + 1.6]
    result = drawing_compare(_sheet(tmp_path), _model(tmp_path), spec, cut_mm=1200)
    assert result["on_a_line_percent"] < 10
    assert result["typical_shift_mm"]["horizontal"] == pytest.approx(-80, abs=4)


@pytest.mark.parametrize("view", ["front", "back", "left", "right"])
def test_elevation(tmp_path: pathlib.Path, view: str):
    """The outline of the house, 2700 high; the inner walls are hidden behind it."""
    wide = 8000 if view in ("front", "back") else 6000
    mirrored = view in ("back", "left")

    def place(u: float, z: float) -> list[float]:
        return [40 + (wide - u if mirrored else u) / 50, 190 - z / 50]

    image = Image.new("L", (round(260 / 25.4 * DPI), round(220 / 25.4 * DPI)), 255)
    corners = [place(0, 0), place(wide, 0), place(wide, 2700), place(0, 2700)]
    pixels = [(x / 25.4 * DPI, y / 25.4 * DPI) for x, y in corners]
    ImageDraw.Draw(image).line([*pixels, pixels[0]], fill=0, width=4)
    path = tmp_path / "elevation.png"
    image.save(path, dpi=(DPI, DPI))
    points = [(0, 0), (wide, 0), (wide, 2700)]
    spec = {"points": [{"sheet": place(*p), "model": list(p)} for p in points]}
    # the ends of the outer walls show as lines in the side views and are not drawn
    tags = ["Walls"] if view in ("front", "back") else None
    result = drawing_compare(str(path), _model(tmp_path), spec, view=view, tags=tags)
    outline = 2 * (wide + 2700) / 1000
    assert result["within_mm_percent"]["10"] * result["edge_length_m"] / 100 == pytest.approx(
        outline, abs=0.3
    )
    assert "FRONT" in result["view"] or view != "front"


def test_a_tag_behind_other_parts_stays_hidden(tmp_path: pathlib.Path):
    points = [(0, 0), (6000, 0), (6000, 2700)]
    spec = {"points": [{"sheet": _place(p), "model": list(p)} for p in points]}
    sheet, model = _sheet(tmp_path), _model(tmp_path)
    hidden = drawing_compare(sheet, model, spec, view="right", tags=["Cross"])
    assert "Nothing of the model is in this view" in hidden["error"]
    open_view = {"view": "right", "tags": ["Cross"], "hide_tags": ["Walls"]}
    assert drawing_compare(sheet, model, spec, **open_view)["edge_length_m"] > 10


def test_wrong_values(tmp_path: pathlib.Path):
    sheet, model, spec = _sheet(tmp_path), _model(tmp_path), _known(*CORNERS)
    for more in ({"view": "iso_se"}, {"cut_mm": 9999}, {"good_mm": 0}, {"page": 2}):
        assert "error" in drawing_compare(sheet, model, spec, **more), more
    assert "error" in drawing_compare(sheet, model, spec, cut_mm=1200, region=[0, 0, 9, 9])
    assert "error" in drawing_compare(sheet, str(tmp_path / "no.skp"), spec)
    result = drawing_compare(sheet, model, spec, cut_mm=1200, hide_tags=["Trees"])
    assert result["notes"] == ["No such tag in the model: trees"]
    for more in ({"region": [5, 5, 5, 9]}, {"width": 10}, {"page": 0}, {"out_path": "a.jpg"}):
        assert "error" in drawing_view(sheet, **more), more
    assert "error" in drawing_view(model)


def test_pdf_page(tmp_path: pathlib.Path):
    pytest.importorskip("pypdfium2")
    path = tmp_path / "two.pdf"
    blank = Image.new("L", (1654, 1169), 255)
    drawn = blank.copy()
    ImageDraw.Draw(drawn).line([(200, 300), (1400, 300)], fill=0, width=4)
    blank.save(path, save_all=True, append_images=[drawn], resolution=200)
    sheet = Sheet(str(path), 2)
    assert (sheet.width_mm, sheet.height_mm) == pytest.approx((210, 148.5), abs=0.3)
    result = drawing_view(str(path), page=2, lines=True)
    (line,) = result["lines"]
    assert line["from"] == pytest.approx([200 / 200 * 25.4, 302 / 200 * 25.4], abs=0.3)
    part = drawing_view(str(path), page=2, region=[20, 30, 120, 50], lines=True)
    assert part["lines"][0]["from"][1] == pytest.approx(line["from"][1], abs=0.1)
    assert "error" in drawing_view(str(path), page=3)


def test_resolution_that_is_not_known(tmp_path: pathlib.Path):
    path = tmp_path / "photo.png"
    Image.new("RGB", (600, 300), "white").save(path)
    result = drawing_view(str(path))
    assert result["sheet_mm"] == pytest.approx([50.8, 25.4])
    assert "assumed" in result["notes"][0]


def test_command_line(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], monkeypatch):
    from su_mcp_bridge.cli import sb

    sheet, model = _sheet(tmp_path), _model(tmp_path)
    points = tmp_path / "points.json"
    points.write_text(json.dumps(_known(*CORNERS)), encoding="utf-8")
    out = tmp_path / "out" / "a.png"
    base = ["saie", "drawing"]
    monkeypatch.setattr(
        "sys.argv", [*base, "view", sheet, "--out", str(out), "--region", "0,0,90,90"]
    )
    sb.main()
    assert out.is_file() and "260 x 220 mm" in capsys.readouterr().out
    more = ["--calibration", str(points), "--cut-mm", "1200", "--json"]
    monkeypatch.setattr("sys.argv", [*base, "compare", sheet, model, *more])
    sb.main()
    assert json.loads(capsys.readouterr().out)["on_a_line_percent"] >= 98
