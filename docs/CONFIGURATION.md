# Configuration Reference

SAIE ships a central configuration schema in **`saie.toml`**, loaded by both Python (`saie.get_config()` / `saie.load_config()`) and Ruby (`SUMCPBridge::Config`).

---

## Resolution Order

The first file that exists wins:

| # | Location | When to use |
|---|---|---|
| 1 | `$SAIE_CONFIG` (env var) | CI, ad-hoc overrides, per-shell switches |
| 2 | `./saie.toml` (current working dir) | Per-project overrides |
| 3 | `~/.saie/saie.toml` | Recommended for end users (seeded by the plugin installer) |
| 4 | `<repo-root>/saie.toml` | Bundled defaults |

To inspect the resolved Python config from a terminal (works without SketchUp):

```bash
python -c "from saie import get_config; print(get_config())"
```

Inside SketchUp, open **Extensions → SU MCP Bridge → Dashboard & Logs → Config** to see the resolved file path used by the Ruby plugin.

---

## Environment Variable Overrides

Every field in `SaieConfig` / `SUMCPBridge::Config` can be overridden with an environment variable matching:

```text
SAIE_<SECTION>_<KEY>
```

Examples:

| Env var | Effect |
|---|---|
| `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true` | Enables `execute_ruby` / `ops.execute_ruby` (disabled by default) |
| `SAIE_BRIDGE_PORT=9999` | Overrides `[bridge].port` in `SaieConfig` and Ruby `Server.new` |
| `SAIE_STREAM_FPS=12` | Overrides `[stream].fps` used by the SketchUp Dashboard |
| `SAIE_PROJECTS_SUBDIRS=model,captures,reports` | Comma-separated list override |

Booleans: `1`, `true`, `yes`, and `on` (case-insensitive) are truthy; everything else is falsy.

### Additional direct environment variables

Several Python modules also read dedicated environment variables directly:

| Env var | Read by | Default |
|---|---|---|
| `SKETCHUP_HOST` | `mcp_server/server.py`, `cli/sb.py`, `core/lifecycle.py` | `localhost` |
| `SKETCHUP_PORT` | `mcp_server/server.py` (9876), `cli/sb.py` (reads `~/.su_mcp_port` if unset), `core/lifecycle.py` (9876) | `9876` |
| `SKETCHUP_EXE` | `core/lifecycle.py` (full path of `SketchUp.exe`, used before the automatic search) | Auto-detected |
| `ANTHROPIC_API_KEY` | `api_agent/agent.py` | — |
| `OLLAMA_HOST` | `api_agent/ollama_agent.py`, `cli/sb.py` | `http://localhost:11434` |
| `SU_MCP_BRIDGE_LOG` | `core/logger.py` (falls back to `SKETCHUP_AI_LOG`) | `INFO` |

---

## Runtime Wiring Status

All nine sections below are parsed and exposed by `saie.get_config()` (Python) and `SUMCPBridge::Config` (Ruby). Not every field is consumed by every component yet:

