# CLI Reference

Complete reference for all **24** subcommands provided by `saie` (implemented in `src/su_mcp_bridge/cli/sb.py`; `sb` is kept as a backward-compatible alias).

## Usage

```text
saie <command> [options] [arguments]
```

Run `saie --help` (or `saie <command> --help`) at any time — no SketchUp instance is required for `--help`.

---

## System Commands

### `saie ping`
Test connectivity to the SketchUp bridge (requires SketchUp running).
```bash
saie ping
# PONG  plugin_v1.0.0 (latency: 12.34ms)
```

### `saie status`
Show bridge status, plugin version, protocol version (`v1.0`), registered method count (67), and scene summary.
```bash
saie status
```

### `saie summary`
Print the `query.scene_summary` JSON digest.

### `saie model-info`
Print `lifecycle.model_info` metadata (`title`, `path`, `units`, `entity_count`, etc.).

---

## Introspection Commands

### `saie scan`
Run `query.deep_scan` and print a tabular entity inventory with types, layers, materials, solid status, and geometry counts.

### `saie report`
Run `query.deep_scan` and generate a model report file.
```bash
saie report                       # Markdown report (default)
saie report --format csv          # CSV inventory
saie report --format json         # JSON snapshot
saie report --output ./reports    # Custom output directory
```

### `saie verify <id> [<id> ...]`
Verify that expected `ai_id`s exist in the model (`query.verify`). Exits with code 0 if clean, 1 otherwise.
```bash
saie verify W1 W2 DOOR_1 SLAB_GF
```

