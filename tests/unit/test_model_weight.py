"""How much SketchUp has to draw: every copy counts, the size of the file does not."""

from __future__ import annotations

import json
import subprocess
import sys

from su_mcp_bridge.core import model_weight
from su_mcp_bridge.core.file_mode import file_build, file_info
from su_mcp_bridge.core.file_view import file_view
from su_mcp_bridge.core.model_weight import Part, face_triangles, weigh


def _window_plan(columns: int, rows: int) -> dict:
    """A pane inside a window, and the window many times on a facade."""
    return {
        "units": "mm",
        "definitions": [
            {
                "name": "Pane",
                "shapes": [{"type": "cylinder", "radius": 50, "height": 10, "segments": 24}],
            },
            {
                "name": "Window",
                "shapes": [{"type": "box", "size": [500, 50, 900]}],
                "instances": [
                    {"definition": "Pane", "translation": [100, 0, 100]},
                    {"definition": "Pane", "translation": [100, 0, 400]},
                ],
            },
        ],
        "instances": [
            {
                "definition": "Window",
                "array": {
                    "type": "grid",
                    "counts": [columns, 1, rows],
                    "steps": [[1000, 0, 0], [0, 1000, 0], [0, 0, 2000]],
                },
            }
        ],
    }


def test_triangles_of_a_face():
    assert face_triangles([3]) == 1
    assert face_triangles([4]) == 2
    assert face_triangles([4, 4]) == 8  # with a hole
    assert face_triangles([]) == 0


def test_copies_inside_copies_are_multiplied():
    parts = {
        "root": Part("root", 1, ["house"] * 10),
        "house": Part("House", 100, ["window"] * 20),
        "window": Part("Window", 30, []),
        "unused": Part("Unused", 999, []),
    }
    weight = weigh(parts, "root")
    assert weight["triangles_with_copies"] == 1 + 10 * 100 + 200 * 30
    assert weight["triangles_stored"] == 131
    assert weight["heaviest"][0] == {
        "definition": "Window",
        "triangles_each": 30,
        "copies": 200,
        "triangles": 6000,
        "share_percent": 85.7,
    }


def test_huge_numbers_of_copies_and_faulty_files_take_no_time():
    parts = {i: Part(str(i), 1, [i + 1] * 10) for i in range(2000)}
    parts[2000] = Part("last", 1, [])
    assert weigh(parts, 0)["triangles_with_copies"] == (10**2001 - 1) // 9
    looped = {0: Part("a", 1, [1, 1, 7]), 1: Part("b", 2, [0, 1])}  # 7 is missing
    assert weigh(looped, 0)["triangles_with_copies"] == 5
    assert weigh({0: Part("empty", 0, [])}, 0)["heaviest"] == []


def test_build_and_info_agree_with_the_picture(tmp_path):
    out = tmp_path / "facade.skp"
    built = file_build(plan=_window_plan(4, 3), out_path=str(out))
    assert built["status"] == "built", built
    weight = built["weight"]
    assert weight["heaviest"][0]["definition"] == "Pane"
    assert weight["heaviest"][0]["copies"] == 24
    assert not weight["heavy"]
    assert not [w for w in built["warnings"] if "Heavy" in w]
    info = file_info(str(out))
    assert info["weight"] == weight
    assert info["warnings"] == []
    seen = file_view(str(out), max_triangles=1)
    assert seen["total_triangles"] == weight["triangles_with_copies"]


def test_a_heavy_model_is_built_and_named(tmp_path, monkeypatch):
    monkeypatch.setattr(model_weight, "HEAVY_TRIANGLES", 1000)
    plan = _window_plan(4, 3)
    dry = file_build(plan=plan, dry_run=True)
    out = tmp_path / "facade.skp"
    built = file_build(plan=plan, out_path=str(out))
    assert dry["status"] == "valid" and built["status"] == "built"
    assert out.exists()
    for reply in (dry, built, file_info(str(out))):
        assert reply["weight"]["heavy"]
        (warning,) = [w for w in reply["warnings"] if w.startswith("Heavy model")]
        assert "'Pane' with 92 triangles x 24" in warning


def test_the_command_line_shows_it(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(_window_plan(2, 1)), encoding="utf-8")
    out = tmp_path / "facade.skp"
    for args in (["build", str(plan), str(out)], ["info", str(out)]):
        done = subprocess.run(
            [sys.executable, "-m", "su_mcp_bridge.cli.sb", "file", *args],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        assert "392 triangles with all copies" in done.stdout
