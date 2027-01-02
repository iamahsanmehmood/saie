# Changelog — SketchUp Automation & Intelligence Engine (SAIE)

All notable changes to this project will be documented in this file.

> Project formerly known as "SU MCP Bridge". The canonical commands are `saie` and `saie-mcp`; the internal package `su_mcp_bridge` and CLI aliases `sb` / `sketchup-mcp` remain available for backward compatibility.

## [1.0.0] - Unreleased

### Added — `file_edit` Changes Parts of an Existing File
- **Move, turn, rename, repaint, retag or delete parts of a `.skp` into a new file**, without SketchUp: `saie file edit house.skp new.skp edits.json`, or `file_edit`. The original is never changed.
- **Everything else stays as it was**, also what SAIE cannot read, such as styles and shadows: only the records of the named parts are changed. The new file is kept only when a comparison finds the wanted changes in it and no others.
- **It asks instead of guessing.** A name that fits several parts, or a part inside a component that is placed more than once, changes nothing until you say which one, or that all of them are meant.
- Works on files of SketchUp 2021 and later, with materials and tags that the file already has. See [LIMITATIONS](docs/LIMITATIONS.md).

### Changed — `file_compare` Sees Every Part
- **A part that was moved, turned, renamed, hidden or painted is found and named.** Before, `file_compare` looked at counts, areas and outer sizes, so it said "identical" when a post was moved between two others, or two parts changed names. `parts` now lists every placed part that was added, removed or changed, with the values before and after.
- **Scenes, attributes, texts, dimensions, guides and single faces are compared too**, and `not_compared` names what is not, such as styles and shadows.
- Two files that were called identical before can now differ.
- SAIE now needs OpenSKP 1.10 or newer, which reads what a scene hides.

### Added — One Command Tries Every Live Tool
- **`saie livetest` tries all 67 live tools in a real SketchUp 2025** and writes `report.html` with pictures. It starts a SketchUp of its own with a new empty model, builds a small house, and looks at what each tool did: the volume of a wall after a cut, the number of parts after undo, the saved file, the picture. It also tries what must be refused, such as an unknown part, a batch with a fault, or a new model over unsaved work.
- **It never touches your model.** While any SketchUp is open it does not start, and at the end it closes only its own.
- **It says what it did not try:** a live tool without a step, steps after SketchUp stopped answering, and a SketchUp 2026 that is not installed. It also says when the installed plugin is not the one in the source folder.

### Fixed — The Checks Say What They Left Out
- **`file_check` with `ignore_tags` no longer answers `ok` for findings it hides.** A villa with 7 clashes, all at the pool, came back as "0 clashes, 256 objects checked". Objects with an ignored tag are now checked as well, and `ignored` gives the tags, the number of objects and the findings left out. When these are the only findings, the status is `issues_ignored`. `objects_checked` no longer counts ignored objects.
- **`file_walk` does the same** for the faults that ignored objects cause, such as a closed door in the way, and names the stairs that could not be found without them.
- **`ok` now means that everything was checked.** Hidden objects, and in `file_check` bodies that are not closed solids, give `partly_checked`; a file without a visible object gives `nothing_checked`. Both commands print the status.

### Fixed — `saie sketchup start` Finds SketchUp 2025
- **SketchUp 2025 is found where its installer puts it**, in `SketchUp 2025\SketchUp\SketchUp.exe`, one folder deeper than before. The older place still works.
- **`SKETCHUP_EXE` goes before the automatic search.** When it points to a file that is not there, the command says so instead of starting another version.
- **`start` says when SketchUp is not ready.** Without a file it stops at its Welcome window until you choose a template; before, the command said "started" although no live tool could work. It waits 60 seconds instead of 30.
- **When SketchUp is not found, the message names every place that was looked in**, and the exit code is 1. `saie sketchup restart` no longer closes a SketchUp that it cannot start again.

### Fixed — Thin Steel in `file_check`, and Level Pictures
- **`file_check` finds thin parts that go through others.** A 1.4 mm steel truss that came out through the roof was not reported, because the overlap was never wider than the steel itself and so stayed under the 5 mm tolerance. For such parts the depth is now how far they have to move to be clear. Parts that only touch, a frame drawn inside a solid wall, and screws are still not reported. A post or sheet that crosses a sloping roof between the heights that are looked at first is found too.
- **`set_camera` gives a level view.** Without `up` it kept the tilt of the last view, so pictures came out crooked. Now a new `eye` or `target` stands level, and a view straight down has north at the top. A parallel view or a field of view that is not given stays as it was.

