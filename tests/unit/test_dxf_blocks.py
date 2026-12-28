"""DXF with blocks, and the question before a very large export."""

from __future__ import annotations

import itertools
import json
import pathlib
import re
from typing import Any

import ezdxf
import numpy as np
import pytest
from ezdxf.disassemble import recursive_decompose

from su_mcp_bridge.core import model_weight
from su_mcp_bridge.core.file_mode import file_build, file_export

# A body without any symmetry, so that a wrong turn or a wrong side shows
WEDGE = {
    "type": "extrude",
    "points": [[0, 0, 0], [400, 0, 0], [0, 200, 0]],
    "vector": [0, 0, 100],
}
PEG = {"type": "box", "min": [300, 0, 100], "max": [330, 20, 180]}
PLACES: dict[str, dict[str, Any]] = {
    "as it is": {},
    "turned": {"rotation": {"axis": [1, 2, 3], "angle_deg": 50}},
    "mirrored": {"scale": [-1, 1, 1]},
    "stretched": {"scale": [2, 0.5, 3], "rotation": {"axis": [0, 0, 1], "angle_deg": 30}},
    "skewed": {"matrix3x3": [1, 0.4, 0, 0, 1, 0.2, 0, 0, 1]},
    "far away": {"translation": [900_000_000, -700_000_000, 50_000]},
}


def _build(folder: pathlib.Path, plan: dict[str, Any]) -> str:
    out = folder / "model.skp"
    result = file_build({"units": "mm", **plan}, str(out))
    assert "error" not in result, result
    return str(out)


def _corners(model: str, folder: pathlib.Path, fmt: str) -> np.ndarray:
    """(n, 3, 3) corners of the triangles in the file, in mm."""
    out = folder / f"out.{fmt}"
    result = file_export(model, format=fmt, out_path=str(out), binary_stl=False)
    assert "error" not in result, result
    if fmt == "stl":
        found = re.findall(r"vertex (\S+) (\S+) (\S+)", out.read_text())
        triangles = np.array(found, dtype=float).reshape(-1, 3, 3).tolist()
    else:
        triangles = [
            [tuple(v.dxf.location) for v in face[:3]]
            for mesh in recursive_decompose(ezdxf.readfile(out).modelspace())
            for face in mesh.faces()
        ]
    return np.array(triangles)


def _farthest(one: np.ndarray, other: np.ndarray) -> float:
    """How far a triangle of one set is from the nearest of the other, whichever side it shows."""
    orders = [other[:, list(order)] for order in itertools.permutations(range(3))]
    gaps = [np.abs(one[:, None] - turned[None]).max(axis=(2, 3)) for turned in orders]
    return float(np.min(gaps, axis=(0, 2)).max())


@pytest.mark.parametrize("place", PLACES, ids=str)
@pytest.mark.parametrize("nested", [False, True])
def test_every_triangle_is_in_its_place(tmp_path: pathlib.Path, place: str, nested: bool):
    """The same triangles as in the STL, in which every copy is written out."""
    plan = {
        "definitions": [
            {"name": "peg", "shapes": [PEG]},
            {
                "name": "part",
                "shapes": [WEDGE],
                "instances": [
                    {"definition": "peg", "rotation": {"axis": [0, 0, 1], "angle_deg": 25}},
                    {"definition": "peg", "translation": [-50, 90, 5]},
                ],
            },
            {"name": "frame", "instances": [{"definition": "part", **PLACES[place]}]},
        ],
        "instances": [
            {"definition": "part", "translation": [0, 0, 9000]},
            {
                "definition": "frame",
                "scale": [1, 3, 1] if nested else 1,
                "rotation": {"axis": [0, 1, 0], "angle_deg": 70 if nested else 0},
            },
        ],
    }
    model = _build(tmp_path, plan)
    blocks, copies = _corners(model, tmp_path, "dxf"), _corners(model, tmp_path, "stl")
    assert blocks.shape == copies.shape
    assert max(_farthest(blocks, copies), _farthest(copies, blocks)) <= 0.1


def test_a_component_is_stored_once(tmp_path: pathlib.Path):
    plan = {
        "definitions": [
            {"name": "peg", "shapes": [{"type": "sphere", "center": [0, 0, 0], "radius": 50}]},
            {
                "name": 'chair: 18"',
                "shapes": [WEDGE],
                "instances": [
                    {"definition": "peg"},
                    {"definition": "peg", "translation": [9, 9, 9]},
                ],
            },
        ],
        "instances": [
            {
                "definition": 'chair: 18"',
                "array": {"type": "grid", "counts": [20, 20], "steps": [[900, 0, 0], [0, 900, 0]]},
            }
        ],
    }
    model = _build(tmp_path, plan)
    out = tmp_path / "chairs.dxf"
    result = file_export(model, format="dxf", out_path=str(out))
    doc = ezdxf.readfile(out)
    assert doc.audit().errors == []
    assert len(doc.modelspace().query("INSERT")) == 400
    assert len(doc.modelspace().query("POLYLINE")) == 0
    own = [b for b in doc.blocks if not b.name.startswith("*")]
    assert sorted(b.name for b in own) == ["chair_ 18_", "peg"]
    assert sum(len(b.query("POLYLINE")) for b in own) == 2
    assert result["size_bytes"] < 400_000


