"""tests/unit/test_tool_groups.py — The short tool list and its groups."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from su_mcp_bridge import __version__
from su_mcp_bridge.core.config import load_config
from su_mcp_bridge.mcp_server import server
from su_mcp_bridge.mcp_server.tool_groups import GROUP_OF, GROUPS, ToolError

mcp = server.mcp
ROOT = Path(__file__).resolve().parents[2]
ON_THEIR_OWN = {
    *("file_build", "file_view", "file_info", "file_tree", "file_inspect", "file_quantities"),
    *("file_compare", "file_export", "drawing_read", "drawing_view", "standards_lookup"),
    *("asset_fetch", "execute_ruby", "view_snapshot"),
}


@pytest.fixture(autouse=True)
def _short_list(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mcp, "tool_list", "short")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    """What would go to SketchUp."""
    calls: list[tuple[str, dict]] = []

    def call(method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        calls.append((method, params or {}))
        return {"status": "ok"}

    monkeypatch.setattr(server, "_call", call)
    return calls


def _tools() -> dict[str, Any]:
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


def _run(name: str, /, **arguments: Any) -> str:
    result = asyncio.run(mcp.call_tool(name, arguments))
    return getattr(result, "content", result)[0].text


def _refused(name: str, /, **arguments: Any) -> str:
    with pytest.raises(ToolError) as info:
        _run(name, **arguments)
    return str(info.value)


def test_short_list():
    assert set(_tools()) == ON_THEIR_OWN | set(GROUPS)


def test_every_tool_is_in_exactly_one_place(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mcp, "tool_list", "all")
    every = set(_tools())
    assert sum(len(g.actions) for g in GROUPS.values()) == len(GROUP_OF)
    assert every == ON_THEIR_OWN | set(GROUP_OF)
    assert not ON_THEIR_OWN & set(GROUP_OF)


def test_short_list_stays_short():
    sizes = [
        len(json.dumps(t.model_dump(by_alias=True, exclude_none=True))) for t in _tools().values()
    ]
    assert sum(sizes) < 38_000  # 77,000 for all


def test_reading_group_cannot_change_the_model():
    """An AI app may let sketchup_query run without asking."""
    for action in GROUPS["sketchup_query"].actions:
        code = inspect.getsource(getattr(server, action))
        for method in re.findall(r'_call\(\s*"([\w.]+)"', code):
            assert method in ("ping", "hello") or re.match(
                r"query\.|selection\.info|view\.(get_camera|stream\.status)|lifecycle\.(model_info|save_copy)",
                method,
            ), (action, method)


@pytest.mark.parametrize("action", sorted(GROUP_OF))
def test_action_names_every_value(action: str):
    line = next(
        row
        for row in _tools()[GROUP_OF[action]].description.splitlines()
        if row.startswith(f"- {action}(")
    )
    for name in inspect.signature(getattr(server, action)).parameters:
        assert re.search(rf"\b{name}\b", line)


@pytest.mark.parametrize("shape", ["object", "text", "beside"])
def test_values_reach_the_tool(shape: str, sent: list):
    values = {"ai_id": "W1", "centerline": [[0, 0], [5000, 0]], "height_mm": 2500}
    given = {"object": {"args": values}, "text": {"args": json.dumps(values)}, "beside": values}
    assert json.loads(_run("sketchup_edit", action="create_wall", **given[shape])) == {
        "status": "ok"
    }
    ((method, params),) = sent
    assert method == "ops.wall.create"
    assert params["centerline"] == [[0, 0], [5000, 0]] and params["height_mm"] == 2500


def test_action_without_values(sent: list):
    _run("sketchup_edit", action="undo")
    assert [m for m, _ in sent] == ["ops.undo"]


def test_a_tool_answers_to_its_own_name(sent: list):
    _run("delete_wall", ai_id="W1")
    assert sent == [("ops.wall.delete", {"ai_id": "W1"})]


def test_a_picture_comes_through(tmp_path: Path):
    """What a tool returns is passed on as it is."""
    plan = {"parts": [{"type": "floor", "outline": [[0, 0], [2000, 0], [2000, 2000], [0, 2000]]}]}
    out = tmp_path / "a.skp"
    assert json.loads(_run("file_build", plan=plan, out_path=str(out)))["status"] == "built"
    result = asyncio.run(
        mcp.call_tool("file_view", {"path": str(out), "width": 200, "height": 150})
    )
    assert "image" in [c.type for c in getattr(result, "content", result)]
    assert "vff" in _run("file_more", action="file_provenance", args={"path": str(out)})


def test_wrong_values_get_the_description(sent: list):
    text = _refused("sketchup_edit", action="create_wall", args={"ai_id": "W1"})
    assert "centerline: Field required" in text and "thickness_mm: float = 150" in text
    text = _refused("sketchup_edit", action="undo", args={"steps": 2})
    assert "undo does not take steps" in text
    # Also when every value has a default, where it would go unnoticed
    text = _refused("sketchup_view", action="capture_view", args={"view": "plan"})
    assert "does not take view" in text and "preset" in text
    assert "has to be an object" in _refused("sketchup_edit", action="undo", args=[1])
    assert "not valid JSON" in _refused("sketchup_edit", action="undo", args="{")
    assert sent == []


def test_wrong_place(sent: list):
    text = _refused("sketchup_query", action="clear_model")
    assert text == "'clear_model' is an action of sketchup_edit, not of sketchup_query"
    assert "call it directly" in _refused("sketchup_edit", action="execute_ruby")
    assert "Actions: file_check, file_walk, drawing_compare, " in _refused("check", action="stairs")
    assert "Actions: file_check, file_walk, drawing_compare, " in _refused("check")
    assert sent == []


def test_help():
    text = _run("sketchup_edit", action="help", args={"action": "cut_openings"})
    assert text.startswith("cut_openings(wall_id: str") and "sill_mm" in text
    assert "create_wall(" not in text
    text = _run("library", action="help")
    assert all(f"{action}(" in text for action in GROUPS["library"].actions)


def test_setting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.delenv("SAIE_MCP_TOOLS", raising=False)
    assert load_config(tmp_path / "none.toml").mcp.tools == "short"
    own = tmp_path / "saie.toml"
    own.write_text('[mcp]\ntools = "all"\n', encoding="utf-8")
    assert load_config(own).mcp.tools == "all"
    assert load_config(ROOT / "saie.toml").mcp.tools == "short"
    monkeypatch.setenv("SAIE_MCP_TOOLS", "all")
    cfg = load_config(ROOT / "saie.toml")
    monkeypatch.setattr("su_mcp_bridge.mcp_server.tool_groups.get_config", lambda: cfg)
    monkeypatch.setattr(mcp, "tool_list", None)
    assert len(_tools()) == 99
    cfg.mcp.tools = "everything"
    assert len(_tools()) == 20


@pytest.mark.parametrize(("flags", "count"), [([], 20), (["--tools", "all"], 99)])
def test_over_stdio(flags: list[str], count: int):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {k: v for k, v in os.environ.items() if k != "SAIE_MCP_TOOLS"}
    env["PYTHONPATH"] = str(ROOT / "src")

    async def run() -> None:
        params = StdioServerParameters(command=sys.executable, args=["-m", "saie", *flags], env=env)
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            about = await session.initialize()
            about = getattr(about, "server_info", None) or about.serverInfo
            assert about.version == __version__
            assert len((await session.list_tools()).tools) == count
            ask = {"action": "check_rules_list", "args": {"system": "masonry"}}
            result = await session.call_tool("check", ask)
            assert json.loads(result.content[0].text)["status"] == "ok"
            result = await session.call_tool("check_rules_list", {"system": "masonry"})
            assert json.loads(result.content[0].text)["status"] == "ok"
            result = await session.call_tool("check", {"action": "nope"})
            assert "Actions: file_check" in result.content[0].text
            assert getattr(result, "is_error", getattr(result, "isError", None))

    asyncio.run(run())


def test_server_input_is_out_of_the_way():
    """Descriptor 0 is free while the server reads, and in place again afterwards."""
    code = """
import os, sys
from su_mcp_bridge.mcp_server.tool_groups import private_stdin
with private_stdin():
    print(os.read(0, 9), sys.stdin.buffer.readline())
    import numpy
print(os.read(0, 4))
"""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    done = subprocess.run(
        [sys.executable, "-c", code], input=b"one\n", capture_output=True, env=env, timeout=60
    )
    assert done.stdout.split() == [b"b''", b"b'one\\n'", b"b''"], done.stderr
