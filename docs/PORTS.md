# Port Reference

SAIE uses **two** local TCP ports, both bound to `127.0.0.1` inside the SketchUp Ruby plugin.

---

## Port Table

| Port | Purpose | Protocol | Direction | Port file |
|---|---|---|---|---|
| **9876** | Bridge (JSON-RPC) | WebSocket | Python ↔ SketchUp | `~/.su_mcp_port` |
| **9877** | Live view stream | HTTP / MJPEG | Local browser → SketchUp | `~/.su_mcp_stream_port` |

If the starting port is busy, each server probes up to 10 consecutive ports (`start_port .. start_port + 9`) and writes the actual port chosen to its port file.

---

## 9876 — WebSocket Bridge

The **core RPC channel** between Python clients and SketchUp.

- **Protocol:** JSON-RPC 2.0 frames carried over a persistent WebSocket connection.
- **Server:** `SUMCPBridge::WSTransport` (`ruby_plugin/su_mcp_bridge/transport.rb`) binds `TCPServer.new('127.0.0.1', port)` on SketchUp's main thread and polls on a `UI.start_timer` loop.
- **Clients:**
  - The Python MCP server (`saie-mcp`)
  - The `saie` / `sb` CLI
  - Custom Python scripts using `from saie import SketchUpWSClient`
- **Localhost only:** `transport.rb` binds `127.0.0.1` unconditionally, and authentication token enforcement is not implemented yet. Keep the bridge on loopback only.

---

## 9877 — HTTP MJPEG Live View

A browser-friendly view of the SketchUp viewport, served by `SUMCPBridge::StreamServer` (`ruby_plugin/su_mcp_bridge/stream_server.rb`) on `127.0.0.1`.

### Routes

| Path | Returns |
|---|---|
| `/` or `/index.html` | Minimal HTML viewer (`<img src="/stream">`) |
| `/stream` or `/stream.mjpg` | `multipart/x-mixed-replace; boundary=sumcpframe` continuous JPEG frames |
| `/snapshot.jpg` or `/snapshot` | Single fresh JPEG (one-shot) |
| `/healthz` | `200 OK` plain text `ok` |

### Starting the stream

The HTTP listener is lazy-initialized and stays closed until you start it via:

- The `start_live_view` MCP tool (`view.stream.start` JSON-RPC method), or
- Inside SketchUp: **Extensions → SU MCP Bridge → Open Live View in Browser**, or
- Inside the SAIE Dashboard (**Live View → Start Stream**).

### Capture sources

- `source = "window"` *(default on Windows)* — Uses Win32 `GetWindowDC` + `BitBlt` (`ops/win_capture.rb`) to capture SketchUp's window framebuffer including axes, selection highlights, and viewport overlays, even when another window is in front. On macOS (where Win32 DLLs are unavailable), it automatically falls back to `source = "view"`.
- `source = "view"` — Calls SketchUp's `view.write_image` for a clean offline render at the requested `width` × `height` without UI overlays.

---

## Port Discovery

When `WSTransport` starts, it writes the bound port to `~/.su_mcp_port`:

```text
9876
```

- `SketchUpWSClient`, `saie-mcp`, and the `saie` CLI all resolve the port in the same precedence order (`resolve_bridge_port()`): explicit `port=` argument → `SKETCHUP_PORT` environment variable → `~/.su_mcp_port` (when present and a valid port `1..65535`) → fallback `9876`.
- If multiple SketchUp instances are open concurrently, set `SKETCHUP_PORT=<port>` explicitly (or pass `port=<port>` in Python) to target a specific instance.
- `StreamServer` writes its bound port to `~/.su_mcp_stream_port`.
- All port files (`.su_mcp_port`, `.su_mcp_stream_port`, `.saie_port`) are listed in `.gitignore`.

---

## Changing Ports

**In `saie.toml`** (read by the Ruby plugin on startup when no SketchUp preference override is stored):

```toml
# ~/.saie/saie.toml
[bridge]
port = 19876
```

**Via SketchUp's menu:** **Extensions → SU MCP Bridge → Configure Port...** saves the port in SketchUp's preference store (`Sketchup.write_default("SU_MCP_Bridge", "port", ...)`) and restarts the server immediately. This preference takes precedence over `saie.toml`.

**Via environment variables:**

```bash
# Override port for the Python CLI / MCP server
SKETCHUP_PORT=19876 saie ping
```

---

## Conflict Cheat Sheet

| Conflict | Behaviour / Resolution |
|---|---|
| Port 9876 already in use at startup | `WSTransport` probes `9876..9885` and writes the actual port to `~/.su_mcp_port`. |
| Two SketchUp instances open | The first binds `9876`; the second falls back to the next free port (`9877+`). Note that the bridge (`9876..9885`) and stream (`9877..9886`) ranges overlap, so whichever starts second skips already-bound ports. |
| `saie-mcp` connects to the wrong instance | Set `SKETCHUP_PORT=<port>` explicitly to match the target SketchUp instance. |