### Fixed — STL, PLY and DXF Exports Stand Upright
- **STL, PLY and DXF now have Z up**, as CAD programs and 3D printing expect. They were written with the height in Y, so a building lay on its side. GLB and OBJ keep Y up; IFC, DAE and KMZ already had Z up.
- **DXF is in millimetres by default** and can be written in metres or inches (`units`), with the matching `$INSUNITS` and `$MEASUREMENT` in the header. It was always in inches, with a header that said metric. STL and PLY take `in` too, and PLY now takes `units`.
- **`file_export` names the `units` and the `up_axis`** of every format except JSON, and refuses units that a format cannot have instead of ignoring them.
- **Binary PLY files have the right faces.** With several materials, faces pointed at vertices of other parts.

### Fixed — Openings, Undo and Errors in the Live Mode
- **Doors and windows are where they were asked for.** An offset counts from the wall's start point, whichever way the wall was drawn and also after a door is cut. A single door down to the floor is cut (it was reported as cut, but was not), and openings cut together have their exact height, not 50 mm more.
- **An opening can be changed or deleted afterwards.** The wall lost its record of its openings, so `modify_opening` and `delete_opening` failed, and `cut_openings` crashed from the second opening on. The wall also keeps its name, tag, material and `ai_id`.
- **One command is one undo step**, and a command that fails halfway leaves the model as it was.
- **With SketchUp closed, a live tool says so** and names the `file_*` tools that work without it. If SketchUp does not answer, the reply says that a window such as "Purge Unused?" may be waiting there.
- **`install_plugin.ps1` installs over an existing plugin** instead of stopping with an error.

### Fixed — `clear_model` Hung, and Wrote Over Your File
- **`clear_model` no longer saves first.** It wrote the open model over its file without being asked, and SketchUp could stop there with its question "Purge Unused?", so the command never answered. Clearing is one undo step: `undo` brings everything back.

### Fixed — Opening, Starting and Closing Leave Unsaved Work Alone
- **`new_file`, `open_file`, `saie sketchup stop` and `restart` no longer save the open model over its file** without asking, or lose a model that was never saved. With unsaved changes they do nothing and say so. `discard_changes` (`--discard-changes`) gives the changes up; the file on disk keeps its last saved state.
- **SketchUp no longer stops with a question there.** Before, "Purge Unused?" or "Save changes?" kept the command waiting.
- **`saie sketchup restart` starts nothing while the old SketchUp is still open.**
- Some extensions change every model as it opens. SketchUp then reports unsaved changes in a file that nobody touched, and the message says that this can be the reason.

### Changed — "Check After Building" Means the Strongest Checks
- `AGENTS.md` and the server's instructions name `file_check` (without left-out tags), `file_walk` for every building with a stair, `drawing_compare`, and pictures that were looked at. Before, an agent that read only `AGENTS.md` did not learn about them.

### Added — `file_build` Plans Straight into the Open Model
- **New MCP tool `build_live`** (in the group `sketchup_edit`): takes the same plan as `file_build` and puts the result into the model that is open in SketchUp, as one editable component with names, tags and materials, and as one undo step. Before, stairs, railings and real roofs needed a file and `place_component`, and a second version landed on top of the first.
- **Build again with the same name to replace it**, where it is now. What was changed by hand in SketchUp is never overwritten without being asked.

### Added — Textures in Pictures
- **`file_view` draws materials with their texture**, at its real size, direction and position, as SketchUp does. Bricks that are too big or boards that run the wrong way can now be seen. `textures=False` (`--no-textures`) gives one colour per material as before. An image that cannot be read is named in the reply.

### Fixed — `saie agent` Used Models That No Longer Exist
- **The default model is `claude-sonnet-5-6`, and it is a setting:** `default_anthropic_model` under `[agents]` in `saie.toml`, or `--model`. The names in the code were switched off by Anthropic, so every request failed, and the setting was never read.
- A model that does not exist gives a message that says where to change it. The old name that our installer copied into `~/.saie/saie.toml` is replaced by the new default, with a note.
- An answer that was cut off or declined says so instead of ending without a word, and there is room for the thinking of current models.