- **Enforced / wired at runtime today:**
  - `[experimental].enable_raw_ruby_exec` — enforced by both Python `execute_ruby` (MCP tool) and Ruby `ops.execute_ruby`.
  - `[bridge].port` — read by Ruby `SUMCPBridge::Server` as the default port (unless overridden by SketchUp's saved `Configure Port...` preference).
  - `[stream].fps` — read by the SketchUp Dashboard when starting live view.
  - `[sketchup].version` — read by `scripts/install_plugin.ps1` and `scripts/install_plugin.sh` when `-Version` / `--version` is not passed.
- **Loaded into config objects, not yet wired everywhere:**
  - `[bridge].host`, `[bridge].port_range`, `[bridge].port_file`, `[bridge].timeout` — Ruby `WSTransport` currently binds `127.0.0.1`, probes 10 ports, and writes `~/.su_mcp_port`; Python `SketchUpWSClient` reads `~/.su_mcp_port` when `port=None`.
  - `[stream].enabled`, `port`, `port_range`, `source`, `quality`, `width`, `height`, `cache_ms` — `StreamServer` defaults to port `9877` (writing `~/.su_mcp_stream_port`) and `Ops::Stream` defaults to `800×600`, quality `70`, `cache_ms=100`, `source="window"`; adjust at runtime via `configure_live_view` / `start_live_view`.
  - `[projects].root` / `subdirs` — `su_mcp_bridge.core.project` currently defaults to `~/Documents/SU_MCP_Projects` unless `base_dir` is passed.
  - `[security].localhost_only` / `auth_token` — servers always bind `127.0.0.1`; `auth_token` is **not enforced yet**.
  - `[experimental].enable_walkthrough_video` / `enable_dxf_import` — reserved flags, not yet checked at call time.
  - `[capture].*`, `[agents].*`, `[logging].*` — defaults loaded in config objects; individual tools and CLI commands use their own argument defaults and env vars listed above.

---

## Section Reference

### `[bridge]` — WebSocket JSON-RPC channel

| Key | Type | Default | Notes |
|---|---|---|---|
| `host` | string | `"127.0.0.1"` | Ruby `WSTransport` currently hardcodes `127.0.0.1` |
| `port` | int | `9876` | Read by Ruby `Server`; if busy, probes next 10 ports |
| `port_range` | int | `10` | Config field (Ruby probes 10 ports) |
| `port_file` | path | `"~/.saie_port"` | Config field (runtime currently uses `~/.su_mcp_port`) |
| `timeout` | float | `30.0` | Config field (`SketchUpWSClient` defaults to `30.0`s) |

### `[stream]` — HTTP MJPEG live view

| Key | Type | Default | Notes |
|---|---|---|---|
| `enabled` | bool | `true` | Config field |
| `port` | int | `9877` | `StreamServer` defaults to `9877` |
| `port_range` | int | `10` | `StreamServer` probes up to 10 ports |
| `source` | string | `"window"` | `"window"` (Win32 framebuffer; falls back to `"view"` on macOS) or `"view"` (`view.write_image`) |
| `fps` | int | `5` | 1..30; read by Dashboard when starting stream |
| `quality` | int | `70` | JPEG quality 1..100 |
| `width` | int | `800` | Honoured by `source = "view"` |
| `height` | int | `600` | Honoured by `source = "view"` |
| `cache_ms` | int | `100` | Frame reuse window for concurrent consumers |

### `[sketchup]` — SketchUp install detection

| Key | Type | Default | Notes |
|---|---|---|---|
| `version` | string | `"2025"` | Read by plugin install scripts to locate `Plugins` |
| `install_path` | path | `""` | Optional install path in `SaieConfig` |
| `plugins_path` | path | `""` | Explicit override used by `SaieConfig.resolved_plugins_path()` |
| `autostart_bridge` | bool | `true` | Config field (current plugin auto-starts on load) |

### `[projects]` — Per-project folder layout

| Key | Type | Default | Notes |
|---|---|---|---|
| `root` | path | `"~/Documents/SAIE_Projects"` | Config field (`core/project.py` currently uses `~/Documents/SU_MCP_Projects`) |
| `subdirs` | list[str] | `["model", "captures", "reports", "data/scan_history", "assets"]` | Standard project subfolders |

### `[capture]` — Capture defaults

| Key | Type | Default | Values |
|---|---|---|---|
| `default_preset` | string | `"iso"` | `plan` / `iso` / `elev_n` / `elev_s` / `elev_e` / `elev_w` |
| `default_resolution` | string | `"med"` | `low` / `med` / `high` / `ultra` |
| `default_style` | string | `"default"` | `default` / `hidden_line` / `wireframe` / `shaded` / `shaded_tex` / `monochrome` / `xray` |
| `isolation_margin` | float | `0.15` | Bbox margin when isolating a single entity |

### `[agents]` — AI provider defaults

| Key | Type | Default |
|---|---|---|
| `default_provider` | string | `"anthropic"` |
| `default_anthropic_model` | string | `"claude-sonnet-5-6"` |
| `default_ollama_model` | string | `"gemma3:4b"` |
| `ollama_host` | string | `"http://localhost:11434"` |

`saie agent` uses `default_anthropic_model` unless you pass `--model`. The environment variable is `SAIE_AGENTS_DEFAULT_ANTHROPIC_MODEL`. Anthropic switches old models off after a while; the [current names](https://platform.claude.com/docs/en/about-claude/models/overview) are in its documentation. With `--provider ollama` the default is still `qwen2.5:7b`; `default_provider`, `default_ollama_model` and `ollama_host` are not read yet.

### `[logging]`

| Key | Type | Default | Notes |
|---|---|---|---|
| `level` | string | `"info"` | `trace` / `debug` / `info` / `warn` / `error` |
| `ring_buffer_size` | int | `500` | In-memory log buffer shown in Dashboard |
| `file` | path | `""` | Optional log file path field |

### `[security]`

| Key | Type | Default | Notes |
|---|---|---|---|
| `localhost_only` | bool | `true` | Ruby servers currently bind `127.0.0.1` unconditionally |
| `auth_token` | string | `""` | Reserved — not yet enforced by the bridge |

### `[mcp]`

| Key | Type | Default | Effect |
|---|---|---|---|
| `tools` | string | `"short"` | Which tools an AI sees. `"short"`: 20, the most used ones and [six groups](MCP_TOOLS.md#the-short-list) for the rest. `"all"`: all 100 on their own. Same as `SAIE_MCP_TOOLS` and `saie-mcp --tools`. Restart the MCP server after a change. |

### `[experimental]` — Feature flags

| Key | Type | Default | Effect |
|---|---|---|---|
| `enable_raw_ruby_exec` | bool | `false` | **Enforced.** When `false` (default), `execute_ruby` and `ops.execute_ruby` return a clear error explaining how to opt in. |
| `enable_walkthrough_video` | bool | `true` | Reserved flag (not yet enforced at call time) |
| `enable_dxf_import` | bool | `true` | Reserved flag (not yet enforced at call time) |

---

## Example: opting in to raw Ruby execution

Raw Ruby execution is **disabled by default**. To enable it explicitly:

```toml
# ~/.saie/saie.toml
[experimental]
enable_raw_ruby_exec = true
```

Or for a single session via environment variable:

```bash
SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true saie-mcp
```

Remember to restart both `saie-mcp` and SketchUp (or reload the plugin) after editing `saie.toml`.