def test_tags_and_colours(tmp_path: pathlib.Path):
    plan = {
        "tags": [{"name": "Oak/Doors"}, {"name": "Later", "hidden": True}],
        "materials": [
            {"name": "Red", "color": [200, 10, 20]},
            {"name": "Glass", "color": [100, 150, 200], "opacity": 0.4},
        ],
        "definitions": [
            {"name": "red", "shapes": [{**WEDGE, "material": "Red"}]},
            {"name": "glass", "shapes": [{**WEDGE, "material": "Glass"}]},
            {"name": "plain", "shapes": [WEDGE]},
        ],
        "instances": [
            {"definition": "red", "tag": "Oak/Doors"},
            {"definition": "glass", "tag": "Later"},
            {"definition": "plain"},
            # The same component in another colour is another block
            {"definition": "plain", "material": "Red"},
        ],
    }
    out = tmp_path / "tags.dxf"
    assert "error" not in file_export(_build(tmp_path, plan), format="dxf", out_path=str(out))
    doc = ezdxf.readfile(out)
    inserts = list(doc.modelspace().query("INSERT"))
    assert [i.dxf.layer for i in inserts] == ["Oak_Doors", "Later", "0", "0"]
    assert doc.layers.get("Later").is_frozen()
    assert not doc.layers.get("Oak_Doors").is_frozen()
    meshes = [doc.blocks.get(i.dxf.name).query("POLYLINE").first for i in inserts]
    assert meshes[0].rgb == meshes[3].rgb == (200, 10, 20)
    assert meshes[1].rgb == (100, 150, 200)
    assert meshes[1].transparency == pytest.approx(0.6, abs=0.01)
    assert meshes[2].rgb != meshes[3].rgb


@pytest.fixture
def small_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_weight, "LARGE_EXPORT_MB", 1)


@pytest.fixture(scope="module")
def many(tmp_path_factory: pytest.TempPathFactory) -> str:
    """100 balls, one component."""
    ball = {"type": "sphere", "center": [0, 0, 0], "radius": 100}
    grid = {"type": "grid", "counts": [10, 10], "steps": [[300, 0, 0], [0, 300, 0]]}
    plan = {
        "definitions": [{"name": "ball", "shapes": [ball]}],
        "instances": [{"definition": "ball", "array": grid}],
    }
    return _build(tmp_path_factory.mktemp("many"), plan)


@pytest.mark.usefixtures("small_limit")
@pytest.mark.parametrize(
    ("fmt", "advice"),
    [
        ("obj", ["GLB with instanced=true", "DXF"]),
        ("ply", ["GLB with instanced=true", "DXF", "PLY with binary_ply=true"]),
        ("glb", ["GLB with instanced=true", "DXF"]),
    ],
)
def test_a_very_large_file_is_asked_for_twice(
    many: str, tmp_path: pathlib.Path, fmt: str, advice: list[str]
):
    out = tmp_path / "new" / f"balls.{fmt}"
    refused = file_export(many, format=fmt, out_path=str(out))
    assert refused["error"].startswith(f"Not written: this {fmt.upper()} would be about ")
    assert "allow_large" in refused["error"]
    assert [s.split(" (")[0].split(":")[0] for s in refused["suggestions"]] == advice
    assert not out.parent.exists()
    written = file_export(many, format=fmt, out_path=str(out), allow_large=True)
    assert written["status"] == "exported"
    # The estimate is good enough to choose by
    size = written["size_bytes"] / 1e6
    assert size / 2 < refused["estimated_size_mb"] < size * 2


@pytest.mark.usefixtures("small_limit")
def test_the_better_choices_are_written(many: str, tmp_path: pathlib.Path):
    for fmt, options in (("dxf", {}), ("glb", {"instanced": True})):
        out = tmp_path / f"balls.{fmt}"
        result = file_export(many, format=fmt, out_path=str(out), **options)
        assert result["status"] == "exported", result
        assert result["size_bytes"] < 1_000_000


@pytest.mark.usefixtures("small_limit")
def test_the_question_in_mcp_and_on_the_command_line(
    many: str,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    from su_mcp_bridge.cli import sb
    from su_mcp_bridge.mcp_server import server

    out = str(tmp_path / "balls.obj")
    assert "Not written" in json.loads(server.file_export(many, "obj", out_path=out))["error"]
    command = ["saie", "file", "export", many, "--format", "obj", "-o", out]
    monkeypatch.setattr("sys.argv", command)
    with pytest.raises(SystemExit) as stop:
        sb.main()
    assert stop.value.code == 1
    assert "--allow-large" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", [*command, "--allow-large"])
    sb.main()
    assert "Exported OBJ" in capsys.readouterr().out
