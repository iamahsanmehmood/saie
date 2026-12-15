# Changelog — SketchUp Automation & Intelligence Engine (SAIE)

All notable changes to this project will be documented in this file.

> Project formerly known as "SU MCP Bridge". The canonical commands are `saie` and `saie-mcp`; the internal package `su_mcp_bridge` and CLI aliases `sb` / `sketchup-mcp` remain available for backward compatibility.

## [1.0.0] - Unreleased

### Added — Offline `.skp` Software Renderer (`file_view`, `saie file view`)
- **New `src/su_mcp_bridge/core/file_view.py` module, MCP tool `file_view` (93 MCP tools total / 23 offline), and CLI `saie file view <path>`:**
  - Renders parallel-projection PNG images directly from `openskp.SkpFile.parse()` using only existing dependencies (`openskp`, `numpy`, `Pillow`, `mapbox_earcut`) — no SketchUp, no GPU, and immune to openskp #903 (`build_scene()` shifting nested parts under far-away components).
  - Supports `top`/`plan`, `bottom`, `front`, `back`, `left`, `right`, and isometric views from all 8 corners (`iso`/`iso_se`, `iso_sw`, `iso_ne`, `iso_nw`, `iso_*_bottom`), optional `target` (component/instance/definition/`root`) and `tag` isolation/zoom, and `include_hidden` toggle.
  - Uses a per-pixel float32 depth buffer for opaque occlusion, deterministic coplanar front-over-back tie-breaking, correct front/back material colours (including mirrored components with `det(M) < 0`), depth-tested back-to-front alpha blending for transparent faces, simple two-light architectural shading, and depth-tested hard model edges drawn on top.
  - Supports exact Sutherland-Hodgman section-plane clipping (`cut_z_mm` or general `cut_plane`) with cut-section edges drawn cleanly so plan views reveal walls and openings.
  - Draws overall `W x D x H mm`, scale bar, and XYZ axis triad on the PNG, and returns the exact same dimensions in the text reply alongside the inline PNG image in MCP (like `view_snapshot`).
  - Enforces an explicit `max_triangles` limit (default `250,000`) refusing oversized files cleanly.
- **Updated `sketchup-modelling`, `project-intake`, `AGENTS.md`, and `mcp.instructions`** to visually inspect built/existing `.skp` models offline via `file_view`.
- **Proof test suite (`tests/unit/test_file_view.py`)**: verifies exact corner pixel positions across cardinal and iso views, depth-buffer occlusion (including interlocking boxes), front/back colours, transparency blending & hiding behind opaque geometry, mirrored components (`det < 0`), section-cut opening visibility (`cut_z_mm` and `cut_plane`), hidden entity/tag filtering, `target`/`tag` zoom, far-away nested component regression (`openskp #903`), triangle-limit refusal, MCP stdio inline PNG + text return, and `saie file view` CLI.

### Changed — Portable Relative Thumbnail Paths in `library_index`
- Stored extracted thumbnail paths (`thumbnail.path`) in `.saie_library_index.json` relative to the index file's directory (e.g. `.saie_library_thumbs/<hash>.png`) instead of absolute paths, returned resolved `thumbnail.abs_path` in `library_index` and `library_search` responses so callers/agents can open thumbnails directly regardless of working directory, and resolved moved `file_path` entries cleanly so relocating a library folder preserves thumbnails and cache hits.
- Documented in `docs/MCP_TOOLS.md` and the `library_index` / `library_search` docstrings that both the index JSON and `.saie_library_thumbs/` folder are written inside `folder` unless `index_path` is given, and that callers should open `thumbnail.abs_path`.
- Added a moved-folder test in `tests/unit/test_library.py` verifying on-disk relative `thumbnail.path`, direct opening of returned `thumbnail.abs_path` after moving the folder, search results, and zero-reparse cache hits.

### Added — Offline PDF & DXF Drawing Reader (`drawing_read`)
- **New `src/su_mcp_bridge/core/drawing_read.py` module, MCP tool `drawing_read(path)` (92 MCP tools total / 22 offline), and CLI `saie drawing read <path>` (27 subcommands)**:
  - **PDF support (via `pypdf>=4.0.0`, pure-Python BSD-3-Clause):** extracts per-page text, dimension strings (metric, imperial, pairs, spacing, levels, pitch), scale notes, title-block fields (sheet number, title, project, scale, revision, date), sheet index entries, paper size, and vector line segments in mm from PDF path operators (`q`/`Q`/`cm`/`m`/`l`/`re`/`h`), flagging raster-only PDFs with `is_likely_scanned: true`.
  - **DXF support (via existing `ezdxf>=1.1.0`, MIT):** extracts `$INSUNITS` units, layouts, extents, layers with per-layer entity counts, `LINE` segments, `LWPOLYLINE`/`POLYLINE` vertices & perimeters, `DIMENSION` overrides & actual measurements, named block definitions and placed `INSERT` references with `ATTRIB` tags, `TEXT`/`MTEXT` annotations, title-block fields, scale notes, and dimension strings.
  - Written fresh; read-only extraction only (refuses `.dwg` cleanly with export guidance).
- **Updated `reading-drawings` skill, `AGENTS.md`, and `mcp.instructions`** to instruct agents to call `drawing_read(path)` on `.pdf` and `.dxf` files during intake before asking questions.
- **Self-drawn PDF & DXF proof suite (`tests/unit/test_drawing_read.py`)**: programmatically draws two complete drawing sets (an LGS wall panel and a small single-room house, in both multi-sheet vector PDF and DXF) and reads back expected dimensions, sheet lists, title blocks, scales, vector lines, layers, polylines, blocks, and attributes offline (direct Python, MCP stdio, and CLI).

