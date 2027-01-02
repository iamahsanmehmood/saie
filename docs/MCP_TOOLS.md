# MCP Tools Reference

Complete reference for all **100** MCP tools registered by `src/su_mcp_bridge/mcp_server/server.py` (served by `saie-mcp` / `python -m saie`).

All bridge-backed tools require a running SketchUp 2025 instance with the Ruby plugin loaded, except:

- `file_info`, `file_tree`, `file_inspect`, `file_quantities`, `file_export`, `file_provenance`, `file_compare`, `file_edit`, `file_scrub`, `file_build`, `file_import_mesh`, `file_check`, `file_walk`, `frame_check`, `drawing_read`, `drawing_view`, `drawing_compare`, `library_index`, `library_search`, `asset_search`, `asset_fetch`, `standards_lookup`, `check_rules_list`, `check_stud_spacing`, `check_opening_clearances`, `check_framing_members`, `check_concrete_elements`, `check_masonry_elements` (offline `.skp` file mode, PDF/DXF drawing reader, local component library, CC0 public asset, jurisdiction standards lookup, and sourced construction rule check tools — work without SketchUp running and without touching the WebSocket bridge)
- `parse_dxf_plan` (parses local `.dxf` files via `ezdxf`)
- `create_project`, `list_all_projects`, `set_active_project` (local project directories)
- `execute_ruby` when disabled by default (immediately returns an opt-in error without connecting to SketchUp)

All linear dimensions are in **millimeters**.

## The Short List

By default an AI sees 20 tools instead of 100, which takes about 8,000 tokens instead of 19,000. Nothing is missing: six of them are groups that run the others.

| Listed | For |
|---|---|
| `file_build`, `file_view`, `file_info`, `file_tree`, `file_inspect`, `file_quantities`, `file_compare`, `file_export` | `.skp` files on disk |
| `drawing_read`, `drawing_view`, `standards_lookup` | Drawings and building standards |
| `asset_fetch`, `execute_ruby`, `view_snapshot` | Download an asset, run Ruby, look at the open model |
| `sketchup_query` (17) | `scene_summary`, `deep_scan`, `inspect_entity`, `model_info`, `find_entities_by_attribute`, `get_entity_attribute`, `list_entity_dictionaries`, `get_selection`, `get_camera`, `verify_model`, `verify_saved`, `detect_clashes`, `generate_report`, `export_model_json`, `live_view_status`, `ping`, `hello` |
| `sketchup_view` (19) | `capture_view`, `capture_canonical`, `capture_view_to_dir`, `capture_hq_render`, `generate_walkthrough`, `set_camera`, `orbit_view`, `pan_view`, `zoom_view`, `zoom_extents`, `zoom_selection`, `select_entity`, `deselect_entity`, `clear_selection`, `isolate_entity`, `show_all`, `start_live_view`, `stop_live_view`, `configure_live_view` |
| `sketchup_edit` (29) | `build_live`, `create_wall`, `modify_wall`, `delete_wall`, `cut_openings`, `cut_opening`, `modify_opening`, `delete_opening`, `create_slab`, `create_roof`, `delete_roof`, `place_component`, `delete_component`, `create_primitive`, `create_dimension`, `delete_entity`, `upsert_material`, `assign_material`, `upsert_layer`, `assign_layer`, `set_entity_attribute`, `set_entity_attributes_bulk`, `batch_operations`, `undo`, `clear_model`, `new_file`, `open_file`, `save_file`, `save_as` |
| `check` (10) | `file_check`, `file_walk`, `frame_check`, `drawing_compare`, `check_rules_list`, `check_stud_spacing`, `check_opening_clearances`, `check_framing_members`, `check_concrete_elements`, `check_masonry_elements` |
| `library` (4) | `library_index`, `library_search`, `asset_search`, `file_import_mesh` |
| `file_more` (7) | `file_edit`, `file_provenance`, `file_scrub`, `parse_dxf_plan`, `create_project`, `list_all_projects`, `set_active_project` |

A group takes the name of an `action` and its values in `args`:

```json
{ "action": "create_wall", "args": { "ai_id": "W1", "centerline": [[0, 0], [5000, 0]] } }
```

Wrong values are answered with what is wrong and the full description of the action. `{"action": "help", "args": {"action": "create_wall"}}` gives that description directly.

`[mcp] tools = "all"` in `saie.toml`, `SAIE_MCP_TOOLS=all` or `saie-mcp --tools all` lists all 100 tools instead of the groups. Each of the 100 also answers to its own name when it is not listed.

If your AI app asks before it uses a tool, it asks once for each group. `sketchup_query` changes nothing in the model; `sketchup_edit` can change, overwrite and delete.

---

## System & Scene Queries (10)

### `ping()`
Test connectivity to the SketchUp bridge. Calls `ping`.

### `hello()`
Handshake with the bridge. Sends `client_version: "1.0.0"` and returns `protocol_version`, `plugin_version`, and the list of registered Ruby JSON-RPC capabilities.

### `scene_summary()`
Token-efficient (~200 token) model digest with bounds, entity counts, layer names, and material names. Calls `query.scene_summary`.

### `deep_scan(limit=None, offset=0, include_attrs=False, type_filter=None)`
Comprehensive recursive model introspection with optional pagination and inline attribute embedding. Calls `query.deep_scan`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `limit` | int \| None | `None` | Max entities per page (omit for all) |
| `offset` | int | `0` | Skip first N entities |
| `include_attrs` | bool | `False` | Embed non-internal attribute dicts under `"attrs"` |
| `type_filter` | str \| None | `None` | Filter by entity type (`"wall"`, `"slab"`, `"roof"`, etc.) |

### `model_info()`
Model metadata: `title`, `path`, `modified`, `description`, `geo_location`, `units`, `entity_count`, `component_definitions`, `materials_count`, `layers_count`. Calls `lifecycle.model_info`.

### `get_selection()`
Report currently selected entities (`persistent_id`, `ai_id`, `type`, `name`). Calls `selection.info`.

### `inspect_entity(ai_id)`
Get attributes and stored specs for a single entity by `ai_id`. Calls `query.entity`.

### `export_model_json()`
Export all tracked model entities as JSON. Calls `query.export_json`.

### `verify_model(expected_ids)`
Verify that all `expected_ids` (`list[str]`) exist in the model; reports `found`, `missing`, `orphans`, and `status`. Calls `query.verify`.

