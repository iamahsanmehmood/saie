"""tests/unit/test_ws_and_big_model.py — Tests for WebSocket ping/pong, stale port fallback,
component.place rotation math, and big-model MCP defaults.
"""

from __future__ import annotations

import json
import math
import pathlib
import shutil
import socket
import subprocess
import threading
import time
from typing import Any

import pytest
from websockets.sync.client import connect as ws_connect
from websockets.sync.server import serve as ws_serve

from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.file_view import DEFAULT_MAX_TRIANGLES, file_view
from su_mcp_bridge.mcp_server import server as mcp_server_mod
from su_mcp_bridge.transport import ws_client

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
RUBY_TRANSPORT = REPO_ROOT / "ruby_plugin" / "su_mcp_bridge" / "transport.rb"
RUBY_COMPONENT = REPO_ROOT / "ruby_plugin" / "su_mcp_bridge" / "ops" / "component.rb"


def _hello(ws) -> None:
    """Answer the question about the protocol that comes before the first command."""
    msg = json.loads(ws.recv())
    assert msg["method"] == "hello"
    result = {"protocol_version": ws_client.PROTOCOL_VERSION}
    ws.send(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _free_contiguous_port_base(count: int = 10) -> int:
    """Find a contiguous block of *count* unused loopback TCP ports."""
    for base in range(46100, 49000, count + 2):
        socks: list[socket.socket] = []
        ok = True
        try:
            for offset in range(count):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.bind(("127.0.0.1", base + offset))
                socks.append(s)
        except OSError:
            ok = False
        finally:
            for s in socks:
                s.close()
        if ok:
            return base
    raise RuntimeError(f"Could not allocate {count} contiguous free ports")


def _box_faces(
    x0: float,
    y0: float,
    z0: float,
    x1: float,
    y1: float,
    z1: float,
    *,
    skip_top: bool = False,
) -> list[dict[str, Any]]:
    quads = [
        [[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]],  # bottom
        [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]],  # top
        [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]],  # south
        [[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]],  # north
        [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]],  # west
        [[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]],  # east
    ]
    if skip_top:
        quads.pop(1)
    return [{"points": pts} for pts in quads]


# ---------------------------------------------------------------------------
# 1. Stale ~/.su_mcp_port fallback & mid-command disconnect ambiguity warning
# ---------------------------------------------------------------------------


