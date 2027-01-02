# MCP Client Setup

How to wire up SAIE in MCP hosts that support stdio (or HTTP) MCP servers.

After installing SAIE from source (see [docs/INSTALL.md](INSTALL.md)), the `saie-mcp` console script (or `python -m saie`) launches the MCP server over **stdio** by default.

---

## Claude Desktop

**Config file:**

- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "saie": {
      "command": "saie-mcp"
    }
  }
}
```

Restart Claude Desktop to load the server.

**With an explicit virtual-environment Python interpreter** (recommended when `saie-mcp` is not on your global `PATH`):

```json
{
  "mcpServers": {
    "saie": {
      "command": "<path-to-venv>/Scripts/python.exe",
      "args": ["-m", "saie"]
    }
  }
}
```

*(On macOS/Linux, use `<path-to-venv>/bin/python`.)*

---

## Claude Code (`claude` CLI)

```bash
claude mcp add saie -- saie-mcp
claude mcp list
```

Or in `~/.claude/mcp.json`:

```json
{
  "mcpServers": {
    "saie": {
      "command": "saie-mcp"
    }
  }
}
```

---

## Cursor

**Config:** Settings → MCP → Edit `mcp.json`:

```json
{
  "mcpServers": {
    "saie": {
      "command": "saie-mcp"
    }
  }
}
```

---

## Cline (VS Code extension)

`Settings → Cline → MCP Servers → Add server`:

| Field | Value |
|---|---|
| Name | `saie` |
| Command | `saie-mcp` |
| Args | *(empty)* |
| Env | *(empty)* |

---

## Continue.dev

In `.continue/config.json`:

```json
{
  "mcp": {
    "servers": {
      "saie": {
        "command": "saie-mcp"
      }
    }
  }
}
```

---

## Any Other Stdio MCP Host

Any MCP client that spawns a local stdio server can connect using:

- Command: `saie-mcp` (or `<path-to-venv>/Scripts/python.exe` with args `["-m", "saie"]`)
- Optional environment variables:
  - `SKETCHUP_HOST` (default `localhost`)
  - `SKETCHUP_PORT` (default `9876`)
  - `SAIE_CONFIG` (explicit path to `saie.toml`)
  - `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC` (`true` to opt in to `execute_ruby`; defaults to `false`)

---

## HTTP Transports (`sse` / `streamable-http`)

The default transport is **stdio**. For HTTP-mode MCP hosts, `saie-mcp` also supports `--transport sse` and `--transport streamable-http`:

```bash
saie-mcp --transport sse --host 127.0.0.1 --port 8765
# or
saie-mcp --transport streamable-http --host 127.0.0.1 --port 8765
```

Run `saie-mcp --help` to see all transport flags.

---

## Programmatic MCP Client (Python)

A runnable end-to-end example using the official Python `mcp` SDK (`stdio_client` + `ClientSession`) is included in [examples/mcp_client_demo.py](../examples/mcp_client_demo.py):

```bash
python examples/mcp_client_demo.py
```

It spawns `python -m saie`, lists the 20 tools of the [short list](MCP_TOOLS.md#the-short-list), and demonstrates the default `execute_ruby` opt-in guard — with no running SketchUp instance required.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Host shows `saie` failed to start | Check the host's MCP logs. Most often `saie-mcp` is not on the host's `PATH` — point `command` at your virtual environment's `python` with `args: ["-m", "saie"]`. |
| Tool calls return `Cannot connect to SketchUp` | The MCP server registers all 100 tools at startup and connects lazily on first bridge-backed tool call (offline `file_*`, `drawing_read`, `library_*`, `asset_*`, `standards_lookup`, and `check_*` tools never connect to SketchUp). Run `saie ping` in a terminal to verify SketchUp 2025 is running and the Ruby plugin loaded. |
| Tool calls time out | Default RPC timeout is 30 s (`ops.batch` auto-scales up to 300 s). Large `deep_scan` calls should use `limit` and `offset` pagination. |
| Multiple SketchUp instances are open | Pass `SKETCHUP_PORT=<port>` in the server's `env` config to target a specific instance. |
