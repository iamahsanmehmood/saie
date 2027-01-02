# What SAIE can do, in detail

Every tool group with its commands, the two ways of working, and a worked example. For a short overview see the [README](../README.md).

---

## File Mode vs. Live Mode

```
                         ┌──────────────────────────────┐
Claude Desktop / Code ──▶│                              │───▶ Offline on disk (no SketchUp):
Cursor / Cline (MCP)     │  saie-mcp / saie CLI         │     • .skp read/build/diff/scrub/export (openskp)
saie CLI / Python API ──▶│ 100 MCP tools · 27 CLI cmds  │     • .pdf / .dxf drawing_read (pypdf, ezdxf)
Anthropic / Ollama    ──▶│  7 skills · 5 rule tables    │     • .skp component library index & search
                         └──────────────┬───────────────┘     • CC0 asset fetch (Poly Haven, ambientCG)
                                        │                     • Jurisdiction standards & check_* rules
                                        │ JSON-RPC 2.0 over ws://127.0.0.1:9876
                                        ▼ (only for live tools)
                         ┌──────────────────────────────┐
                         │  SketchUp 2025 + Ruby plugin │───▶ Live MJPEG stream (http://127.0.0.1:9877/)
                         └──────────────────────────────┘
```

| Mode | Needs SketchUp open? | What it covers today |
|---|---|---|
| **Offline file mode** | **No** (Python 3.10+ only) | `.skp` inspection, offline parallel PNG rendering (`file_view` with depth buffer, materials, transparency, edges, and section cuts), quantities, declarative `file_build`, GLB/glTF/OBJ import, diff, provenance/scrub, 9 export formats (`glb`, `obj`, `stl`, `ply`, `ifc`, `dae`, `kmz`, `json`, `dxf`); PDF/DXF `drawing_read`; local `.skp` library index & search; CC0 Poly Haven/ambientCG fetch; jurisdiction `standards_lookup`; offline `check_*` construction rule audits. |
| **Live SketchUp 2025 mode** | **Yes** (SketchUp 2025 + Ruby plugin) | Interactive walls (butt/T/cross joints), boolean door/window openings, slabs, roofs, primitives, component placement, materials & tags, BIM attribute dictionaries, camera/selection/isolate controls, inline `view_snapshot` JPEGs, HQ renders (up to 3840×2880), walkthroughs, clash detection, reports, live MJPEG stream, undo, and batch operations. |

---

## Core Capabilities

### 1. Offline `.skp` File Mode (via OpenSKP)

Powered by [OpenSKP](https://github.com/iamahsanmehmood/openskp) (`openskp>=1.10.0`), supporting both modern VFF (SketchUp 2021+) and classic (pre-2021) `.skp` files without opening SketchUp or the WebSocket bridge:

| MCP Tool | CLI Command | What it does |
|---|---|---|
| `file_info` | `saie file info <path>` | SketchUp version, container format (`vff`/`classic`), units, entity/library counts, world bounds in mm/in, and model attribute dictionaries |
| `file_tree` | `saie file tree <path>` | Paged hierarchy of groups/component instances with names, tags, transforms, bounds, and solid flags (`--limit`, `--offset`, `--type`, `--max-depth`) |
| `file_inspect` | `saie file inspect <path> <target>` | Full detail for a definition, placed instance (by path, name, or GUID), or `root`: faces, edges, materials, attributes, and solid volume |
| `file_quantities` | `saie file quantities <path>` | Builder takeoff: face area by material and tag, edge length by tag, placed instance counts by definition, and volumes of closed manifold solids |
| `file_build` | `saie file build <plan.json> <out.skp>` | Build a VFF or classic `.skp` from a validated declarative JSON geometry plan (definitions, transforms, faces with holes, materials, tags, scenes); refuses overwrite unless `--overwrite` ([schema](FILE_BUILD_SCHEMA.md)) |
| `file_import_mesh` | `saie file import-mesh <mesh> <out.skp>` | Convert `.glb`, `.gltf`, or `.obj` (+ `.mtl`) into a single-component `.skp` scaled to mm with bottom-center origin, coplanar triangle merging, edge softening, material retention, and clean refusal of Draco/meshopt/skins/morph targets |
| `file_check` | `saie file check <path>` | Overlapping objects (measured on the real solids), objects that float and walls that hover above their support |
| `file_walk` | `saie file walk <path>` | Walks every stair, or your own lines: holes in the floor, walls in the way, headroom, unequal steps |
| `frame_check` | `saie file frame <building> [<frame>]` | Lays a timber or steel frame over the building: walls without a frame, parts outside, openings without a header, covered stair openings. Geometry only, no strength |
| `file_compare` | `saie file compare <a> <b>` | Content-based diff: every placed part (name, place, turn, tag, material, hidden, attributes), definitions, materials, tags, scenes, face areas, world bounds; ignores internal IDs and names what it does not compare |
| `file_edit` | `saie file edit <in> <out> <edits.json>` | Move, turn, rename, repaint, retag or delete parts of an existing `.skp` into a new file; everything else is copied as it is, and the result is compared with the original before it is kept |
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

SAIE follows a reuse-first ladder documented in [docs/OPTIONAL_GENERATORS.md](OPTIONAL_GENERATORS.md) (search local library / CC0 assets first → native tools / `file_build` → optional external generators last):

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

Every skill lives under `skills/` (bundled inside the Python wheel and indexed in [AGENTS.md](../AGENTS.md)) and is exposed by `saie-mcp` as an MCP prompt and a `saie://skills/<name>` MCP resource (plus companion reference resources). The `project-intake` workflow is also embedded directly in `mcp.instructions` so every MCP client receives it on connect:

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
- **Geometry & openings:** walls from centerlines with butt/T/cross joint resolution, boolean door/window cuts (the wall has to be a closed solid, see [LIMITATIONS.md](LIMITATIONS.md)), polygon slabs, flat/shed/gable/hip roofs, primitives, and `.skp` component placement.
- **Inspection, clashes & BIM metadata:** token-efficient `scene_summary`, recursive `deep_scan`, clash detection with the real solids (`detect_clashes`, the same check as `file_check`), Markdown/CSV/JSON model reports, persistent SketchUp attribute dictionaries, and `verify_model` / `verify_saved`.
- **Views, renders & live stream:** orbit/zoom/pan/camera/selection/isolate controls, inline base64 JPEG `view_snapshot`, canonical & HQ renders (up to 3840×2880), orbital/flythrough/cinematic walkthroughs, and local MJPEG viewport streaming at `http://127.0.0.1:9877/` (Win32 GDI window capture on Windows; `view.write_image` on macOS or when `source="view"`).

---

## Short Worked Example (With Files Only)

Every command below runs locally with Python alone using the LGS wall panel plan shipped in [evals/lgs_wall_panel/reference_plan.json](../evals/lgs_wall_panel/reference_plan.json):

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

## CLI Quick Reference

Selected commands from the **27** `saie` subcommands (legacy alias `sb`; full reference in [docs/CLI_REFERENCE.md](CLI_REFERENCE.md)):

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