### `verify_saved(expected, tolerance_mm=1.0)`
Save a temporary `.skp` copy of the open SketchUp model through the live bridge (`lifecycle.save_copy`, backed by `model.save_copy` so the open document's path, title, and modified state remain untouched), parse the saved bytes offline via OpenSKP, and compare against what you expect to have built. Cleans up the temporary copy automatically. If an older Ruby plugin is installed without `lifecycle.save_copy`, returns a clear error instructing the user to update the plugin (never falls back to `lifecycle.save_as`).

| Param | Type | Default | Notes |
|---|---|---|---|
| `expected` | dict | *(required)* | Expected model properties: `definitions` (or `instance_counts_by_definition`: `{name: count}` or `[name, ...]`), `materials` (`[name, ...]` or `{name: [r,g,b] \| {"rgb": ..., "opacity": ...}}`), `tags` (`[name, ...]` or `{name: hidden_bool \| {"hidden": ..., "rgb": ...}}`), `bounds_mm` (`min`/`max`/`size` subset), `counts`, `face_area_by_material_m2`, `face_area_by_tag_m2`, `solid_count`, `total_solid_volume_m3`, plus optional `strict_definitions`, `strict_materials`, `strict_tags`, and tolerance overrides |
| `tolerance_mm` | float | `1.0` | Maximum allowed per-axis error in mm for `bounds_mm` checks |

Returns `status` (`"verified"` or `"mismatch"`), `passed`, `checks_run`, `checks_passed`, `checks_failed`, `checks`, `mismatches`, `warnings`, `actual_summary`, and `temp_copy_cleaned`.

---

## Walls & Openings (7)

### `create_wall(ai_id, centerline, thickness_mm=150, height_mm=2800, level="GF")`
Create (or upsert if `ai_id` exists) a wall from a two-point centerline `[[x1, y1], [x2, y2]]` in mm. Calls `ops.wall.create`.

### `modify_wall(ai_id, centerline, thickness_mm=150, height_mm=2800, level="GF")`
Modify an existing wall (erases and recreates). Caller must re-cut openings afterward. Calls `ops.wall.modify`.

### `delete_wall(ai_id)`
Delete a wall by `ai_id`. Calls `ops.wall.delete`.

### `cut_opening(ai_id, wall_id, offset_mm, width_mm, height_mm, sill_mm=0, generate_frame=None)`
Cut a door or window opening in a wall via boolean subtraction (`sill_mm=0` for doors, e.g. `900` for windows). Optional `generate_frame` (`"door"` or `"window"`) builds an aligned frame inside the wall's local coordinate transform. Calls `ops.opening.cut`. For multiple openings on the same wall, prefer `cut_openings` (see [docs/LIMITATIONS.md](LIMITATIONS.md)).

### `cut_openings(wall_id, openings, tags=None)`
Cut multiple door/window openings on one wall in a **single** boolean subtract via `ops.opening.batch_cut`, avoiding the progressive geometry corruption caused by sequential single-opening cuts on the same wall. Each entry in `openings` is a dict with `offset_mm`, `width_mm`, `height_mm`, optional `sill_mm` (default `0`), optional `ai_id`, and optional `generate_frame` (`"door"` or `"window"`). Optional `tags` applies tags to the resulting wall group.

### `modify_opening(ai_id, wall_id="", offset_mm=0, width_mm=0, height_mm=0, sill_mm=0)`
Modify an existing opening by rebuilding its host wall and re-cutting openings. Non-zero values are forwarded. Calls `ops.opening.modify`.

### `delete_opening(ai_id, wall_id="")`
Delete an opening and rebuild the host wall without it. Calls `ops.opening.delete`.

---

## Slabs, Roofs, Primitives, Components & Dimensions (8)

### `create_slab(ai_id, polygon, thickness_mm=150, top_or_bottom="bottom", base_z_mm=0)`
Create a floor or ceiling slab from a polygon `[[x, y], ...]` (at least 3 points, mm). Calls `ops.slab.create`.

### `create_roof(ai_id, footprint, kind="gable", pitch_deg=30, ridge_height_mm=0, eave_overhang_mm=0, base_z_mm=0)`
Create a roof from a footprint polygon `[[x, y], ...]` (mm). `kind`: `"flat"`, `"shed"`, `"gable"`, or `"hip"`. Calls `ops.roof.create`.

### `delete_roof(ai_id)`
Delete a roof by `ai_id`. Calls `ops.roof.delete`.

### `place_component(ai_id, position_mm, recipe="", definition_path="", rotation_deg=0, width_mm=900, height_mm=2100, thickness_mm=40, attached_to="")`
Place a component instance at `[x, y, z]` mm from either a built-in `recipe` (`"door"` or `"window"`) or an external `.skp` `definition_path`. Calls `ops.component.place`.

### `delete_component(ai_id)`
Delete a component instance by `ai_id`. Calls `ops.component.delete`.

### `build_live(name, plan=None, plan_path=None, position_mm=None, rotation_deg=None, replace_changed=False)`
Build a [`file_build` plan](FILE_BUILD_SCHEMA.md) straight into the open model: walls, stairs, railings, any roof, shapes and anything else a plan can hold. Calls `ops.live_build.put`.

- The result is **one component** called `name`, with its parts, names, tags and materials. Open it with a double click to edit it. It is **one undo step**.
- **The same `name` again replaces it**, where it is now, also when it was moved, turned, tagged or copied. Parts and materials that only the old version used go away with it. `position_mm` and `rotation_deg` put it somewhere else.
- **Changed by hand in between?** Then nothing happens, and the reply has `changed_by_hand`. Ask the user before you pass `replace_changed=True`. A new colour given to a material in SketchUp is not noticed.
- Nothing happens either when the component is locked, when a group is open for editing, or when something else has that name.
- `renamed_materials`: the model already had a different material with that name, so SketchUp added a number.
- The reply also has the `warnings`, `notes`, `geometry_check` and `weight` of `file_build`. Scenes of a plan work only in a file.

### `create_primitive(ai_id, kind, dimensions, position_mm=None, rotation_deg=None)`
Create a primitive shape (`kind`: `"box"`, `"sphere"`, `"cylinder"`, `"cone"`, or `"pyramid"` — the Ruby handler also accepts `"text"`). `dimensions` is a dict (e.g. `{"width_mm": 1000, "depth_mm": 500, "height_mm": 800}`). `position_mm` is `[x, y, z]` mm; `rotation_deg` is `[rx, ry, rz]` degrees. Calls `ops.primitive.create`.

### `create_dimension(ai_id, start_pt, end_pt, offset_vector=None)`
Add a linear dimension between `start_pt` and `end_pt` (`[x, y, z]` in mm); `offset_vector` (default `[0, 0, 250]`) is how far the line stands off. Calls `ops.dimension.create`.

### `delete_entity(ai_id)`
Delete any AI-tracked entity by `ai_id`. Calls `ops.delete`.

---

## Materials & Layers (4)

### `upsert_material(id, color_hex, alpha=1.0)`
Create or update a material (`color_hex` is `"RRGGBB"` without `#`, `alpha` in `0.0..1.0`). Calls `ops.material.upsert`.

### `assign_material(material_id, target_ids)`
Assign a material to a list of entity `ai_id`s (`target_ids: list[str]`). Calls `ops.material.assign`.

### `upsert_layer(id, color=None, visible=True)`
Create or update a SketchUp tag/layer (`color`: optional `[r, g, b]` 0–255). Calls `ops.layer.upsert`.

### `assign_layer(layer_id, target_ids)`
Assign a list of entity `ai_id`s to a layer. Calls `ops.layer.assign`.

---

## BIM Attribute Database (5)

### `get_entity_attribute(ai_id, dict_name, key=None)`
Read one `key` or the entire attribute dictionary `dict_name` (e.g. `"bim"`) from an entity. Calls `query.attr.get`.

### `list_entity_dictionaries(ai_id)`
List all attribute dictionary names on an entity. Calls `query.attr.list`.

### `find_entities_by_attribute(dict_name, key, value=None, entity_type=None, limit=None, depth=None)`
Scan model entities for attribute matches with optional `value`, `entity_type`, early-exit `limit`, and recursion `depth`. Calls `query.attr.find`.

### `set_entity_attribute(ai_id, dict_name, key, value)`
Write a scalar (`str | float | bool`) attribute key to an entity. Calls `ops.attr.set`.

### `set_entity_attributes_bulk(operations)`
Atomically write multiple `{ai_id, dict_name, key, value}` entries in one undo step. Calls `ops.attr.set_bulk`.

---

## View Control, Selection & Isolation (12)

### `orbit_view(horizontal=0.0, vertical=0.0)`
Orbit the camera around its current target (degrees). Calls `view.orbit`.

### `zoom_view(factor=1.0)`
Zoom the camera (`< 1.0` zooms in, `> 1.0` zooms out). Calls `view.zoom`.

### `zoom_extents()`
Zoom to fit all visible entities. Calls `view.zoom_extents`.

### `zoom_selection()`
Zoom to fit the current selection. Calls `view.zoom_selection`.

### `pan_view(dx=0.0, dy=0.0, dz=0.0)`
Pan camera eye and target by `(dx, dy, dz)` in mm. Calls `view.pan`.

### `set_camera(eye=None, target=None, up=None, perspective=None, fov=None)`
Set camera vectors/projection directly (`eye` and `target` in mm); omitted fields keep current values, but a new `eye` or `target` without `up` gives a level view (north at the top when it looks straight down). Calls `view.set_camera`.

### `get_camera()`
Read current camera `eye`, `target`, `up`, `perspective`, and `fov` (points in mm). Calls `view.get_camera`.

### `select_entity(ai_id=None, ai_ids=None, persistent_id=None, persistent_ids=None, name=None, mode="add")`
Select entities (`mode`: `"add"`, `"replace"`, or `"toggle"`). Calls `selection.select`.

### `deselect_entity(ai_id=None, ai_ids=None, persistent_id=None, persistent_ids=None)`
Remove specified entities from the current selection. Calls `selection.deselect`.

### `clear_selection()`
Deselect all entities. Calls `selection.clear`.

### `isolate_entity(ai_id=None, ai_ids=None, persistent_id=None, persistent_ids=None)`
Hide all top-level entities except the specified targets (or current selection if omitted). Calls `view.isolate`.

### `show_all()`
Unhide all hidden top-level entities. Calls `view.unisolate`.

---

## Captures & Live View (9)

### `capture_view(preset="iso", resolution="med", style="default", entity_id=None, ai_id=None, name=None, isolate=False)`
Capture a view to disk, optionally targeting and isolating a specific entity. Calls `view.capture`.

- `preset`: `"plan"`, `"iso"`, `"elev_n"`, `"elev_s"`, `"elev_e"`, `"elev_w"`
- `resolution`: `"low"` (512×384), `"med"` (1024×768), `"high"` (1920×1440), `"ultra"` (3840×2880)
- `style`: `"default"`, `"hidden_line"`, `"wireframe"`, `"shaded"`, `"shaded_tex"`, `"monochrome"`, `"xray"`

### `capture_view_to_dir(preset="iso", resolution="med", save_dir="")`
Capture a view to `save_dir` (defaults to the active project's `captures/` folder if set). Calls `view.capture`.

### `capture_canonical(resolution="med", save_dir="")`
Capture all 6 canonical presets (`plan`, `iso`, `elev_n`, `elev_e`, `elev_s`, `elev_w`) in one call. Calls `view.capture_canonical`.

### `capture_hq_render(preset="iso", resolution="ultra", save_dir="")`
Capture a high-resolution render (default `"ultra"`, 3840×2880), routing to the active project's `assets/` folder when `save_dir` is omitted. Calls `view.capture`.

### `view_snapshot(width=800, height=600, quality=70, source="window")`
Return an inline JPEG image (`MCPImage`) directly to the MCP client. `source="window"` captures SketchUp's window framebuffer on Windows (automatically falls back to `"view"` on macOS); `source="view"` uses `view.write_image` at `width`×`height`. Calls `view.snapshot`.

### `start_live_view(fps=5)`
Start the local HTTP MJPEG server (clamped to 1–30 fps) and return its URL (`http://localhost:9877/`). Calls `view.stream.start`.

### `stop_live_view()`
Stop the HTTP MJPEG server and disconnect browser clients. Calls `view.stream.stop`.

### `live_view_status()`
Report live-view server status (running state, port, URL, client count, last frame age). Calls `view.stream.status`.

### `configure_live_view(width=None, height=None, quality=None, cache_ms=None)`
Update default capture dimensions, JPEG quality, and frame cache window (`cache_ms`). Calls `view.stream.configure`.

---

## Reports, Clash Detection & DXF Parsing (3)

### `generate_report(format="md")`
Run `query.deep_scan` and write a Markdown (`"md"`), CSV (`"csv"`), or JSON (`"json"`) report file.

### `detect_clashes(tolerance_mm=5.0, ignore_tags=None, max_results=50)`
The same check as [`file_check`](#file_checkpath-tolerance_mm50-ignore_tagsnone-max_results50) for the model that is open in SketchUp, with the same result: overlapping, floating and hovering objects. It saves a temporary copy (`lifecycle.save_copy`), checks it and deletes it; the open model is not changed. Every visible object counts, also those drawn by hand. The reply has no `path`.

### `parse_dxf_plan(filepath, layer_name="", default_thickness_mm=200.0, default_height_mm=2500.0, scale_factor=1.0)`
Parse a local 2D `.dxf` file using `ezdxf` and return wall creation dicts (`LINE`, `LWPOLYLINE`, `POLYLINE`). Does not require SketchUp.

---

## Lifecycle & Project Management (9)

### `new_file(discard_changes=False)`
Create a new empty SketchUp model. When the open model has changes that are not saved, nothing happens and the reply says so; `discard_changes` gives them up. Its file is never written. Calls `lifecycle.new`.

### `open_file(path, discard_changes=False)`
Open an existing `.skp` file in SketchUp. Unsaved changes are treated as in `new_file`. When the file is open already, the reply is `already_open` with `unsaved_changes`, and the file is not read again. Calls `lifecycle.open`.

### `save_file(path="")`
Save the active model (auto-routes to active project's `model/` folder when `path` is empty). Calls `lifecycle.save`.

### `save_as(path)`
Save the active model to a new `.skp` path. Calls `lifecycle.save_as`.

### `clear_model()`
Delete all entities from the active model and reset the `ai_id` cache. Calls `ops.clear_model`. One undo step; the file on disk is not touched.

### `undo()`
Undo the last operation in SketchUp (`Sketchup.undo`) via the declarative `ops.undo` handler (never routes through raw Ruby / `eval`).

### `create_project(name, base_dir="")`
Create a local project folder under `base_dir` (default `~/Documents/SU_MCP_Projects`) and set it active. Does not require SketchUp.

### `list_all_projects(base_dir="")`
List existing project folders under `base_dir` (default `~/Documents/SU_MCP_Projects`). Does not require SketchUp.

### `set_active_project(name, base_dir="")`
Fuzzy-match and activate an existing project folder. Does not require SketchUp.

---

## Animation (1)

### `generate_walkthrough(preset="orbit", frames=120, fps=30, resolution="med", save_dir="")`
Render a multi-frame camera walkthrough (`preset`: `"orbit"`, `"flythrough"`, or `"cinematic"`; `resolution`: `"low"` 640×480, `"med"` 1280×720, `"high"` 1920×1080) and stitch to MP4 if FFmpeg is found. Calls `view.walkthrough`.

---

## Batch & Advanced (2)

### `batch_operations(ops)`
Execute a list of `{"method": "...", "params": {...}}` operations atomically in a single SketchUp undo step, with adaptive timeout scaling (`15s + 0.8s/op`, capped at 300s). Calls `ops.batch`.

### `execute_ruby(code)`
Execute arbitrary Ruby code inside SketchUp (`ops.execute_ruby`).

> **Disabled by default (opt-in).** By default `[experimental].enable_raw_ruby_exec = false`, and calling `execute_ruby` immediately returns an error without contacting SketchUp. To opt in, set `enable_raw_ruby_exec = true` under `[experimental]` in `saie.toml` or set `SAIE_EXPERIMENTAL_ENABLE_RAW_RUBY_EXEC=true`.

---

## File mode (works without SketchUp) (11)

These tools operate directly on `.skp` files (or GLB/OBJ meshes) on disk using OpenSKP's public API (`openskp>=1.10.0`). The MCP server starts and runs all eleven tools with no SketchUp instance running and without connecting to the WebSocket bridge. Every tool returns a structured `{"error": "..."}` JSON object for missing files, unsupported extensions, directories, empty files, damaged/truncated files, or invalid plans.

### `file_info(path)`
Return file metadata and model summary: container format (`vff` or `classic`), SketchUp version, units (`"unknown"` on pre-2021 classic files where `SkpModel.units` is unset; SketchUp's internal geometry unit is always `"inches"`), file GUID, counts (`definitions`, `component_definitions`, `group_definitions`, `image_definitions`, `instances`, `component_instances`, `groups`, `root_instances`, `faces`, `edges`, `root_faces`, `root_edges`, `materials`, `tags`, `scenes`), world bounding box (`bounds_mm` and `bounds_in`), tag/material/scene name lists, and model-level `attribute_dictionaries`.

`weight` says how much SketchUp has to draw, which the size of the file does not show, because a component is stored once and drawn as often as it is used: `triangles_with_copies`, `triangles_stored`, `heavy` (from 500,000), and `heaviest`, the five definitions with the largest share (`triangles_each`, `copies`, `triangles`, `share_percent`). Hidden objects count too. A heavy model is also named in `warnings`. This is advice: no model is refused or simplified.

### `file_tree(path, limit=100, offset=0, type_filter=None, max_depth=None, include_attrs=False, include_matrices=False)`
Return the paged hierarchy of placed groups and component instances with `summary` and `page` (`offset`, `limit`, `returned`, `total`, `has_more`, `next_offset`, `hint`) returned **first**, followed by `nodes` (default 100 nodes per page; pass `limit=0` for all). Each node includes `path`, `parent_path`, `depth`, `name`, `definition_name`, `kind` (`"group"` or `"component"`), `tag`, `material`, `hidden`, `transform` (`position_mm`, plus `world_matrix_mm`/`local_matrix_mm` when `include_matrices=True`), `counts`, `bounds_mm`, and `is_solid`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to a `.skp` file on disk |
| `limit` | int \| None | `100` | Max nodes per page (`0` for all) |
| `offset` | int | `0` | Skip first N nodes |
| `type_filter` | str \| None | `None` | Filter by `"group"` or `"component"` |
| `max_depth` | int \| None | `None` | Maximum nesting depth (`0` = root-level instances only) |
| `include_attrs` | bool | `False` | Embed instance and definition attribute dictionaries under `"attrs"` |
| `include_matrices` | bool | `False` | Include 4×4 `world_matrix_mm` and `local_matrix_mm` on every node |

### `file_inspect(path, target, kind="auto")`
Inspect one definition, placed instance, or the model root (`"root"`) in full detail: every face with area (`area_m2`, `area_mm2`, `area_in2`, accounting for holes), front/back materials, tag, normal, and attribute dictionaries; every edge with length (`length_m`, `length_mm`, `length_in`), endpoints, tag, and soft/smooth/hidden flags; materials used; bounds; solid status and volume; attribute dictionaries; and direct child instances. Placed instances are measured in world space (including scaling/rotation); definitions are measured in local space.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to a `.skp` file on disk |
| `target` | str | *(required)* | Instance path (e.g. `"WallAssembly / BrickPanel"`), instance name or GUID, definition name or GUID, or `"root"` |
| `kind` | str | `"auto"` | Lookup scope: `"auto"`, `"instance"`, or `"definition"` |

### `file_quantities(path, include_hidden=True, limit=100, offset=0)`
Compute builder takeoff totals over all placed geometry in world space: always returns full-model `totals` and `page` metadata **first**, followed by paged rows (default 100; pass `limit=0` for all) for `solid_volumes` and `instance_counts_by_definition`, plus `face_area_by_material`, `face_area_by_tag`, and `edge_length_by_tag`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to a `.skp` file on disk |
| `include_hidden` | bool | `True` | Include hidden instances, faces, edges, and hidden tags; set `False` to exclude them |
| `limit` | int \| None | `100` | Max rows per paged table (`0` for all rows) |
| `offset` | int | `0` | Starting row offset for paged tables |

### `file_export(path, format, out_path="", output_path="", output_dir="", units="", textures=False, instanced=False, binary_stl=True, binary_ply=False, latitude=None, longitude=None, heading=0.0, allow_large=False)`
Export a `.skp` file through OpenSKP's public exporters without SketchUp. Supports all 9 formats released in `openskp>=1.10.0`: `"glb"`, `"obj"`, `"stl"`, `"ply"`, `"ifc"`, `"dae"`, `"kmz"`, `"json"`, and `"dxf"`. Strictly refuses to overwrite the input `.skp` file and rejects unknown formats with the list of supported formats (`supported_formats`). By default writes to `<active-project>/exports/<stem>.<format>` (or `<source-dir>/exports/<stem>.<format>` when no project is active). Returns `status`, `output_path`, `units`, `up_axis`, `size_bytes`, and any `sidecar_files` (such as `.mtl` or `_metadata.json`).

| Format | Units | Up |
|---|---|---|
| `glb` | `m` (default), `mm` | Y, as glTF defines it |
| `obj` | m | Y |
| `stl`, `dxf` | `mm` (default), `m`, `in` | Z |
| `ply` | `m` (default), `mm`, `in` | Z |
| `ifc` | mm | Z |
| `dae`, `kmz` | m | Z |

**Large files.** A `.skp` stores a component once, but OBJ, STL, PLY, IFC, DAE, KMZ and a plain GLB write out every copy. When such a file would be over 100 MB (estimated from the triangles, without textures), nothing is written: the reply has an `error` with the `estimated_size_mb` and smaller `suggestions`. Pass `allow_large=True` to write it anyway.

**DXF.** Every group and component is a block, stored once and inserted as often as it is used, with its own blocks inside. A tag is a layer (a hidden tag is frozen), untagged parts are on layer 0, and colours are the colours of the materials. Faces are polyface meshes; loose edges and textures are not written.

A DXF states its units in the header (`$INSUNITS`). STL, PLY and OBJ cannot, so pass `units` and `up_axis` on with the file.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Source `.skp` file path |
| `format` | str | *(required)* | One of `"glb"`, `"obj"`, `"stl"`, `"ply"`, `"ifc"`, `"dae"`, `"kmz"`, `"json"`, `"dxf"` |
| `out_path` | str | `""` | Explicit output file path (relative paths resolve under `exports/`; must differ from `path`) |
| `output_path` | str | `""` | Alias for `out_path` (backward compatibility) |
| `output_dir` | str | `""` | Explicit output directory (uses `<stem>.<format>`) |
| `units` | str | `""` | Units of a GLB, STL, PLY or DXF, see the table above. For the other formats they are fixed |
| `textures` | bool | `False` | Embed textures in GLB export |
| `instanced` | bool | `False` | Preserve component instancing in GLB export |
| `binary_stl` | bool | `True` | Binary STL (`True`) or ASCII STL (`False`) |
| `binary_ply` | bool | `False` | Binary PLY (`True`) or ASCII PLY (`False`) |
| `latitude` | float \| None | `None` | WGS84 latitude (degrees) for KMZ placement when the model is not geo-located |
| `longitude` | float \| None | `None` | WGS84 longitude (degrees) for KMZ placement |
| `heading` | float | `0.0` | Clockwise heading (degrees from true north) for KMZ placement |
| `allow_large` | bool | `False` | Write the file even when it will be over 100 MB |

### `file_provenance(path)`
Return OpenSKP's provenance report (`openskp.provenance_report(path).to_dict()`): file format, SketchUp save version, file GUID, stored provenance items with source record paths (timestamps, save clients, embedded file paths, geolocation, plugin dictionaries), and path-derived summary.

### `file_check(path, tolerance_mm=5.0, ignore_tags=None, max_results=50)`
Find two faults that are easy to miss in a picture. `clashes` lists objects that occupy the same space, deepest first, with `depth_mm`, `volume_l`, `bounds_mm` and both tags. It compares cross-sections of the real solids, not boxes, so a chair under a table is fine. Where the overlap is thinner than the tolerance, as with sheet steel, `depth_mm` is how far the part has to move to be clear, so a 1.4 mm truss that comes out through a roof is found; a thin part wholly inside another one (a frame drawn in a solid wall) and screws up to 15 mm wide are not reported. `floating` lists objects that touch nothing which leads to the rest of the model, with `gap_below_mm` and what is below (`null`: nothing). Objects at the lowest level of the main group are left out, because the ground is often not modelled. `clashes_by_tags` gives the counts per pair of tags.

`hovering` lists walls and chimneys that stand on nothing, with `gap_mm` and what is `above` that gap. A whole storey can hover while a stair or a pipe still joins it to the rest, so `floating` does not see it. Only tall, heavy objects (from 1 m and 0.3 m³) are looked at, because windows and cupboards hang in or on a wall on purpose; `carried_percent` is the share of the underside that does rest on something (up to 20 % is reported).

An object is a component up to 5 m wide with all its parts, or else a single body; parts of one object are not checked against each other. Bodies that are not closed solids are not checked for overlaps, hidden objects are not checked at all, and `notes` says how many there are of each. Not every hit is a mistake: a post cast into a slab overlaps on purpose.

`status` is one of:

- `ok`: everything was checked and nothing was found
- `issues_found`
- `issues_ignored`: the only findings are at objects with a tag from `ignore_tags`
- `partly_checked`: nothing was found, but some objects could not be checked (see `notes`)
- `nothing_checked`: there is no visible object in the file

`ai_ids` gives the `ai_id` of the objects in the reply that have one, by name.

With `ignore_tags` the reply has a part `ignored`: the `tags` with the number of objects of each, `objects`, the `findings` left out in total, and `clash_count`, `clashes_by_tags`, `floating_count` and `hovering_count` of these. `objects_checked` does not count the ignored objects. Whoever passes the result on should pass this on too.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `tolerance_mm` | float | `5.0` | Overlaps up to this depth and gaps up to this width are accepted |
| `ignore_tags` | list[str] \| None | `None` | Tags whose objects are not reported; they still support others. `ignored` in the reply says what that hides |
| `max_results` | int | `50` | Longest list returned; the counts are always complete |

### `frame_check(path, frame_path=None, frame_tags=None, wall_tags=None, ignore_tags=None, stud_gap_mm=1300.0, tolerance_mm=50.0, frame_offset_mm=None, max_results=50)`
Does the frame fit the building? Lays the timber or steel frame over the walls, floors and roof of the building, from one file with both or from two files, and lists:

- `walls_without_frame`: a wall, or a stretch of it, with no stud, post or rail in it or within 150 mm beside it. `frame` is `none` or `partly`; `length_mm` adds up the storeys of the wall
- `frame_outside`: parts `outside the walls`, `above the roof`, or upright `in a room, not in a wall`
- `openings_without_header`: windows and doors that no frame part spans, within 300 mm above their top
- `openings_with_frame_in_them`: a part that stands in an opening
- `covered_floor_openings`: sheets or joists over a hole in the floor, or in the way on a stair

**Geometry only.** It does not say whether a part is strong enough, and it uses no building code. The `check_*` tools compare sizes and distances with published tables.

`compared` says what was found in both, and `walls_found_by` how the walls were recognised: by `wall_tags`, by the word wall in a tag or name, or by their shape. `not_checked` counts what could not be judged: walls that are not closed solids, hidden objects, openings in walls that have no frame at all, a building without a roof. Windows that do not cut the wall, and openings up to the top of a wall, cannot be seen. `status` is `ok` only when nothing was found and nothing was left out, otherwise `issues_found`, `partly_checked` or `nothing_checked`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | `.skp` file of the building, with the frame in it or not |
| `frame_path` | str \| None | `None` | `.skp` file of the frame, when it has its own |
| `frame_tags` | list[str] \| None | `None` | Tags of the frame. Needed in one file when no tag says frame, stud, LGS, joist, rafter or truss |
| `wall_tags` | list[str] \| None | `None` | Tags of the walls |
| `ignore_tags` | list[str] \| None | `None` | Tags that are left out, such as walls of brick or concrete that need no frame |
| `stud_gap_mm` | float | `1300.0` | Widest distance between two studs that is not a fault. For a hall, the distance of its posts |
| `tolerance_mm` | float | `50.0` | How far a part may stick out of the building |
| `frame_offset_mm` | list[float] \| None | `None` | `[x, y, z]` to move the frame by, when the two files have different origins |
| `max_results` | int | `50` | Longest list returned; the counts are always complete |

### `file_walk(path, walks=None, headroom_mm=2000.0, step_mm=260.0, width_mm=500.0, ignore_tags=None, max_results=50)`
Can a person use the building? Closed solids that neither overlap nor float can still make a stair that arrives at a hole. `file_walk` finds every stair from its level faces (steps of 90 to 260 mm, each beside the one before; names and tags do not matter) and walks it from the floor below to the floor above. At the end of a stair any direction will do, straight on or with a turn.

Each stair has `from`, `to`, `rises`, `rise_mm` (smallest and largest), `going_mm`, `least_headroom` and `faults`. A fault has a `kind`, a `place` (`bottom`, `steps`, `top`), where it starts and ends, and the `object`:

- `no_floor`: nothing to stand on, with `drop_mm` down to the next floor (`null`: nothing below)
- `blocked`: a solid in the way, with its height above the floor (`rise_mm`)
- `low`: less than `headroom_mm` free
- `uneven`: the steps of a flight differ by more than 10 mm (`rises_mm`)
- `narrow`: only along your own lines, something within `width_mm`

A stair that is not in the list was not walked: one with fewer than three steps, or one that is cut to pieces. Give a line for it with `walks`, and use lines for doors and corridors too. A ground that is not modelled is no fault.

`status` is `ok`, `issues_found`, `issues_ignored` (the only faults come from ignored tags), `partly_checked` (no fault, but hidden objects were left out) or `nothing_checked`. With `ignore_tags` the reply has a part `ignored`: the `tags` with the number of objects of each, `objects`, the `faults` that they cause when they are there, and `stairs_not_walked`, the stairs that could not be found without them.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `walks` | list[dict] \| None | `None` | Lines to follow instead of the stairs: `[{"name": "hall", "points": [[x, y], ...], "start_z": 0}]` in mm |
| `headroom_mm` | float | `2000.0` | Free height above the floor |
| `step_mm` | float | `260.0` | Highest step up or down that is not a fault |
| `width_mm` | float | `500.0` | Free width along your own lines; not used for stairs |
| `ignore_tags` | list[str] \| None | `None` | Tags that are not there for the walk, such as doors that stand closed. `ignored` in the reply says what that hides |
| `max_results` | int | `50` | Most stairs or walks returned, those with faults first |

### `file_compare(path_a, path_b, tolerance_mm=0.01, area_tolerance_m2=1e-5, max_results=100)`
Compare two `.skp` files on disk strictly by names and content (never internal IDs or GUIDs). Returns `identical` (bool), `summary`, `counts` deltas, and:

- `parts`: every placed group and component, matched by what it is and where it stands. `added`, `removed` and `changed` with their complete counts, and `unchanged_count`. A changed part has `changed_fields` (`name`, `definition`, `kind`, `tag`, `material`, `hidden`, `attributes`, `position_mm`, `axes` for turn and scale) with the values `before` and `after`. A part inside a component is one entry: `inside` names the component, `placed_times` how often it is placed.
- `outside_groups`: loose faces, edges, texts, dimensions, section planes and guides that are in no group.
- `scenes`: added, removed and changed (camera, hidden tags and objects, section plane), and `order_changed`.
- `units_shown`: `before` and `after`, `null` when a file does not say it. Another unit alone leaves `identical` true.
- `not_compared`: what was not looked at, such as styles and shadows. `identical` says nothing about these.

Also `definitions` (`added`, `removed`, `changed` down to single faces and edges, `unchanged_count`), `instance_counts_by_definition` (`added`, `removed`, `changed`, totals), `materials` (`added`, `removed`, `changed` for RGB/opacity/texture), `tags` (`added`, `removed`, `changed` for color/hidden), `face_area_by_material`, `face_area_by_tag`, and `bounds_mm` (`before`, `after`, `changed`, deltas).

| Param | Type | Default | Notes |
|---|---|---|---|
| `path_a` | str | *(required)* | Baseline ("before") `.skp` file path |
| `path_b` | str | *(required)* | Updated ("after") `.skp` file path |
| `tolerance_mm` | float | `0.01` | Linear tolerance in mm for places, bounds and edge lengths |
| `area_tolerance_m2` | float | `1e-5` | Area tolerance in m² for face-area comparisons |
| `max_results` | int | `100` | Most parts listed per kind of change; the counts are always complete |

### `file_edit(path, out_path, edits, overwrite=False, dry_run=False)`
Change parts of an existing `.skp` into a **new** file. Everything else is copied as it is, also what SAIE cannot read. The new file is kept only when a comparison finds the wanted changes in it and no others; otherwise you get an error and no file.

`edits` is a list. Each entry names a part and says what to do with it:

| Key | Value |
|---|---|
| `part` | *(required)* The name of a part or its component, or its path from `file_tree`, such as `"Bay 1 / Post"` |
| `near` | `[x, y, z]`: of several parts with this name, the one whose origin is nearest |
| `all` | `true`: all parts with this name |
| `in_all_copies` | `true`: needed for a part inside a component that is placed more than once, because every copy changes |
| `move` | `[x, y, z]`: by so many mm |
| `move_to` | `[x, y, z]`: its origin goes there |
| `turn` | `{"angle_deg": 90, "axis": [0, 0, 1], "about": [x, y, z]}`; without `axis` around a vertical one, without `about` around the middle of the part |
| `rename` | The new name; `""` takes it away |
| `material`, `tag` | A name that is in the file; `null` takes it away |
| `delete` | `true`; cannot be combined with other changes |

Points and directions are in the axes of the model, in mm. A turn comes before a move. Several entries for one part add up. All parts are looked up in the file as it was, so a renamed part keeps its old name for the rest of the list.

The answer has `changes` (every part that was changed or removed, with the values before and after), `everything_else`, `not_compared` and `notes`, for example when a new material does not show because the faces have their own. For files of SketchUp 2021 and later; older ones are refused. See [LIMITATIONS](LIMITATIONS.md).

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | The `.skp` file to read. It is never changed |
| `out_path` | str | *(required)* | The new `.skp` file |
| `edits` | list[dict] | *(required)* | See above |
| `overwrite` | bool | `False` | Replace `out_path` when it exists |
| `dry_run` | bool | `False` | Do everything, comparison included, but keep no file |

### `file_scrub(path, out_path="", dry_run=False, remove=None, keep=None)`
Scrub provenance metadata from a `.skp` file into a **new** output file via `openskp.scrub()`. Strictly refuses to overwrite the input file (`out_path` must differ from `path`, enforced even when `dry_run=True`).

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Source `.skp` file path |
| `out_path` | str | `""` | Destination `.skp` file path (required when `dry_run=False`; must differ from `path`) |
| `dry_run` | bool | `False` | If `True`, report what would be removed without writing any file |
| `remove` | list[str] \| str \| None | `None` | Categories to remove instead of defaults (`contributor`, `paths`, `definition-load-times`); optional categories: `location`, `history`, `guids`, `plugin-dictionaries`, `warehouse`, or `"all"` |
| `keep` | list[str] \| str \| None | `None` | Categories to keep even when selected for removal |

### `file_build(plan=None, out_path="", overwrite=False, plan_path=None, dry_run=False)`
Write a new `.skp` file from a declarative JSON geometry plan using OpenSKP's writer (`openskp.create_vff()` for `"vff"` or `openskp.create()` for `"classic"`), without SketchUp running. Accepts either an inline `plan` dict or `plan_path` pointing to a JSON file on disk (recommended for large models). Supports building `parts` (walls with doors, windows and openings, floors, roofs, stairs, railings) and ready-made parametric `shapes` (`box`, `extrude`, `cylinder`, `cone`, `sphere`, `revolve`, `sweep`, and `member` for beams, columns and studs by section name) in definitions and at the root (soft/smooth seams on rounded surfaces, closed outward-wound solids), instance `array` expansion (`linear`, `grid`, `radial` with numbered names), textured materials (`texture: {path, width_mm?, height_mm?}` mapped cleanly onto shapes), display unit propagation (`mm`, `m`, `in`), reusable definitions, placed instances with transforms, raw faces with optional holes, tags, scenes, and attribute dictionaries.

Validates the full plan (including face coplanarity, self-intersection, hole containment/overlap, shapes, arrays, textures, and references) before touching disk — reporting every offending face/shape in the plan's declared units with exact JSON paths. Strictly refuses to overwrite an existing file unless `overwrite=True`. Pass `dry_run=True` to validate without writing disk bytes. After writing, runs an advisory `geometry_check` reporting any non-closed definitions, doubled faces, or duplicate coincident instances in `warnings` (without refusing the build). `weight` gives the triangles to draw with every copy, as in `file_info`, and a heavy model gets a warning, already with `dry_run=True`. See [docs/FILE_BUILD_SCHEMA.md](FILE_BUILD_SCHEMA.md) and [docs/file_build_plan.schema.json](file_build_plan.schema.json).

| Param | Type | Default | Notes |
|---|---|---|---|
| `plan` | dict \| None | `None` | Inline declarative JSON geometry plan (omit when using `plan_path`) |
| `out_path` | str | `""` | Destination `.skp` file path (optional when `dry_run=True`) |
| `overwrite` | bool | `False` | Allow replacing an existing `out_path` (refused by default) |
| `plan_path` | str \| None | `None` | Path to a JSON geometry plan file on disk (omit when using `plan`) |
| `dry_run` | bool | `False` | Validate geometry, shapes, textures, and references without writing `out_path` |

### `file_import_mesh(mesh_path, out_skp, input_units="auto", up_axis="auto", component_name="", merge_coplanar=True, coplanar_angle_deg=0.5, soften_angle_deg=20.0, center_bottom=True, format="vff", overwrite=False, attributes=None)`
Read a glTF 2.0 binary (`.glb`), glTF 2.0 JSON + external `.bin` (`.gltf`), or Wavefront OBJ (`.obj` + optional `.mtl`) mesh directly in Python/NumPy without extra third-party mesh dependencies and write a single-component `.skp` via OpenSKP's writer, offline without SketchUp. Converts coordinates to mm (reporting `assumed_input_units` and `input_units_used`), shifts the component origin to the bottom centre, merges coplanar same-material triangles into clean polygonal faces (preserving holes and enforcing OpenSKP's strict planarity tolerance), softens and smooths shared edges whose dihedral angle is `<= soften_angle_deg`, preserves material names and RGB/opacity values, optionally attaches attribute dictionaries to the component definition and instance, and refuses to overwrite an existing `out_skp` unless `overwrite=True`.

**Unsupported glTF/GLB features:** Draco compression (`KHR_draco_mesh_compression`), meshopt compression (`EXT_meshopt_compression`), skinned/rigged meshes (`skins`), and morph targets (`targets`) are refused with a clear error rather than importing corrupted geometry. Image textures (such as `baseColorTexture`) are not embedded onto SketchUp faces—material names and `baseColorFactor` RGB/opacity are kept and a warning is returned when a material references a texture.

| Param | Type | Default | Notes |
|---|---|---|---|
| `mesh_path` | str | *(required)* | Source `.glb`, `.gltf`, or `.obj` mesh file path |
| `out_skp` | str | *(required)* | Destination `.skp` file path |
| `input_units` | str | `"auto"` | `"auto"` (assumes `"m"` for GLB & OBJ) or override `"mm"`, `"cm"`, `"m"`, `"in"`, `"ft"` |
| `up_axis` | str | `"auto"` | `"auto"` (`"y"` for GLB, `"z"` for OBJ) or override `"y"` / `"z"` |
| `component_name` | str | `""` | Component definition name (defaults to input file stem) |
| `merge_coplanar` | bool | `True` | Merge coplanar same-material triangles into polygonal faces |
| `coplanar_angle_deg` | float | `0.5` | Max normal angle in degrees for coplanar merging (`0..45`) |
| `soften_angle_deg` | float | `20.0` | Soften and smooth shared edges at or below this dihedral angle in degrees (`0..180`; `0` keeps all edges sharp) |
| `center_bottom` | bool | `True` | Place component origin at bottom centre of bounding box |
| `format` | str | `"vff"` | Output `.skp` container format: `"vff"` (SketchUp 2021+) or `"classic"` |
| `overwrite` | bool | `False` | Allow replacing an existing `out_skp` (refused by default) |
| `attributes` | dict \| None | `None` | Optional `{dict_name: {key: value}}` attributes attached to the component definition and placed instance |

### `file_view(path, view="", scene=None, eye_mm=None, target_mm=None, up=None, fov=None, ortho_height_mm=None, focus=None, width=1024, height=768, out_path="", target=None, tag=None, hide_tags=None, include_hidden=False, cut_z_mm=None, cut_plane=None, show_edges=True, textures=True, show_dimensions=True, background="#f4f6f8", max_triangles=1000000)`
Render an offline PNG of a `.skp` file directly from `openskp.SkpFile.parse()` using NumPy and Pillow (no SketchUp, no GPU). Uses a per-pixel depth buffer for occlusion, front/back materials with their textures (handling mirrored components with negative determinant), exact per-pixel depth-sorted (A-buffer) transparency, simple two-light shading, and scale-aware depth-tested model edges on top (lightened on narrow/small parts). Supports standard parallel views, saved SketchUp scenes (real perspective with near-plane clipping for perspective scenes, parallel for parallel scenes), free camera placement (`eye_mm`, `target_mm`, `up`, `fov`, `ortho_height_mm`), context-preserving zoom (`focus`), `target`/`tag` isolation, explicit `hide_tags` exclusion, and section cuts. Returns the PNG inline (like `view_snapshot`) alongside JSON metadata containing the exact `overall_dimensions_mm`, `bounds_mm`, `camera`, `counts`, `filter`, `cut`, and `render_ms`. Refuses `out_path` values that do not end in `.png` or match the input `.skp`, validates `tag` / `hide_tags` against real model tags, suggests closest names for unknown `target` / `focus`, and refuses files exceeding `max_triangles`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to a VFF or classic `.skp` file on disk |
| `view` | str | `""` | Parallel view preset: `"top"`/`"plan"`, `"bottom"`, `"front"`, `"back"`, `"left"`, `"right"`, `"iso"`/`"iso_se"`, `"iso_sw"`, `"iso_ne"`, `"iso_nw"`, `"iso_se_bottom"`, `"iso_sw_bottom"`, `"iso_ne_bottom"`, `"iso_nw_bottom"`. Leave empty to use `scene` or `eye_mm` (defaults to `"iso_se"` when both are omitted) |
| `scene` | str \| None | `None` | Optional saved SketchUp scene name (case-insensitive); applies the scene's hidden tags/entities and uses its saved perspective/parallel camera unless `view` or `eye_mm` overrides it |
| `eye_mm` | list[float] \| None | `None` | Custom camera eye point `[x, y, z]` in mm (perspective by default, or parallel if `ortho_height_mm` is set) |
| `target_mm` | list[float] \| None | `None` | Custom camera look-at point `[x, y, z]` in mm (defaults to `focus` centre or model centre when `eye_mm` is set) |
| `up` | list[float] \| None | `None` | Optional camera up vector `[ux, uy, uz]` (default `[0, 0, 1]`) |
| `fov` | float \| None | `None` | Vertical FOV in degrees (`1..175`; default `45` with `eye_mm`, or overrides a perspective scene's FOV) |
| `ortho_height_mm` | float \| None | `None` | Parallel viewport height in mm (renders in parallel projection instead of perspective) |
| `focus` | str \| list[float] \| dict \| None | `None` | Zoom to a part/definition name or 3D box (`[x0,y0,z0,x1,y1,z1]` or `{"min_mm":..., "max_mm":...}`) **while keeping surrounding geometry visible** |
| `width` / `height` | int | `1024` / `768` | Output PNG dimensions in pixels (`64..4096`) |
| `out_path` | str | `""` | Optional `.png` disk path (must end in `.png` and differ from `path`; overwriting an existing `.png` is allowed) |
| `target` | str \| None | `None` | Optional instance path/name/GUID, definition name/GUID, or `"root"` to isolate (hides everything else) and zoom to |
| `tag` | str \| None | `None` | Optional real tag/layer name (case-insensitive) to isolate and zoom to |
| `hide_tags` | list[str] \| None | `None` | Optional list of real tag/layer names (case-insensitive) to exclude (e.g. `["Roof", "Upper Floor"]`); unknown tags return an error with available tags |
| `include_hidden` | bool | `False` | Include model-hidden entities and tags (tags hidden by `scene` or `hide_tags` remain excluded) |
| `cut_z_mm` | float \| None | `None` | Optional horizontal section-cut height in mm (keeps `z <= cut_z_mm`). Without `cut_z_mm` or `cut_plane`, a `scene` is shown with its own section cut |
| `cut_plane` | dict \| None | `None` | Optional general section plane (`{"normal": [nx,ny,nz], "offset_mm": d}` — normal is scaled to length 1 so `offset_mm` is signed mm along the unit normal — or `"point_mm"`, or `{"axis": "x"\|"y"\|"z", "value_mm": v, "keep": "below"\|"above"}`) |
| `show_edges` | bool | `True` | Draw depth-tested hard model edges (and cut edges) on top |
| `textures` | bool | `True` | Draw materials with their texture at its real size, direction and position, as in SketchUp, also tinted, distorted and see-through ones. `False`: one colour per material. The reply names the materials (`textures.shown`) and those whose image cannot be read, with the reason (`textures.not_shown`); these are drawn in one colour |
| `show_dimensions` | bool | `True` | Draw top header with overall `W x D x H mm`, bottom scale bar, and XYZ axis triad |
| `background` | str | `"#f4f6f8"` | Background hex colour |
| `max_triangles` | int | `1000000` | Triangle ceiling before refusing oversized files (errors report exact triangle count and a sufficient `max_triangles`) |

---

## Component Library (works without SketchUp) (2)

Offline component library tools backed by `openskp` (`core/library.py`). Never index or search a default directory — callers always supply `folder` (or `index_path`).

### `library_index(folder, index_path="", recursive=True, thumbnails=True)`
Scan every `.skp` file under `folder` and save a JSON index containing per-file metadata: `name`, `file_path`, `bounds_mm`, `origin_relative_to_bounds` (`bottom_center`, `bottom_min_corner`, etc.), `face_count`, `edge_count`, `instance_count`, `definitions`, `tags`, `materials`, and a resized PNG `thumbnail` (`<= 128 px`) if a non-placeholder VFF preview image exists. Unless `index_path` is given, both the index file (`<folder>/.saie_library_index.json`) and the thumbnail folder (`<folder>/.saie_library_thumbs/`) are written inside `folder`; when `index_path` is given, `.saie_library_thumbs/` is written beside `index_path`. On disk, `thumbnail.path` is stored **relative to the index file's directory** so moving the library folder keeps references valid; in the tool response, each thumbnail also includes **`thumbnail.abs_path`** (resolved against the index directory) — callers and agents should open `thumbnail.abs_path` directly rather than `thumbnail.path`. Each entry stores a `cache_key` (`path`, `size_bytes`, `mtime_ns`) so subsequent calls only re-parse new or changed files.

| Param | Type | Default | Notes |
|---|---|---|---|
| `folder` | str | *(required)* | Explicit library folder containing `.skp` files |
| `index_path` | str | `""` | Optional custom JSON index file path (default: `<folder>/.saie_library_index.json`; thumbnails written to `<index_dir>/.saie_library_thumbs/`) |
| `recursive` | bool | `True` | Scan subdirectories recursively |
| `thumbnails` | bool | `True` | Extract small PNG thumbnails when present in VFF `.skp` files |

### `library_search(query="", folder="", index_path="", min_width_mm=None, max_width_mm=None, min_depth_mm=None, max_depth_mm=None, min_height_mm=None, max_height_mm=None, tag=None, material=None, limit=50)`
Search an existing library index by space-separated keywords (matching all words case-insensitively across names, file stems, definitions, tags, and materials) and optional X/Y/Z size ranges in mm. Returned matches with thumbnails include both the stored relative `thumbnail.path` and the resolved **`thumbnail.abs_path`** (open `thumbnail.abs_path` directly so file reads work regardless of the server's working directory). Run `library_index(folder)` first.

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | str | `""` | Space-separated keywords (omit for size/tag/material-only filtering) |
| `folder` | str | `""` | Library folder containing `.saie_library_index.json` (or pass `index_path`) |
| `index_path` | str | `""` | Optional explicit path to index JSON |
| `min_width_mm` / `max_width_mm` | float \| None | `None` | X-axis bounding size filter in mm |
| `min_depth_mm` / `max_depth_mm` | float \| None | `None` | Y-axis bounding size filter in mm |
| `min_height_mm` / `max_height_mm` | float \| None | `None` | Z-axis bounding size filter in mm |
| `tag` | str \| None | `None` | Optional tag substring filter |
| `material` | str \| None | `None` | Optional material substring filter |
| `limit` | int | `50` | Maximum matches to return |

---

## CC0 Public Assets (works without SketchUp) (2)

CC0-only public asset search and download tools (`core/asset_fetch.py`) backed by the official public REST JSON APIs of **Poly Haven** (`https://api.polyhaven.com`, *"Powered by Poly Haven"*) and **ambientCG** API v3 (`https://ambientcg.com/api/v3/assets`). Never scrapes HTML, strictly refuses 3D Warehouse and any non-CC0 asset, caps JSON API metadata responses at 50 MB, streams downloads in chunks under a configurable `max_mb` cap (default 500 MB), and never downloads into a default directory.

### `asset_search(query="", source="all", asset_type="all", limit=20)`
Search CC0 3D models, PBR materials, and HDRIs across Poly Haven and ambientCG. Filters out any entry declaring a non-CC0 licence and returns normalized metadata (`source`, `asset_id`, `name`, `asset_type`, `author`, `licence`, `licence_url`, `source_url`, `categories`, `tags`, `dimensions_mm` when available, `thumbnail_url`).

| Param | Type | Default | Notes |
|---|---|---|---|
| `query` | str | `""` | Search keywords (e.g. `"chair"`, `"oak wood"`, `"bricks"`) |
| `source` | str | `"all"` | `"all"`, `"polyhaven"`, or `"ambientcg"` (3D Warehouse and other sources are refused) |
| `asset_type` | str | `"all"` | `"all"`, `"model"`, `"material"`, or `"hdri"` |
| `limit` | int | `20` | Maximum results (`1..100`) |

### `asset_fetch(asset_id, source, folder, resolution="1k", file_format="auto", convert_to_skp=True, soften_angle_deg=20.0, skp_format="vff", max_mb=500.0, overwrite=False)`
Download a verified CC0 asset from Poly Haven or ambientCG into `<folder>/<asset_id>/`, streaming files in chunks to temporary files and enforcing `max_mb` (default `500.0` MB) against HTTP `Content-Length`, running streamed byte totals, and total uncompressed ZIP size before extracting anything. Any size-limit, licence, checksum, or extraction error deletes all temporary files and leaves nothing behind. Writes `manifest.json` next to the downloaded files (and updates `<folder>/manifest.json`), and—when `convert_to_skp=True`—writes `<asset_id>.skp` (via `file_import_mesh` for `.gltf`/`.glb`/`.obj` models, or a 1000 × 1000 mm swatch component with sampled diffuse RGB for PBR materials) storing `source_url`, `author`, `licence` (`CC0 1.0`), and `licence_url` in the component's `saie_asset` attribute dictionary.

| Param | Type | Default | Notes |
|---|---|---|---|
| `asset_id` | str | *(required)* | Exact asset ID from `asset_search` (e.g. `"painted_wooden_stool"`, `"Bricks113A"`) |
| `source` | str | *(required)* | `"polyhaven"` or `"ambientcg"` |
| `folder` | str | *(required)* | User-given destination folder (no default folder) |
| `resolution` | str | `"1k"` | Target resolution (`"1k"`, `"2k"`, `"4k"`, etc.) |
| `file_format` | str | `"auto"` | Preferred format (`"auto"` selects glTF for models, JPG/ZIP for materials) |
| `convert_to_skp` | bool | `True` | Automatically write `<asset_id>.skp` with `saie_asset` provenance attributes |
| `soften_angle_deg` | float | `20.0` | Dihedral edge softening angle (degrees) passed to `file_import_mesh` |
| `skp_format` | str | `"vff"` | Output `.skp` format: `"vff"` (SketchUp 2021+) or `"classic"` |
| `max_mb` | float | `500.0` | Maximum cumulative download / uncompressed ZIP size in MB (checked before and during streaming) |
| `overwrite` | bool | `False` | Allow replacing an existing downloaded asset (refused by default) |

---

## Drawings (works without SketchUp) (3)

Offline architectural and structural drawing reader (`core/drawing_read.py`, powered by `pypdf` and `ezdxf`). Read-only extraction; never modifies files or generates geometry.

### `drawing_read(path, pages=None, include_vectors=True, include_text_positions=False, max_entities=500)`
Read a `.pdf` or `.dxf` drawing file directly instead of relying only on screenshots/images. On PDFs, extracts per-page text, dimension strings, scale notes, title-block fields, sheet index entries, paper size, and vector line segments in mm (flagging `is_likely_scanned: true` if neither text nor vectors are present). On DXFs, extracts units, layouts, extents, layers, lines, polylines, `DIMENSION` measurements/overrides, block definitions & placed `INSERT` attributes, `TEXT`/`MTEXT`, title-block fields, scale notes, and dimension strings.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to a `.pdf` or `.dxf` drawing file on disk |
| `pages` | list[int] \| None | `None` | PDF only: optional list of 1-based page numbers (omit to read all pages) |
| `include_vectors` | bool | `True` | PDF only: extract vector line segments (in mm) when present |
| `include_text_positions` | bool | `False` | PDF only: `text_items` per page, every text with `x`, `y`, `height_mm` and `angle_deg` in the same frame as the vector lines, for example to match a dimension to its line |
| `max_entities` | int | `500` | Cap on returned entity arrays per category/page (total counts are always exact) |

### `drawing_view(path, page=1, region=None, calibration=None, width=1400, grid=True, lines=False, min_line_mm=5.0, max_lines=200, out_path="")`
Show any part of a PDF page, a scan or a photo with a measured grid. Start with the whole page, then zoom in with `region` until the dimensions can be read. Positions are mm of paper from the top left corner; with a `calibration` the grid shows mm of the building.

**Calibration:** `{"points": [{"sheet": [x, y], "model": [u, v]}, ...]}`, points whose place in the building you know, such as grid crossings. Two give scale, rotation and place. Three or more also take out the stretch of paper and scanner, and `largest_point_error_mm` shows a wrong point. One is enough together with `"scale": 100`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | PDF, TIFF, PNG or JPEG |
| `page` | int | `1` | Page of the file |
| `region` | list[float] \| None | `None` | `[left, top, right, bottom]` in mm of paper |
| `calibration` | dict \| None | `None` | See above |
| `width` | int | `1400` | Picture width in pixels |
| `grid` | bool | `True` | Draw the grid |
| `lines` | bool | `False` | Also list the straight lines along the sheet with exact positions, longest first; with a calibration also in mm of the building |
| `min_line_mm` | float | `5.0` | Shortest line listed, in mm of paper |
| `max_lines` | int | `200` | Longest list returned |
| `out_path` | str | `""` | Also save the picture as PNG |

### `drawing_compare(drawing, model, calibration, page=1, view="top", cut_mm=None, tags=None, hide_tags=None, region=None, good_mm=20.0, reach_mm=150.0, min_edge_mm=150.0, max_results=30, width=1600, out_path="")`
Lay a `.skp` model over a sheet and measure how far each of its edges is from a drawn line in the same direction. Works with scans. The picture shows edges green (within `good_mm`), orange (farther) or red (no line), and drawn lines that the model does not have violet.

- `on_a_line_percent`: how much of the edge length lies on a drawn line, within the thickness of that line (`drawn_line_mm`). A drawing is not more exact than its lines are thick.
- `within_mm_percent`: how much lies within 5, 10, 20, 50 and 100 mm of the middle of a line.
- `by_chance_percent`: the same edges measured in wrong places. A sheet full of brick courses has a line near everything; trust only what is well above this.
- `not_in_model`: places with drawn lines that have no model edge along them within `good_mm`, violet in the picture, the most lines first. `from` and `to` are the corners of the place in model mm. The fit alone does not notice what was left out: without its partitions and stairs, the Robie House fits its plan as well as before. Arrows, hatching and dashed lines overhead are in the list too, so look at each place. `not_in_model_percent` is their share of all drawn lines inside the outline of the model (`drawn_line_m`). Only straight lines along the sheet from 5 mm of paper are found, and there is no such list when `tags` picks parts of the model.
- `typical_shift_mm`: not zero means the calibration is off. `off`: the edges to look at, with the move that would put each on its line.

| Param | Type | Default | Notes |
|---|---|---|---|
| `drawing`, `page`, `region` | | | The sheet, as in `drawing_view` |
| `model` | str | *(required)* | Path to the `.skp` file |
| `calibration` | dict | *(required)* | Model points are `[x, y]` for a plan, `[x, z]` for front and back, `[y, z]` for left and right |
| `view` | str | `"top"` | `top`, `bottom`, `front`, `back`, `left` or `right` |
| `cut_mm` | float \| None | `None` | Height of the cut for a plan, or its place for a section. Without it the visible edges are compared, as in an elevation |
| `tags`, `hide_tags` | list[str] \| None | `None` | Compare only these tags; in an elevation the rest still hides what lies behind it. `hide_tags` are taken away completely |
| `good_mm` | float | `20.0` | Accepted distance |
| `reach_mm` | float | `150.0` | How far to look for a line |
| `min_edge_mm` | float | `150.0` | Shorter edges are left out |
| `max_results` | int | `30` | Longest list under `off` and `not_in_model` |
| `width`, `out_path` | | | As in `drawing_view` |

---

## Construction Rule Checks & Jurisdiction Standards (works without SketchUp) (7)

Offline jurisdiction lookup (`core/jurisdictions.py`, `rules/jurisdictions.json`) and advisory construction checks (`core/construction_checks.py`) reading `.skp` files via OpenSKP and comparing them against SAIE's sourced free-to-read public rule tables under `rules/*.json` (**AISI S230-19**, **AISI S240-20**, **HUD Residential Structural Design Guide 2017 Edition**, **CMHC Canadian Wood-Frame House Construction 2014 Revised Metric Edition**, **ICC 2021 International Residential Code (IRC)**, **UK Building Regulations Approved Document A: Structure**, and **Australia NCC 2022 ABCB Housing Provisions Standard**). Every rule row carries a `jurisdiction` field so checks select rows for the project's location (and state clearly when no location was provided instead of guessing). Checks and vocabulary only: never modifies files, never generates framing or sizes members, and reports every broken rule row as an advisory `warning` with its exact `rule_id`, `jurisdiction`, `source`, `edition`, and `section`.

### `standards_lookup(location=None, system="all")`
Look up the governing model building code and residential/structural standards (LGS, timber, concrete, masonry), free-to-read status, official links, and matching SAIE `rules/*.json` rows for a country or state/province (`rules/jurisdictions.json`: USA + CA/FL/NY/TX, Canada + ON/BC/QC/AB, Australia + NSW/QLD/VIC/WA, New Zealand, UK + England/Wales/Scotland/Northern Ireland, EU Eurocodes + Germany/France/Ireland). Always reminds that local adoption and amendments vary and must be confirmed with the AHJ; if `location` is omitted, refuses to guess.

| Param | Type | Default | Notes |
|---|---|---|---|
| `location` | str \| None | `None` | Country, state, province, or devolved nation (e.g. `"US"`, `"California"`, `"Canada"`, `"Ontario"`, `"Australia"`, `"New Zealand"`, `"UK"`, `"Scotland"`, `"EU"`, `"Germany"`). Returns `status: "location_required"` when omitted |
| `system` | str | `"all"` | `"all"`, `"lgs"`, `"timber"`, `"concrete"`, or `"masonry"` |

### `check_rules_list(system="all", category="all", location=None)`
List SAIE's sourced construction rule tables (`rules/lgs_framing.json`, `rules/timber_framing.json`, `rules/openings_and_clearances.json`, `rules/concrete.json`, `rules/masonry.json`) filtered by construction system, check category, and/or project location.

| Param | Type | Default | Notes |
|---|---|---|---|
| `system` | str | `"all"` | `"all"`, `"lgs_wall"`, `"timber_wall"`, `"floor"`, `"roof"`, `"openings"`, `"lgs"`, `"timber"`, `"concrete"`, or `"masonry"` |
| `category` | str | `"all"` | `"all"`, `"spacing"`, `"size"`, `"clearance"`, `"bearing"`, `"alignment"`, `"deflection"`, `"presence"`, or `"ratio"` |
| `location` | str \| None | `None` | Optional project location (e.g. `"US"`, `"Canada"`, `"UK"`, `"Australia"`) to filter by `jurisdiction` |

### `check_stud_spacing(path, system="lgs_wall", max_spacing_mm=None, wall_axis="auto", tolerance_mm=15.0, include_hidden=False, location=None)`
Group vertical wall studs by wall run on a `.skp` file, separate built-up pairs and header-bridged opening bays from regular bays, and report any regular bay exceeding the sourced spacing limit (plus LGS prescriptive height > `3048 mm`) as advisory warnings.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `system` | str | `"lgs_wall"` | `"lgs_wall"` (AISI S230-19 `609.6 mm`), `"timber_wall"` (CMHC 2014 `600.0 mm`, or HUD `609.6 mm` when `location` is US), or `"timber_wall_us"` (HUD 2017 `609.6 mm`) |
| `max_spacing_mm` | float \| None | `None` | Optional override for max center-to-center spacing (mm) |
| `wall_axis` | str | `"auto"` | `"auto"` (inferred from stud cross-section), `"x"`, or `"y"` |
| `tolerance_mm` | float | `15.0` | Comparison tolerance in mm |
| `include_hidden` | bool | `False` | Include hidden instances |
| `location` | str \| None | `None` | Optional project location; selects matching jurisdiction rows (or explicitly notes `location_specified: false` when omitted) |

### `check_opening_clearances(path, system="lgs_wall", openings=None, tolerance_mm=1.0, include_hidden=False, location=None)`
Check rough-opening clear apertures (zero intruding framing members), header presence, flanking full-height king studs, and header end bearing (`38.1 mm` LGS; `38.0 mm` timber span `<= 3000 mm` / `76.0 mm` timber span `> 3000 mm`) on a `.skp` file, reporting broken rule rows as warnings.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `system` | str | `"lgs_wall"` | `"lgs_wall"`, `"timber_wall"`, or `"timber_wall_us"` |
| `openings` | list[dict] \| None | `None` | Optional list of opening boxes (`{name, x_min..z_max}` or `{name, min_mm, max_mm}` in mm); auto-detected from opening boxes and headers/sills when omitted |
| `tolerance_mm` | float | `1.0` | Geometric overlap and bearing tolerance in mm |
| `include_hidden` | bool | `False` | Include hidden instances |
| `location` | str \| None | `None` | Optional project location to filter rules by jurisdiction |

### `check_framing_members(path, system="lgs_wall", tolerance_mm=1.0, include_hidden=False, location=None)`
Check wall stud minimum cross-section dimensions, floor joist or roof rafter/truss spacing limits against sourced rule rows, and list any negatively scaled (mirrored, `det < 0`) framing instances.

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `system` | str | `"lgs_wall"` | `"lgs_wall"`, `"timber_wall"`, `"timber_wall_us"`, `"lgs_floor"` (`"floor"`), `"timber_floor"`, `"lgs_roof"` (`"roof"`), or `"timber_roof"` |
| `tolerance_mm` | float | `1.0` | Comparison tolerance in mm |
| `include_hidden` | bool | `False` | Include hidden instances |
| `location` | str \| None | `None` | Optional project location to filter rules by jurisdiction |

### `check_concrete_elements(path, exposure="formed_exposed_small", wall_type="reinforced", slab_code=None, tolerance_mm=1.0, include_hidden=False, location=None)`
Check concrete elements present in a `.skp` model against free-to-read prescriptive residential concrete rules (`rules/concrete.json`): slab thickness, footing width and depth, concrete wall thickness, and rebar clear cover (checked only when reinforcement bars are actually modelled inside concrete pours; skipped cleanly with a note when bars are absent).

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `exposure` | str | `"formed_exposed_small"` | Rebar cover exposure condition: `"earth_cast"` (`75 mm`), `"formed_exposed_large"` (`50 mm`), `"formed_exposed_small"` (`38 mm`), or `"interior"` (`19 mm`) |
| `wall_type` | str | `"reinforced"` | `"reinforced"` (`>= 152 mm`, 2021 IRC R404.1.3.2) or `"plain"` (`>= 191 mm`, 2021 IRC R404.1.4.2) |
| `slab_code` | str \| None | `None` | `"irc"` (`>= 89 mm`, 2021 IRC R506.1) or `"cmhc"` (`>= 75 mm`, CMHC 2014); auto-selects `"cmhc"` for Canada and `"irc"` otherwise when omitted |
| `tolerance_mm` | float | `1.0` | Comparison tolerance in mm |
| `include_hidden` | bool | `False` | Include hidden instances |
| `location` | str \| None | `None` | Optional project location to filter rules by jurisdiction |

### `check_masonry_elements(path, wall_type="bearing_hollow", cavity=False, tolerance_mm=1.0, include_hidden=False, location=None)`
Check masonry elements present in a `.skp` model against free-to-read prescriptive residential masonry rules (`rules/masonry.json`): single-wythe or cavity leaf thickness, clear cavity width (auto-paired parallel leaves across a `1..250 mm` gap), wall height-to-thickness (`h/t`) slenderness ratio, and lintel end bearing over masonry jambs (checked when lintels are modelled).

| Param | Type | Default | Notes |
|---|---|---|---|
| `path` | str | *(required)* | Path to `.skp` file on disk |
| `wall_type` | str | `"bearing_hollow"` | `"bearing_solid"` (`h/t <= 20`), `"bearing_hollow"` (`h/t <= 18`), `"nonbearing_exterior"` (`h/t <= 18`), or `"nonbearing_interior"` (`h/t <= 36`) |
| `cavity` | bool | `False` | Force cavity-wall leaf & cavity width checks (also auto-enabled when parallel facing masonry leaves are detected) |
| `tolerance_mm` | float | `1.0` | Geometric comparison tolerance in mm |
| `include_hidden` | bool | `False` | Include hidden instances |
| `location` | str \| None | `None` | Optional project location to filter rules by jurisdiction |