### Added — Scenes with a Section Cut
- **`cut` in a scene of a `file_build` plan:** a height for a floor plan, or any plane for a section. The other scenes show the whole model. Needs an openskp newer than 1.11.0; with an older one the plan is refused with that reason.
- **`file_view` shows a scene with its own section cut**, also in files made in SketchUp. `cut_z_mm` or `cut_plane` replaces it.

### Changed — One List of Limits, One List of Work
- `docs/LIMITATIONS.md` holds only what is true today. Planned work, known faults and what was tested in SketchUp are in the new `docs/ROADMAP.md`. `docs/ISSUES.md` is gone: it described problems of an old house generator as if they were open.
- The documents and help texts say "works without SketchUp" where they said that SketchUp is not needed: SAIE works live inside SketchUp, and it can also build models without it.

### Added — A Warning When a Model Is Heavy to Draw
- **`file_build` (also with `dry_run`) and `file_info` report `weight`:** the triangles SketchUp has to draw, with every copy counted, and the components that cause them. From 500,000 on they warn. A file under 3 MB could need more than a million triangles, because a leaded window was stored once and used 108 times, and nothing said so. No model is refused or changed.

### Fixed — An Old Plugin With a New Package
- **The plugin and the Python package compare a protocol number on every connection.** Both said 1.0.0, although an old plugin reads inches where the package sends millimetres. If the numbers differ, no command is sent, and the message says which of the two to update and how. The plugin checks too, so an old package cannot change a model through a new plugin.
- **After this update, install the plugin again** (`scripts/install_plugin.ps1` or `.sh`) and open SketchUp again. A program of your own that talks to the plugin has to send `"protocol_version": 2` with every request.

### Added — Walk Through a Model (`file_walk`), and Storeys That Hover
- **New MCP tool `file_walk`** (in the group `check`) and `saie file walk <path>`, without SketchUp: finds every stair of a `.skp` file, whatever made it, and walks it from the floor below to the floor above. It reports a hole where the stair arrives, a wall or a chimney in the way, too little headroom and unequal steps. Own lines, for example from the entrance to every room, go through `walks`.
- **`file_check` lists walls that hover (`hovering`):** a storey 450 mm above the one below passed every check while a stair still joined the two.

### Fixed — `file_build` No Longer Stores the Folder of a Texture
- The `.skp` file held the whole path of every texture (`C:\Users\<name>\...\brick.png`), visible to everybody it was shared with. It now holds only the file name; the picture is embedded as before. For files built earlier, use `saie file scrub`.

### Added — What the Drawing Has and the Model Has Not
- **`drawing_compare` lists the places where lines are drawn that the model does not have (`not_in_model`)**, violet in the picture. Until now a stair or a wall that was left out cost nothing: the fit counts only what is there.

### Added — Case Study: the Robie House
- `examples/robie-house/`: a model built by an AI agent from 25 scanned drawings, with the `.skp` file, pictures, the calibration of every drawing, and `compare.py`, which repeats the measurement.
- **Corrected model:** a wall stood across the landing of the main stair. The landing now has its two single steps, as drawn.
- **Wood grain:** the oak of the model now has its grain along each post, rail and slat. No dimension changed.

### Fixed — The Live Clash Check Looks at the Real Solids
- **`detect_clashes` and `saie clash` now use the engine of `file_check`** on a temporary copy of the open model. The old check compared boxes, so sloping or turned parts gave false clashes, and it only looked at top-level objects with an `ai_id`: a model drawn by hand came back as "clean" without having been checked. The open model is not changed, and both checks give the same result. New options `ignore_tags` and `max_results`; `tolerance_mm` is now 5 by default, as in `file_check`.
- **The reply has the fields of `file_check`** (`clash_count`, `clashes` with `a`, `b`, `depth_mm`, ...) instead of `total` and `severity`. `ai_ids` names the objects that have an `ai_id`, in both checks.
- **Removed the plugin method `query.clash_detect`.** An older package gets "method not found" from the new plugin instead of a wrong "clean". The new package needs a plugin with `lifecycle.save_copy` and says so when it is missing.

### Fixed — No Hang with the Older MCP Library on Windows
- With version 1.x of the `mcp` library on Windows, SAIE stopped answering at the first tool that loads numpy or another compiled module. It now answers (`private_stdin` in `src/su_mcp_bridge/mcp_server/tool_groups.py`).

