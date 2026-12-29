"""The live clash check: file_check on a temporary copy of the open model."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import shutil
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from su_mcp_bridge.core.file_check import file_check
from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.mcp_server import server
from su_mcp_bridge.transport.ws_client import BridgeError


def _box(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> dict:
    return {"type": "box", "min": [x0, y0, z0], "max": [x1, y1, z1]}


FLOOR = _box(0, 0, -200, 8000, 6000, 0)
WALL = _box(0, 0, 0, 6000, 100, 2500)
CUPBOARD = _box(1000, 70, 0, 1600, 700, 2000)
# Two beams at 45 degrees, side by side with 200 mm between them. Their boxes overlap.
BEAMS = [
    {
        "type": "extrude",
        "points": [[x, 1000, 0], [x + 2000, 3000, 0], [x + 2000, 3100, 0], [x, 1100, 0]],
        "vector": [0, 0, 200],
    }
    for x in (1000, 1300)
]


def _model(folder: pathlib.Path, parts: dict[str, dict], ids: tuple[str, ...] = ()) -> str:
    plan = {
        "units": "mm",
        "definitions": [{"name": name, "shapes": [shape]} for name, shape in parts.items()],
        "instances": [
            {"definition": name, "name": name}
            | ({"attributes": {"su_mcp_bridge": {"ai_id": f"ID_{name}"}}} if name in ids else {})
            for name in parts
        ],
    }
    out = folder / "open_model.skp"
    result = file_build(plan, str(out))
    assert "error" not in result, result
    return str(out)


class _SketchUp:
    """Answers like the plugin, with *model* as the open document."""

    def __init__(self, model: str) -> None:
        self.model, self.methods, self.copies = model, [], []

    def __call__(self, method: str, params: Any = None, timeout: float | None = None) -> dict:
        self.methods.append(method)
        assert method == "lifecycle.save_copy", f"unexpected request: {method}"
        self.copies.append(pathlib.Path(params["path"]))
        shutil.copy(self.model, params["path"])
        return {"status": "saved", "path": params["path"]}


@pytest.fixture
def open_model(monkeypatch: pytest.MonkeyPatch):
    def start(model: str) -> _SketchUp:
        sketchup = _SketchUp(model)
        monkeypatch.setattr(server, "_call", sketchup)
        return sketchup

    return start


def test_a_model_drawn_by_hand_is_checked(tmp_path: pathlib.Path, open_model):
    """No object has an ai_id. The old check looked at none of them and said "clean"."""
    path = _model(tmp_path, {"floor": FLOOR, "wall": WALL, "cupboard": CUPBOARD})
    sketchup = open_model(path)
    result = json.loads(server.detect_clashes())
    assert (result["status"], result["objects_checked"]) == ("issues_found", 3)
    assert {result["clashes"][0]["a"], result["clashes"][0]["b"]} == {"wall", "cupboard"}
    assert "ai_ids" not in result
    # One request, which leaves the open model alone, and no copy left behind
    assert sketchup.methods == ["lifecycle.save_copy"]
    assert not sketchup.copies[0].parent.exists()


def test_turned_parts_with_overlapping_boxes_do_not_clash(tmp_path: pathlib.Path, open_model):
    parts = {"floor": FLOOR, "beam 1": BEAMS[0], "beam 2": BEAMS[1]}
    open_model(_model(tmp_path, parts, ids=("beam 1", "beam 2")))
    result = json.loads(server.detect_clashes())
    assert (result["status"], result["clash_count"]) == ("ok", 0)


@pytest.mark.parametrize("options", [{}, {"ignore_tags": ["Layer0"]}, {"tolerance_mm": 100}])
def test_the_same_result_as_the_file_check(tmp_path: pathlib.Path, open_model, options: dict):
    path = _model(tmp_path, {"floor": FLOOR, "wall": WALL, "cupboard": CUPBOARD}, ids=("wall",))
    open_model(path)
    live = json.loads(server.detect_clashes(**options))
    assert live.pop("checked_via") == "bridge_save_copy_and_openskp"
    saved = file_check(path, **options)
    assert saved.pop("path")
    assert live == saved


def test_objects_are_named_with_their_ai_id(tmp_path: pathlib.Path, open_model):
    open_model(_model(tmp_path, {"floor": FLOOR, "wall": WALL, "cupboard": CUPBOARD}, ("wall",)))
    assert json.loads(server.detect_clashes())["ai_ids"] == {"wall": "ID_wall"}


@pytest.mark.parametrize("raises", [False, True])
def test_an_older_plugin_is_an_error_not_a_clean_model(raises: bool):
    from su_mcp_bridge.core.live_check import detect_clashes

    def send(method: str, params: Any) -> dict:
        if raises:
            raise BridgeError("Method not found: lifecycle.save_copy", code=-32601)
        return {"error": "Method not found: lifecycle.save_copy", "code": -32601}

    result = detect_clashes(send)
    assert result["code"] == -32601
    assert "Update the SAIE Ruby plugin" in result["error"]
    assert "status" not in result


def test_a_copy_that_was_not_written_is_an_error():
    from su_mcp_bridge.core.live_check import detect_clashes

    result = detect_clashes(lambda method, params: {"status": "saved", "path": params["path"]})
    assert "not found" in result["error"]
    assert "status" not in result


def test_the_command_line(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    from su_mcp_bridge.cli import sb

    class Client:
        send_request = staticmethod(
            _SketchUp(_model(tmp_path, {"floor": FLOOR, "wall": WALL, "box": CUPBOARD}, ("wall",)))
        )

        def disconnect(self) -> None:
            pass

    monkeypatch.setattr(sb, "_get_client", Client)
    monkeypatch.setattr("sys.argv", ["saie", "clash"])
    sb.main()
    text = capsys.readouterr().out
    assert "Status:    issues_found" in text
    assert "wall [ID_wall]" in text
    assert "clean" not in text


@pytest.mark.parametrize("name", ["agent", "ollama_agent"])
def test_the_agents_use_the_same_check(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    # The libraries of the AI services are optional, and nothing is asked of them here
    for library in ("anthropic", "openai"):
        if importlib.util.find_spec(library) is None:
            monkeypatch.setitem(sys.modules, library, SimpleNamespace(OpenAI=None))
    module = importlib.import_module(f"su_mcp_bridge.api_agent.{name}")
    monkeypatch.delitem(sys.modules, module.__name__)
    cls = module.OllamaAgent if name == "ollama_agent" else module.BuilderAgent
    agent = object.__new__(cls)

    class Bridge:
        is_connected = True
        send_request = staticmethod(
            _SketchUp(_model(tmp_path, {"floor": FLOOR, "wall": WALL, "box": CUPBOARD}))
        )

    agent._bridge = Bridge()
    result = json.loads(agent._execute_tool("detect_clashes", {"tolerance_mm": 5}))
    assert (result["status"], result["clash_count"]) == ("issues_found", 1)
