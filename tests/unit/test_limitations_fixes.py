"""tests/unit/test_limitations_fixes.py — Unit tests for ops.undo, port discovery, and openings.

Verifies:
  1. `ops.undo` Ruby registration, `undo` MCP tool, and `saie undo` CLI command
     (never calling `eval` or `ops.execute_ruby`).
  2. Bridge port discovery across `resolve_bridge_port()`, `SketchUpWSClient`,
     `saie-mcp` (`server._get_client`), and `saie` CLI (`sb._get_client`):
     explicit `port=` > `SKETCHUP_PORT` > `~/.su_mcp_port` > `9876`, with invalid
     or out-of-range port files falling back cleanly to `9876`.
  3. `cut_opening(..., generate_frame="door"|"window")` and `cut_openings(...)`
     routing through `ops.opening.cut` and `ops.opening.batch_cut` with exact
     JSON-RPC method and params verification plus input validation.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from su_mcp_bridge.cli import sb as cli_sb
from su_mcp_bridge.mcp_server import server as mcp_server_mod
from su_mcp_bridge.transport.ws_client import (
    DEFAULT_BRIDGE_PORT,
    BridgeConnectionError,
    SketchUpWSClient,
    resolve_bridge_port,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _set_fake_home(monkeypatch: pytest.MonkeyPatch, fake_home: Path) -> None:
    """Point `os.path.expanduser('~')` at *fake_home* across Windows and POSIX."""
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))


# ---------------------------------------------------------------------------
# 1. ops.undo — Ruby registration, MCP tool, and CLI
# ---------------------------------------------------------------------------


def test_ruby_plugin_registers_ops_undo():
    """Verify ruby_plugin/ registers ops.undo via Ops::Lifecycle.undo (Sketchup.undo)."""
    main_rb = (REPO_ROOT / "ruby_plugin" / "su_mcp_bridge" / "main.rb").read_text(encoding="utf-8")
    lifecycle_rb = (REPO_ROOT / "ruby_plugin" / "su_mcp_bridge" / "ops" / "lifecycle.rb").read_text(
        encoding="utf-8"
    )
    assert '"ops.undo"' in main_rb
    assert "Ops::Lifecycle.undo" in main_rb
    assert "def self.undo" in lifecycle_rb
    assert "Sketchup.undo" in lifecycle_rb
    assert '"error" => "undo failed:' in lifecycle_rb


def test_mcp_undo_calls_ops_undo_never_raw_ruby(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, dict[str, Any] | None]] = []

    def _fake_call(method: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        calls.append((method, params))
        assert method not in ("eval", "ops.execute_ruby"), f"Undo must never use {method!r}"
        return {"status": "undone"}

    monkeypatch.setattr(mcp_server_mod, "_call", _fake_call)

    res = json.loads(mcp_server_mod.undo())
    assert res == {"status": "undone"}
    assert calls == [("ops.undo", None)]


def test_cli_cmd_undo_calls_ops_undo_never_eval(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    sent: list[tuple[str, dict[str, Any] | None]] = []
    disconnected = {"count": 0}

    class _FakeClient:
        def send_request(self, method: str, params: dict[str, Any] | None = None):
            sent.append((method, params))
            assert method not in ("eval", "ops.execute_ruby")
            return {"status": "undone"}

        def disconnect(self) -> None:
            disconnected["count"] += 1

    monkeypatch.setattr(cli_sb, "_get_client", lambda: _FakeClient())

    cli_sb.cmd_undo(argparse.Namespace())
    out = capsys.readouterr().out
    assert "Undo: undone" in out
    assert sent == [("ops.undo", None)]
    assert disconnected["count"] == 1


def test_cli_cmd_undo_exits_nonzero_on_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    disconnected = {"count": 0}

    class _ErrorClient:
        def send_request(self, method: str, params: dict[str, Any] | None = None):
            assert method == "ops.undo"
            return {"error": "undo failed: nothing to undo"}

        def disconnect(self) -> None:
            disconnected["count"] += 1

    monkeypatch.setattr(cli_sb, "_get_client", lambda: _ErrorClient())

    with pytest.raises(SystemExit) as excinfo:
        cli_sb.cmd_undo(argparse.Namespace())
    assert excinfo.value.code == 1
    assert "undo failed" in capsys.readouterr().err
    assert disconnected["count"] == 1


# ---------------------------------------------------------------------------
# 2. Port discovery: explicit port= > SKETCHUP_PORT > ~/.su_mcp_port > 9876
# ---------------------------------------------------------------------------


def test_port_discovery_fallback_when_env_and_file_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _set_fake_home(monkeypatch, tmp_path)
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)

    assert resolve_bridge_port() == DEFAULT_BRIDGE_PORT == 9876
    client = SketchUpWSClient()
    assert client.port == 9876
    assert client.uri == "ws://127.0.0.1:9876"


def test_port_discovery_reads_port_file_when_env_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _set_fake_home(monkeypatch, tmp_path)
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)
    (tmp_path / ".su_mcp_port").write_text("9879\n", encoding="utf-8")

    assert resolve_bridge_port() == 9879
    client = SketchUpWSClient(host="localhost")
    assert client.port == 9879
    assert client.uri == "ws://localhost:9879"


@pytest.mark.parametrize("bad_content", ["", "   \n", "not-a-number", "0", "-42", "65536", "99999"])
def test_port_discovery_ignores_invalid_port_file_and_falls_back(
    bad_content: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _set_fake_home(monkeypatch, tmp_path)
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)
    (tmp_path / ".su_mcp_port").write_text(bad_content, encoding="utf-8")

    assert resolve_bridge_port() == 9876
    assert SketchUpWSClient().port == 9876


def test_port_discovery_env_overrides_port_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_fake_home(monkeypatch, tmp_path)
    (tmp_path / ".su_mcp_port").write_text("9879", encoding="utf-8")
    monkeypatch.setenv("SKETCHUP_PORT", "9881")

    assert resolve_bridge_port() == 9881
    assert SketchUpWSClient().port == 9881


def test_port_discovery_empty_env_falls_through_to_port_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _set_fake_home(monkeypatch, tmp_path)
    (tmp_path / ".su_mcp_port").write_text("9880", encoding="utf-8")
    monkeypatch.setenv("SKETCHUP_PORT", "   ")

    assert resolve_bridge_port() == 9880
    assert SketchUpWSClient().port == 9880


def test_port_discovery_explicit_port_arg_wins_over_env_and_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _set_fake_home(monkeypatch, tmp_path)
    (tmp_path / ".su_mcp_port").write_text("9879", encoding="utf-8")
    monkeypatch.setenv("SKETCHUP_PORT", "9881")

    assert resolve_bridge_port(9883) == 9883
    client = SketchUpWSClient(port=9883)
    assert client.port == 9883
    assert client.uri == "ws://127.0.0.1:9883"


def test_mcp_server_and_cli_get_client_port_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Both saie-mcp (`server._get_client`) and `saie` CLI (`sb._get_client`) read ~/.su_mcp_port."""
    _set_fake_home(monkeypatch, tmp_path)
    (tmp_path / ".su_mcp_port").write_text("9878\n", encoding="utf-8")
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)
    monkeypatch.setenv("SKETCHUP_HOST", "127.0.0.1")

    # Stub connect() so no socket is opened
    monkeypatch.setattr(SketchUpWSClient, "connect", lambda self: None)

    # 1. MCP server reads ~/.su_mcp_port when SKETCHUP_PORT is unset
    monkeypatch.setattr(mcp_server_mod, "_client", None)
    mcp_client = mcp_server_mod._get_client()
    assert mcp_client.port == 9878
    assert mcp_client.uri == "ws://127.0.0.1:9878"

    # 2. CLI reads ~/.su_mcp_port when SKETCHUP_PORT is unset
    cli_client = cli_sb._get_client()
    assert cli_client.port == 9878
    assert cli_client.uri == "ws://127.0.0.1:9878"

    # 3. Explicit SKETCHUP_PORT overrides ~/.su_mcp_port in both MCP server and CLI
    monkeypatch.setenv("SKETCHUP_PORT", "9884")
    monkeypatch.setattr(mcp_server_mod, "_client", None)
    assert mcp_server_mod._get_client().port == 9884
    assert cli_sb._get_client().port == 9884

    # 4. Missing ~/.su_mcp_port + unset SKETCHUP_PORT falls back to 9876 in both
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)
    (tmp_path / ".su_mcp_port").unlink()
    monkeypatch.setattr(mcp_server_mod, "_client", None)
    assert mcp_server_mod._get_client().port == 9876
    assert cli_sb._get_client().port == 9876