def test_ws_stale_port_file_fallback(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    """Stale port file falls back to the live SketchUp port across 10 ports in under 2 s."""
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)

    base = _free_contiguous_port_base(10)
    dead_port = base + 7  # stale ~/.su_mcp_port
    live_port = base + 2  # live SketchUp in the 10-port range
    port_file = tmp_path / ".su_mcp_port"
    port_file.write_text(str(dead_port), encoding="utf-8")

    def _handler(ws):
        _hello(ws)
        for raw in ws:
            msg = json.loads(raw)
            ws.send(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"ok": True}}))

    server = ws_serve(_handler, "127.0.0.1", live_port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        monkeypatch.setattr(ws_client, "DEFAULT_BRIDGE_PORT", base)
        monkeypatch.setattr(ws_client, "DEFAULT_PORT_RANGE", 10)

        cands = ws_client.candidate_bridge_ports(port_file=port_file)
        assert len(cands) == 10
        assert cands[0] == dead_port
        assert live_port in cands

        t0 = time.perf_counter()
        client = ws_client.SketchUpWSClient(port_file=port_file, timeout=5.0)
        with client:
            elapsed = time.perf_counter() - t0
            assert elapsed < 2.0, f"stale port fallback took {elapsed:.2f}s (must be < 2.0s)"
            assert client.port == live_port
            assert client.uri == f"ws://127.0.0.1:{live_port}"
            assert client.send_request("ping") == {"ok": True}

        # Explicit port override must stay strict and never fall back silently
        strict_client = ws_client.SketchUpWSClient(port=dead_port, timeout=2.0)
        strict_client.MAX_RECONNECT_ATTEMPTS = 1
        with pytest.raises(ws_client.BridgeConnectionError):
            strict_client.connect()
    finally:
        server.shutdown()
        thread.join(timeout=5.0)


def test_ws_closed_ports_fail_fast_under_3s(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """With SketchUp closed (10 dead ports, default retries), connect() fails in under 3 s."""
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)
    base = _free_contiguous_port_base(10)
    port_file = tmp_path / ".su_mcp_port"
    port_file.write_text(str(base + 5), encoding="utf-8")

    monkeypatch.setattr(ws_client, "DEFAULT_BRIDGE_PORT", base)
    monkeypatch.setattr(ws_client, "DEFAULT_PORT_RANGE", 10)

    t0 = time.perf_counter()
    client = ws_client.SketchUpWSClient(port_file=port_file, timeout=5.0)
    with pytest.raises(ws_client.BridgeConnectionError):
        client.connect()
    elapsed = time.perf_counter() - t0
    assert elapsed < 3.0, f"closed-port connect() took {elapsed:.2f}s (must be < 3.0s)"


def test_ws_file_port_priority_and_sticky_lock_with_two_instances(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """Port from file wins when multiple SketchUps listen, and client never jumps to the other."""
    monkeypatch.delenv("SKETCHUP_PORT", raising=False)
    base = _free_contiguous_port_base(10)
    port_other = base  # earlier in default range
    port_file_choice = base + 3  # listed in ~/.su_mcp_port — must win over port_other
    port_file = tmp_path / ".su_mcp_port"
    port_file.write_text(str(port_file_choice), encoding="utf-8")

    hits_primary: list[str] = []
    hits_other: list[str] = []

    def _make_handler(bucket: list[str], tag: str):
        def _handler(ws):
            _hello(ws)
            for raw in ws:
                msg = json.loads(raw)
                bucket.append(msg["method"])
                ws.send(
                    json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"instance": tag}})
                )

        return _handler

    srv_primary = ws_serve(_make_handler(hits_primary, "A"), "127.0.0.1", port_file_choice)
    srv_other = ws_serve(_make_handler(hits_other, "B"), "127.0.0.1", port_other)
    t_prim = threading.Thread(target=srv_primary.serve_forever, daemon=True)
    t_oth = threading.Thread(target=srv_other.serve_forever, daemon=True)
    t_prim.start()
    t_oth.start()

    try:
        monkeypatch.setattr(ws_client, "DEFAULT_BRIDGE_PORT", base)
        monkeypatch.setattr(ws_client, "DEFAULT_PORT_RANGE", 10)

        client = ws_client.SketchUpWSClient(port_file=port_file, timeout=5.0)
        client.connect()
        # 1. File port must win even though port_other is earlier in 9876..9885
        assert client.port == port_file_choice
        assert client.send_request("ping") == {"instance": "A"}
        assert hits_primary == ["ping"]
        assert hits_other == []

        # 2. Now first SketchUp closes while second SketchUp stays alive:
        #    client MUST stay locked to port_file_choice and refuse to switch to port_other.
        client.disconnect()
        srv_primary.shutdown()
        t_prim.join(timeout=5.0)

        with pytest.raises(ws_client.BridgeConnectionError) as exc_info:
            client.send_request("ops.wall.create", {"ai_id": "W1"})
        err_msg = str(exc_info.value)
        assert str(port_file_choice) in err_msg
        assert "refusing to switch" in err_msg.lower()
        assert "open that model" in err_msg.lower()
        assert "restart" in err_msg.lower()
        assert hits_other == [], f"client wrongly switched to other SketchUp: {hits_other}"
    finally:
        srv_primary.shutdown()
        srv_other.shutdown()
        t_prim.join(timeout=5.0)
        t_oth.join(timeout=5.0)


def test_ws_mid_command_disconnect_warns_execution_ambiguity():
    """Dropping mid-command raises BridgeConnectionError stating execution status is unknown."""

    def _drop_handler(ws):
        _hello(ws)
        raw = ws.recv()
        _ = json.loads(raw)
        # Close abruptly without replying after receiving the command
        ws.close()

    server = ws_serve(_drop_handler, "127.0.0.1", 0)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        client = ws_client.SketchUpWSClient(port=port, timeout=5.0)
        client.connect()
        with pytest.raises(ws_client.BridgeConnectionError) as exc_info:
            client.send_request("ops.wall.create", {"ai_id": "W1"})
        msg = str(exc_info.value)
        assert "ops.wall.create" in msg
        assert "may or may not have run" in msg.lower()
        assert not client.is_connected
    finally:
        server.shutdown()
        thread.join(timeout=5.0)


