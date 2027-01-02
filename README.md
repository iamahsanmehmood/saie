<div align="center">

# SAIE

**Give an AI agent your drawings. Get back a SketchUp model, measured against them.**

<img src="docs/images/drawings-to-model.gif" width="760" alt="An AI agent sorts 25 scanned drawings, reads them, builds the Robie House version by version, and lays the model over the plan"/>

### [Watch the film](https://openskp.com/blog/robie-house-from-25-drawings.html) · [Turn the house around in 3D](https://openskp.com/viewer/?model=robie) · [Install](#install) · [openskp.com/saie](https://openskp.com/saie/)

[![Status: Beta](https://img.shields.io/badge/status-beta-yellow.svg)](pyproject.toml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![MCP Compatible](https://img.shields.io/badge/MCP-Compatible-purple.svg)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![CI](https://github.com/iamahsanmehmood/saie/actions/workflows/ci.yml/badge.svg)](https://github.com/iamahsanmehmood/saie/actions)
[![SAIE on Glama](https://glama.ai/mcp/servers/iamahsanmehmood/saie/badges/score.svg)](https://glama.ai/mcp/servers/iamahsanmehmood/saie)
[![Views](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fiamahsanmehmood%2Fopenskp%2Fbadges%2Fviews-saie.json)](https://github.com/iamahsanmehmood/openskp/blob/badges/views-history.json)

</div>

SAIE (SketchUp Automation & Intelligence Engine) is a free, open-source MCP server. It lets Claude, Cursor and other AI programs read drawings, build `.skp` models from real parts, look at their own work and correct it. **It works live inside SketchUp 2025, and can also generate complex models without it.**

---

## From 25 scanned drawings to a whole house

https://github.com/user-attachments/assets/28c7cfab-3993-4f00-bcd1-2f397a79348c

An AI agent got 25 scanned sheets of Frank Lloyd Wright's Robie House and one request: build it, inside and outside, and prove that it matches. It worked offline, without SketchUp.

| 25 | 58 min | 759 | 95 % |
|:---:|:---:|:---:|:---:|
| scanned sheets read | to the first complete model | closed solids in the final file | of main floor edges within 50 mm of a drawn line (9 % would by chance) |

[![Above, the south side as drawn in 1963. Below, the model from the same side](examples/robie-house/images/south.jpg)](examples/robie-house/README.md)

<sub>Above, the 1963 drawing. Below, the agent's model from the same side.</sub>

| The living room | The model laid over the main floor plan |
|---|---|
| ![The living room with its fireplace, chairs and row of glass doors](examples/robie-house/images/living.jpg) | ![The main floor plan with the cut through the model on top, nearly all of it green](examples/robie-house/images/main_floor.jpg) |

It was not perfect at the first try: a second round of 31 minutes, after our review, corrected the building and added the furniture. The elevations match less closely than the plans, and some things are assumed. The [case study](examples/robie-house/README.md) has every number, what is not proven, the model to download, and the script to measure it yourself.

<sub>Drawings: Historic American Buildings Survey, HABS IL-1005, Library of Congress. Film music: "Cipher" by Kevin MacLeod (incompetech.com), CC BY 4.0. Rendered in Blender from SAIE's GLB export.</sub>

---

## Inside SketchUp, or without it

If you work in SketchUp, the agent works there with you, in the model you have open. It can also generate a complex model without SketchUp. Either way you get a normal `.skp` file.

| | With SketchUp 2025 open | Without SketchUp |
|---|---|---|
| **Build** | Draws walls, openings, slabs and roofs in your window | Writes the `.skp` file by itself, up to a whole furnished house |
| **See** | Takes pictures of the SketchUp window | Draws its own pictures of the file, from any side or cut open |
| **Change** | Changes the model you have open, with undo | Changes its plan, builds the next version and lists what is different |
| **Check** | Clashes, and whether the saved file matches the model | Clashes, floating parts, blocked stairs, fit to the drawing |
| **Tools** | 70 | 27 |

They go together: let the agent generate the model first, then open it in SketchUp and carry on there. A `.skp` file made by someone else can be read, drawn, checked and converted without SketchUp; to change it, have it open in SketchUp.

The Robie House above was generated without SketchUp. Two views of that file:

| Drawn by SAIE, in seven seconds | Rendered in Blender, from the same file |
|---|---|
| ![The Robie House with brick, tiles and windows, drawn by SAIE from the .skp file](examples/robie-house/images/seen-by-saie.jpg) | ![The same house from the same side, rendered in Blender](examples/robie-house/images/seen-in-blender.jpg) |

---

## Built with SAIE

**A villa from one written request.** The agent built it, opened 87 pictures of its own work, found a balcony roof with nothing holding it up and a shower nobody could walk into, and corrected both.

<div align="center">
<img src="docs/images/saie-villa.gif" width="720" alt="A two-storey villa assembles part by part, then turns into its own light steel frame"/>
</div>

https://github.com/user-attachments/assets/2b38c108-3a05-417a-89bd-c0db39dc8ae9

<sub>1,201 placed parts, then a light steel frame of 995 members. The frame shows modelling and checking only: its sections are assumed, not engineered. Film music: "Horizons" by Scott Buckley, www.scottbuckley.com.au, CC BY 4.0.</sub>

---

## What it can do

| | |
|---|---|
| **Read drawings** | PDF, DXF and scans: text, dimensions, scales, and a close look at any part of a sheet |
| **Build models** | Real `.skp` files from named parts in true sizes, after checking the plan for mistakes |
| **Compare with the drawing** | Lays the model over a plan, section or elevation and measures how well it fits |
| **Look at its own work** | Pictures from any side, with parts hidden or cut open |
| **Find mistakes** | Solids that are open or inside out, overlapping and floating parts, stairs nobody can walk |
| **Count** | Areas, lengths, numbers of parts and volumes |
| **Check building rules** | 53 published rules for light steel, timber, concrete and masonry. It never sizes a beam: an engineer still decides |
| **Convert** | GLB, OBJ, STL, PLY, IFC, DAE, KMZ, DXF and JSON |
| **Work live in SketchUp 2025** | Walls, openings, roofs, clash detection and views in an open SketchUp window |

It registers **99** MCP tools and **28** commands. Every one is described in [What SAIE can do, in detail](docs/CAPABILITIES.md). File reading and writing is done by [OpenSKP](https://github.com/iamahsanmehmood/openskp).

---

## Install

Needs Python 3.10 or later and Git. SAIE is in beta and not on PyPI yet, so it installs from GitHub:

```bash
pip install git+https://github.com/iamahsanmehmood/saie.git
```

**Claude Code:**

```bash
claude mcp add saie -- saie-mcp
```

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "saie": { "command": "saie-mcp" }
  }
}
```

[Cursor, Cline and other programs](docs/MCP_CLIENTS.md) · [Full install guide](docs/INSTALL.md)

**Then ask for something:** give the agent a PDF of a floor plan and say *"Read these drawings, build the house as a .skp file, and compare it with the plan."*

Or use it yourself from the command line:

```bash
saie file info house.skp          # what is in the file
saie file view house.skp          # a picture of it
saie file quantities house.skp    # areas, lengths, counts, volumes
saie file check house.skp         # overlapping and floating parts
saie drawing read plans.pdf       # text, dimensions and scales of a drawing
```

<details>
<summary>Set up the live mode inside SketchUp 2025</summary>

A small plugin connects SAIE to your open SketchUp window:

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

The live mode was made and tested on SketchUp 2025. SketchUp 2024 and 2026 have not been tested. See [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

</details>

---

## MCP Tools (99)

The MCP server registers **99** tools:

**Short list (the default).** An AI reads every listed tool before it starts. So it sees 20: the most used tools, and six groups (`sketchup_query`, `sketchup_view`, `sketchup_edit`, `check`, `library`, `file_more`) that take the name of any other tool as `action` and its values in `args`. `saie-mcp --tools all` lists all 99 on their own, see [docs/CONFIGURATION.md](docs/CONFIGURATION.md#mcp).

<details>
<summary>All 99 tools by name</summary>

**File mode (offline `.skp`, works without SketchUp)**
`file_info` `file_tree` `file_inspect` `file_quantities` `file_export` `file_provenance` `file_compare` `file_edit` `file_scrub` `file_build` `file_import_mesh` `file_view` `file_check` `file_walk`

**Component library & CC0 public assets (works without SketchUp)**
`library_index` `library_search` `asset_search` `asset_fetch`

**Drawing reader, jurisdiction standards & construction checks (works without SketchUp)**
`drawing_read` `drawing_view` `drawing_compare` `standards_lookup` `check_rules_list` `check_stud_spacing` `check_opening_clearances` `check_framing_members` `check_concrete_elements` `check_masonry_elements`

**Scene queries (live SketchUp)**
`ping` `hello` `scene_summary` `deep_scan` `model_info` `get_selection` `inspect_entity` `export_model_json` `verify_model` `verify_saved`

**Geometry (live SketchUp)**
`create_wall` `modify_wall` `delete_wall` `cut_opening` `cut_openings` `modify_opening` `delete_opening` `create_slab` `create_roof` `delete_roof` `build_live` `create_primitive` `place_component` `delete_component` `create_dimension` `delete_entity`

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

</details>

---

## Configuration & Security Model

<details>
<summary>Where settings live, and what is switched off by default</summary>

`saie.toml` is searched in order: `$SAIE_CONFIG` → `./saie.toml` → `~/.saie/saie.toml` → repo-bundled `saie.toml`. Override any key with `SAIE_<SECTION>_<KEY>` (e.g., `SAIE_BRIDGE_PORT=9999`, `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`). See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) and [docs/PORTS.md](docs/PORTS.md).

- **Localhost only:** both the Ruby WebSocket bridge (`127.0.0.1:9876`) and MJPEG live-view server (`127.0.0.1:9877`) bind to loopback only. Auth token enforcement is not implemented yet, so keep both ports local.
- **Raw Ruby disabled by default:** `execute_ruby` / `ops.execute_ruby` refuse calls unless explicitly enabled via `saie.toml` or `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`.
- **Offline overwrite behavior:** `file_build`, `file_edit` and `file_import_mesh` refuse to overwrite an existing output file unless `overwrite=true` / `--overwrite` is passed. `file_scrub` and `file_export` never modify the input `.skp`, but both replace an existing file at the output path without prompting (`saie file export` has no `--overwrite` flag).

</details>

---

## Documentation

<details>
<summary>All documents</summary>

| Document | What it covers |
|---|---|
| [docs/CAPABILITIES.md](docs/CAPABILITIES.md) | Everything SAIE can do, tool by tool, with a worked example |
| [AGENTS.md](AGENTS.md) | 7-skill index and mandatory `project-intake` workflow |
| [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md) | All 99 MCP tools with parameters and defaults |
| [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md) | All 28 `saie` / `sb` subcommands |
| [docs/FILE_BUILD_SCHEMA.md](docs/FILE_BUILD_SCHEMA.md) | Declarative JSON geometry plan schema for `file_build` ([JSON Schema](docs/file_build_plan.schema.json)) |
| [docs/OPTIONAL_GENERATORS.md](docs/OPTIONAL_GENERATORS.md) | Reuse ladder and optional external generator licence boundaries (Sculta, `manifold3d`, `build123d`) |
| [evals/README.md](evals/README.md) | Offline model & intake evaluations (`lgs_wall_panel`, `single_room_house`, `intake_extension_gaps`, `intake_workshop_skp`) |
| [docs/INSTALL.md](docs/INSTALL.md) | Source install, SketchUp plugin setup, and uninstall |
| [docs/MCP_CLIENTS.md](docs/MCP_CLIENTS.md) | Claude Desktop, Claude Code, Cursor, Cline, and HTTP transport wiring |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Bridge design and 68 JSON-RPC handlers |
| [docs/API_REFERENCE.md](docs/API_REFERENCE.md) | Raw JSON-RPC 2.0 method catalog |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every `saie.toml` field and env var |
| [docs/PORTS.md](docs/PORTS.md) | Local TCP ports and port-discovery files |
| [docs/PROJECT_SYSTEM.md](docs/PROJECT_SYSTEM.md) | Per-project folder layout and Python API |
| [docs/action_schema.md](docs/action_schema.md) | Declarative action wire contract |
| [docs/bim_metadata_schema.md](docs/bim_metadata_schema.md) | BIM attribute dictionary conventions |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | What SAIE cannot do today, and what to do instead |
| [docs/ROADMAP.md](docs/ROADMAP.md) | The one list of planned work |
| [docs/PUBLISHING.md](docs/PUBLISHING.md) | Maintainer release checklist (not published yet) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup and PR checklist |
| [CHANGELOG.md](CHANGELOG.md) | Version history |

</details>

---

## Development

<details>
<summary>Set up, test and format</summary>

```bash
git clone https://github.com/iamahsanmehmood/saie.git
cd saie
pip install -e ".[dev]"

# Offline unit tests (works without SketchUp)
pytest tests/unit -v

# Lint and format check (matches CI)
ruff check src/
ruff format --check src/

# Every live tool in a real SketchUp 2025, with a report (close SketchUp first)
saie livetest

# Live integration tests (requires SketchUp 2025 running with plugin loaded)
pytest tests/integration/test_bridge.py -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development guide.

</details>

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
