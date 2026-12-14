<div align="center">

# SAIE

**SketchUp Automation & Intelligence Engine**

*The Model Context Protocol bridge between AI agents and SketchUp 2025.*

[![Status: Beta](https://img.shields.io/badge/status-beta-yellow.svg)](pyproject.toml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![SketchUp 2025](https://img.shields.io/badge/SketchUp-2025-red.svg)](https://www.sketchup.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![MCP Compatible](https://img.shields.io/badge/MCP-Compatible-purple.svg)](https://modelcontextprotocol.io/)
[![CI](https://github.com/iamahsanmehmood/saie/actions/workflows/ci.yml/badge.svg)](https://github.com/iamahsanmehmood/saie/actions)

</div>

---

SAIE lets **Claude Desktop, Claude Code, Cursor, Cline, Ollama, and other MCP clients** drive SketchUp 2025 natively. AI agents can build walls, cut openings, place components, run clash detection, generate walkthroughs, and inspect entities — over a declarative JSON-RPC contract, with raw Ruby evaluation disabled by default.

> **Status & compatibility:** SAIE is currently in **Beta** (`Development Status :: 4 - Beta`). It was developed and tested on **SketchUp 2025**; **SketchUp 2026 has not been tested yet** (and SketchUp 2024 is untested). See [docs/LIMITATIONS.md](docs/LIMITATIONS.md) for known SketchUp engine caveats such as sequential boolean wall cuts and clearing heavy models.

It ships:

- A **Python MCP server** (`saie-mcp`) — registers **92** MCP tools over stdio (or SSE / streamable HTTP), including 22 offline/non-bridge `.skp` file-mode, drawing-reader (PDF/DXF), component-library, CC0 asset-fetch, jurisdiction-standards, and construction-rule-check tools that need no SketchUp running, plus 7 built-in domain skills exposed as MCP prompts and MCP resources.
- A **Ruby SketchUp plugin** — runs inside SketchUp 2025, listens on a local WebSocket (`127.0.0.1:9876`), and dispatches 67 JSON-RPC methods.
- A **CLI** (`saie`, with legacy alias `sb`) — 27 subcommands for terminal control without an MCP host.
- A **live MJPEG stream** — watch the SketchUp viewport in a local browser while an agent works.
- A **central config file** (`saie.toml`) — shared schema loaded by both `saie.get_config()` (Python) and `SUMCPBridge::Config` (Ruby).

---

## Highlights

| Capability | What you can do |
|---|---|
| **Walls + openings** | Build walls from centerlines (Python helper resolves butt/T/cross joints), cut doors and windows with boolean subtraction (see [docs/LIMITATIONS.md](docs/LIMITATIONS.md) regarding multiple sequential cuts on one wall). |
| **Slabs + roofs** | Polygon-based slabs at any Z; flat, shed, gable, and hip roofs. |
| **Components & primitives** | Place `.skp` components or built-in door/window recipes; create boxes, spheres, cylinders, cones, and pyramids; assign materials and layers. |
| **Live view stream** | Local HTTP MJPEG server on port `9877`. On Windows, `source="window"` captures SketchUp's framebuffer via Win32 GDI (including axes and selection highlights); `source="view"` uses `view.write_image` (used as fallback on macOS). |
| **AI snapshots** | `view_snapshot` returns an inline base64 JPEG directly to the MCP client. |
| **View control** | Orbit, zoom, pan, set/get camera, select/deselect, and isolate/show entities via MCP. |
| **Reports** | Markdown, CSV, and JSON model reports; persistent BIM attribute dictionaries on entities. |
| **Clash detection** | AABB overlap analysis with severity grading. |
| **Walkthroughs** | Orbital, flythrough, and cinematic frame renders (stitched to MP4 when FFmpeg is available). |
| **HQ renders** | Up to 3840×2880 renders across canonical camera presets (`plan`, `iso`, `elev_n/e/s/w`). |
| **DXF import** | Parse 2D DXF lines and polylines into wall creation specs via `ezdxf`. |
| **File mode (no SketchUp needed)** | Inspect, build, diff, scrub, and export `.skp` files directly on disk via `openskp`: version/units/counts/bounds, paged hierarchy tree, per-entity faces/edges/attributes, builder quantity takeoff, declarative `.skp` creation from a JSON plan (`file_build`), content-based diff (`file_compare`), non-destructive provenance scrubbing (`file_scrub`), provenance report, and export to GLB, OBJ, STL, PLY, IFC, DAE, KMZ, JSON, and DXF. |
| **Domain skills** | Built-in Markdown skills (`sketchup-modelling`, `reading-drawings`, `construction-basics`, `lgs-framing`, `takeoff-and-quantities`) under `skills/` + `AGENTS.md`, served by `saie-mcp` as MCP prompts and `saie://skills/*` MCP resources. |
| **Project system** | Per-project folders for models, captures, reports, scan snapshots, exports, and assets. |
| **BIM attribute DB** | Read, list, search, set, and bulk-set SketchUp attribute dictionaries on tracked entities. |

---

## Architecture

```
┌────────────────────┐      MCP stdio       ┌─────────────────┐
│  Claude Desktop    │ ────────────────────▶│                 │
│  Claude Code       │                      │  saie-mcp       │
│  Cursor / Cline    │                      │  (Python MCP    │
└────────────────────┘                      │   server)       │
                                            │                 │
┌────────────────────┐      direct WS       │                 │
│  saie CLI          │ ────────────────────▶│                 │
└────────────────────┘                      │                 │
                                            │                 │
┌────────────────────┐      tool use        │                 │
│  Anthropic agent   │ ────────────────────▶│                 │
│  Ollama agent      │                      └────────┬────────┘
└────────────────────┘                               │
                                                     │ JSON-RPC 2.0
                                                     │ over WebSocket
                                                     ▼
                                            ┌─────────────────┐
                                            │  SketchUp 2025  │
                                            │  + Ruby plugin  │
                                            │  + MJPEG :9877  │
                                            └─────────────────┘
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full method registry and entity lifecycle.

---

## Quick Start

### Prerequisites

- **Python 3.10+** (sufficient on its own for offline file mode: `file_*` MCP tools and `saie file ...`)
- **SketchUp 2025** installed for live modeling (Windows or macOS; SketchUp 2026 is not tested yet)
- *Optional:* Anthropic API key (`ANTHROPIC_API_KEY`) or local Ollama server (for `saie agent`)

### 1. Install from source

SAIE is **not published to PyPI yet** (a PyPI package is planned). Install from source:

```bash
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e .
```

Or install directly from GitHub:

```bash
pip install git+https://github.com/iamahsanmehmood/saie.git
```

Optional extras when installing from a local clone:

```bash
pip install -e ".[dev]"      # pytest, pytest-cov, ruff, mypy
pip install -e ".[agent]"    # anthropic SDK for `saie agent`
pip install -e ".[ollama]"   # openai SDK for `saie agent --provider ollama`
pip install -e ".[dev,all]"  # everything above
```

Verify the CLI and MCP entry points (no SketchUp needed):

```bash
saie --help
saie-mcp --help
```

### 2. Install the SketchUp Ruby plugin

**Windows (PowerShell):**

```powershell
.\scripts\install_plugin.ps1
```

**macOS:**

```bash
./scripts/install_plugin.sh
```

The installer copies (or symlinks/junctions with `-Symlink` / `--symlink`) `ruby_plugin/su_mcp_bridge.rb` and `ruby_plugin/su_mcp_bridge/` into SketchUp's `Plugins` folder and seeds `~/.saie/saie.toml` if not already present.

For manual install instructions see [docs/INSTALL.md](docs/INSTALL.md).

### 3. Launch SketchUp 2025

The plugin registers and auto-starts on launch. Look for **Extensions → SU MCP Bridge** in SketchUp's menu bar. The WebSocket bridge listens on `ws://127.0.0.1:9876` by default.

### 4. Verify connectivity

```bash
saie ping
# PONG  plugin_v1.0.0 (latency: ...ms)
```

### 5. Build something (requires SketchUp running)

```bash
# With Claude (requires `pip install -e ".[agent]"`)
export ANTHROPIC_API_KEY="sk-ant-..."
saie agent "Build a 6x6m room with a door on the south wall"

# With local Ollama (requires `pip install -e ".[ollama]"` and `ollama serve`)
saie agent --provider ollama --model qwen2.5:7b "Draw a table with 4 legs"
```

### 6. Watch live (requires SketchUp running)

Start the live-view server via the `start_live_view` MCP tool or from SketchUp's menu (**Extensions → SU MCP Bridge → Open Live View in Browser**), then open `http://localhost:9877/`.

---

## MCP Client Setup

### Claude Desktop

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "saie": {
      "command": "saie-mcp"
    }
  }
}
```

### Claude Code / Cursor / Cline / other stdio MCP hosts

Point the host at the `saie-mcp` console script (or `python -m saie` using the Python interpreter from your virtual environment). See [docs/MCP_CLIENTS.md](docs/MCP_CLIENTS.md) for per-client configuration snippets.

### Programmatic MCP client example

A runnable stdio MCP client example that requires no SketchUp instance is included at [examples/mcp_client_demo.py](examples/mcp_client_demo.py):

```bash
python examples/mcp_client_demo.py
```

---

## File mode (no SketchUp needed)

SAIE bundles [OpenSKP](https://github.com/iamahsanmehmood/openskp) (`openskp>=1.8.0`) so AI agents and CLI users can read, build, quantify, diff, scrub, check provenance on, and export `.skp` files directly from disk **with no SketchUp installed or running and without opening the WebSocket bridge**.

Both modern VFF (SketchUp 2021+) and classic (pre-2021) `.skp` files are supported:

| MCP Tool | CLI Command | What it does |
|---|---|---|
| `file_info` | `saie file info <path>` | SketchUp version, container format (`vff`/`classic`), units, counts (definitions, instances, faces, edges, materials, tags, scenes), world bounding box, and model attribute dictionaries |
| `file_tree` | `saie file tree <path>` | Paged hierarchy of groups and component instances with names, tags, transforms, bounds, solid status, and counts (`--limit`, `--offset`, `--type`, `--max-depth`) |
| `file_inspect` | `saie file inspect <path> <target>` | Full detail for one definition, placed instance (by path, name, or GUID), or `root`: faces with areas, edges with lengths, materials, attribute dictionaries, and solid volume |
| `file_quantities` | `saie file quantities <path>` | Builder takeoff totals: face area by material and by tag, edge length by tag, placed instance counts by definition, and volumes of all closed manifold solids |
| `file_export` | `saie file export <path> --format <fmt>` | Export to `glb`, `obj`, `stl`, `ply`, `ifc`, `dae`, `kmz`, `json`, or `dxf` via OpenSKP's public exporters without ever overwriting the input (writes under `<active-project>/exports/` by default, or `<source-dir>/exports/` when no project is active) |
| `file_provenance` | `saie file provenance <path>` | OpenSKP provenance report: stored save versions, GUIDs, timestamps, embedded paths, geolocation, and plugin attribute dictionaries |
| `file_compare` | `saie file compare <path_a> <path_b>` | Compare two `.skp` files by names and content (never internal IDs): definitions added/removed/changed, instance counts per definition, materials and colors, tags, total face area per material and per tag, and world bounds |
| `file_scrub` | `saie file scrub <path> <out_path> [--dry-run]` | Preview or strip provenance metadata (contributor, paths, timestamps, location, GUIDs, plugin dictionaries) via `openskp.scrub()` into a new file without ever overwriting the input |
| `file_build` | `saie file build <plan.json> <out_path> [--overwrite]` | Write a new `.skp` file (VFF or classic) from a validated declarative JSON geometry plan (definitions, instances with transforms, faces with holes, materials, tags, scenes) in one call; refuses to overwrite unless `--overwrite` / `overwrite=true` (schema in [docs/FILE_BUILD_SCHEMA.md](docs/FILE_BUILD_SCHEMA.md)) |
| `file_import_mesh` | `saie file import-mesh <mesh> <out.skp>` | Import a `.glb`, `.gltf`, or `.obj` (+ `.mtl`) mesh into a single-component `.skp` via OpenSKP: scales units to mm (reports assumed unit and accepts overrides), places origin at bottom centre, merges coplanar same-material triangles into faces, softens edges within a dihedral threshold, keeps materials/colours, refuses Draco/meshopt/skins/morphs cleanly, and never overwrites unless `--overwrite` / `overwrite=true` |
| `library_index` | `saie library index <folder>` | Index every `.skp` under a user-specified folder (never scans a default directory) into a cached JSON index keyed by `(path, size, mtime)` with bounds, origin placement, face count, definitions, tags, materials, and preview thumbnails |
| `library_search` | `saie library search [query] --folder <folder>` | Search an indexed `.skp` library by keywords (names, definitions, tags, materials) and width/depth/height size ranges in mm |
| `asset_search` | `saie asset search [query]` | Search CC0 public 3D models and PBR materials on Poly Haven and ambientCG via their official public JSON APIs (never scrapes; refuses 3D Warehouse and non-CC0 sources) |
| `asset_fetch` | `saie asset fetch <id> --source <src> --folder <dir>` | Download a CC0 asset from Poly Haven or ambientCG into a user-specified folder, convert meshes (or PBR material swatches) to `.skp` with `source_url`, `author`, and `licence` in `saie_asset` component attributes, and write `manifest.json` next to the files |
| `drawing_read` | `saie drawing read <path>` | Read PDF (text, dimension strings, title blocks, sheet index, scale notes, vector lines) and DXF (layers, lines, polylines, dimensions, blocks, text, extents) drawing files offline via `pypdf` & `ezdxf` |
| `standards_lookup` | `saie check standards <location> [--system ...]` | Look up the building code in force and residential/structural standards (LGS, timber, concrete, masonry), free-to-read status, and official links by country or state/province (`rules/jurisdictions.json`: USA, Canada, Australia, New Zealand, UK, EU Eurocodes); never guesses when location is omitted |
| `check_rules_list` | `saie check rules [--system ...] [--location ...]` | List SAIE's sourced public construction rule tables (`rules/*.json`, each row tagged with `jurisdiction`, citing AISI S230-19, AISI S240-20, HUD 2017, CMHC 2014, ICC 2021 IRC, UK Approved Document A, Australia NCC 2022 Housing Provisions); checks and vocabulary only |
| `check_stud_spacing` | `saie check stud-spacing <path>` | Check wall stud on-center spacing (and LGS height limit) on a `.skp` model, reporting broken rule rows as advisory warnings citing exact standard, edition, and section |
| `check_opening_clearances` | `saie check opening-clearances <path>` | Check door/window rough opening clearances, header presence, flanking king studs, and header end bearing on a `.skp` model, reporting broken rule rows as warnings |
| `check_framing_members` | `saie check framing-members <path>` | Check wall stud minimum cross-section sizes, floor joist / roof rafter spacing limits, and negatively scaled (mirrored) framing instances |
| `check_concrete_elements` | `saie check concrete <path>` | Check cast-in-place/precast concrete slab thickness, footing width/depth, concrete wall thickness, and rebar clear cover (only when rebar is modelled) against free public residential codes |
| `check_masonry_elements` | `saie check masonry <path>` | Check masonry wall/leaf thickness, cavity width, wall height-to-thickness (`h/t`) slenderness ratio, and lintel end bearing (when lintels are modelled) against free public residential codes |

CLI examples (add `--json` to any subcommand for machine-readable output):

```bash
saie file info model.skp
saie file tree model.skp --limit 25 --offset 0
saie file inspect model.skp "WallAssembly / BrickPanel"
saie file quantities model.skp
saie file export model.skp --format ifc
saie file export model.skp --format kmz --latitude 48.8584 --longitude 2.2945
saie file provenance model.skp
saie file compare rev1.skp rev2.skp
saie file scrub model.skp clean.skp --dry-run
saie file build plan.json model.skp
saie file import-mesh chair.glb chair.skp --soften-angle-deg 20
```

---

## CLI Reference

Selected commands from the 27 `saie` subcommands (full reference in [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md)):

| Command | Purpose |
|---|---|
| `saie ping` | Test bridge connectivity |
| `saie status` | Bridge status + scene summary |
| `saie summary` | Token-efficient model digest |
| `saie scan` | Deep recursive scan |
| `saie report --format md\|csv\|json` | Generate model report |
| `saie clash` | Run clash detection |
| `saie verify W1 DOOR_1` | Confirm entity IDs exist |
| `saie capture [preset]` | Capture a view (`plan`, `iso`, `elev_n/e/s/w`) |
| `saie capture-all` | Capture all 6 canonical views |
| `saie render [preset]` | Ultra-HQ render (3840×2880) |
| `saie walkthrough [preset]` | Orbital / flythrough / cinematic walkthrough |
| `saie save [path]` | Save the model |
| `saie new` / `saie open <path>` / `saie clear` | Model file lifecycle |
| `saie model-info` | Model metadata |
| `saie project create\|list\|open\|info` | Project folder management |
| `saie file info\|tree\|inspect\|quantities\|export\|provenance\|compare\|scrub\|build\|import-mesh ...` | Offline `.skp` file mode via OpenSKP (no SketchUp needed) |
| `saie library index\|search ...` | Offline `.skp` component library index and search |
| `saie asset search\|fetch ...` | CC0 public asset search & fetch (Poly Haven, ambientCG) |
| `saie check standards\|rules\|stud-spacing\|opening-clearances\|framing-members\|concrete\|masonry ...` | Offline jurisdiction standards lookup and construction rule checks against sourced `rules/*.json` tables |
| `saie drawing read <path> [--pages ...] [--no-vectors]` | Offline PDF & DXF drawing file reader (text, dimensions, title blocks, sheet index, layers, vectors) |
| `saie sketchup start\|stop\|restart` | Windows SketchUp process lifecycle |
| `saie house [prompt]` | Template house generator |
| `saie agent "<prompt>"` | Anthropic or Ollama (`--provider ollama`) agent |
| `saie mcp` | Run the MCP server on stdio (same as `saie-mcp`) |

`sb` and `sketchup-mcp` are kept as legacy command aliases for `saie` and `saie-mcp`.

---

## MCP Tools (92)

The MCP server registers **92** tools:

**Scene queries**
`ping` `hello` `scene_summary` `deep_scan` `model_info` `get_selection` `inspect_entity` `export_model_json` `verify_model` `verify_saved`

**Geometry**
`create_wall` `modify_wall` `delete_wall` `cut_opening` `cut_openings` `modify_opening` `delete_opening` `create_slab` `create_roof` `delete_roof` `create_primitive` `place_component` `delete_component` `create_dimension` `delete_entity`

**Materials & layers**
`upsert_material` `assign_material` `upsert_layer` `assign_layer`

**BIM metadata**
`get_entity_attribute` `list_entity_dictionaries` `find_entities_by_attribute` `set_entity_attribute` `set_entity_attributes_bulk`

**View control**
`orbit_view` `zoom_view` `zoom_extents` `zoom_selection` `pan_view` `set_camera` `get_camera` `select_entity` `deselect_entity` `clear_selection` `isolate_entity` `show_all`

**Captures & live view**
`view_snapshot` `capture_view` `capture_view_to_dir` `capture_canonical` `capture_hq_render` `start_live_view` `stop_live_view` `live_view_status` `configure_live_view`

**Reports & analysis**
`generate_report` `detect_clashes` `parse_dxf_plan`

**Lifecycle & projects**
`new_file` `open_file` `save_file` `save_as` `clear_model` `undo` `create_project` `set_active_project` `list_all_projects`

**Animation**
`generate_walkthrough`

**Batch & advanced**
`batch_operations` `execute_ruby`

**File mode (offline .skp)**
`file_info` `file_tree` `file_inspect` `file_quantities` `file_export` `file_provenance` `file_compare` `file_scrub` `file_build` `file_import_mesh`

**Component library (offline .skp)**
`library_index` `library_search`

**CC0 public assets (no SketchUp needed)**
`asset_search` `asset_fetch`

**Construction rule checks, standards lookup & drawing reader (offline)**
`drawing_read` `standards_lookup` `check_rules_list` `check_stud_spacing` `check_opening_clearances` `check_framing_members` `check_concrete_elements` `check_masonry_elements`

> `execute_ruby` is **disabled by default** (`[experimental].enable_raw_ruby_exec = false`). Enable it explicitly in `saie.toml` or via `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true` if you need raw Ruby evaluation.

Full tool reference with parameters and defaults: [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md).

---

## Configuration

`saie.toml` is searched in this order by `saie.get_config()` and `SUMCPBridge::Config`:

1. `$SAIE_CONFIG` environment variable
2. `./saie.toml` in the current working directory
3. `~/.saie/saie.toml`
4. Repo-bundled `saie.toml`

Override any field in `saie.toml` with `SAIE_<SECTION>_<KEY>` environment variables (for example `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true` or `SAIE_BRIDGE_PORT=9999`). The Python CLI and MCP server also read `SKETCHUP_HOST`, `SKETCHUP_PORT`, `ANTHROPIC_API_KEY`, `OLLAMA_HOST`, and `SU_MCP_BRIDGE_LOG`.

| Section | Controls |
|---|---|
| `[bridge]` | WebSocket host/port, fallback range, timeout, port-file setting |
| `[stream]` | MJPEG port, FPS, JPEG quality, capture source |
| `[sketchup]` | SketchUp version (used by plugin install scripts), install/plugins paths |
| `[projects]` | Project root directory and subfolder layout |
| `[capture]` | Default preset/resolution/style for captures |
| `[agents]` | Default AI provider, model names, Ollama endpoint |
| `[logging]` | Log level, ring-buffer size, optional log file |
| `[security]` | Localhost flag and reserved auth token field |
| `[experimental]` | Feature flags (including `enable_raw_ruby_exec = false` by default) |

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for which keys are currently wired at runtime vs reserved, and [docs/PORTS.md](docs/PORTS.md) for port discovery details.

---

## Documentation

| Document | What it covers |
|---|---|
| [INSTALL.md](docs/INSTALL.md) | Source install, SketchUp plugin setup, uninstall |
| [AGENTS.md](AGENTS.md) | Agent skill index & mandatory project-intake rule: `project-intake`, `sketchup-modelling`, `reading-drawings`, `construction-basics`, `construction-systems`, `lgs-framing`, and `takeoff-and-quantities` |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Every `saie.toml` field and env var |
| [PORTS.md](docs/PORTS.md) | Local TCP ports and port-discovery files |
| [MCP_TOOLS.md](docs/MCP_TOOLS.md) | All 92 MCP tools with parameters and defaults |
| [FILE_BUILD_SCHEMA.md](docs/FILE_BUILD_SCHEMA.md) | Declarative JSON geometry plan schema for `file_build` ([JSON Schema](docs/file_build_plan.schema.json)) |
| [OPTIONAL_GENERATORS.md](docs/OPTIONAL_GENERATORS.md) | Reuse ladder (library → native tools → generate) and optional external generator boundaries (Sculta, `manifold3d`, `build123d`) |
| [evals/README.md](evals/README.md) | Offline brief evaluations (`lgs_wall_panel`, `single_room_house`, `intake_extension_gaps`, `intake_workshop_skp`), `file_*` & intake grading checks, and explicit reference plans/replies |
| [MCP_CLIENTS.md](docs/MCP_CLIENTS.md) | Claude Desktop, Claude Code, Cursor, Cline, and HTTP transport wiring |
| [CLI_REFERENCE.md](docs/CLI_REFERENCE.md) | All 27 `saie` / `sb` subcommands |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Bridge design and 67 JSON-RPC handlers |
| [API_REFERENCE.md](docs/API_REFERENCE.md) | Raw JSON-RPC 2.0 method catalog |
| [PROJECT_SYSTEM.md](docs/PROJECT_SYSTEM.md) | Per-project folder layout and Python API |
| [action_schema.md](docs/action_schema.md) | Declarative action wire contract |
| [bim_metadata_schema.md](docs/bim_metadata_schema.md) | BIM attribute dictionary conventions |
| [LIMITATIONS.md](docs/LIMITATIONS.md) | Known SketchUp engine and pipeline limitations |
| [ISSUES.md](docs/ISSUES.md) | Historical `HouseGenerator` geometry notes |
| [PUBLISHING.md](docs/PUBLISHING.md) | Planned release channels and maintainer checklist |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup and PR checklist |
| [CHANGELOG.md](CHANGELOG.md) | Version history |

---

## Live View

Start the live-view HTTP server via the `start_live_view` MCP tool (e.g. `start_live_view(fps=8)`) or inside SketchUp via **Extensions → SU MCP Bridge → Open Live View in Browser**, then open `http://localhost:9877/`.

On Windows, the default `source="window"` mode reads SketchUp's window device context via Win32 GDI (`GetWindowDC` + `BitBlt`), capturing axes, selection outlines, and viewport overlays even when another window is in front. On macOS (or when `source="view"` is selected), frames are rendered via SketchUp's `view.write_image`.

---

## Security Model

- **Localhost only.** Both the Ruby WebSocket bridge (`transport.rb`) and HTTP MJPEG stream server (`stream_server.rb`) bind to `127.0.0.1` only. Authentication token enforcement is not implemented yet, so keep both ports local.
- **Raw Ruby evaluation is disabled by default.** The `execute_ruby` MCP tool and `ops.execute_ruby` RPC handler reject calls unless `[experimental].enable_raw_ruby_exec = true` in `saie.toml` or `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true` is set in the environment.

---

## Development

```bash
# Clone and install dev dependencies
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e ".[dev]"

# Run unit tests (no SketchUp needed)
pytest tests/unit -v

# Lint and format check (matches CI)
ruff check src/
ruff format --check src/

# Run integration tests (requires SketchUp 2025 running with the plugin loaded)
pytest tests/integration/test_bridge.py -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development guide.

---

## Publishing Status

SAIE is **not published yet** — there is currently no PyPI package, GitHub Release, or registry listing (MCP Registry, Smithery, mcp.so, or Cline marketplace). Install from source using the instructions above. Planned release steps are documented in [docs/PUBLISHING.md](docs/PUBLISHING.md).

---

## License

[MIT](LICENSE) — © 2026 Ahsan Mehmood.

## Author

**Ahsan Mehmood** — [@iamahsanmehmood](https://github.com/iamahsanmehmood)