### Changed — A Shorter Tool List
- **An AI now sees 20 tools instead of 99 (`src/su_mcp_bridge/mcp_server/tool_groups.py`):** 14 tools and six groups that run the other 85 by name. That leaves it about 13,000 tokens more to work with. `saie-mcp --tools all`, `SAIE_MCP_TOOLS=all` or `[mcp] tools = "all"` lists all 99. Every tool still answers to its own name. An AI app that asks before it uses a tool asks again for each group.
- Tools no longer send every reply twice (as text and as `structuredContent`).
- **Millimetres everywhere:** `set_camera`, `get_camera`, `pan_view`, `orbit_view` (its reply) and `create_dimension` used inches, everything else millimetres. They now use millimetres too, also in `batch_operations`. Update the SketchUp plugin together with the Python package: an older plugin still reads inches.

### Changed — Smaller Exports, and a Question Before a Very Large One
- **A DXF stores each component once, as a block**, with nested blocks as in the model. The Robie House example (3.2 MB) gives 18 MB instead of 595 MB, in a third of the time, with the same triangles. Tags are layers now, and materials keep their exact colour and transparency.
- **`file_export` does not write a file over 100 MB without being asked twice.** It names the estimated size and smaller choices, for example a GLB with `instanced`. `allow_large` / `--allow-large` writes it anyway.

### Added — Find Overlapping and Floating Objects (`file_check`)
- New MCP tool `file_check` (in the group `check`) and `saie file check <path>`, without SketchUp. It finds objects that occupy the same space, measured with cross-sections of the real solids instead of boxes, and objects that touch nothing which leads to the rest of the model.

### Added — Stairs and Railings in `file_build`
- **`stair` part (`src/su_mcp_bridge/core/stair_parts.py`, `stair_layout.py`):** straight, with any number of turns (landings or tapered steps), spiral, or free by the outline of every step. As a slab with a sloping underside, solid, or open boards on stringers. The step count follows from the height, or from the floor it leads to.
- **`railing` part, and `railing` on a stair:** along any level or sloping path, `on` a named floor or climbing `on` a stair of any shape, with bars, rails, glass or nothing between the posts, and any component of the plan as a post.
- A floor takes the name of a stair in `holes`, and an `underside_material`. The reply warns about missing head room, steps in a wall or in front of a door, and stairs that end beside their floor.

### Added — `file_build` Reports Solids That Are Inside Out
- A closed solid whose faces all point inwards used to pass as good, although SketchUp shows the back side of its faces. It is now a warning and listed under `inside_out_definitions`.
- The scene reference explains `ortho_height`, which a parallel view needs.

### Added — Floors and Roofs in `file_build`
- **`floor` and `roof` parts (`plan_parts.py`, `src/su_mcp_bridge/core/roof_surfaces.py`):** floors with holes, by points or by the name of the wall around them. Roofs: flat with parapet, shed, gable and hip, also on L, T and U outlines, with overhang and roof windows, and `free` for any roof made of flat surfaces.
- **`up_to` on a wall:** the wall ends at the underside of a roof of any form, which gives gable walls.

### Added — Walls with Doors and Windows in `file_build`
- **`parts` (`src/su_mcp_bridge/core/plan_parts.py`):** a wall by its path, thickness and height, with `openings` of kind `door`, `window` or `opening`. The result is one closed solid with mitred corners, plus doors and windows with frame, leaf or glass and handle. Works in the plan and inside a definition.
- Inside walls stop at the face of the wall they run into. Walls, doors and windows get their own tags, equal doors and windows share one component, and each carries its sizes in a `saie_part` attribute dictionary.
- Openings take any outline (round, arched) and any component of the plan, not only the built-in doors and windows.
- Openings that do not fit are refused with the values that would. The reply lists default sizes and shortened walls in `notes`.

### Added — Rounded Walls and Corner Openings in `file_build`
- **`corner_radius` on a wall:** rounds every corner of the path, or each one by its own radius. The wall stays one closed solid with smooth curves.
- **Openings around corners:** a plain opening from one point `at` the wall `to` another, past any number of sharp or rounded corners.
- **`window` and `door` parts without a wall**, between two points, for shop fronts, glass corners and screens.
- **`setback`** on a door or window places its frame at a depth of your choice behind the front of the wall, and **`frame_width`** sets how wide the frame is (50 mm before).

### Fixed — A Lining Along Another Wall
- An open wall that runs along the face of another wall is no longer shortened to nothing where it only touches that face.

