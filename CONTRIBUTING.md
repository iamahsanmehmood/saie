# Contributing to SAIE (SketchUp Automation & Intelligence Engine)

Thank you for considering contributing! This guide covers local setup, testing, and how to add new operations.

> Note: The canonical CLI commands are `saie` and `saie-mcp`, with `sb` and `sketchup-mcp` kept as backward-compatible aliases. The internal Python implementation lives under `src/su_mcp_bridge/` (re-exported via `src/saie/`).

## Development Setup

### Prerequisites

- **Python 3.10+**
- **SketchUp 2025** (for live integration testing; SketchUp 2026 is not tested yet)
- **Git**

### 1. Clone and Install

```bash
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e ".[dev]"
```

### 2. Deploy the Ruby Plugin

**Windows (PowerShell):**

```powershell
.\scripts\install_plugin.ps1 -Symlink
```

**macOS:**

```bash
./scripts/install_plugin.sh --symlink
```

Or manually link/copy `ruby_plugin/su_mcp_bridge/` and `ruby_plugin/su_mcp_bridge.rb` into SketchUp's `Plugins` folder (see [docs/INSTALL.md](docs/INSTALL.md)).

### 3. Verify

```bash
# Works without SketchUp:
saie --help
saie-mcp --help
pytest tests/unit -v

# With SketchUp 2025 running:
saie ping
# Expected: PONG  plugin_v1.0.0 (latency: ...ms)
```

---

## Running Tests & Checks

```bash
# Unit tests (works without SketchUp)
pytest tests/unit -v

# With coverage
pytest tests/unit --cov=su_mcp_bridge --cov-report=term-missing

# Single test file
pytest tests/unit/core/test_geometry.py -v

# Lint and formatting (same checks as CI)
ruff check src/
ruff format --check src/

# Every live tool in a real SketchUp 2025, with a report (close SketchUp first)
saie livetest

# Integration tests (requires SketchUp 2025 running with the plugin loaded)
pytest tests/integration/test_bridge.py -v
```

`saie livetest` uses the plugin that is installed in SketchUp, so install the changed one first. A new live tool needs a step in `src/su_mcp_bridge/core/live_test.py`; a unit test checks that every live tool has one.

---

## Project Structure

```
saie/
├── ruby_plugin/                 # SketchUp Ruby extension
│   ├── su_mcp_bridge.rb         # Extension loader
│   └── su_mcp_bridge/
│       ├── main.rb              # Server + 67 JSON-RPC handlers
│       ├── config.rb            # saie.toml loader
│       ├── envelope.rb          # JSON-RPC 2.0 envelope helpers
│       ├── transport.rb         # WebSocket server (127.0.0.1:9876)
│       ├── stream_server.rb     # HTTP MJPEG server (127.0.0.1:9877)
│       ├── ai_id.rb             # Entity tracker cache
│       ├── logger.rb            # Logger + subscribers
│       ├── dashboard.rb         # HtmlDialog UI
│       └── ops/                 # Operation handlers (wall, opening, slab, roof, ...)
├── src/
│   ├── saie/                    # Canonical user-facing package & saie-mcp entry point
│   └── su_mcp_bridge/           # Core implementation
│       ├── core/                # Config, geometry, model, diff, apply, reports, projects, file_mode, mesh_import, library, asset_fetch, drawing_read, jurisdictions, construction_checks, skills
│       ├── transport/           # WebSocket client
│       ├── mcp_server/          # MCP server (99 tools, skill prompts & resources)
│       ├── api_agent/           # Anthropic + Ollama agents
│       ├── cli/                 # saie / sb CLI (28 subcommands)
│       ├── parser/              # DXF parser
│       └── tools/               # Tool definition registry
├── skills/                      # Domain knowledge skills (project-intake, sketchup-modelling, reading-drawings, construction-basics, construction-systems, lgs-framing, takeoff-and-quantities)
├── rules/                       # Sourced public construction rule tables & jurisdiction lookup (jurisdictions.json, lgs_framing.json, timber_framing.json, openings_and_clearances.json, concrete.json, masonry.json)
├── evals/                       # Offline brief evaluations (lgs_wall_panel, single_room_house, intake_extension_gaps, intake_workshop_skp) + file_* & intake checkers
├── AGENTS.md                    # Agent skill index and operating rules
├── examples/                    # Runnable examples (mcp_client_demo.py)
├── scripts/                     # Plugin installers (PowerShell + bash)
├── tests/                       # Unit, integration, and benchmark tests
├── docs/                        # Documentation
├── saie.toml                    # Bundled default configuration
└── README.md
```

---

## Code Style

### Python
- **Formatter**: `ruff format` (line length 100, configured in `pyproject.toml`)
- **Linter**: `ruff check src/`
- **Type hints**: Recommended for all public functions
- **Docstrings**: Google-style

### Ruby
- **Style**: SketchUp Ruby API conventions (checked with `ruby -c` in CI)
- **Naming**: `snake_case` for methods, `UPPER_CASE` for constants
- **Module structure**: All ops under `SUMCPBridge::Ops::*`

---

## Adding a New Operation

### 1. Ruby Handler

Create `ruby_plugin/su_mcp_bridge/ops/my_op.rb`:
```ruby
module SUMCPBridge
  module Ops
    module MyOp
      def self.create(params)
        # ... SketchUp API calls ...
        { "ai_id" => params["ai_id"], "status" => "created" }
      end
    end
  end
end
```

### 2. Register in `main.rb`

```ruby
require_relative 'ops/my_op'
# In build_handlers:
"ops.my_op.create" => ->(p) { Ops::MyOp.create(p) },
```

### 3. MCP Tool in `server.py`

```python
@mcp.tool()
def create_my_op(ai_id: str, ...) -> str:
    result = _call("ops.my_op.create", {"ai_id": ai_id, ...})
    return json.dumps(result, indent=2)
```

Update the tool count and tool list in `README.md`, `.mcp.json`, `smithery.yaml`, and `docs/MCP_TOOLS.md` — unit tests verify that the docs stay in sync with the registered tools.

### 4. CLI Command in `sb.py`

Add parser entry + handler function + `DISPATCH` entry if user-facing.

### 5. Tests

Add unit tests under `tests/unit/`.

---

## Pull Request Checklist

- [ ] Unit tests pass (`pytest tests/unit -v`)
- [ ] `ruff check src/` and `ruff format --check src/` pass
- [ ] New Ruby handler registered in `main.rb` and passes `ruby -c`
- [ ] MCP tool added to `server.py` with docstring and documented in `README.md` and `docs/MCP_TOOLS.md`
- [ ] `docs/ARCHITECTURE.md` and `docs/API_REFERENCE.md` updated if new JSON-RPC methods were added
- [ ] No hardcoded user-specific paths
- [ ] Domain errors returned as `{"error": "..."}`

---

## Debugging

### Ruby Console
Open SketchUp → **Extensions → SU MCP Bridge → Ruby Console (Developer)**

### Dashboard
Open SketchUp → **Extensions → SU MCP Bridge → Dashboard & Logs**

### Python Logging
```bash
SU_MCP_BRIDGE_LOG=DEBUG saie status
```

---

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
