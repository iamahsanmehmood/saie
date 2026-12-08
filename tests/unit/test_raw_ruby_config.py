"""tests/unit/test_raw_ruby_config.py — Verify raw Ruby opt-in defaults and CLI help."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from saie.__main__ import build_parser as build_mcp_parser
from su_mcp_bridge.core import config as config_mod
from su_mcp_bridge.core.config import SaieConfig, get_config, load_config
from su_mcp_bridge.mcp_server import server as server_mod

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _reset_config_cache(monkeypatch):
    """Ensure each test gets a clean config cache and no leaked env overrides."""
    monkeypatch.delenv("SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC", raising=False)
    monkeypatch.delenv("SAIE_CONFIG", raising=False)
    config_mod._CACHED = None
    yield
    config_mod._CACHED = None


def test_dataclass_default_disables_raw_ruby():
    cfg = SaieConfig()
    assert cfg.experimental.enable_raw_ruby_exec is False


def test_bundled_saie_toml_disables_raw_ruby():
    cfg = load_config(REPO_ROOT / "saie.toml")
    assert cfg.experimental.enable_raw_ruby_exec is False


def test_ruby_config_default_disables_raw_ruby():
    rb_text = (REPO_ROOT / "ruby_plugin" / "su_mcp_bridge" / "config.rb").read_text(
        encoding="utf-8"
    )
    match = re.search(r"enable_raw_ruby_exec:\s*(true|false)", rb_text)
    assert match is not None
    assert match.group(1) == "false"


def test_execute_ruby_blocked_by_default_with_clear_opt_in_message():
    with patch.object(server_mod, "_call") as mock_call:
        raw = server_mod.execute_ruby("1 + 1")

    mock_call.assert_not_called()
    payload = json.loads(raw)
    assert "error" in payload
    err = payload["error"]
    assert "disabled" in err.lower()
    assert "enable_raw_ruby_exec = true" in err
    assert "SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true" in err


def test_execute_ruby_enabled_via_env_var(monkeypatch):
    monkeypatch.setenv("SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC", "true")
    get_config(reload=True)

    with patch.object(
        server_mod, "_call", return_value={"success": True, "result": "2"}
    ) as mock_call:
        raw = server_mod.execute_ruby("1 + 1")

    mock_call.assert_called_once_with("ops.execute_ruby", {"code": "1 + 1"})
    payload = json.loads(raw)
    assert payload == {"success": True, "result": "2"}


def test_execute_ruby_enabled_via_config_file(monkeypatch, tmp_path):
    cfg_file = tmp_path / "saie.toml"
    cfg_file.write_text("[experimental]\nenable_raw_ruby_exec = true\n", encoding="utf-8")
    monkeypatch.setenv("SAIE_CONFIG", str(cfg_file))
    get_config(reload=True)

    with patch.object(
        server_mod, "_call", return_value={"success": True, "result": "42"}
    ) as mock_call:
        raw = server_mod.execute_ruby("40 + 2")

    mock_call.assert_called_once_with("ops.execute_ruby", {"code": "40 + 2"})
    assert json.loads(raw)["result"] == "42"


def test_saie_mcp_parser_defaults_and_http_args():
    parser = build_mcp_parser()
    args = parser.parse_args([])
    assert args.transport == "stdio"

    sse_args = parser.parse_args(["--transport", "sse", "--host", "127.0.0.1", "--port", "8765"])
    assert sse_args.transport == "sse"
    assert sse_args.host == "127.0.0.1"
    assert sse_args.port == 8765

    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--help"])
    assert exc.value.code == 0
