"""A file_build plan put straight into the open model. The plugin's half is in tests/ruby."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from su_mcp_bridge.core.file_mode import file_info
from su_mcp_bridge.mcp_server import server

PLAN = {
    "units": "mm",
    "materials": [{"name": "Oak", "color": "#B98A5A"}],
    "parts": [
        {
            "type": "stair",
            "name": "Stair",
            "rise": 2700,
            "start": [0, 0],
            "direction": [1, 0],
            "material": "Oak",
        }
    ],
}


class _SketchUp:
    """Answers like the plugin and looks at the file while it is there."""

    def __init__(self, **reply: Any) -> None:
        self.reply = reply or {"status": "placed", "name": "House", "copies": 1}
        self.requests: list[tuple[str, dict]] = []
        self.path = pathlib.Path()

    def __call__(self, method: str, params: dict, timeout: float | None = None) -> dict:
        self.path = pathlib.Path(params["path"])
        assert file_info(str(self.path))["materials"]
        self.requests.append((method, {k: v for k, v in params.items() if k != "path"}))
        return self.reply


@pytest.fixture
def sketchup(monkeypatch: pytest.MonkeyPatch):
    def start(**reply: Any) -> _SketchUp:
        stand_in = _SketchUp(**reply)
        monkeypatch.setattr(server, "_call", stand_in)
        return stand_in

    return start


def _build(*args: Any, **kwargs: Any) -> dict:
    return json.loads(server.build_live(*args, **kwargs))


def test_the_file_is_sent_and_deleted(sketchup):
    stand_in = sketchup()
    reply = _build("House", PLAN)
    assert stand_in.requests == [
        ("ops.live_build.put", {"name": "House", "replace_changed": False})
    ]
    assert not stand_in.path.exists()
    assert reply["status"] == "placed" and reply["geometry_check"]["non_solid_count"] == 0
    assert any("16 steps" in note or "15 steps" in note for note in reply["notes"])
    assert str(stand_in.path.parent.name) not in json.dumps(reply)


def test_a_place_is_only_sent_when_given(sketchup):
    stand_in = sketchup()
    _build(" House ", PLAN, position_mm=[0, 0, 0], rotation_deg=0, replace_changed=True)
    assert stand_in.requests[0][1] == {
        "name": "House",
        "position_mm": [0, 0, 0],
        "rotation_deg": 0,
        "replace_changed": True,
    }


@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({"name": " ", "plan": PLAN}, "name is required"),
        ({"name": "A", "plan": PLAN, "position_mm": [1, 2]}, "three numbers"),
        ({"name": "A"}, "plan"),
        ({"name": "A", "plan": {"parts": [{"type": "stair", "rise": -1}]}}, "rise"),
    ],
)
def test_a_wrong_request_never_reaches_sketchup(sketchup, args: dict, words: str):
    stand_in = sketchup()
    assert words in _build(**args)["error"]
    assert stand_in.requests == []


def test_a_refusal_is_passed_on(sketchup):
    sketchup(error="'House' was changed by hand in SketchUp", changed_by_hand=1)
    assert _build("House", PLAN) == {
        "error": "'House' was changed by hand in SketchUp",
        "changed_by_hand": 1,
    }


def test_an_older_plugin(sketchup):
    sketchup(error="Method not found: ops.live_build.put", code=-32601)
    assert "install_plugin" in _build("House", PLAN)["error"]


def test_what_is_left_out_or_renamed_is_said(sketchup, tmp_path: pathlib.Path):
    sketchup(status="placed", name="House", copies=1, renamed_materials={"Oak": "Oak1"})
    scenes = [{"name": "A", "eye": [0, -9000, 3000], "target": [0, 0, 0]}]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({**PLAN, "scenes": scenes}), encoding="utf-8")
    notes = " ".join(_build("House", plan_path=str(path))["notes"])
    assert "scenes of the plan were not added" in notes and "'Oak1'" in notes
