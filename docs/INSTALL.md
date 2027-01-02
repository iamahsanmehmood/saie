# Installation

SAIE has **two pieces** that must both be installed for live SketchUp control:

1. The **Python package** (installed from source — provides `saie`, `saie-mcp`, `sb`, and `sketchup-mcp` commands).
2. The **SketchUp Ruby plugin** — copied or linked into SketchUp's `Plugins` directory so it auto-loads when SketchUp starts.

> **PyPI status:** SAIE is **not published to PyPI yet** (a PyPI package is planned). Install from source using the commands below.

---

## Prerequisites

| Requirement | Version / Notes |
|---|---|
| **SketchUp** | Developed and tested on **SketchUp 2025** (Pro or Studio). SketchUp 2026 and 2024 are not tested yet. |
| **Python** | 3.10 or newer |
| **OS** | Windows 10/11 or macOS 12+ (some helpers such as `saie sketchup` and `source="window"` live capture are Windows-only) |
| **Anthropic key** *(optional)* | Set `ANTHROPIC_API_KEY` and install `.[agent]` for `saie agent` with Claude |
| **Ollama** *(optional)* | Run `ollama serve` and install `.[ollama]` for `saie agent --provider ollama` |

---

## 1 — Python package

### From a local clone (recommended)

```bash
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e .
```

Optional extras:

```bash
pip install -e ".[agent]"    # adds anthropic SDK for `saie agent`
pip install -e ".[ollama]"   # adds openai SDK for `saie agent --provider ollama`
pip install -e ".[all]"      # both agent extras
pip install -e ".[dev]"      # adds pytest, pytest-cov, ruff, mypy
pip install -e ".[dev,all]"  # everything
```

### Directly from GitHub (non-editable)

```bash
pip install git+https://github.com/iamahsanmehmood/saie.git
```

### Verify (works without SketchUp)

```bash
saie --help
saie-mcp --help
```

Both commands should print usage info and exit cleanly.

---

## 2 — SketchUp Ruby plugin

The plugin lives at `ruby_plugin/su_mcp_bridge/` with loader `ruby_plugin/su_mcp_bridge.rb`. Both need to be in SketchUp's `Plugins` directory.

### Automatic install (from a local clone)

**Windows (PowerShell):**

```powershell
cd <repo-root>
.\scripts\install_plugin.ps1
```

**macOS:**

```bash
cd <repo-root>
./scripts/install_plugin.sh
```

The installer:

1. Reads `[sketchup].version` from `saie.toml` (default `2025`) unless `-Version` / `--version` is passed.
2. Copies `ruby_plugin/su_mcp_bridge.rb` and `ruby_plugin/su_mcp_bridge/` into SketchUp's `Plugins` directory.
3. Copies `saie.toml` to `~/.saie/saie.toml` if no user config exists yet.

For development, pass `-Symlink` (PowerShell) or `--symlink` (macOS) to link `su_mcp_bridge/` directly to the repo so edits take effect on the next SketchUp launch.

### From a release (once there is one)

Download `saie-plugin-vX.Y.Z.rbz` from the [releases page](https://github.com/iamahsanmehmood/saie/releases), then in SketchUp: **Extensions → Extension Manager → Install Extension**. The plugin and the Python package must have the same version.

### Manual install

**Windows:**

| Source (in repo) | Destination |
|---|---|
| `ruby_plugin/su_mcp_bridge.rb` | `%APPDATA%\SketchUp\SketchUp 2025\SketchUp\Plugins\su_mcp_bridge.rb` |
| `ruby_plugin/su_mcp_bridge/` (entire folder) | `%APPDATA%\SketchUp\SketchUp 2025\SketchUp\Plugins\su_mcp_bridge\` |

**macOS:**

| Source (in repo) | Destination |
|---|---|
| `ruby_plugin/su_mcp_bridge.rb` | `~/Library/Application Support/SketchUp 2025/SketchUp/Plugins/su_mcp_bridge.rb` |
| `ruby_plugin/su_mcp_bridge/` | `~/Library/Application Support/SketchUp 2025/SketchUp/Plugins/su_mcp_bridge/` |

---

## 3 — Launch SketchUp 2025

Start SketchUp 2025. You should see:

- A new **Extensions → SU MCP Bridge** menu with **Dashboard & Logs**, **Ruby Console (Developer)**, **Configure Port...**, **Open Live View in Browser**, **Stop Live View**, **Restart Server**, **Stop Server**, and **Cache Stats**.
- A startup log line in the Ruby Console: `SU MCP Bridge Server started on port 9876 (v1.0.0)`.

---

## 4 — Verify the bridge (requires SketchUp running)

```bash
saie ping
```

Expected output:

```text
PONG  plugin_v1.0.0 (latency: ...ms)
```

If the ping fails:

- Open SketchUp's Ruby Console (`Window → Ruby Console` or `Extensions → SU MCP Bridge → Ruby Console (Developer)`) and check for plugin load errors.
- Check whether port 9876 is already in use (`netstat -an | findstr 9876` on Windows, `lsof -i :9876` on macOS).
- Check `~/.su_mcp_port` to see which port the plugin actually bound.

---

## 5 — Wire up an MCP client

See [docs/MCP_CLIENTS.md](MCP_CLIENTS.md) for Claude Desktop, Claude Code, Cursor, and Cline setup.

For Claude Desktop, add:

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

## Uninstall

```bash
pip uninstall saie
```

Then delete `su_mcp_bridge.rb` and `su_mcp_bridge/` from the SketchUp `Plugins` directory above, plus `~/.saie/` if you want to remove your user config.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `saie ping` fails with connection refused | SketchUp isn't running, or the plugin failed to load. Check SketchUp's Ruby Console. |
| A live command says that the plugin is older (or newer) than the Python package | Both have to come from the same version of SAIE. Update the plugin with `scripts/install_plugin.ps1` (macOS: `scripts/install_plugin.sh`) and open SketchUp again; or update the package with `pip install`. No command was run. |
| `saie agent` errors with `ANTHROPIC_API_KEY not set` | Set `ANTHROPIC_API_KEY` in your shell, or install `.[ollama]` and pass `--provider ollama`. |
| Targeting a different SketchUp Plugins version folder | Pass `-Version <YYYY>` to `install_plugin.ps1` (`--version <YYYY>` to `install_plugin.sh`) or edit `[sketchup].version` in `saie.toml`. Note: only SketchUp 2025 has been tested. |
| `execute_ruby` returns a disabled error | Raw Ruby execution is off by default. Set `[experimental] enable_raw_ruby_exec = true` in `saie.toml` or set `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`. |