# ---------------------------------------------------------------------------
# 3. Openings: generate_frame on cut_opening + cut_openings (ops.opening.batch_cut)
# ---------------------------------------------------------------------------


def test_cut_opening_params_with_and_without_generate_frame(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, dict[str, Any] | None]] = []

    def _fake_call(method: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        calls.append((method, params))
        return {
            "ai_id": (params or {}).get("ai_id"),
            "wall_id": (params or {}).get("wall_id"),
            "status": "cut",
        }

    monkeypatch.setattr(mcp_server_mod, "_call", _fake_call)

    # Without generate_frame: key is omitted
    res_plain = json.loads(
        mcp_server_mod.cut_opening("OP_1", "W_SOUTH", offset_mm=1000, width_mm=900, height_mm=2100)
    )
    assert res_plain["status"] == "cut"
    assert calls[-1] == (
        "ops.opening.cut",
        {
            "ai_id": "OP_1",
            "wall_id": "W_SOUTH",
            "offset_mm": 1000,
            "width_mm": 900,
            "height_mm": 2100,
            "sill_mm": 0,
        },
    )

    # With generate_frame="door"
    res_door = json.loads(
        mcp_server_mod.cut_opening(
            "DOOR_1",
            "W_SOUTH",
            offset_mm=1200,
            width_mm=900,
            height_mm=2100,
            sill_mm=0,
            generate_frame="door",
        )
    )
    assert res_door["status"] == "cut"
    assert calls[-1] == (
        "ops.opening.cut",
        {
            "ai_id": "DOOR_1",
            "wall_id": "W_SOUTH",
            "offset_mm": 1200,
            "width_mm": 900,
            "height_mm": 2100,
            "sill_mm": 0,
            "generate_frame": "door",
        },
    )

    # With generate_frame="window"
    res_win = json.loads(
        mcp_server_mod.cut_opening(
            "WIN_1",
            "W_EAST",
            offset_mm=1500,
            width_mm=1200,
            height_mm=1200,
            sill_mm=900,
            generate_frame="window",
        )
    )
    assert res_win["status"] == "cut"
    assert calls[-1] == (
        "ops.opening.cut",
        {
            "ai_id": "WIN_1",
            "wall_id": "W_EAST",
            "offset_mm": 1500,
            "width_mm": 1200,
            "height_mm": 1200,
            "sill_mm": 900,
            "generate_frame": "window",
        },
    )

    # Invalid generate_frame fails before calling the bridge
    calls_before = len(calls)
    res_bad = json.loads(
        mcp_server_mod.cut_opening(
            "BAD_1",
            "W_EAST",
            offset_mm=500,
            width_mm=900,
            height_mm=1200,
            generate_frame="arch",
        )
    )
    assert "error" in res_bad and "generate_frame" in res_bad["error"]
    assert len(calls) == calls_before


def test_cut_openings_sends_single_ops_opening_batch_cut(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, dict[str, Any] | None]] = []

    def _fake_call(method: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        calls.append((method, params))
        openings_in = (params or {}).get("openings", [])
        return {
            "wall_id": (params or {}).get("wall_id"),
            "openings": [{"ai_id": o.get("ai_id", "auto"), "status": "cut"} for o in openings_in],
            "status": "batch_cut",
            "count": len(openings_in),
        }

    monkeypatch.setattr(mcp_server_mod, "_call", _fake_call)

    res = json.loads(
        mcp_server_mod.cut_openings(
            wall_id="W_SOUTH",
            openings=[
                {
                    "ai_id": "DOOR_MAIN",
                    "offset_mm": 800,
                    "width_mm": 900,
                    "height_mm": 2100,
                    "sill_mm": 0,
                    "generate_frame": "door",
                },
                {
                    "ai_id": "WIN_LEFT",
                    "offset_mm": 2400,
                    "width_mm": 1200,
                    "height_mm": 1200,
                    "sill_mm": 900,
                    "generate_frame": "window",
                },
                {
                    "offset_mm": 4200,
                    "width_mm": 1000,
                    "height_mm": 1200,
                    "sill_mm": 900,
                },
            ],
            tags=["Exterior"],
        )
    )
    assert res["status"] == "batch_cut"
    assert res["count"] == 3
    assert len(calls) == 1
    assert calls[0] == (
        "ops.opening.batch_cut",
        {
            "wall_id": "W_SOUTH",
            "openings": [
                {
                    "ai_id": "DOOR_MAIN",
                    "offset_mm": 800.0,
                    "width_mm": 900.0,
                    "height_mm": 2100.0,
                    "sill_mm": 0.0,
                    "generate_frame": "door",
                },
                {
                    "ai_id": "WIN_LEFT",
                    "offset_mm": 2400.0,
                    "width_mm": 1200.0,
                    "height_mm": 1200.0,
                    "sill_mm": 900.0,
                    "generate_frame": "window",
                },
                {
                    "offset_mm": 4200.0,
                    "width_mm": 1000.0,
                    "height_mm": 1200.0,
                    "sill_mm": 900.0,
                },
            ],
            "tags": ["Exterior"],
        },
    )


@pytest.mark.parametrize(
    "wall_id,openings",
    [
        ("", [{"offset_mm": 500, "width_mm": 900, "height_mm": 2100}]),
        ("W1", []),
        ("W1", ["not-a-dict"]),
        ("W1", [{"offset_mm": 500, "width_mm": 900, "height_mm": 2100, "extra": 1}]),
        ("W1", [{"offset_mm": 500, "width_mm": 900}]),  # missing height_mm
        ("W1", [{"offset_mm": 500, "width_mm": 0, "height_mm": 2100}]),  # width <= 0
        ("W1", [{"offset_mm": float("nan"), "width_mm": 900, "height_mm": 2100}]),
        ("W1", [{"offset_mm": True, "width_mm": 900, "height_mm": 2100}]),
        ("W1", [{"offset_mm": 500, "width_mm": 900, "height_mm": 2100, "generate_frame": "arch"}]),
        ("W1", [{"ai_id": "  ", "offset_mm": 500, "width_mm": 900, "height_mm": 2100}]),
    ],
)
def test_cut_openings_validation_rejects_bad_input_without_calling_bridge(
    wall_id: str, openings: list[Any], monkeypatch: pytest.MonkeyPatch
):
    called = {"n": 0}

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        called["n"] += 1
        raise AssertionError("Bridge should not be called on invalid cut_openings input")

    monkeypatch.setattr(mcp_server_mod, "_call", _forbid)
    res = json.loads(mcp_server_mod.cut_openings(wall_id=wall_id, openings=openings))
    assert "error" in res
    assert called["n"] == 0


def test_call_says_what_to_do_when_sketchup_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """SketchUp closed: an answer that names the way out, not a bare exception."""

    def _closed() -> None:
        raise BridgeConnectionError("connection refused")

    monkeypatch.setattr(mcp_server_mod, "_get_client", _closed)
    res = mcp_server_mod._call("system.ping")
    assert "Cannot connect to SketchUp" in res["error"]
    assert "file_build" in res["error"]
    assert res["detail"] == "connection refused"