### `saie clash`
Find overlapping, floating and hovering objects in the open model. Saves a temporary copy, checks it like [`saie file check`](#file-mode-commands-no-sketchup-needed) with the same options and result, and deletes it. The open model is not changed.

---

## Capture & Animation Commands

### `saie capture [preset]`
Capture a single view from a preset camera angle. (`SketchUpWSClient` automatically transcodes returned `.png` paths to `.webp` when Pillow is installed.)
```bash
saie capture iso                  # Isometric view (default)
saie capture plan                 # Top-down plan
saie capture elev_n               # North elevation
saie capture iso -r high          # High resolution
saie capture plan -d ./output     # Custom directory
```

- **Presets:** `plan`, `iso`, `elev_n`, `elev_e`, `elev_s`, `elev_w`
- **Resolutions (`-r` / `--resolution`):** `low` (512×384), `med` (1024×768), `high` (1920×1440)

### `saie capture-all`
Capture all 6 canonical views (`-r low|med|high`, `-d <dir>`).

### `saie render [preset]`
Capture an ultra-resolution (3840×2880) render.
```bash
saie render                       # ISO ultra render (default)
saie render plan                  # Plan ultra render
saie render iso -s hidden_line    # Apply SketchUp style
saie render -d ./output           # Custom directory
```
- **Styles (`-s` / `--style`):** `default`, `hidden_line`, `wireframe`, `shaded`, `shaded_tex`, `monochrome`, `xray`

### `saie walkthrough [preset]`
Generate a multi-frame camera walkthrough (stitches to MP4 if FFmpeg is found).
```bash
saie walkthrough orbit                    # 360° aerial orbit (default)
saie walkthrough flythrough               # Linear path
saie walkthrough cinematic                # Smooth arc
saie walkthrough orbit --frames 60 --fps 24 -r high -d ./out
```

---

## Model & Application Lifecycle Commands

### `saie save [path]`
Save the active model (auto-routes to active project `model/` folder when `path` is omitted).

### `saie new [--discard-changes]`
Create a new empty SketchUp model.

### `saie open <path> [--discard-changes]`
Open an existing `.skp` file in SketchUp.

With unsaved changes in the open model, `new`, `open`, and `sketchup stop` and `restart` do nothing and end with exit code 1. Save first (`saie save`), or give the changes up with `--discard-changes`. SAIE never writes your file by itself.

### `saie clear`
Delete all entities and reset the `ai_id` cache (`ops.clear_model`). One undo step; the file on disk is not touched.

### `saie sketchup <start|stop|restart> [--file <path>] [--discard-changes]`
Start, stop, or restart SketchUp (`core/lifecycle.py`). **Windows-only** (uses `winreg` to locate SketchUp).

### `saie livetest [--out <folder>] [--version 2025|2026] [--keep-open] [--json]`
Try every live tool in a real SketchUp and write `report.html`, with pictures, and `report.json`. Close SketchUp first: the command starts one of its own, makes a new empty model in it and closes it at the end, and it does not start while another SketchUp is open. It takes about two minutes.

- Uses every installed SketchUp of 2025 and 2026, and says which one was not tested. `--version` chooses one.
- Tests the plugin that is installed in SketchUp. The report says whether that is the one in the source folder.
- When SketchUp asks a question, such as "Purge Unused?", it is answered with No and named in the report (Windows only).
- Exit code 1 when a step failed or was not run, or when a live tool has no step.
- The folder is `livetest_<date>` when `--out` is not given.

### `saie undo`
Undo the last operation in SketchUp via the declarative `ops.undo` JSON-RPC handler (`Sketchup.undo`).

---

## Project Commands (works without SketchUp)

Projects are stored under `~/Documents/SU_MCP_Projects/` by default.

### `saie project create <name>`
Create a new project folder with `project.json`, `model/`, `captures/`, `reports/`, `data/scan_history/`, and `assets/`, and set it active.

### `saie project list`
List all projects in the default projects directory.

### `saie project open <name>`
Fuzzy-match an existing project and set it active.

### `saie project info`
Display the currently active project.

---

## File Mode Commands (works without SketchUp)

Offline `.skp` inspection, building, quantity takeoff, diffing, scrubbing, export, and provenance powered by OpenSKP (`openskp>=1.10.0`). No SketchUp installation or WebSocket bridge is required. Add `--json` to any subcommand for machine-readable output.

### `saie file info <path> [--json]`
Show SketchUp version, container format (`vff`/`classic`), units, entity counts (definitions, instances, faces, edges, materials, tags, scenes), world bounding box, and model attribute dictionaries.

### `saie file tree <path> [--limit N] [--offset N] [--type group|component] [--max-depth N] [--include-attrs] [--json]`
Print the hierarchy of groups and component instances with names, tags, positions, and counts. Supports pagination (`--limit`, `--offset`), type filtering, depth cap, and inline attributes.

### `saie file inspect <path> <target> [--kind auto|instance|definition] [--json]`
Inspect one definition, placed instance (by path, name, or GUID), or `root` in full: faces with areas, edges with lengths, materials, attribute dictionaries, bounds, and solid volume.

### `saie file quantities <path> [--exclude-hidden] [--limit N] [--offset N] [--json]`
Compute builder takeoff totals: face area by material and by tag, edge length by tag, placed instance counts by definition, and volumes of all closed manifold solids. Optional `--limit` / `--offset` pages `solid_volumes` and `instance_counts_by_definition` while always returning full-model `totals`.

### `saie file export <path> --format <glb|obj|stl|ply|ifc|dae|kmz|json|dxf> [options]`
Export a `.skp` file through OpenSKP's public exporters without overwriting the input file. Writes under `<active-project>/exports/` by default (or `<source-dir>/exports/` if no project is active).

```bash
saie file export model.skp --format glb [--units mm|m] [--textures] [--instanced]
saie file export model.skp --format obj
saie file export model.skp --format stl [--units mm|m|in] [--ascii-stl]
saie file export model.skp --format ply [--units m|mm|in] [--binary-ply]
saie file export model.skp --format ifc
saie file export model.skp --format dae
saie file export model.skp --format kmz [--latitude 48.8584 --longitude 2.2945 --heading 0]
saie file export model.skp --format json
saie file export model.skp --format dxf [--units mm|m|in]
```

STL, PLY, DXF, IFC, DAE and KMZ have Z up, GLB and OBJ have Y up. The command prints the units and the axis.

A DXF stores each component once, as a block. Other formats write out every copy; when that would give more than 100 MB, the command writes nothing, names smaller choices such as `--format glb --instanced`, and ends with exit code 1. `--allow-large` writes the file anyway.

Use `--output <path>` (`-o`) or `--output-dir <dir>` (`-d`) to override the output destination.

### `saie file provenance <path> [--json]`
Print OpenSKP's provenance report (format, SketchUp save version, file GUID, stored timestamps, embedded paths, geolocation, and plugin attribute dictionaries).

### `saie file check <path> [--tolerance-mm 5] [--ignore-tag <tag>] [--max-results 50] [--json]`
Find objects that overlap, objects that float and walls that hover, in a saved file. `--ignore-tag` can be repeated; the result then says how many objects have that tag and how many findings were left out, and the status is not `ok` when there were any.

### `saie file compare <path_a> <path_b> [--tolerance-mm 0.01] [--area-tolerance-m2 1e-5] [--max-results 100] [--json]`
Compare two `.skp` files by names and content (never internal IDs). Lists every placed part that was added, removed, moved, turned, renamed, hidden, or got another tag, material or attributes. Also scenes, definitions added/removed/changed, placed instance counts per definition, materials and colors, tags, total face area per material and per tag, and world bounds.

### `saie file edit <path> <out_path> <edits.json> [--overwrite] [--dry-run] [--json]`
Move, turn, rename, repaint, retag or delete parts of a `.skp`, always into a **new** file. `edits.json` holds a list such as `[{"part": "Post 3", "move": [500, 0, 0]}, {"part": "Shed", "delete": true}]`; `-` reads it from standard input. All keys are in [MCP_TOOLS](MCP_TOOLS.md). The new file is kept only when a comparison finds the wanted changes in it and no others.

### `saie file scrub <path> [out_path] [--dry-run] [--remove CAT ...] [--keep CAT ...] [--json]`
Preview (`--dry-run`) or scrub provenance metadata into a **new** `.skp` file via `openskp.scrub()` without ever overwriting `<path>`. Default categories are `contributor`, `paths`, and `definition-load-times`; pass `--remove all` or specific optional categories (`location`, `history`, `guids`, `plugin-dictionaries`, `warehouse`) as needed.

### `saie file build <plan.json> [<out_path>] [--overwrite] [--dry-run] [--json]`
Validate a declarative JSON geometry plan (see [docs/FILE_BUILD_SCHEMA.md](FILE_BUILD_SCHEMA.md)) and write a new `.skp` file (VFF 2025 or classic v17) via OpenSKP's writer without SketchUp, setting display units from the plan (`mm`, `m`, `in`). Supports ready-made `shapes`, instance `array` expansion, and textured materials. Pass `--dry-run` to check all geometry and references without writing an `.skp` file. Refuses to overwrite an existing `<out_path>` unless `--overwrite` is passed.

### `saie file import-mesh <mesh_path> <out_skp> [options]`
Import a `.glb` or `.obj` (+ `.mtl`) mesh into a single-component `.skp` file via OpenSKP without SketchUp. Scales coordinates to mm (assumes meters by default; override with `--input-units mm|cm|m|in|ft`), converts up-axis (`--up-axis auto|y|z`), places origin at bottom centre (disable with `--no-center-bottom`), merges coplanar same-material triangles (`--no-merge-coplanar`, `--coplanar-angle-deg 0.5`), softens shared edges up to `--soften-angle-deg 20.0`, keeps materials/colours, and refuses to overwrite an existing `<out_skp>` unless `--overwrite` is passed. Supports `--name`, `--format vff|classic`, and `--json`.

### `saie file view <path> [--view iso_se] [--scene NAME] [--eye X,Y,Z] [--target-point X,Y,Z] [--up UX,UY,UZ] [--fov DEG] [--ortho-height MM] [--focus NAME_OR_BOX] [--out out.png] [--width 1024] [--height 768] [--target NAME] [--tag TAG] [--hide-tag TAG ...] [--include-hidden] [--cut-z MM] [--cut-plane NX,NY,NZ,OFFSET] [--no-edges] [--no-dimensions] [--background #HEX] [--max-triangles 1000000] [--json]`
Render an offline PNG of `<path>` via NumPy and Pillow without SketchUp or GPU. Supports standard parallel presets (`--view`), saved SketchUp scenes (`--scene NAME`, rendering real perspective for perspective scenes and parallel for parallel scenes), free camera placement (`--eye`, `--target-point`, `--up`, `--fov` or `--ortho-height`), context-preserving zoom (`--focus` by part name or `'x0,y0,z0,x1,y1,z1'` mm box), and explicit tag exclusion (`--hide-tag TAG`, repeatable or comma-separated). Refuses `--out` paths that do not end in `.png` or match `<path>`, validates tag names against the model, and scales `--cut-plane` normals to unit length (so `OFFSET` is signed mm along the unit normal). Writes `<out>` (default `<stem>_<view_or_scene>.png` next to `<path>`) and prints dimensions and geometry counts.

---

## Component Library Commands (works without SketchUp)

Offline `.skp` library indexing and search powered by OpenSKP (`core/library.py`). Never indexes a default folder — always pass the library folder explicitly.

### `saie library index <folder> [--index-path PATH] [--no-recursive] [--no-thumbnails] [--json]`
Scan every `.skp` file under `<folder>` and save a cached JSON index (`<folder>/.saie_library_index.json` by default) keyed by `(path, size_bytes, mtime_ns)`. Subsequent runs only re-read new or modified files.

### `saie library search [query] --folder <folder> [--min-width-mm N] [--max-width-mm N] [--min-depth-mm N] [--max-depth-mm N] [--min-height-mm N] [--max-height-mm N] [--tag NAME] [--material NAME] [--limit N] [--json]`
Search an indexed library by words (names, definitions, tags, materials) and bounding-box size ranges in mm.

---

## CC0 Public Asset Commands (works without SketchUp)

Search and fetch CC0 1.0 assets from **Poly Haven** and **ambientCG** via their official public REST JSON APIs (`core/asset_fetch.py`). Refuses 3D Warehouse and any non-CC0 source; requires an explicit `--folder` on fetch.

### `saie asset search [query] [--source all|polyhaven|ambientcg] [--type all|model|material|hdri] [--limit 20] [--json]`
Search CC0 3D models, PBR materials, and HDRIs on Poly Haven and ambientCG.

### `saie asset fetch <asset_id> --source <polyhaven|ambientcg> --folder <dir> [--resolution 1k] [--format auto] [--max-mb 500] [--no-skp] [--soften-angle-deg 20.0] [--skp-format vff|classic] [--overwrite] [--json]`
Download a CC0 asset into `<dir>/<asset_id>/` (streaming in chunks under `--max-mb`, checking `Content-Length`, running bytes, and uncompressed ZIP totals), write `manifest.json` next to the files (plus update `<dir>/manifest.json`), and convert downloaded 3D meshes (or PBR material swatches) into a `.skp` component carrying `source_url`, `author`, and `licence` in its `saie_asset` attributes.

---

## Construction Rule Check & Jurisdiction Standards Commands (works without SketchUp)

Offline jurisdiction lookup (`core/jurisdictions.py`, `rules/jurisdictions.json`) and advisory construction checks (`core/construction_checks.py`) against SAIE's sourced free-to-read public rule tables (`rules/*.json` citing AISI S230-19, AISI S240-20, HUD 2017, CMHC 2014, ICC 2021 IRC, UK Approved Document A, and Australia NCC 2022 Housing Provisions). Pass `--location` on any check command to filter to the project's jurisdiction; without `--location`, tools explicitly report `location_specified: false` instead of guessing. Checks and vocabulary only; never modifies models or generates framing.

### `saie check standards [location] [--system all|lgs|timber|concrete|masonry] [--json]`
Look up the building code in force and residential/structural standards (LGS, timber, concrete, masonry), free-to-read access, and official links for a country or state/province (`US`, `California`, `Canada`, `Ontario`, `Australia`, `New Zealand`, `UK`, `Scotland`, `EU`, `Germany`, etc.).

### `saie check rules [--system all] [--category all] [--location LOC] [--json]`
List the sourced public construction rule tables and thresholds (optionally filtered by `--location`).

### `saie check stud-spacing <path> [--system lgs_wall|timber_wall|timber_wall_us] [--max-spacing-mm N] [--wall-axis auto|x|y] [--tolerance-mm 15.0] [--location LOC] [--include-hidden] [--json]`
Check wall stud on-center spacing (and LGS prescriptive height limit) per wall run, reporting broken rule rows as advisory warnings.

### `saie check opening-clearances <path> [--system lgs_wall|timber_wall|timber_wall_us] [--openings-json PATH] [--tolerance-mm 1.0] [--location LOC] [--include-hidden] [--json]`
Check rough-opening clear apertures, header presence, flanking king studs, and header end bearing against sourced rules.

### `saie check framing-members <path> [--system lgs_wall|timber_wall|lgs_floor|timber_floor|lgs_roof|timber_roof] [--tolerance-mm 1.0] [--location LOC] [--include-hidden] [--json]`
Check stud minimum cross-section dimensions, floor joist / roof framing spacing limits, and negatively scaled (mirrored) instances.

### `saie check concrete <path> [--exposure formed_exposed_small|formed_exposed_large|earth_cast|interior] [--wall-type reinforced|plain] [--slab-code irc|cmhc] [--tolerance-mm 1.0] [--location LOC] [--include-hidden] [--json]`
Check concrete slab thickness, footing width/depth, concrete wall thickness, and rebar clear cover (only when rebar is modelled inside concrete pours) against `rules/concrete.json`.

### `saie check masonry <path> [--wall-type bearing_hollow|bearing_solid|nonbearing_exterior|nonbearing_interior] [--cavity] [--tolerance-mm 1.0] [--location LOC] [--include-hidden] [--json]`
Check masonry wall/leaf thickness, cavity width, wall height-to-thickness (`h/t`) slenderness ratio, and lintel end bearing (when lintels are modelled) against `rules/masonry.json`.

---

## Drawing File Reader Commands (works without SketchUp)

Offline PDF and DXF drawing file reader (`core/drawing_read.py`, powered by `pypdf` and `ezdxf`). Read-only; never modifies files.

### `saie drawing read <path> [--pages 1,2] [--no-vectors] [--text-positions] [--max-entities 500] [--json]`
Extract text, dimension strings, scale notes, title blocks, sheet index, and vector lines from `.pdf` drawings, or layers, lines, polylines, dimensions, block inserts/attributes, text, layouts, and extents from `.dxf` drawings.

### `saie drawing view <path> --out <png> [--page 1] [--region l,t,r,b] [--calibration <json>] [--lines] [--width 1600] [--json]`
Save a part of a sheet, also of a scan, as a picture with a measured grid. `--calibration` takes JSON text or a file.

### `saie drawing compare <path> <model.skp> --calibration <json> [--view top] [--cut-mm N] [--tag T] [--hide-tag T] [--good-mm 20] [--out <png>] [--json]`
Measure how well a model fits a plan, section or elevation, and save the overlay. See [MCP_TOOLS.md](MCP_TOOLS.md) for the numbers.

---

## Generator, Agent & MCP Commands

### `saie house [prompt...]`
Run the template `HouseGenerator` against SketchUp using explicit flags or an Ollama prompt parser (requires `openai` package for prompt parsing):
```bash
saie house --bedrooms 2 --bathrooms 1 --roof hip --style modern
saie house --bedrooms 3 --garage --render
saie house "3 bedroom modern house with garage" --model gemma4:e2b
```

### `saie agent [prompt...]`
Start the standalone AI agent in single-shot or interactive REPL mode (requires SketchUp running):
```bash
# Single-shot with Claude (requires `pip install -e ".[agent]"` and ANTHROPIC_API_KEY)
saie agent "Build a 6x6m room with 4 walls"

# Interactive REPL
saie agent

# Local Ollama (requires `pip install -e ".[ollama]"` and `ollama serve`)
saie agent --provider ollama --model qwen2.5:7b "Draw a table"

# Another Anthropic model (default: [agents] default_anthropic_model in saie.toml, claude-sonnet-5-6)
saie agent -m claude-opus-5-6 "Build a house"
```

### `saie mcp`
Start the MCP server on stdio (equivalent to `saie-mcp` with default stdio transport).

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SKETCHUP_HOST` | `localhost` | Bridge host |
| `SKETCHUP_PORT` | *(reads `~/.su_mcp_port`, else `9876`)* | Bridge port override |
| `SKETCHUP_EXE` | Auto-detect (Windows) | Full path of `SketchUp.exe` for `saie sketchup start`. Goes before the automatic search |
| `ANTHROPIC_API_KEY` | — | API key for `saie agent` (Anthropic provider) |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama OpenAI-compatible base URL |
| `SU_MCP_BRIDGE_LOG` | `INFO` | Python log level (`DEBUG`/`INFO`/`WARNING`/`ERROR`) |
| `SAIE_CONFIG` | — | Explicit path to `saie.toml` |
| `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC` | `false` | Opt in to raw Ruby execution |
