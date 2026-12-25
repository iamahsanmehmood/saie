<div align="center">

# SAIE

**SketchUp Automation & Intelligence Engine**

*Offline `.skp` file mode, PDF/DXF drawing reader, component library, jurisdiction checks, domain skills, and a live SketchUp 2025 MCP bridge.*

[![Status: Beta](https://img.shields.io/badge/status-beta-yellow.svg)](pyproject.toml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![SketchUp 2025](https://img.shields.io/badge/SketchUp-2025-red.svg)](https://www.sketchup.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![MCP Compatible](https://img.shields.io/badge/MCP-Compatible-purple.svg)](https://modelcontextprotocol.io/)
[![Views](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fiamahsanmehmood%2Fopenskp%2Fbadges%2Fviews-saie.json)](https://github.com/iamahsanmehmood/openskp/blob/badges/views-history.json)
[![CI](https://github.com/iamahsanmehmood/saie/actions/workflows/ci.yml/badge.svg)](https://github.com/iamahsanmehmood/saie/actions)

</div>

---

SAIE connects **Claude Desktop, Claude Code, Cursor, Cline, Ollama, and CLI workflows** to SketchUp models in two ways:

1. **Offline file mode (Python 3.10+ only — no SketchUp installed or running):** read, build, quantify, diff, scrub, check, and export `.skp` files directly on disk via [OpenSKP](https://github.com/iamahsanmehmood/openskp); read `.pdf` and `.dxf` drawings; index and search local `.skp` component libraries; fetch CC0 3D assets from Poly Haven and ambientCG; look up building codes and structural standards by location; and run sourced construction checks.
2. **Live SketchUp 2025 mode (Python + Ruby plugin):** drive a running SketchUp 2025 session over a local WebSocket JSON-RPC bridge (`127.0.0.1:9876`) to create walls, openings, slabs, roofs, and components, inspect scenes, run clash detection, capture viewport snapshots, stream live MJPEG video (`:9877`), and manage BIM attributes.

> **Status & compatibility:** SAIE is in **Beta** (`Development Status :: 4 - Beta`) and is **not published to PyPI yet** — install from source below. Offline tools require only Python 3.10+. Live mode was developed and tested on **SketchUp 2025** (SketchUp 2026 and 2024 have not been tested). Raw Ruby execution (`execute_ruby`) is disabled by default. See [docs/LIMITATIONS.md](docs/LIMITATIONS.md) for known SketchUp engine caveats.

### Built with SAIE

<div align="center">
<img src="docs/images/saie-villa.gif" width="720" alt="A two-storey villa assembles part by part, then turns into its own light steel frame"/>
</div>

**Watch the two-minute film:**

https://github.com/user-attachments/assets/2b38c108-3a05-417a-89bd-c0db39dc8ae9

An AI agent built this villa from one written request, offline, without SketchUp. It then looked at its own work and corrected it:

| | First version | After the agent's review |
|---|---|---|
| Placed components and groups | 922 | 1,201 |
| Faces | 13,349 | 15,835 |
| Balcony roof | nothing holding it up | three posts |
| Way into the shower | 350 mm | 750 mm |

The agent opened 87 pictures of the model in ten minutes to find these. An agent then built a light steel frame for the same villa: 995 members in 38 wall panels, a floor and a roof. `saie file build` flagged 16 parts that were not closed solids, and the agent repaired all 16. The frame shows modelling and checking only: its sections are assumed, not engineered.

| Garden side | Ground floor, with the roof and upper floor hidden |
|---|---|
| ![Two-storey white villa with a glass-railed balcony, a terrace and a pool](docs/images/villa-garden.jpg) | ![View into the ground floor: living room, dining table, kitchen with an island, and stairs](docs/images/villa-ground-floor.jpg) |

The agent wrote its own Python script to generate the JSON plan, and `saie file build` turned that plan into the `.skp` file. The pictures and the film were rendered in Blender from SAIE's GLB export. Ready-made shapes were added to `file_build` after this villa was made ([docs/FILE_BUILD_SCHEMA.md](docs/FILE_BUILD_SCHEMA.md)); ready-made building parts are the next step.

<sub>Film music: "Horizons" by Scott Buckley, www.scottbuckley.com.au, CC BY 4.0.</sub>

### Case Study: a House from 25 Scanned Drawings

[![The Robie House, built by an AI agent from scanned drawings](examples/robie-house/images/house.jpg)](https://openskp.com/blog/robie-house-from-25-drawings.html)

An AI agent read the 1963 survey drawings of Frank Lloyd Wright's Robie House, built it as a `.skp` file with SAIE, and measured the result against the sheets: 95 % of the edges on the main floor plan lie within 50 mm of a drawn line (9 % would by chance). [Watch the film and read the story](https://openskp.com/blog/robie-house-from-25-drawings.html), or open the [case study](examples/robie-house/README.md) with the model, the drawings and a script that repeats the measurement.

### What Ships Today

- **Python MCP server (`saie-mcp`):** registers **97** MCP tools (an AI sees a short list of 20) over stdio (or SSE / streamable HTTP) — **27** offline/non-bridge tools + **70** live SketchUp bridge tools — plus **7** built-in domain skills exposed as MCP prompts (`7`) and `saie://skills/*` MCP resources (`14`).
- **CLI (`saie`, legacy alias `sb`):** **27** subcommands covering both offline file/drawing/library/asset/check workflows and live SketchUp control.
- **Ruby SketchUp 2025 plugin:** runs inside SketchUp 2025, listens on `127.0.0.1:9876`, dispatches **67** JSON-RPC methods, and serves an optional local MJPEG viewport stream on `127.0.0.1:9877`.
- **Shared configuration (`saie.toml`):** read by both `saie.get_config()` (Python) and `SUMCPBridge::Config` (Ruby).

---

## File Mode vs. Live Mode

```
                         ┌──────────────────────────────┐
Claude Desktop / Code ──▶│                              │───▶ Offline on disk (no SketchUp):
Cursor / Cline (MCP)     │  saie-mcp / saie CLI         │     • .skp read/build/diff/scrub/export (openskp)
saie CLI / Python API ──▶│  97 MCP tools · 27 CLI cmds  │     • .pdf / .dxf drawing_read (pypdf, ezdxf)
Anthropic / Ollama    ──▶│  7 skills · 5 rule tables    │     • .skp component library index & search
                         └──────────────┬───────────────┘     • CC0 asset fetch (Poly Haven, ambientCG)
                                        │                     • Jurisdiction standards & check_* rules
                                        │ JSON-RPC 2.0 over ws://127.0.0.1:9876
                                        ▼ (only for live tools)
                         ┌──────────────────────────────┐
                         │  SketchUp 2025 + Ruby plugin │───▶ Live MJPEG stream (http://127.0.0.1:9877/)
                         └──────────────────────────────┘
```

| Mode | Requires SketchUp? | What it covers today |
|---|---|---|
| **Offline file mode** | **No** (Python 3.10+ only) | `.skp` inspection, offline parallel PNG rendering (`file_view` with depth buffer, materials, transparency, edges, and section cuts), quantities, declarative `file_build`, GLB/glTF/OBJ import, diff, provenance/scrub, 9 export formats (`glb`, `obj`, `stl`, `ply`, `ifc`, `dae`, `kmz`, `json`, `dxf`); PDF/DXF `drawing_read`; local `.skp` library index & search; CC0 Poly Haven/ambientCG fetch; jurisdiction `standards_lookup`; offline `check_*` construction rule audits. |
| **Live SketchUp 2025 mode** | **Yes** (SketchUp 2025 + Ruby plugin) | Interactive walls (butt/T/cross joints), boolean door/window openings, slabs, roofs, primitives, component placement, materials & tags, BIM attribute dictionaries, camera/selection/isolate controls, inline `view_snapshot` JPEGs, HQ renders (up to 3840×2880), walkthroughs, clash detection, reports, live MJPEG stream, undo, and batch operations. |

---

## Core Capabilities

### 1. Offline `.skp` File Mode (via OpenSKP)

Powered by [OpenSKP](https://github.com/iamahsanmehmood/openskp) (`openskp>=1.8.0`), supporting both modern VFF (SketchUp 2021+) and classic (pre-2021) `.skp` files without opening SketchUp or the WebSocket bridge:

| MCP Tool | CLI Command | What it does |
|---|---|---|
| `file_info` | `saie file info <path>` | SketchUp version, container format (`vff`/`classic`), units, entity/library counts, world bounds in mm/in, and model attribute dictionaries |
| `file_tree` | `saie file tree <path>` | Paged hierarchy of groups/component instances with names, tags, transforms, bounds, and solid flags (`--limit`, `--offset`, `--type`, `--max-depth`) |
| `file_inspect` | `saie file inspect <path> <target>` | Full detail for a definition, placed instance (by path, name, or GUID), or `root`: faces, edges, materials, attributes, and solid volume |
| `file_quantities` | `saie file quantities <path>` | Builder takeoff: face area by material and tag, edge length by tag, placed instance counts by definition, and volumes of closed manifold solids |
| `file_build` | `saie file build <plan.json> <out.skp>` | Build a VFF or classic `.skp` from a validated declarative JSON geometry plan (definitions, transforms, faces with holes, materials, tags, scenes); refuses overwrite unless `--overwrite` ([schema](docs/FILE_BUILD_SCHEMA.md)) |
| `file_import_mesh` | `saie file import-mesh <mesh> <out.skp>` | Convert `.glb`, `.gltf`, or `.obj` (+ `.mtl`) into a single-component `.skp` scaled to mm with bottom-center origin, coplanar triangle merging, edge softening, material retention, and clean refusal of Draco/meshopt/skins/morph targets |
| `file_check` | `saie file check <path>` | Overlapping objects (measured on the real solids), objects that float and walls that hover above their support |
| `file_walk` | `saie file walk <path>` | Walks every stair, or your own lines: holes in the floor, walls in the way, headroom, unequal steps |
| `file_compare` | `saie file compare <a> <b>` | Content-based diff (definitions, instance counts, materials, tags, face areas, world bounds) ignoring internal IDs |
| `file_provenance` | `saie file provenance <path>` | OpenSKP provenance report (save versions, GUIDs, timestamps, embedded paths, geolocation, plugin dictionaries) |
| `file_scrub` | `saie file scrub <in> <out> [--dry-run]` | Preview or strip provenance metadata into a new file without ever overwriting the input |
| `file_export` | `saie file export <path> --format <fmt>` | Export to `glb`, `obj`, `stl`, `ply`, `ifc`, `dae`, `kmz`, `json`, or `dxf` without modifying the input `.skp` (replaces any existing file at the output path) |
| `file_view` | `saie file view <path> [--view iso_se] [--scene NAME] [--eye X,Y,Z] [--focus ...] [--hide-tag TAG]` | Render an offline PNG (standard parallel presets, saved SketchUp `scene` with real perspective/parallel camera, or free `eye_mm`/`target_mm`/`fov`/`ortho_height_mm` camera) via NumPy & Pillow with a depth buffer, front/back materials, per-pixel sorted transparency, scale-aware depth-tested edges, context-preserving `focus` zoom, `hide_tags` exclusion, `target`/`tag` isolation, section cuts, and model-size HUD bar; returns the PNG inline in MCP alongside exact dimensions |

### 2. Drawing Reader (PDF & DXF, Offline)

| MCP Tool | CLI Command | What it does |
|---|---|---|
| `drawing_view` | `saie drawing view <path>` | Shows any part of a sheet, also of a scan, with a measured grid; finds exact line positions |
| `drawing_compare` | `saie drawing compare <path> <model>` | Lays a model over a plan, section or elevation and measures how well it fits |
| `drawing_read` | `saie drawing read <path>` | Reads `.pdf` (via `pypdf`) for per-page text, dimension strings, scale notes, title-block fields, sheet index, paper size, vector line segments in mm, and scanned-PDF detection (`is_likely_scanned`); reads `.dxf` (via `ezdxf`) for `$INSUNITS`, layouts, extents, layers, `LINE`, `LWPOLYLINE`/`POLYLINE`, `DIMENSION`, blocks & placed `INSERT` `ATTRIB`s, and `TEXT`/`MTEXT`. Read-only extraction only. |
| `parse_dxf_plan` | *(MCP tool)* | Parses 2D DXF lines/polylines into wall creation specs for live modeling |

### 3. Component Libraries & CC0 Public Assets (Offline)

SAIE follows a reuse-first ladder documented in [docs/OPTIONAL_GENERATORS.md](docs/OPTIONAL_GENERATORS.md) (search local library / CC0 assets first → native tools / `file_build` → optional external generators last):

| MCP Tool | CLI Command | What it does |
|---|---|---|
| `library_index` | `saie library index <folder>` | Indexes every `.skp` under an explicit user-supplied folder (never scans a default directory) into `<folder>/.saie_library_index.json` + `<folder>/.saie_library_thumbs/` (or beside `index_path` if given). Stores `thumbnail.path` relative to the index directory on disk so moving the library folder preserves thumbnails and `(path, size, mtime)` cache hits, and returns resolved `thumbnail.abs_path` for direct opening. |
| `library_search` | `saie library search [query] --folder <dir>` | Searches an indexed `.skp` library by keywords (name, definitions, tags, materials) and width/depth/height size ranges in mm, returning resolved `file_path` and `thumbnail.abs_path`. |
| `asset_search` | `saie asset search [query]` | Queries the official public JSON APIs of **Poly Haven** and **ambientCG** (v3) for CC0 3D models and PBR materials (no HTML scraping; refuses non-CC0 and 3D Warehouse) |
| `asset_fetch` | `saie asset fetch <id> --source <src> --folder <dir>` | Streams a CC0 asset (with byte-cap & zip-bomb guards) into a user-specified folder, converts to `.skp` with `source_url`, `author`, and `licence` in `saie_asset` attributes, and writes `manifest.json` |

### 4. Jurisdiction Standards & Construction Rule Checks (Offline, Advisory Only)

Checks and vocabulary only — SAIE never generates framing or sizes structural members, never guesses a jurisdiction when location is omitted, and reports broken rules as advisory warnings citing exact free-to-read public sources (`rules/*.json`):

| MCP Tool | CLI Command | What it does |
|---|---|---|
| `standards_lookup` | `saie check standards <location> [--system ...]` | Looks up the governing building code in force (verified `2026-12`), residential & structural standards for LGS, timber, concrete, and masonry, `free_to_read` status, official links, and AHJ amendment caveats across the USA, Canada, Australia, New Zealand, UK, and EU Eurocodes (`rules/jurisdictions.json`) |
| `check_rules_list` | `saie check rules [--system ...] [--location ...]` | Lists all **53** sourced free-to-read rule rows across 5 `rules/*.json` tables (AISI S230-19, AISI S240-20, HUD 2017, CMHC 2014, ICC 2021 IRC, UK Approved Document A, Australia NCC 2022 Housing Provisions) |
| `check_stud_spacing` | `saie check stud-spacing <path> [--location ...]` | Checks wall stud on-center spacing and prescriptive LGS height limits |
| `check_opening_clearances` | `saie check opening-clearances <path> [--location ...]` | Checks rough opening clearances, header presence, flanking king studs, and header end bearing |
| `check_framing_members` | `saie check framing-members <path> [--location ...]` | Checks stud minimum cross-section sizes, floor/roof member spacing, and negatively scaled (mirrored) framing instances |
| `check_concrete_elements` | `saie check concrete <path> [--location ...]` | Checks slab thickness, footing width/depth, concrete wall thickness, and rebar clear cover (when bars are modelled) |
| `check_masonry_elements` | `saie check masonry <path> [--location ...]` | Checks single-wythe and cavity masonry leaf thickness, clear cavity width, wall `h/t` slenderness ratio, and lintel end bearing |

### 5. Seven Built-In Domain Skills (MCP Prompts & Resources)

Every skill lives under `skills/` (bundled inside the Python wheel and indexed in [AGENTS.md](AGENTS.md)) and is exposed by `saie-mcp` as an MCP prompt and a `saie://skills/<name>` MCP resource (plus companion reference resources). The `project-intake` workflow is also embedded directly in `mcp.instructions` so every MCP client receives it on connect:

| Skill | Purpose |
|---|---|
| **`project-intake`** | **Run first on every project:** read all inputs (brief, drawings via `drawing_read`, `.skp` via `file_*`, photos, location via `standards_lookup`), write a concise Findings Sheet, ask **all** open questions once grouped with proposed defaults, then work end-to-end without stopping for small choices |
| **`sketchup-modelling`** | SketchUp geometry/container rules, offline vs. live tool selection, reuse ladder, and verified build loop |
| **`reading-drawings`** | Calling `drawing_read(path)` on PDF/DXF first, drawing-set structure, scale verification, closure checks, and conflict reporting |
| **`construction-basics`** | Assembly order, load paths, walls, openings (headers/jambs/sills/cripples), floors, roofs, and typical residential terminology |
| **`construction-systems`** | LGS, timber, cast/ICF/precast concrete, and single-wythe/cavity masonry assemblies, `standards_lookup`, and offline `check_*` workflows |
| **`lgs-framing`** | Cold-formed steel member roles, panelised hierarchy, stud-in-track seating, opening framing, trusses, and relational checks |
| **`takeoff-and-quantities`** | Quantity takeoff rules, bidirectional schedule reconciliation, surface vs. net area, solid checks, and `file_quantities` / `file_compare` workflows |

### 6. Live SketchUp 2025 Modeling & Inspection

When SketchUp 2025 is running with SAIE's Ruby plugin installed:
- **Geometry & openings:** walls from centerlines with butt/T/cross joint resolution, boolean door/window cuts (see [docs/LIMITATIONS.md](docs/LIMITATIONS.md) for sequential-cut caveats), polygon slabs, flat/shed/gable/hip roofs, primitives, and `.skp` component placement.
- **Inspection, clashes & BIM metadata:** token-efficient `scene_summary`, recursive `deep_scan`, AABB clash detection, Markdown/CSV/JSON model reports, persistent SketchUp attribute dictionaries, and `verify_model` / `verify_saved`.
- **Views, renders & live stream:** orbit/zoom/pan/camera/selection/isolate controls, inline base64 JPEG `view_snapshot`, canonical & HQ renders (up to 3840×2880), orbital/flythrough/cinematic walkthroughs, and local MJPEG viewport streaming at `http://127.0.0.1:9877/` (Win32 GDI window capture on Windows; `view.write_image` on macOS or when `source="view"`).

---

## Short Worked Example (Offline — Zero SketchUp Needed)

Every command below runs locally with Python alone using the LGS wall panel plan shipped in [evals/lgs_wall_panel/reference_plan.json](evals/lgs_wall_panel/reference_plan.json):

```bash
# 1. Build a 4,800 × 90 × 2,700 mm LGS wall panel .skp from an explicit JSON plan
saie file build evals/lgs_wall_panel/reference_plan.json wall_panel.skp
# Built VFF .skp: wall_panel.skp (19854 bytes, units=mm)
# Counts: 13 definitions, 24 placed instances (24 root), 144 faces, 4 materials, 6 tags, 0 scenes

# 2. Inspect file metadata, bounds, and builder quantities (areas, lengths, counts, solid volumes)
saie file info wall_panel.skp
saie file quantities wall_panel.skp
# Bounds mm:  min=[0.0, 0.0, 0.0]  max=[4800.0, 90.0, 2700.0]  size=[4800.0, 90.0, 2700.0]
# Solids:     24 (0.153 m3)   Faces: 144 (10.4956 m2)

# 3. Look up governing LGS standards for a location and run an offline framing check
saie check standards "California, USA" --system lgs
saie check stud-spacing wall_panel.skp --location US
# Jurisdiction: US-CA (California, United States) — 2025 Title 24 (in force since 1 Jan 2026)
# Stud spacing (lgs_wall): ok — 8 studs across 1 wall run(s), 5 regular bay(s) (max=600.0 mm, limit=609.6 mm), 0 warning(s)

# 4. Run the offline deterministic grading suite against the brief
python -m evals.runner lgs_wall_panel wall_panel.skp
# Result: PASS (9/9 checks passed)

# 5. Export to GLB (or IFC/OBJ/STL/DXF/KMZ) without modifying the input .skp
saie file export wall_panel.skp --format glb
# Exported GLB: exports/wall_panel.glb (+ metadata JSON and thumbnail PNG)
```

---

## Installation & Setup

### 1. Install from source (Python 3.10+)

SAIE is **not published to PyPI yet**. Install from a local clone or directly from GitHub:

```bash
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e .
```

Or without cloning first:

```bash
pip install git+https://github.com/iamahsanmehmood/saie.git
```

Optional extras (from a local clone):

```bash
pip install -e ".[dev]"      # pytest, pytest-cov, ruff, mypy
pip install -e ".[agent]"    # anthropic SDK for `saie agent`
pip install -e ".[ollama]"   # openai SDK for `saie agent --provider ollama`
pip install -e ".[dev,all]"  # everything above
```

Verify the offline install (no SketchUp needed):

```bash
saie --help
saie-mcp --help
python examples/mcp_client_demo.py
```

### 2. Connect an MCP Client

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "saie": {
      "command": "saie-mcp"
    }
  }
}
```

For Claude Code, Cursor, Cline, and HTTP/SSE transport wiring, see [docs/MCP_CLIENTS.md](docs/MCP_CLIENTS.md).

### 3. Optional: Live SketchUp 2025 Plugin Setup

Only needed for live SketchUp modeling, captures, and viewport streaming:

**Windows (PowerShell):**

```powershell
.\scripts\install_plugin.ps1
```

**macOS:**

```bash
./scripts/install_plugin.sh
```

Launch SketchUp 2025 (look for **Extensions → SU MCP Bridge**), then test the bridge:

```bash
saie ping
# PONG  plugin_v1.0.0 (latency: ...ms)
```

Optional live-view stream (`http://localhost:9877/`) via `start_live_view` or **Extensions → SU MCP Bridge → Open Live View in Browser**, and optional CLI agents (`saie agent "<prompt>"` with `ANTHROPIC_API_KEY` or `saie agent --provider ollama --model qwen2.5:7b "<prompt>"`). Manual plugin setup and uninstall instructions live in [docs/INSTALL.md](docs/INSTALL.md).

---

## MCP Tools (97)

The MCP server registers **97** tools:

**Short list (the default).** An AI reads every listed tool before it starts. So it sees 20: the most used tools, and six groups (`sketchup_query`, `sketchup_view`, `sketchup_edit`, `check`, `library`, `file_more`) that take the name of any other tool as `action` and its values in `args`. `saie-mcp --tools all` lists all 97 on their own, see [docs/CONFIGURATION.md](docs/CONFIGURATION.md#mcp).

**File mode (offline `.skp`, no SketchUp needed)**
`file_info` `file_tree` `file_inspect` `file_quantities` `file_export` `file_provenance` `file_compare` `file_scrub` `file_build` `file_import_mesh` `file_view` `file_check` `file_walk`

**Component library & CC0 public assets (offline, no SketchUp needed)**
`library_index` `library_search` `asset_search` `asset_fetch`

**Drawing reader, jurisdiction standards & construction checks (offline, no SketchUp needed)**
`drawing_read` `drawing_view` `drawing_compare` `standards_lookup` `check_rules_list` `check_stud_spacing` `check_opening_clearances` `check_framing_members` `check_concrete_elements` `check_masonry_elements`

**Scene queries (live SketchUp)**
`ping` `hello` `scene_summary` `deep_scan` `model_info` `get_selection` `inspect_entity` `export_model_json` `verify_model` `verify_saved`

**Geometry (live SketchUp)**
`create_wall` `modify_wall` `delete_wall` `cut_opening` `cut_openings` `modify_opening` `delete_opening` `create_slab` `create_roof` `delete_roof` `create_primitive` `place_component` `delete_component` `create_dimension` `delete_entity`

**Materials & layers (live SketchUp)**
`upsert_material` `assign_material` `upsert_layer` `assign_layer`

**BIM metadata (live SketchUp)**
`get_entity_attribute` `list_entity_dictionaries` `find_entities_by_attribute` `set_entity_attribute` `set_entity_attributes_bulk`

**View control (live SketchUp)**
`orbit_view` `zoom_view` `zoom_extents` `zoom_selection` `pan_view` `set_camera` `get_camera` `select_entity` `deselect_entity` `clear_selection` `isolate_entity` `show_all`

**Captures & live view (live SketchUp)**
`view_snapshot` `capture_view` `capture_view_to_dir` `capture_canonical` `capture_hq_render` `start_live_view` `stop_live_view` `live_view_status` `configure_live_view`

**Reports & analysis (live SketchUp)**
`generate_report` `detect_clashes` `parse_dxf_plan`

**Lifecycle & projects (live SketchUp)**
`new_file` `open_file` `save_file` `save_as` `clear_model` `undo` `create_project` `set_active_project` `list_all_projects`

**Animation, batch & advanced (live SketchUp)**
`generate_walkthrough` `batch_operations` `execute_ruby`

> `execute_ruby` is **disabled by default** (`[experimental].enable_raw_ruby_exec = false`). Enable it explicitly in `saie.toml` or via `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true` if you need raw Ruby evaluation.

Full tool reference with parameters and defaults: [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md).

---

## CLI Quick Reference

Selected commands from the **27** `saie` subcommands (legacy alias `sb`; full reference in [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md)):

| Command | Mode | Purpose |
|---|---|---|
| `saie file info\|tree\|inspect\|quantities\|build\|import-mesh\|compare\|provenance\|scrub\|export\|view ...` | Offline | Read, render PNG views, build, quantify, diff, scrub, and export `.skp` files via OpenSKP |
| `saie drawing read <path> [--pages ...] [--no-vectors]` | Offline | Read PDF and DXF drawing text, dimensions, scales, title blocks, sheets, layers, and vectors |
| `saie library index\|search ...` | Offline | Index and search a local `.skp` component library |
| `saie asset search\|fetch ...` | Offline | Search and fetch CC0 assets from Poly Haven and ambientCG |
| `saie check standards\|rules\|stud-spacing\|opening-clearances\|framing-members\|concrete\|masonry ...` | Offline | Look up standards by location and run sourced construction rule checks |
| `saie mcp` | Offline / Live | Run the MCP server on stdio (same as `saie-mcp`) |
| `saie ping` / `saie status` / `saie summary` / `saie scan` | Live | Bridge connectivity and scene inspection |
| `saie capture` / `saie capture-all` / `saie render` / `saie walkthrough` | Live | Viewport captures, HQ renders, and walkthroughs |
| `saie report` / `saie clash` / `saie verify` | Live | Reports, clash detection, and entity verification |
| `saie new` / `saie open` / `saie save` / `saie clear` / `saie project ...` | Live | Model and project lifecycle |
| `saie house [prompt]` / `saie agent "<prompt>"` / `saie sketchup start\|stop\|restart` | Live | Template generator, Anthropic/Ollama agent, and Windows SketchUp process control |

---

## Configuration & Security Model

`saie.toml` is searched in order: `$SAIE_CONFIG` → `./saie.toml` → `~/.saie/saie.toml` → repo-bundled `saie.toml`. Override any key with `SAIE_<SECTION>_<KEY>` (e.g., `SAIE_BRIDGE_PORT=9999`, `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`). See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) and [docs/PORTS.md](docs/PORTS.md).

- **Localhost only:** both the Ruby WebSocket bridge (`127.0.0.1:9876`) and MJPEG live-view server (`127.0.0.1:9877`) bind to loopback only. Auth token enforcement is not implemented yet, so keep both ports local.
- **Raw Ruby disabled by default:** `execute_ruby` / `ops.execute_ruby` refuse calls unless explicitly enabled via `saie.toml` or `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`.
- **Offline overwrite behavior:** `file_build` and `file_import_mesh` refuse to overwrite an existing output file unless `overwrite=true` / `--overwrite` is passed. `file_scrub` and `file_export` never modify the input `.skp`, but both replace an existing file at the output path without prompting (`saie file export` has no `--overwrite` flag).

---

## Documentation

| Document | What it covers |
|---|---|
| [AGENTS.md](AGENTS.md) | 7-skill index and mandatory `project-intake` workflow |
| [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md) | All 97 MCP tools with parameters and defaults |
| [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md) | All 27 `saie` / `sb` subcommands |
| [docs/FILE_BUILD_SCHEMA.md](docs/FILE_BUILD_SCHEMA.md) | Declarative JSON geometry plan schema for `file_build` ([JSON Schema](docs/file_build_plan.schema.json)) |
| [docs/OPTIONAL_GENERATORS.md](docs/OPTIONAL_GENERATORS.md) | Reuse ladder and optional external generator licence boundaries (Sculta, `manifold3d`, `build123d`) |
| [evals/README.md](evals/README.md) | Offline model & intake evaluations (`lgs_wall_panel`, `single_room_house`, `intake_extension_gaps`, `intake_workshop_skp`) |
| [docs/INSTALL.md](docs/INSTALL.md) | Source install, SketchUp plugin setup, and uninstall |
| [docs/MCP_CLIENTS.md](docs/MCP_CLIENTS.md) | Claude Desktop, Claude Code, Cursor, Cline, and HTTP transport wiring |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Bridge design and 67 JSON-RPC handlers |
| [docs/API_REFERENCE.md](docs/API_REFERENCE.md) | Raw JSON-RPC 2.0 method catalog |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every `saie.toml` field and env var |
| [docs/PORTS.md](docs/PORTS.md) | Local TCP ports and port-discovery files |
| [docs/PROJECT_SYSTEM.md](docs/PROJECT_SYSTEM.md) | Per-project folder layout and Python API |
| [docs/action_schema.md](docs/action_schema.md) | Declarative action wire contract |
| [docs/bim_metadata_schema.md](docs/bim_metadata_schema.md) | BIM attribute dictionary conventions |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Known SketchUp engine and pipeline limitations |
| [docs/ISSUES.md](docs/ISSUES.md) | Historical `HouseGenerator` geometry notes |
| [docs/PUBLISHING.md](docs/PUBLISHING.md) | Maintainer release checklist (not published yet) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup and PR checklist |
| [CHANGELOG.md](CHANGELOG.md) | Version history |

---

## Development

```bash
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e ".[dev]"

# Offline unit tests (no SketchUp needed)
pytest tests/unit -v

# Lint and format check (matches CI)
ruff check src/
ruff format --check src/

# Live integration tests (requires SketchUp 2025 running with plugin loaded)
pytest tests/integration/test_bridge.py -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development guide.

---

## Custom work

Want Claude or another AI assistant to work inside your own design software,
or SAIE extended for your firm's standards, components and drawing rules?
I build custom MCP servers and AI tools for SketchUp, CAD and BIM.

Reach me on [Upwork](https://www.upwork.com/freelancers/~013b870f45cd7e4345) or
[Fiverr](https://www.fiverr.com/me_ahsanmehmood) with what you need, and I'll reply
with a fixed price.

---

## License & Author

[MIT](LICENSE) — © 2026 **Ahsan Mehmood** ([@iamahsanmehmood](https://github.com/iamahsanmehmood)).