### Added — Beams, Columns and Studs by Section Name in `file_build`
- **`member` shape (`src/su_mcp_bridge/core/sections.py`, `plan_shapes.py`):** `{"type": "member", "section": "IPE 200", "start": [...], "end": [...]}` builds a closed solid with the real profile, with `align`, `roll_deg` and `up`. Knows IPE, HEA/HEB/HEM, UPE, UPN, angles, SHS/RHS/CHS, HSS, common W shapes, SSMA studs and tracks, lipped channels and US lumber. An unknown name fails before writing and lists the nearest sizes.
- A definition that is exactly one `member` carries its section, length and mass in a `saie_member` attribute dictionary. Every table row is tested against its published mass per metre.
- `saie file build` prints every problem in an invalid plan, not only the first one.

### Added — Ready-Made Shapes, Instance Arrays & Textured Materials in `file_build` (`d/plan-shapes`)
- **Parametric `shapes` in `file_build` (`src/su_mcp_bridge/core/plan_shapes.py`):** Added closed, outward-wound solid shape primitives usable in both `definitions` and the root plan `shapes` list:
  - `box` (`origin`/`size`/`centered` or `min`/`max`), `extrude` (2D `xy`/`xz`/`yz` or 3D coplanar outline + inner `holes`, along any orthogonal or oblique vector), `cylinder`, `cone` (pointed and truncated frustum), `sphere`, `revolve` (full 360° or capped partial outline rotated around an axis), and `sweep` (circular radius or 2D profile + optional holes swept along a twist-free Bishop-frame mitered 3D path, open or `closed=True`).
  - Rounded surfaces (`cylinder`, `cone`, `sphere`, `revolve`, `radius` `sweep`, and smooth extruded arcs) mark curved seams `soft_edges=True, smooth_edges=True` while keeping flat cap rims sharp; verified against analytical volume and surface-area formulas across plain, 3D-rotated, and negatively scaled (mirrored) placements and opened with SketchUp 2025's C library (`SketchUpAPI.dll`).
  - Rewrote the `single_room_house` brief (`evals/single_room_house/shapes_plan.json`, 4,925 bytes vs 40,925 bytes raw faces — 8.3× smaller) passing all 8/8 eval checks.
- **Instance `array` expansion:** Added `linear`, 2D/3D `grid`, and `radial` (full or partial arc, with `rotate=True/False`) arrays on instances generating numbered names (`Name_1`, `Grid_1_2`, etc.).
- **Textured materials & real-world mm UVs:** Extended `materials` with optional `"texture": {"path", "width_mm", "height_mm"}` (PNG/JPEG for `"vff"`, PNG/JPEG/TIFF for `"classic"`), embedding images cleanly and mapping metric `front_uv` coordinates across all shapes (both directly painted and instance-painted).
- **Pre-write geometry validation, display units & `--dry-run`:**
  - `validate_build_plan` now checks coplanarity, collinearity/degeneracy, outer-loop self-intersection, hole containment/boundary crossing, and hole-to-hole overlap BEFORE touching disk, reporting every bad face with its JSON path in the plan's declared units.
  - `file_build` propagates `plan["units"]` (`mm`, `m`, `in`) to the `.skp` model's display units for both `"vff"` and `"classic"` formats, adds `dry_run=True` (`saie file build --dry-run`), and prints `--overwrite` in CLI overwrite refusal errors.
- **Sticky-lock error guidance (`src/su_mcp_bridge/transport/ws_client.py`):** Added actionable recovery steps (re-open that model in SketchUp on the locked port, or restart the MCP server / create a new `SketchUpWSClient` to connect to another window) when the locked SketchUp port stops answering.
- **Docs & skills:** Updated `docs/FILE_BUILD_SCHEMA.md` (including coplanarity, CCW front-face winding, and `soft_edges` / `smooth_edges` / `auto_triangulate`), `docs/file_build_plan.schema.json`, `docs/MCP_TOOLS.md`, `docs/CLI_REFERENCE.md`, and `skills/sketchup-modelling/SKILL.md`.

### Fixed — GLB Files 1,000 Times Too Large
- `file_export` writes a GLB in metres by default, the unit of the glTF standard. It wrote millimetres, so Blender, game engines and web viewers showed a 34 m building as 34 km. `units="mm"` still gives the old file. An STL stays in millimetres. The reply names the unit.

