"""An old plugin and a new package, or the other way round, never change a model."""

from __future__ import annotations

import json
import pathlib
import re
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from websockets.sync.server import serve

from su_mcp_bridge.mcp_server import server as mcp_server_mod
from su_mcp_bridge.transport import ws_client

OURS = ws_client.PROTOCOL_VERSION
Plugin = Callable[..., tuple[int, list[dict[str, Any]]]]


@pytest.fixture
def plugin() -> Iterator[Plugin]:
    """Start a plugin that answers "hello" with *replies*, one per connection."""
    servers = []

    def start(*replies: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
        seen: list[dict[str, Any]] = []
        connections = iter(replies)

        def talk(ws: Any) -> None:
            hello = next(connections, replies[-1])
            for raw in ws:
                msg = json.loads(raw)
                seen.append(msg)
                answer = hello if msg["method"] == "hello" else {"result": {"ok": True}}
                ws.send(json.dumps({"jsonrpc": "2.0", "id": msg["id"], **answer}))
                if msg["method"] == "ops.last":
                    return

        server = serve(talk, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.socket.getsockname()[1], seen

    yield start
    for server in servers:
        server.shutdown()


def _says(protocol: Any) -> dict[str, Any]:
    return {"result": {"protocol_version": protocol, "plugin_version": "1.0.0"}}


def _client(port: int) -> ws_client.SketchUpWSClient:
    client = ws_client.SketchUpWSClient(host="127.0.0.1", port=port, timeout=5.0)
    client._candidate_ports = [port]
    return client


@pytest.mark.parametrize(
    ("answer", "advice"),
    [
        (_says("1.0"), "install_plugin"),
        (_says(OURS - 1), "install_plugin"),
        ({"result": {}}, "install_plugin"),
        ({"error": {"code": -32601, "message": "Method not found: hello"}}, "install_plugin"),
        (_says(OURS + 1), "pip install"),
    ],
    ids=["1.0", "one older", "no number", "no hello", "one newer"],
)
def test_no_command_reaches_a_plugin_of_another_protocol(
    plugin: Plugin, answer: dict[str, Any], advice: str
):
    port, seen = plugin(answer)
    client = _client(port)
    for _ in range(2):
        with pytest.raises(ws_client.BridgeVersionError, match=advice) as stop:
            client.send_request("ops.wall.create", {"ai_id": "W1"})
        assert "the model is unchanged" in str(stop.value)
        assert not client.is_connected
    assert {msg["method"] for msg in seen} == {"hello"}


def test_the_same_protocol_is_asked_for_once(plugin: Plugin):
    port, seen = plugin(_says(OURS))
    client = _client(port)
    for _ in range(3):
        assert client.send_request("ops.wall.create") == {"ok": True}
    client.disconnect()
    assert [msg["method"] for msg in seen] == ["hello"] + ["ops.wall.create"] * 3
    assert {msg["protocol_version"] for msg in seen} == {OURS}


def test_it_is_asked_again_after_a_lost_connection(plugin: Plugin):
    """SketchUp can come back with another plugin."""
    port, seen = plugin(_says(OURS), _says("1.0"))
    client = _client(port)
    client.send_request("ops.last")
    client._ws.close()
    with pytest.raises(ws_client.BridgeVersionError):
        client.send_request("ops.wall.create")
    assert [msg["method"] for msg in seen] == ["hello", "ops.last", "hello"]


def test_an_mcp_client_and_the_command_line_get_the_message(
    plugin: Plugin, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from su_mcp_bridge.cli import sb

    port, seen = plugin(_says("1.0"))
    monkeypatch.setattr(mcp_server_mod, "_client", _client(port))
    for method in ("ops.wall.create", "query.scene_summary"):
        assert "install_plugin" in mcp_server_mod._call(method)["error"]

    def connect() -> ws_client.SketchUpWSClient:
        client = _client(port)
        client.connect()
        return client

    monkeypatch.setattr(sb, "_get_client", connect)
    monkeypatch.setattr("sys.argv", ["saie", "clear"])
    with pytest.raises(SystemExit) as stop:
        sb.main()
    assert stop.value.code == 1
    assert "install_plugin" in capsys.readouterr().err
    assert {msg["method"] for msg in seen} == {"hello"}


def test_plugin_and_package_have_the_same_number():
    ruby = pathlib.Path(__file__).parents[2] / "ruby_plugin/su_mcp_bridge/protocol.rb"
    found = re.findall(r"^  PROTOCOL_VERSION = (\d+)$", ruby.read_text(encoding="utf-8"), re.M)
    assert found == [str(OURS)]