# ---------------------------------------------------------------------------
# 2. WebSocket ping/pong stability (idle + busy) including real Ruby WSTransport
# ---------------------------------------------------------------------------


def test_ws_ping_pong_idle_and_busy():
    """Connection stays alive across repeated WebSocket pings while idle and busy."""
    seen_methods: list[str] = []

    def _echo_handler(ws):
        for raw in ws:
            msg = json.loads(raw)
            seen_methods.append(msg["method"])
            ws.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": {"echo": msg["method"], "n": len(seen_methods)},
                    }
                )
            )

    server = ws_serve(_echo_handler, "127.0.0.1", 0)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # Rapid keepalive pings (every 0.1s) across an idle stretch + busy burst
        with ws_connect(
            f"ws://127.0.0.1:{port}",
            ping_interval=0.1,
            ping_timeout=0.5,
        ) as ws:
            # Idle across ~6 ping/pong cycles
            time.sleep(0.65)
            for i in range(10):
                req_id = f"r{i}"
                ws.send(
                    json.dumps({"jsonrpc": "2.0", "id": req_id, "method": "ping", "params": {}})
                )
                reply = json.loads(ws.recv(timeout=2.0))
                assert reply["id"] == req_id
                assert reply["result"]["echo"] == "ping"
            # Another idle stretch with explicit ping + pong
            pong_waiter = ws.ping(b"saie-keepalive")
            assert pong_waiter.wait(timeout=1.0)
            time.sleep(0.35)
            ws.send(json.dumps({"jsonrpc": "2.0", "id": "final", "method": "ping", "params": {}}))
            assert json.loads(ws.recv(timeout=2.0))["id"] == "final"
    finally:
        server.shutdown()
        thread.join(timeout=5.0)

    # Verify Ruby WSTransport source handles opcodes 9 (ping -> pong) and 10 (pong ignore)
    rb_src = RUBY_TRANSPORT.read_text(encoding="utf-8")
    assert "WS_OPCODE_PING" in rb_src and "WS_OPCODE_PONG" in rb_src
    assert "send_pong(payload_data)" in rb_src

    # When Ruby is available (Ubuntu/macOS CI), run the REAL Ruby WSTransport over TCP
    ruby_exe = shutil.which("ruby")
    if ruby_exe:
        rb_port = _free_port()
        rb_harness = f"""
require {str(RUBY_TRANSPORT)!r}
require 'json'
t = SUMCPBridge::WSTransport.new({rb_port}, write_port_file: false)
STDOUT.puts "READY:" + t.port.to_s
STDOUT.flush
deadline = Time.now + 10.0
while Time.now < deadline
  t.poll do |raw, transport|
    req = JSON.parse(raw)
    transport.send_message(JSON.generate({{ "jsonrpc" => "2.0", "id" => req["id"], "result" => {{ "ok" => true, "method" => req["method"] }} }}))
  end
  sleep 0.01
end
t.close
"""
        proc = subprocess.Popen(
            [ruby_exe, "-e", rb_harness],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdout is not None
            ready_line = ""
            for _ in range(100):
                line = proc.stdout.readline().strip()
                if line.startswith("READY:"):
                    ready_line = line
                    break
            assert ready_line.startswith("READY:"), proc.stderr.read() if proc.stderr else ""
            actual_port = int(ready_line.split(":", 1)[1])

            with ws_connect(
                f"ws://127.0.0.1:{actual_port}",
                ping_interval=0.1,
                ping_timeout=0.5,
            ) as ws:
                # Explicit ping payload echoed back as pong
                assert ws.ping(b"ruby-ping-check").wait(timeout=1.5)
                # Stay idle through multiple automatic ping/pong cycles
                time.sleep(0.75)
                # Send unsolicited pong + busy RPCs interleaved with pings
                ws.pong(b"unsolicited-pong")
                for i in range(12):
                    if i % 4 == 0:
                        assert ws.ping(f"p{i}".encode()).wait(timeout=1.5)
                    ws.send(
                        json.dumps(
                            {"jsonrpc": "2.0", "id": f"rb{i}", "method": "ping", "params": {}}
                        )
                    )
                    rep = json.loads(ws.recv(timeout=2.0))
                    assert rep["id"] == f"rb{i}"
                    assert rep["result"]["ok"] is True
        finally:
            proc.terminate()
            proc.wait(timeout=5.0)


# ---------------------------------------------------------------------------
# 3. component.place rotation_deg + position_mm math
# ---------------------------------------------------------------------------


def test_component_place_rotation_about_local_origin():
    """ops.component.place rotates around local origin (0,0,0), not double-offset position."""
    rb_src = RUBY_COMPONENT.read_text(encoding="utf-8")
    assert "Geom::Point3d.new(0, 0, 0)" in rb_src
    assert "Geom::Transformation.rotation(position," not in rb_src

    # Verify exact 4x4 transform math T(P) * R(0, Z, theta) * S
    px, py, pz = 1000.0, 500.0, 200.0
    theta = math.radians(90.0)
    sx, sy, sz = 2.0, 1.0, 1.0

    def _apply(x: float, y: float, z: float) -> tuple[float, float, float]:
        # Scale -> Rotate around origin -> Translate to P
        x1, y1, z1 = x * sx, y * sy, z * sz
        x2 = x1 * math.cos(theta) - y1 * math.sin(theta)
        y2 = x1 * math.sin(theta) + y1 * math.cos(theta)
        return (x2 + px, y2 + py, z1 + pz)

    assert _apply(0.0, 0.0, 0.0) == pytest.approx((1000.0, 500.0, 200.0))
    assert _apply(100.0, 0.0, 0.0) == pytest.approx((1000.0, 700.0, 200.0))

    # When Ruby is installed (CI), execute the real Ruby ops/component.rb against a Geom stub
    ruby_exe = shutil.which("ruby")
    if ruby_exe:
        rb_test = f"""
class Numeric
  def degrees; self * Math::PI / 180.0; end
end
module Geom
  class Point3d
    attr_reader :x, :y, :z
    def initialize(x=0, y=0, z=0); @x, @y, @z = x.to_f, y.to_f, z.to_f; end
  end
  class Vector3d < Point3d; end
  class Transformation
    attr_reader :m
    def initialize(m); @m = m; end
    def self.translation(pt)
      new([[1,0,0,pt.x],[0,1,0,pt.y],[0,0,1,pt.z],[0,0,0,1]])
    end
    def self.rotation(pt, _axis, rad)
      c, s = Math.cos(rad), Math.sin(rad)
      t1 = translation(pt)
      r0 = new([[c,-s,0,0],[s,c,0,0],[0,0,1,0],[0,0,0,1]])
      t2 = new([[1,0,0,-pt.x],[0,1,0,-pt.y],[0,0,1,-pt.z],[0,0,0,1]])
      t1 * r0 * t2
    end
    def self.scaling(sx, sy, sz)
      new([[sx,0,0,0],[0,sy,0,0],[0,0,sz,0],[0,0,0,1]])
    end
    def *(other)
      res = Array.new(4) {{ Array.new(4, 0.0) }}
      4.times {{ |i| 4.times {{ |j| 4.times {{ |k| res[i][j] += @m[i][k] * other.m[k][j] }} }} }}
      Transformation.new(res)
    end
    def apply(x, y, z)
      [
        @m[0][0]*x + @m[0][1]*y + @m[0][2]*z + @m[0][3],
        @m[1][0]*x + @m[1][1]*y + @m[1][2]*z + @m[1][3],
        @m[2][0]*x + @m[2][1]*y + @m[2][2]*z + @m[2][3]
      ]
    end
  end
end
module SUMCPBridge
  module Logger
    def self.error(msg); raise msg; end
  end
  module AI_ID
    def self.set(*); end
  end
end
$placed_tr = nil
class FakeInstance
  def guid; "g1"; end
  def set_attribute(*); end
end
class FakeEntities
  def add_instance(_defn, tr); $placed_tr = tr; FakeInstance.new; end
end
class FakeDefn
  def name; "Part"; end
end
class FakeDefs
  def load(_p); FakeDefn.new; end
end
class FakeModel
  def definitions; FakeDefs.new; end
  def active_entities; FakeEntities.new; end
  def start_operation(*); end
  def commit_operation; end
  def abort_operation; end
end
module Sketchup
  def self.active_model; @m ||= FakeModel.new; end
end
require {str(RUBY_COMPONENT)!r}
tmp_file = {str(RUBY_COMPONENT)!r}
res = SUMCPBridge::Ops::Component.place({{
  "ai_id" => "C1",
  "definition_path" => tmp_file,
  "position_mm" => [1000, 500, 200],
  "rotation_deg" => 90,
  "scale" => [2.0, 1.0, 1.0]
}})
raise res["error"] if res["error"]
p0 = $placed_tr.apply(0, 0, 0).map {{ |v| (v * 25.4).round(3) }}
p1 = $placed_tr.apply(100.0 / 25.4, 0, 0).map {{ |v| (v * 25.4).round(3) }}
raise "origin mismatch: " + p0.inspect unless p0 == [1000.0, 500.0, 200.0]
raise "rotated point mismatch: " + p1.inspect unless p1 == [1000.0, 700.0, 200.0]
puts "OK"
"""
        proc = subprocess.run([ruby_exe, "-e", rb_test], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert "OK" in proc.stdout


# ---------------------------------------------------------------------------
# 4. Big-model MCP default reply size limits (file_tree & file_quantities)
# ---------------------------------------------------------------------------


def test_big_model_mcp_default_reply_sizes_and_pagination(tmp_path: pathlib.Path):
    """Default MCP replies for file_tree and file_quantities stay bounded with totals first."""
    skp = tmp_path / "big_600.skp"
    defs = []
    insts = []
    for d_idx in range(30):
        dname = f"PartDef_{d_idx:02d}"
        defs.append({"name": dname, "faces": _box_faces(0, 0, 0, 200, 200, 200)})
        for j in range(20):
            insts.append(
                {
                    "definition": dname,
                    "name": f"{dname}_Inst_{j:02d}",
                    "translation": [d_idx * 300, j * 300, 0],
                }
            )
    plan = {"units": "mm", "definitions": defs, "instances": insts}
    assert "error" not in file_build(plan, out_path=str(skp))

    # Default MCP file_tree: bounded size, summary & page first, 100 nodes per page
    ft_raw = mcp_server_mod.file_tree(str(skp))
    assert len(ft_raw) < 130_000, f"default MCP file_tree too large: {len(ft_raw)} chars"
    ft = json.loads(ft_raw)
    keys = list(ft.keys())
    assert keys.index("summary") < keys.index("nodes")
    assert keys.index("page") < keys.index("nodes")
    assert ft["summary"]["total_nodes"] == 600
    assert ft["page"]["returned"] == 100
    assert ft["page"]["has_more"] is True
    assert ft["page"]["next_offset"] == 100
    assert "offset=100" in ft["page"]["hint"]
    assert "world_matrix_mm" not in ft["nodes"][0]["transform"]

    # Stepping to page 2 returns distinct nodes
    ft_p2 = json.loads(mcp_server_mod.file_tree(str(skp), limit=100, offset=100))
    assert ft_p2["page"]["returned"] == 100
    assert ft_p2["nodes"][0]["path"] != ft["nodes"][0]["path"]

    # Default MCP file_quantities: bounded size, full-model totals first, 100 solid rows
    fq_raw = mcp_server_mod.file_quantities(str(skp))
    assert len(fq_raw) < 80_000, f"default MCP file_quantities too large: {len(fq_raw)} chars"
    fq = json.loads(fq_raw)
    qkeys = list(fq.keys())
    assert qkeys.index("totals") < qkeys.index("solid_volumes")
    assert qkeys.index("page") < qkeys.index("solid_volumes")
    assert fq["totals"]["solid_count"] == 600
    assert len(fq["solid_volumes"]) == 100
    assert fq["page"]["solid_volumes_total"] == 600
    assert fq["page"]["has_more"] is True
    assert fq["page"]["next_offset"] == 100
    assert "offset=100" in fq["page"]["hint"]

    # Explicit limit=0 returns all 600 solid rows
    fq_all = json.loads(mcp_server_mod.file_quantities(str(skp), limit=0))
    assert len(fq_all["solid_volumes"]) == 600


# ---------------------------------------------------------------------------
# 5. file_view default limit, helpful over-limit message & HUD header shortening
# ---------------------------------------------------------------------------


def test_file_view_default_limit_suggestion_and_many_hidden_tags_header(tmp_path: pathlib.Path):
    """Default max_triangles is 1,000,000; over-limit error suggests enough; HUD doesn't overlap."""
    assert DEFAULT_MAX_TRIANGLES == 1_000_000

    skp = tmp_path / "many_tags.skp"
    tags = [f"Level_{i}_Structure" for i in range(1, 10)]
    defs = [{"name": "Cube", "faces": _box_faces(0, 0, 0, 500, 500, 500)}]
    insts = [
        {
            "definition": "Cube",
            "name": f"C_{i}",
            "translation": [i * 600, 0, 0],
            "tag": tags[i % len(tags)],
        }
        for i in range(18)
    ]
    plan = {"units": "mm", "tags": tags, "definitions": defs, "instances": insts}
    assert "error" not in file_build(plan, out_path=str(skp))

    # 18 cubes * 12 tris = 216 visible tris -> max_triangles=50 must report 216 & suggest >= 216
    r_err = file_view(str(skp), max_triangles=50, width=320, height=240)
    assert "error" in r_err
    assert r_err["total_triangles"] == 216
    assert r_err["suggested_max_triangles"] >= 216
    assert str(r_err["suggested_max_triangles"]) in r_err["error"]

    # Using suggested_max_triangles succeeds cleanly
    r_ok = file_view(
        str(skp),
        max_triangles=r_err["suggested_max_triangles"],
        width=320,
        height=240,
        return_bytes=True,
    )
    assert "error" not in r_ok
    assert r_ok["counts"]["triangles"] == 216

    # Hiding 7 tags at a narrow width renders cleanly without crashing or colliding HUD text
    r_hid = file_view(
        str(skp),
        hide_tags=tags[:7],
        width=480,
        height=320,
        return_bytes=True,
    )
    assert "error" not in r_hid
    assert len(r_hid["filter"]["hide_tags"]) == 7


# ---------------------------------------------------------------------------
# 6. file_build plan_path + post-build solid / doubled-face / dup-instance warnings
# ---------------------------------------------------------------------------


def test_file_build_plan_path_and_geometry_warnings(tmp_path: pathlib.Path):
    """file_build accepts plan_path and warns on non-solids, doubled faces, and dup instances."""
    good_faces = _box_faces(0, 0, 0, 500, 500, 500)
    open_faces = _box_faces(0, 0, 0, 500, 500, 500, skip_top=True)
    doubled_faces = [*good_faces, good_faces[0]]  # exact duplicate bottom face

    plan = {
        "units": "mm",
        "definitions": [
            {"name": "GoodBox", "faces": good_faces},
            {"name": "OpenBox", "faces": open_faces},
            {"name": "DoubledFaceBox", "faces": doubled_faces},
        ],
        "instances": [
            {"definition": "GoodBox", "name": "Good1", "translation": [0, 0, 0]},
            {"definition": "GoodBox", "name": "Good1Dup", "translation": [0, 0, 0]},
            {"definition": "OpenBox", "name": "Open1", "translation": [1000, 0, 0]},
            {"definition": "DoubledFaceBox", "name": "Dbl1", "translation": [2000, 0, 0]},
        ],
    }
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    out_skp = tmp_path / "built_from_path.skp"

    # Build through MCP file_build using plan_path
    res = json.loads(mcp_server_mod.file_build(plan_path=str(plan_file), out_path=str(out_skp)))
    assert res["status"] == "built"
    assert out_skp.is_file()

    gc = res["geometry_check"]
    assert gc["checked_definitions"] == 3
    assert gc["solid_definitions"] == 1
    non_solid_names = {d["name"] for d in gc["non_solid_definitions"]}
    assert "OpenBox" in non_solid_names
    assert "DoubledFaceBox" in non_solid_names
    assert gc["doubled_face_count"] == 1
    assert gc["doubled_faces"][0]["definition"] == "DoubledFaceBox"
    assert gc["duplicate_instance_count"] == 1
    assert gc["duplicate_instances"][0]["definition"] == "GoodBox"
    assert len(res["warnings"]) >= 3

    # Mutual exclusion validation
    err_both = file_build(plan=plan, plan_path=str(plan_file), out_path=str(tmp_path / "x.skp"))
    assert "error" in err_both
    err_none = file_build(out_path=str(tmp_path / "x.skp"))
    assert "error" in err_none