### Fixed — Live Bridge WebSocket Ping/Pong, Stale Port Fallback & `component.place` Rotation; Big-Model MCP Defaults
- **WebSocket Ping/Pong handling (`ruby_plugin/su_mcp_bridge/transport.rb`):** Answered RFC 6455 Ping frames (opcode `9`) with Pong frames (opcode `10`) echoing the payload, ignored Pong frames (`10`) cleanly instead of passing control frames to the JSON-RPC dispatcher, drained control frames in `poll` without delaying queued requests, and added clean `close` / optional `write_port_file: false` support.
- **Bridge client resilience (`src/su_mcp_bridge/transport/ws_client.py`):**
  - Added parallel non-blocking TCP port probing (`_probe_tcp_ports`, ~0.3 s across all candidates) and `candidate_bridge_ports(...)`: fails fast in ~1.7 s on Windows when SketchUp is closed (down from ~7.6 s on `main`), falls back across `9876..9885` in ~0.35 s when a stale `~/.su_mcp_port` does not answer (prioritizing the file port when multiple instances listen), and locks onto the first successfully connected port so a later disconnect never jumps to another open SketchUp window.
  - Updated `_receive_matching(...)` disconnect errors to clear the dead socket and explicitly warn the caller that the in-flight command was already sent and may or may not have executed in SketchUp.
- **Component rotation placement fix (`ruby_plugin/su_mcp_bridge/ops/component.rb`):** Fixed `ops.component.place` rotating around `position` after translating to `position` (which shifted rotated parts to `2*P - R(P)` instead of `P`); now rotates and scales around local origin `(0, 0, 0)` before translating to `position`.
- **Live build show recipe (`skills/sketchup-modelling/SKILL.md`):** Documented building modular `.skp` part files offline with `file_build` and placing them via `batch_operations` (`view.set_camera` + `ops.component.place` + `ops.layer.assign`), including the definition-count note when shared profiles appear across multiple part files.
- **Bounded MCP defaults for large models (`file_tree`, `file_quantities`):**
  - Defaulted MCP `file_tree` to `limit=100` (with `include_matrices=False`) and MCP `file_quantities` to `limit=100`, placing `summary`/`totals` and `page` metadata (`has_more`, `next_offset`, `hint`) first in the response so multi-thousand-part models return concise, bounded replies instead of multi-megabyte JSON dumps.
- **`file_view` large-model ceiling & header safety (`src/su_mcp_bridge/core/file_view.py`):**
  - Raised default `max_triangles` from `250,000` to `1,000,000`, and updated over-limit errors to report the exact `total_triangles` and `suggested_max_triangles` needed to render the view.
  - Shortened HUD hidden-tag lists to `"Hidden: N tags"` when more than 2 tags are hidden, and added pixel-width truncation so left header text can never collide with `"Model size: ..."`.
- **`file_build` `plan_path` & post-build geometry warnings (`src/su_mcp_bridge/core/file_mode.py`, `server.py`):**
  - Added `plan_path` parameter to `file_build` so MCP clients can build directly from a JSON file on disk without passing multi-megabyte plans through tool arguments.
  - Added advisory `geometry_check` and `warnings` in `file_build`'s reply reporting non-closed definitions, doubled faces, and duplicate coincident instances by name (without refusing the build).