### Added — Project Intake Skill (`project-intake`), MCP Server Instructions & Offline Intake Evals
- **New `project-intake` domain skill (`skills/project-intake/SKILL.md` + `reference-findings-and-questions.md`, exposed as MCP prompt #7 and MCP resources #13–#14)**:
  - Codifies SAIE's three-step project intake rule: (1) **analyse everything first** (brief, drawings, `.skp` files, photos, `standards_lookup`) and write a concise Findings Sheet; (2) **ask all open questions once** in a single grouped message (Location & Code, System & Sizes, Scope, Missing Dimensions, Conflicts) with a concrete proposed default on every question; (3) **work end-to-end without stopping for small things**, pausing again only for genuinely new blocking issues and stating why.
- **Same intake rule embedded in both `mcp.instructions` (`src/su_mcp_bridge/mcp_server/server.py`) and `AGENTS.md`**:
  - Ensures every MCP client (Claude Desktop, Claude Code, Cursor, Cline, etc.) receives the analyse-first / ask-once-grouped-with-defaults / work-without-stopping rule at connection time.
- **Two intake evaluation briefs + deterministic offline first-reply checker (`evals/intake_checks.py`, integrated into `evals/runner.py`)**:
  - `evals/intake_extension_gaps/`: Rear residential extension with a 3-sheet drawing set (`A101`, `A201`, `S101`) containing intentional missing dimensions, unstated location/system, and two sheet-to-sheet conflicts (`5,400` vs `5,800 mm` width, `2,400` vs `2,100 mm` door `D1`).
  - `evals/intake_workshop_skp/`: Bristol, England cavity-wall workshop brief with a starter `.skp` plan (`4,200 × 3,000 mm` vs brief's `4,000 × 3,000 mm`), UK Approved Document A lookup, and open build-up/roof/scope questions.
  - `tests/unit/test_project_intake.py` proves both reference replies pass 8/8 checks offline and verifies the checker rejects premature model builds, single-question replies, ungrouped lists, missing defaults, drip-feeding, skipped Findings Sheets, missed conflicts, and silent jurisdiction guessing.

### Added — Jurisdiction Building Codes & Standards Lookup (`standards_lookup`, `rules/jurisdictions.json`) & Location-Aware `check_*` Tools
- **New `rules/jurisdictions.json` lookup table & `core/jurisdictions.py` module (bundled into wheel under `_bundled_rules/`)**:
  - Covers the **USA** (`US`, `US-CA`, `US-FL`, `US-NY`, `US-TX`), **Canada** (`CA`, `CA-ON`, `CA-BC`, `CA-QC`, `CA-AB`), **Australia** (`AU`, `AU-NSW`, `AU-QLD`, `AU-VIC`, `AU-WA`), **New Zealand** (`NZ`), the **United Kingdom** (`UK`, `UK-ENG`, `UK-WLS`, `UK-SCT`, `UK-NIR`), and the **European Union** (`EU` Eurocodes framework + `EU-DE`, `EU-FR`, `EU-IE`).
  - Lists the governing model building code in force, residential and structural standards called up for **LGS**, **timber**, **concrete**, and **masonry**, whether each standard is free to read, official links, and explicit warnings that local adoption, code editions, and municipal/state/provincial amendments vary and must be confirmed with the Authority Having Jurisdiction (AHJ).
- **New offline MCP tool `standards_lookup(location, system="all")` (bringing server total to 91 tools / 21 offline tools) and CLI subcommand `saie check standards [location] [--system ...]`**:
  - Never guesses when `location` is omitted or unlisted; returns `status: "location_required"` or `"not_found"` with supported jurisdictions and AHJ confirmation guidance.
- **Added `jurisdiction` field to all 53 rows across all 5 `rules/*.json` tables and `--location` / `location` support to every `check_*` tool**:
  - When `location` is supplied, checks filter rule rows strictly to that jurisdiction (e.g., `US` uses 609.6 mm HUD timber spacing / 89 mm IRC slab; `Canada` uses 600 mm CMHC timber spacing / 75 mm CMHC slab; `UK` uses Approved Document A 90 mm cavity leaf / 50 mm cavity / 100–150 mm lintel bearing) and never silently substitute foreign codes when no local free-to-read rule row is bundled.
  - When `location` is omitted, every check explicitly sets `location_specified: false` with a `location_notice` instead of guessing, and tags every warning with its rule's `jurisdiction`.
- **Tests & skills**: Added `tests/unit/test_jurisdictions.py` covering all 6 regions, state/province variations, free-to-read flags, no-location refusal, location-filtered checks, MCP stdio, and CLI execution; updated `skills/construction-systems/SKILL.md` and `reference-assemblies-and-rules.md`.

### Added — Concrete & Masonry Construction Systems, Free-to-Read Rule Tables & Offline Checks
- **Expanded `construction-systems` skill (`skills/construction-systems/SKILL.md` + `reference-assemblies-and-rules.md`)**:
  - Added full assembly explanations, reinforcement and joint vocabulary, damp-proofing/DPM/DPC terminology, drawing conventions (hatching, dashed footings, callouts), and SketchUp modelling conventions for cast-in-place slabs and footings, suspended slabs, cast/ICF walls, precast and tilt-up panels, single-wythe CMU/brick masonry, cavity walls, lintels, and bond beams.
- **Two new machine-readable sourced rule tables (`rules/concrete.json` with 14 rows, `rules/masonry.json` with 12 rows; 53 total rows across 5 `rules/*.json` files)**:
  - Exclusively sourced from **free-to-read** public codes and guides with edition, section, and URL on every row: **ICC 2021 International Residential Code (IRC)** (free read-only digital code), **UK Building Regulations Approved Document A: Structure (2004 ed., 2010 & 2013 amendments)**, **Australia NCC 2022 ABCB Housing Provisions Standard**, **CMHC Canadian Wood-Frame House Construction (2014 Revised Metric Edition)**, and **HUD Residential Structural Design Guide (2017 Edition, 2nd Ed.)**. Paywalled standards (ACI 318/332, TMS 402/602, AS 2870/3600/3700, BS EN 1992/1996, CSA A23.3/S304) are explicitly excluded.
- **Two new offline check-only MCP tools (`check_concrete_elements`, `check_masonry_elements`, bringing server total to 90 tools / 20 offline tools) and CLI subcommands (`saie check concrete`, `saie check masonry`)**:
  - `check_concrete_elements` checks slab thickness, footing width/depth, concrete wall thickness, and rebar clear cover (only when reinforcement bars are modelled inside concrete pours).
  - `check_masonry_elements` checks single-wythe and cavity leaf thickness, clear cavity width (auto-pairing parallel leaves across `1..250 mm`), wall `h/t` slenderness ratio, and lintel end bearing over masonry jambs (when lintels are modelled).
  - Checks and vocabulary only — never modifies geometry, never generates framing or reinforcement, and never sizes members; reports every broken rule row as an advisory `warning`.
- **Unit tests & SketchUp C API verification (`tests/unit/test_construction_systems.py`)**: Audited all 5 rule tables (53 rows) for free-to-read provenance and zero paywalled standards, tested passing and failing concrete & masonry models offline (direct Python, MCP stdio, and CLI), and verified generated `.skp` models open cleanly in SketchUp 2025 `SketchUpAPI.dll` (`rc=0, load_status=0`).

### Added — Optional Outside Generators Guide & Reuse Ladder (`docs/OPTIONAL_GENERATORS.md`)
- Added [docs/OPTIONAL_GENERATORS.md](docs/OPTIONAL_GENERATORS.md) documenting SAIE's three-rung **reuse ladder** (1. local `.skp` library & CC0 public assets, 2. native SAIE/SketchUp tools and `file_build`, 3. external generator + `file_import_mesh` last) and the licence and architecture boundaries of optional external generators:
  - **Sculta (formerly Forma):** GPL-3.0-or-later, faceted polyhedral meshes only — SAIE never bundles, imports, or links its code; users may run it independently and import its `.glb`/`.obj` via `file_import_mesh`.
  - **`manifold3d` (Apache-2.0)** and **`build123d` (Apache-2.0):** documented capabilities and use cases strictly as optional future extras only if a later PR needs them (not bundled or declared as dependencies today).
- Linked `docs/OPTIONAL_GENERATORS.md` and the three-rung reuse ladder from `skills/sketchup-modelling/SKILL.md` and `README.md`.

### Added — Construction Systems Skill, Sourced Rule Tables (`rules/*.json`) & Offline `check_*` Tools
- **New `construction-systems` domain skill (`skills/construction-systems/SKILL.md` + `reference-assemblies-and-rules.md`, exposed as MCP prompt #6 and MCP resources #11–#12)**:
  - Covers how cold-formed steel (LGS / CFS) walls, timber platform-frame stud walls, suspended floors, and stick-framed/trussed roofs are put together, the ground-up order of work, a side-by-side LGS/timber construction vocabulary glossary, and how to audit `.skp` framing models with SAIE's offline `check_*` tools.
- **Machine-readable sourced public rule tables (`rules/lgs_framing.json`, `rules/timber_framing.json`, `rules/openings_and_clearances.json`, bundled in wheel via `pyproject.toml`)**:
  - 27 rule rows covering wall stud spacings, minimum stud/joist dimensions, prescriptive wall heights, in-line framing alignment tolerance, web punchout end clearances, floor joist & roof framing spacings and bearings, floor deflection ratios, opening aperture clearances, header presence, flanking king studs, and header/lintel end bearing.
  - Every row carries an explicit verified public citation (`source`, `edition`, `section`, `url`) from **AISI S230-19**, **AISI S240-20**, **HUD Residential Structural Design Guide (2017 Edition, 2nd Ed.)**, or **CMHC Canadian Wood-Frame House Construction (2014 Revised Metric Edition)**. Zero unsourced numbers and zero proprietary/paid-product tables.
- **Four new offline check-only MCP tools (`check_rules_list`, `check_stud_spacing`, `check_opening_clearances`, `check_framing_members`, bringing server total to 88 tools) and `saie check` CLI subcommands (26 subcommands)**:
  - Implemented in `src/su_mcp_bridge/core/construction_checks.py` using OpenSKP (`file_info`/`file_tree`) with no SketchUp running and no WebSocket bridge.
  - Reports every broken rule row as an advisory `warning` naming the offending member paths, measured value, limit, `rule_id`, `source`, `edition`, and `section`. Checks and vocabulary only — never modifies geometry or generates framing.
- **Unit tests & SketchUp C API verification (`tests/unit/test_construction_systems.py`, `tests/unit/test_skills.py`)**: Audits schema and public provenance on every `rules/*.json` row, validates passing and failing LGS wall, eval LGS panel, timber wall (including `<= 3000 mm` 38 mm vs `> 3000 mm` 76 mm lintel bearing), multi-wall L-corner, floor, roof, and mirrored-instance `.skp` models, verifies offline MCP stdio & CLI commands, and confirms generated `.skp` models open cleanly in SketchUp 2025 `SketchUpAPI.dll` (`rc=0, load_status=0`).

### Added — CC0 Public Asset Search & Fetch (`asset_search`, `asset_fetch`) + glTF Import Hardening
- **Two new offline/non-bridge MCP tools (`asset_search`, `asset_fetch`, bringing server total to 84 tools) and `saie asset search|fetch` CLI commands (25 subcommands)**:
  - `core/asset_fetch.py` queries only the official public REST JSON APIs of **Poly Haven** (`https://api.polyhaven.com`, sending required SAIE `User-Agent` and *"Powered by Poly Haven"* attribution) and **ambientCG** API v3 (`https://ambientcg.com/api/v3/assets`) — zero HTML scraping.
  - Strictly enforces CC0 1.0 licensing and streaming size caps: refuses 3D Warehouse (forbidden by its terms), refuses any non-allowlisted source, filters/refuses any non-CC0 licence value before writing files, enforces HTTPS-only allowlisted hosts including redirect targets, caps JSON API responses at 50 MB, streams file downloads to temp files in 64 KiB chunks under `max_mb` (default `500` MB, checked against `Content-Length`, running streamed totals, and total uncompressed ZIP size via `shutil.copyfileobj` with automatic temp-file cleanup on failure), verifies MD5 checksums on Poly Haven downloads, blocks path traversal / zip-slip, requires an explicit destination `folder`, and refuses to overwrite unless `overwrite=True`.
  - Records `source_url`, `author`, and `licence` (`CC0 1.0`) both in per-asset & folder-level `manifest.json` files next to the downloads AND in the `saie_asset` attribute dictionary of generated `.skp` components (converting downloaded `.gltf`/`.glb`/`.obj` models via `file_import_mesh`, and creating 1000 × 1000 mm mean-RGB swatch components for PBR materials).
- **glTF 2.0 `.gltf` support & explicit unsupported-feature refusal in `file_import_mesh` (`core/mesh_import.py`)**:
  - Added `.gltf` (JSON + external `.bin` / data-URI buffers) support alongside `.glb` and `.obj` so Poly Haven glTF 3D models convert directly to `.skp`.
  - Explicitly refuses Draco compression (`KHR_draco_mesh_compression`), meshopt compression (`EXT_meshopt_compression`), skinned/rigged meshes (`skins`), and morph targets (`targets`) with clear errors instead of importing corrupted geometry; warns clearly when materials reference `baseColorTexture` (image textures are not embedded onto SketchUp faces).
  - Tightened merged-face planarity verification to match OpenSKP's strict writer tolerance (`~1e-6` in) so slightly warped float32 artist quads cleanly fall back to triangles with softened interior diagonals.
- **Mocked-HTTP unit tests & SketchUp C API verification (`tests/unit/test_asset_fetch.py`, `tests/unit/test_mesh_import.py`)**: Verified Poly Haven & ambientCG mocked search/fetch flows, non-CC0 & 3D Warehouse refusals, MD5/zip-slip/URL guards, glTF extension/feature refusals, offline MCP/stdio & CLI execution, SketchUp 2025 `SketchUpAPI.dll` ctypes verification on both mocked and live manual fetched `.skp` files.

### Added — Offline GLB & OBJ Mesh Importer (`file_import_mesh`)
- **New offline MCP tool (`file_import_mesh`, bringing server total to 82 tools) and `saie file import-mesh` CLI command**:
  - Self-contained Python/NumPy glTF 2.0 binary (`.glb`) and Wavefront OBJ (`.obj` + `.mtl`) reader in `src/su_mcp_bridge/core/mesh_import.py` (zero extra third-party dependencies).
  - Scales coordinates to mm (assumes meters for both `.glb` and `.obj` when `input_units="auto"`, reports `assumed_input_units` and `input_units_used`, and accepts `"mm"`, `"cm"`, `"m"`, `"in"`, `"ft"` overrides) and converts Y-up `.glb` to SketchUp Z-up (`up_axis="auto"|"y"|"z"`).
  - Places component origin at bottom centre (`center_bottom=True`), welds coincident vertices, merges coplanar same-material triangles into polygonal faces (preserving inner holes and using seed-plane region growing so high-segment curves never chain-merge), softens/smooths shared edges within `soften_angle_deg` (default `20.0°`), keeps material names and RGB/opacity values, supports optional component `attributes`, and writes atomically via OpenSKP's public writer (`vff` or `classic`) without overwriting an existing output unless `overwrite=True`.
- **Unit tests & SketchUp C API check (`tests/unit/test_mesh_import.py`)**: Exercises cube, 24-sided cylinder (verifying 24 softened+smoothed vertical edges and 48 sharp rim edges across VFF and classic), multi-part multi-material chair with glTF node transforms, coplanar hole merging + GLB round-trip, overwrite protection, offline MCP/stdio & CLI execution, and SketchUp 2025 `SketchUpAPI.dll` ctypes verification (status `0`, exact face/edge/soft/smooth counts).

### Added — Offline Component Library Index & Search (`library_index`, `library_search`)
- **Two new offline MCP tools (`library_index`, `library_search`, bringing server total to 81 tools) and `saie library index|search` CLI commands (24 subcommands)**:
  - `core/library.py` scans every `.skp` under an explicit user-supplied folder via OpenSKP (no SketchUp needed; never indexes any default folder) and records name, file path, world bounds in mm, face/edge/instance counts, definitions, tags, materials, origin position relative to bounds (`bottom_center`, `bottom_min_corner`, etc.), and a small resized PNG thumbnail (`<= 128 px`) when a non-placeholder VFF preview image (`meta/preview_thumbnail.png` / `meta/model_thumbnail.png`) is present.
  - Saves a JSON index (`<folder>/.saie_library_index.json` by default) with per-file cache keys `(path, size_bytes, mtime_ns)` so subsequent runs only re-parse new or changed files.
  - `library_search` matches space-separated keywords across names, file stems, definitions, tags, and materials and supports X/Y/Z bounding-box size range filters (`min_width_mm`/`max_width_mm`, `min_depth_mm`/`max_depth_mm`, `min_height_mm`/`max_height_mm`), plus explicit `tag` and `material` filters.
- **Skill & test updates**: Added the reuse-first rule (*"Before modelling an object, search the library"*) to `skills/sketchup-modelling/SKILL.md` and `AGENTS.md`, and added `tests/unit/test_library.py` covering OpenSKP metadata extraction, incremental caching (verifying 0 re-parses on unchanged files and single-file re-parse on edit), search + size filters, thumbnail extraction, offline MCP/stdio & CLI execution, and `SketchUpAPI.dll` ctypes verification.

### Added — Offline Brief Evaluations (`evals/`)
- **Two offline evaluation briefs with deterministic `file_*` grading checks and explicit static reference plans**:
  - `evals/lgs_wall_panel/`: 4,800 × 90 × 2,700 mm cold-formed steel wall panel brief (`brief.md`), offline grading checks (`checks.py`) reading any `.skp` via `file_info` / `file_tree` / `file_quantities` (overall bounds, zero loose root geometry, 24 closed manifold solids, exact member counts by role across tracks/studs/headers/sills/cripples/noggins, clear door and window opening checks with zero intruding members, zero pairwise member overlaps, surface areas by tag, and total steel volume), and explicit declarative `reference_plan.json`.
  - `evals/single_room_house/`: 6,000 × 4,000 mm single-room house brief (`brief.md`), offline grading checks (`checks.py`) reading any `.skp` via `file_info` / `file_tree` / `file_inspect` / `file_quantities` (overall bounds including 400 mm roof overhang, zero loose root geometry, 12 closed manifold solids, element counts across slab/walls/gable ends/roof slopes/openings, punched wall openings + net wall volumes + opening frame alignment, symmetrical 30.0° ± 0.5° gable roof pitch verified directly from inspected face normals, surface areas by tag, and total solid volume), and explicit declarative `reference_plan.json`.
  - Shared runner CLI (`evals/runner.py`: `python -m evals.runner <brief> <skp> [--json]` and `--build-reference`) and guide (`evals/README.md`).
- **CI unit tests & SketchUp C API check (`tests/unit/test_brief_evals.py`)**: Validates both explicit reference plans, builds and grades them in both VFF and classic formats in CI, proves negative regression cases fail cleanly (stud in door, noggin in window, missing member, unpunched wall, wrong roof pitch), exercises the runner CLI, and verifies both reference `.skp` files open with status `0` and exact counts via SketchUp 2025's `SketchUpAPI.dll` when installed locally.
- **Fixed hole-loop winding in `_triangulate_face_local` (`src/su_mcp_bridge/core/file_mode.py`)**: Normalizes inner hole loops to wind opposite to the outer face loop before building directed manifold edges, ensuring consistent solid-volume computation across both VFF and classic `.skp` files containing punched genus-1 solids (walls with window holes).

### Fixed & Added — Limitations Fixes (`ops.undo`, Port Discovery & Batch/Framed Openings)
- **Declarative `ops.undo` handler, `undo` MCP tool, and fixed `saie undo` CLI** (Ruby JSON-RPC methods `66 → 67`; MCP tools `77 → 79`):
  - Added `Ops::Lifecycle.undo` (`Sketchup.undo`, same error shape as `save`/`save_as`/`save_copy`) in `ruby_plugin/su_mcp_bridge/ops/lifecycle.rb` and registered `"ops.undo"` in `ruby_plugin/su_mcp_bridge/main.rb`.
  - Updated `saie undo` (`src/su_mcp_bridge/cli/sb.py`) to call `ops.undo` instead of the unregistered `"eval"` method, and added the `undo()` MCP tool in `src/su_mcp_bridge/mcp_server/server.py` (never routing through raw Ruby).
- **Consistent port discovery across `saie-mcp`, `saie` CLI, and `SketchUpWSClient`**:
  - Added `resolve_bridge_port()` in `src/su_mcp_bridge/transport/ws_client.py` enforcing exact precedence: explicit `port=` → `SKETCHUP_PORT` env var → `~/.su_mcp_port` (when present and valid TCP port `1..65535`) → fallback `9876`. Wired into `SketchUpWSClient.__init__`, `mcp_server/server.py`, `cli/sb.py`, and `core/lifecycle.py`.
- **Opening frames & single-subtract multi-opening cuts**:
  - Exposed optional `generate_frame` (`"door"` or `"window"`) on `cut_opening` (`ops.opening.cut`) with pre-bridge validation.
  - Added `cut_openings(wall_id, openings, tags=None)` MCP tool routing multiple openings on one wall through `ops.opening.batch_cut` in a single boolean subtract (with input validation before touching the bridge).
- **Unit tests & updated docs**: Added `tests/unit/test_limitations_fixes.py` (29 unit tests covering mocked-bridge JSON-RPC methods/params, CLI undo, every port discovery precedence/invalid-file case, and opening validation) and updated `docs/LIMITATIONS.md`, `docs/MCP_TOOLS.md`, `docs/PORTS.md`, `docs/API_REFERENCE.md`, `docs/ARCHITECTURE.md`, `docs/CLI_REFERENCE.md`, `docs/MCP_CLIENTS.md`, `README.md`, `CONTRIBUTING.md`, `.mcp.json`, `smithery.yaml`, and `skills/sketchup-modelling/SKILL.md`. *(Live SketchUp 2025 testing of `ops.undo` and `ops.opening.batch_cut` is pending.)*

### Added — Declarative Offline `.skp` Builder (`file_build`)
- **New offline MCP tool `file_build(plan, out_path, overwrite=False)` (bringing server total to 77 tools, 9 offline `file_*` tools)** and CLI subcommand **`saie file build <plan.json> <out_path> [--overwrite] [--json]`**:
  - Writes a new `.skp` file (VFF 2025 default or classic v17) directly from a declarative JSON geometry plan using OpenSKP's public writer (`openskp.create_vff()` / `openskp.create()`): reusable definitions (topologically sorted so acyclic nesting works in any declaration order), placed instances with transforms (`translation` plus `matrix3x3` or `rotation`/`scale`), faces with optional holes, materials (RGB/RGBA or hex + optional `opacity`), tags, scenes, and attribute dictionaries.
  - Strict fail-fast plan validation (`validate_build_plan`) before touching disk: rejects unknown keys everywhere, faces or holes with fewer than 3 points, non-finite numbers (`NaN`/`Infinity`), booleans in numeric fields, out-of-range colors/opacity, unknown material/tag/definition references, empty definitions or empty root models, singular matrices, zero rotation axis/scale, conflicting transform keys, and cyclic definition chains.
  - Overwrite safety: refuses to overwrite an existing `out_path` unless `overwrite=True` (`--overwrite`), validates `.skp` extension and non-directory target, and writes atomically via a sibling temp file.
  - Purely declarative geometry writer — describes explicit geometry only and never auto-frames walls/panels or embeds vendor framing rules.
- **Published JSON Schema & guide**: Added [docs/file_build_plan.schema.json](docs/file_build_plan.schema.json) (Draft 2020-12) and [docs/FILE_BUILD_SCHEMA.md](docs/FILE_BUILD_SCHEMA.md).
- **1,000-member LGS-style wall proof & unit tests**: Extended `tests/unit/test_file_mode.py` with a single-call 1,000-member LGS-style stud wall build (`3` tracks + `250` studs + `747` noggins = `1,000` placed instances, `6,000` faces, `1,000` manifold solids) read back via OpenSKP (`file_info`, `file_quantities`, `openskp.SkpFile`) verifying exact counts, bounds (`149,440 × 90 × 2,520 mm`), and analytical volume, plus feature, validation, overwrite-guard, CLI, and offline MCP stdio tests.

### Changed — File Export Coverage & Safety (`file_export`)
- **All 9 OpenSKP 1.8.0 exporters exposed (`glb`, `obj`, `stl`, `ply`, `ifc`, `dae`, `kmz`, `json`, `dxf`)**: Added `ply` (ASCII and `--binary-ply` / `binary_ply=True`) and `json` (`openskp.export.json_export`) to `core/file_mode.py`, the `file_export` MCP tool (server total remains 76 tools), and `saie file export`.
- **Overwrite protection & `out_path` support**: `file_export` now accepts `out_path` (alongside backward-compatible `output_path`), strictly refuses to overwrite the input `.skp` file, and returns `supported_formats` when an unknown format is requested.
- **Full format read-back tests**: Upgraded `tests/unit/test_file_mode.py` so every one of the 9 export formats is written from OpenSKP-generated models and parsed back structurally in CI (glTF 2.0 JSON+BIN chunks for GLB, vertex/face/MTL parsing for OBJ, binary & ASCII triangle unpacking for STL, header + vertex/face counts for ASCII & binary PLY, ISO-10303-21 IFC4 entity checks for IFC, `xml.etree.ElementTree` XML validation for DAE and KMZ KML+DAE, `json.loads` schema checks for JSON, and `ezdxf.readfile()` + `audit()` for DXF).

### Added — Knowledge Skills (Part 2)
- **Two additional domain skills under `skills/<name>/SKILL.md`** (bringing total built-in skills to **5 MCP prompts** and **10 MCP resources**, bundled in wheels and listed in `AGENTS.md` and `mcp.instructions`):
  - `lgs-framing` ([reference-sections-and-checks.md](skills/lgs-framing/reference-sections-and-checks.md)): General cold-formed / light gauge steel framing knowledge—member names and roles, open-section face-count invariant (`2p + 4`), mil vs metric BMT thickness naming, panelised hierarchy, the inward-facing envelope rule and stud-in-track seating, conventional header-and-jack vs trussed opening assemblies, screwed mechanical connections and fabrication features, roof trusses (common, truncated hip girder, jack), hip-rafter slope table, ground-up staged build sequence, and relational checks before finishing.
  - `takeoff-and-quantities` ([reference-reconciliation-and-checks.md](skills/takeoff-and-quantities/reference-reconciliation-and-checks.md)): Quantity takeoff and revision-audit methodology—the three core rules, one-source-per-quantity discipline, bidirectional schedule reconciliation, 3D surface-area vs net-area distinctions, hidden and non-solid audits, a 10-point pre-delivery checks list, and an OpenSKP-verified Pavilion Rev A → Rev B worked example using `file_quantities` and `file_compare`.
- **Worked-example unit test**: Extended `tests/unit/test_skills.py` to assert all 5 skills / 5 prompts / 10 resources and to construct the Pavilion Rev A and Rev B models via `openskp.create_vff()`, asserting every quoted `file_quantities` and `file_compare` figure in `skills/takeoff-and-quantities/SKILL.md`.

### Added — File Mode (Part 2: Diff, Scrub & Live Saved-Model Verification)
- **Three new MCP tools (bringing the server total to 76)**:
  - `file_compare(path_a, path_b)`: Offline `.skp` comparison matched strictly by names and content (never internal IDs) — reports definitions added/removed/changed, placed instance counts per definition, materials added/removed/changed (RGB color, opacity, texture), tags added/removed/changed, total face area per material and per tag, and world bounds.
  - `file_scrub(path, out_path, dry_run, remove, keep)`: Offline provenance scrubbing wrapping `openskp.scrub()` (`openskp>=1.8.0`). Strictly refuses to overwrite the input file (even on `dry_run=True`) and previews removable items without writing on `dry_run=True`.
  - `verify_saved(expected, tolerance_mm)`: Live-mode verification that calls the new Ruby JSON-RPC handler `lifecycle.save_copy` (`Sketchup::Model#save_copy`, leaving the open document's path, title, and modified state untouched; brings registered Ruby handlers to 66), parses the saved temporary `.skp` copy offline with OpenSKP via `core/file_mode.compare_saved_file()`, checks definition instance counts, materials, tags, and bounds within tolerance (plus optional counts, face areas, and solid metrics), and cleans up the temporary copy automatically. If an older Ruby plugin does not support `lifecycle.save_copy`, returns a clear plugin-update error and never falls back to `lifecycle.save_as`.
- **Offline CLI subcommands**: Added `saie file compare` and `saie file scrub` (both supporting `--json` and human-readable output).
- **Skill wording fix & tool references**: Reworded `skills/sketchup-modelling/SKILL.md` Section 3, item 3 to clarify that hiding a tag does not delete edges (it hides them, making faces on other tags look open while moving visible geometry still drags the hidden edges), and documented `file_compare`, `file_scrub`, and `verify_saved` in `skills/sketchup-modelling/SKILL.md` and `AGENTS.md`.
- **Unit tests**: Extended `tests/unit/test_file_mode.py` with tests for ID-independent and cross-format `file_compare`, `file_scrub` (`dry_run`, overwrite refusal, byte-for-byte input preservation, provenance check), `compare_saved_file`, mocked-bridge `verify_saved`, CLI subcommands, and offline MCP stdio execution.

### Added — Knowledge Skills (Part 1)
- **Three domain skills under `skills/<name>/SKILL.md`** (each with YAML front matter and a companion reference file beside it):
  - `sketchup-modelling`: SketchUp's geometry and container structure, native tool effects, common model faults, choosing between offline `file_*` mode and live bridge tools, and SAIE's step-by-step build-and-verify loop.
  - `reading-drawings`: Construction drawing set anatomy, scales, grids, levels, dimension chains, tags/symbols/line types, five strict method rules (read whole set first, never invent quantities, prove scale per view, report unknowns with reasons, report contradictions verbatim), and a complete worked example on a single-room building.
  - `construction-basics`: Build order and load paths, load-bearing vs non-load-bearing walls, opening framing, floors and roofs (rafters, trusses, pitch, hip slope, eaves), typical residential dimensions, and general light gauge steel (LGS) framing vocabulary and panelised workflow.
- **MCP prompts, MCP resources & `AGENTS.md`**: Added `src/su_mcp_bridge/core/skills.py` to discover skills (from `skills/` in source checkouts or bundled in wheels), exposed every skill as an MCP prompt and as `saie://skills/<name>` (plus companion reference resources) in `mcp_server/server.py`, pointed `mcp.instructions` at them, added `AGENTS.md` at the repo root, and added `tests/unit/test_skills.py`.

### Added — File Mode (Offline `.skp` via OpenSKP, No SketchUp Needed)
- **OpenSKP dependency (`openskp>=1.8.0`) & core module (`src/su_mcp_bridge/core/file_mode.py`)**: Reads, inspects, quantifies, exports, and reports provenance on `.skp` files (both VFF 2021+ and classic pre-2021) directly on disk using OpenSKP's public API only, with no SketchUp running and without touching the WebSocket bridge.
- **Six offline MCP tools (`file_*`, bringing the server total to 73)**:
  - `file_info`: SketchUp version, container format, units, counts (definitions, instances, faces, edges, materials, tags, scenes), world bounding box, and model attribute dictionaries.
  - `file_tree`: Paged hierarchy of groups and component instances with names, tags, transforms, bounds, solid status, and counts (`limit`, `offset`, `type_filter`, `max_depth`, `include_attrs`).
  - `file_inspect`: Full detail on one definition, placed instance, or `root` — faces with exact areas (subtracting holes), edges with lengths, materials, attribute dictionaries, and solid volume.
  - `file_quantities`: Builder takeoff totals — face area by material and by tag, edge length by tag, instance counts by definition, and volumes of closed manifold solids.
  - `file_export`: Exports `.skp` to `glb`, `ifc`, `dae`, `kmz`, `dxf`, `obj`, and `stl` via OpenSKP's exporters, defaulting to `<active-project>/exports/`.
  - `file_provenance`: Exposes `openskp.provenance_report()` as structured JSON.
- **Offline CLI commands (`saie file`, bringing CLI subcommands to 23)**: `saie file info`, `saie file tree`, `saie file inspect`, `saie file quantities`, `saie file export`, and `saie file provenance`, each supporting `--json` and returning clear errors on missing, non-`.skp`, empty, or truncated files.
- **Unit tests & SDK verification**: Added `tests/unit/test_file_mode.py` building VFF and classic `.skp` models via `openskp.create_vff()` / `openskp.create()`, testing all 6 tools, all 7 export formats, error paths, CLI commands, and real stdio MCP server execution with no WebSocket listener; cross-checked every numeric output against SketchUp 2025's C API (`SketchUpAPI.dll`).
- **Direct geometry dependencies**: Declared `numpy>=2.2.6` and `mapbox_earcut>=1.0` directly in `pyproject.toml` (matching `openskp`'s lower bounds) since `core/file_mode.py` imports both directly.

### Changed — Documentation, Security Defaults & Compatibility
- **Raw Ruby opt-in enforced by default**: Changed `[experimental].enable_raw_ruby_exec` default from `true` to `false` in `saie.toml`, `core/config.py`, and `ruby_plugin/su_mcp_bridge/config.rb`. Both the `execute_ruby` MCP tool and the `ops.execute_ruby` Ruby handler now enforce this flag and return a clear error explaining how to opt in via `saie.toml` or `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`.
- **MCP SDK 2.x compatibility & `saie-mcp` CLI**: Updated `mcp_server/server.py` to support both `mcp` 2.x (`MCPServer`) and `mcp` 1.x (`FastMCP`), and added argument parsing (`--help`, `--version`, `--transport`, `--host`, `--port`) to `src/saie/__main__.py`.
- **Packaging metadata & extras**: Set `pyproject.toml` development status classifier to `Development Status :: 4 - Beta`, fixed the `ollama` / `all` optional extras to depend on `openai>=1.0.0` (matching `ollama_agent.py` and `sb.py`), and included `examples/` in sdist builds.
- **Runnable MCP client example**: Added `examples/mcp_client_demo.py`, a standalone stdio MCP client demo that runs without SketchUp.
- **Doc-sync & raw-Ruby tests**: Added unit tests asserting that the registered MCP tool count (67) and tool names match `README.md`, `.mcp.json`, `smithery.yaml`, and `docs/MCP_TOOLS.md`, and verifying that `execute_ruby` is blocked by default and unlocks when opted in.
- **Documentation truth-pass**: Audited and aligned `README.md`, `CONTRIBUTING.md`, `.mcp.json`, `smithery.yaml`, `scripts/install_plugin.*`, and all files under `docs/` with the actual codebase (from-source installation, unpublished status, SketchUp 2025 tested / 2026 untested, exact tool/method/CLI lists, and accurate config/port behavior).

### Added — Phase 3: Scalability Optimization
- **`deep_scan` pagination**: `limit`, `offset`, `type_filter` params added. Response includes a `"page"` envelope (`offset`, `limit`, `returned`, `total`, `has_more`).
- **`deep_scan` inline attrs**: `include_attrs: true` embeds all non-internal attribute dictionaries on each entity record under `"attrs"` — eliminates N+1 `query.attr.get` calls.
- **`query.attr.find` limits**: `limit` (early exit after N matches) and `depth` (cap recursion depth) params added to prevent runaway scans on complex nested models.
- **Adaptive timeout** (`SketchUpWSClient.batch_timeout(n_ops)`): Scales WebSocket timeout linearly with batch size (`15s + 0.8s/op`, capped at 300s). Auto-applied to all `ops.batch` calls in `server.py`.
- **`dispatch_in_chunks()`** (`core/apply.py`): Splits large op lists into sequential atomic chunks (default 50 ops each). Preserves partial progress — committed chunks survive a later chunk failure.
- **Benchmark suite** (`tests/benchmark/bench_large_model.py`): Builds a 10×10 room grid and measures 7 scenarios — single batch, chunked dispatch, full/paged/inline-attr scans, `attr.set_bulk`, and `attr.find` with/without limit.
- **MCP tools updated**: `deep_scan` and `find_entities_by_attribute` expose the new pagination and limit params.

### Added — Phase 2: Data Integration
- **BIM Attribute DB**: Five JSON-RPC ops — `query.attr.get`, `query.attr.list`, `query.attr.find`, `ops.attr.set`, `ops.attr.set_bulk`. See `ruby_plugin/su_mcp_bridge/ops/attr.rb`.
- **BIM Metadata Schema** (`docs/bim_metadata_schema.md`): Standard `"bim"` dictionary with `structural_role`, `material_spec`, `fire_rating`, `thermal_resistance`, `ifc_class`, `cost_per_unit`, `quantity_basis`, `load_kpa`, `notes`.
- **Five new MCP tools**: `get_entity_attribute`, `list_entity_dictionaries`, `find_entities_by_attribute`, `set_entity_attribute`, `set_entity_attributes_bulk`.
- **Enhanced reports**: `generate_model_report()` and `generate_csv_inventory()` accept optional `bim_data` arg — adds BIM Data table and Quantity Takeoff section with grand total.

### Added — Phase 1: Core Pipeline
- **Ruby JSON-RPC Server**: Persistent WebSocket server running natively inside SketchUp 2025 (`ws://127.0.0.1:9876`). Handles walls, openings, slabs, roofs, primitives, components, materials, layers, view control, live view, captures, lifecycle, and animation ops.
- **Intelligent Wall Joining Protocol**: Python-side geometry calculation (`resolve_butt_joints`) pre-emptively shrinks and pulls back intersecting centerlines for butt/T/cross junctions.
- **Upsert on Create**: `create` ops (wall, slab, roof, primitive) replace an existing entity when a named `ai_id` is provided.
- **Batch Mode (`atomic` | `best_effort`)**: `ops.batch` supports `"atomic"` (default, single undo step, aborts on any failure) and `"best_effort"` (each op independent, inline error entries).
- **WebP Capture System**: Pillow intercepts `.png` capture paths in `SketchUpWSClient` and transcodes them to `.webp`.
- **DXF Floorplan Parser**: `ezdxf` pipeline extracts 2D lines and polylines into wall specs.
- **Local LLM Agent Integration**: `OllamaAgent` drives SketchUp via Ollama's OpenAI-compatible API.
- **`saie` / `sb` CLI**: 22 subcommands for terminal control of the bridge.
- **MCP Server (67 tools)**: Compatible with stdio and HTTP MCP clients.

### Added — Documentation
- `docs/action_schema.md`: Action format specification — wire format, conventions, op catalog, compliance checklist.
- `docs/bim_metadata_schema.md`: BIM attribute dictionary reference with usage examples.

### Fixed
- Opening verification: `query.verify` reads `openings_spec` attributes on host walls so openings remain verifiable after boolean subtractions.
- Batch point extrusion: fixed "Duplicate points in array" crash from malformed array params.
- CLI `--preset` argument parsing in `capture`.
- Wall create bounds output now returned in mm.

### Infrastructure
- Migrated legacy TCP sockets to persistent `websockets` with auto-reconnect and synchronous ID-correlation.
- `PROTOCOL_VERSION = '1.0'`, `PLUGIN_VERSION = '1.0.0'`.