### Added — Offline `.skp` Software Renderer (`file_view`, `saie file view`)
- **New `src/su_mcp_bridge/core/file_view.py` module, MCP tool `file_view` (93 MCP tools total / 23 offline), and CLI `saie file view <path>`:**
  - Renders PNG images directly from `openskp.SkpFile.parse()` using only existing dependencies (`openskp`, `numpy`, `Pillow`, `mapbox_earcut`) — no SketchUp, no GPU, and immune to openskp #903 (`build_scene()` shifting nested parts under far-away components).
  - Supports `top`/`plan`, `bottom`, `front`, `back`, `left`, `right`, isometric views from all 8 corners (`iso`/`iso_se`, `iso_sw`, `iso_ne`, `iso_nw`, `iso_*_bottom`), saved SketchUp scenes (`scene`, rendering perspective scenes in real perspective with near-plane clipping and vertical FOV, and parallel scenes in parallel projection, while applying `hidden_layers`/`hidden_entity_ids`), custom cameras (`eye_mm`, `target_mm`, `up`, `fov`, `ortho_height_mm`), context-preserving zoom (`focus` by part name or 3D box), explicit tag exclusion (`hide_tags` / `--hide-tag`), optional `target` and `tag` isolation, and `include_hidden` toggle.
  - Uses a per-pixel float32 depth buffer for opaque occlusion (`1/z` in perspective for perspective-exact depth), deterministic coplanar front-over-back tie-breaking, correct front/back material colours (including mirrored components with `det(M) < 0` and safe handling of materials with `id=None`), exact per-pixel depth-sorted (A-buffer) transparency eliminating diagonal split-face seams, simple two-light architectural shading, and scale-aware depth-tested hard model edges (preventing bleed-through on thin parts while keeping sloped edges whole, and lightening edges on very narrow/small parts).
  - Resolves tagged faces and edges via `layer_name` (safe across both `openskp 1.8.0` and `1.9.0`), validates `out_path` to refuse overwriting the input `.skp` or non-`.png` destinations, validates `tag`/`hide_tags` against real model tags, and returns closest-name suggestions for unknown `target`/`focus`.
  - Supports exact Sutherland-Hodgman section-plane clipping (`cut_z_mm` or general `cut_plane`, normalizing the plane normal to length 1) with cut-section edges drawn cleanly.
  - Draws `Model size` (or `Target size` / `Tag size`) in mm, bottom scale bar (parallel views), and XYZ axis triad on the PNG, and returns the exact same dimensions in the text reply alongside the inline PNG image in MCP (like `view_snapshot`).
  - Enforces an explicit `max_triangles` limit (default `250,000`) refusing oversized files cleanly.
- **Updated `sketchup-modelling`, `project-intake`, `AGENTS.md`, and `mcp.instructions`** to add the full offline file-mode build → look → fix → look again loop using `file_view` (including saved scenes, free camera/focus, and `hide_tags`).
- **Proof test suite (`tests/unit/test_file_view.py`)**: verifies exact corner pixel positions across cardinal and iso views, depth-buffer occlusion (including interlocking boxes), front/back colours, per-pixel sorted transparency (including transparent boxes with zero false dark triangles), mirrored components (`det < 0`), real perspective scenes & custom camera (`eye_mm`/`target_mm`/`fov`/`ortho_height_mm`/`focus`), saved scenes (`hidden_layers`, scenes without cameras, missing-scene error), `hide_tags` & `tag` validation with real tag lists, closest-name suggestions for wrong `target`, `out_path` safety (refusing `.skp` / input overwrite while allowing `.png` overwrite), tagged faces & tagged edges (hidden and visible) and materials with `id=None`, thin-part edge bleed prevention & sloped-face edge continuity, section-cut opening visibility, hidden entity/tag filtering, far-away nested component regression (`openskp #903`), triangle-limit refusal, MCP stdio inline PNG + text return, and `saie file view` CLI.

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

### Fixed — Scales and Sheet Numbers in `drawing_read`
- A scale printed beside the number of its drawing was read as one number: `1:1001` for drawing 1 at 1:100. Now `1:100`, and `1:10G` is `1:10`.
- Sheet numbers with a dot (`A.104`) are recognised. A sheet number without a label is found by its place, the same on every sheet, or by its size.
- Large CAD sheets came back empty without a word, because of a work limit in pypdf. They are read now, and a page that still cannot be read is named under `warnings`.
- The revision is no longer taken from the next line (`REVISION` above `DWG #` gave the revision "DWG").

### Added — Text Positions in `drawing_read`
- `include_text_positions=True` returns every text of a PDF page with its position, letter height and angle, in the same millimetres as the vector lines.

### Added — Look at Drawings and Compare a Model with Them (`drawing_view`, `drawing_compare`)
- `drawing_view` shows any part of a PDF page or a scan with a measured grid, and finds exact line positions. SAIE could not read scanned sheets before.
- `drawing_compare` lays a model over a plan, section or elevation and measures how far each edge is from a drawn line. A control in wrong places shows how much would match by chance.
- New dependency `pypdfium2`, to draw PDF pages.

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
  - `core/library.py` scans every `.skp` under an explicit user-supplied folder via OpenSKP (works without SketchUp; never indexes any default folder) and records name, file path, world bounds in mm, face/edge/instance counts, definitions, tags, materials, origin position relative to bounds (`bottom_center`, `bottom_min_corner`, etc.), and a small resized PNG thumbnail (`<= 128 px`) when a non-placeholder VFF preview image (`meta/preview_thumbnail.png` / `meta/model_thumbnail.png`) is present.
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

### Added — File Mode (Offline `.skp` via OpenSKP, works without SketchUp)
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
