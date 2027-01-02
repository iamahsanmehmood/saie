---
name: sketchup-modelling
description: How a SketchUp model is structured (edges, faces, groups, components, definitions, instances, transforms, tags, materials, scenes, styles, section planes, annotations, attributes, units), what SketchUp's tools do to that structure, common model faults, when to use SAIE's offline file_* tools vs live bridge tools, and how to build cleanly in named, verified steps. Read before inspecting or editing any SketchUp model.
---

# SketchUp Modelling & Working with SAIE

Read this skill before inspecting a `.skp` file or calling live SketchUp modeling tools. Companion reference tables live in [reference-tools-and-pitfalls.md](reference-tools-and-pitfalls.md) (MCP resource `saie://skills/sketchup-modelling/reference-tools-and-pitfalls.md`).

---

## 1. How a SketchUp Model Is Organised

A SketchUp model is a **surface (B-rep) hierarchy** built from two primitive types—edges and faces—packaged inside reusable containers.

### Edges and Faces (Loose Geometry)
- **Edges** are straight line segments between two 3D vertices. Curves, circles, and arcs are stored as sequences of straight edge segments grouped with curve metadata (not true NURBS).
- **Faces** are planar polygons bounded by an outer loop of coplanar edges and zero or more inner loops (holes). Every face has two sides: a **front** (outward normal, light default color) and a **back** (inward normal, blue-grey default color).
- **Sticky geometry:** Unwrapped edges and faces in the same editing context automatically merge and split wherever they touch or cross. Moving one loose vertex or edge stretches every face attached to it.

### Groups, Components, Definitions, and Instances
- To prevent geometry from sticking together, SketchUp wraps entities inside **groups** or **components**.
- Internally, both a group and a component are an **instance** pointing to a **definition**:
  - A **definition** owns local geometry (vertices, edges, faces) and child instances in its own local coordinate system.
  - An **instance** places that definition in a parent context using a **4×4 affine transformation** (translation, rotation, and scale).
- **Component instances** share one definition: editing any instance updates every placement across the model, and repeated parts (studs, doors, windows, columns, fasteners) stay lightweight and countable by definition name.
- **Groups** represent unique assemblies (a single wall, slab, or room assembly). Copying a group temporarily shares its definition under the hood until one copy is edited, at which point SketchUp automatically makes the edited copy unique.
- **Nesting and transforms:** Definitions can contain child instances to arbitrary depth (e.g., `Level 1 / Wall Assembly / Brick Panel`). A point's world position is the product of every ancestor's transform down to the leaf instance. A transform whose upper 3×3 determinant is **negative** (`det < 0`) is a **mirror**—it reverses face winding, which can break rendering, solid checks, and downstream IFC/STL exports.

### Tags (Formerly Layers)
- **Tags control visibility only; they do NOT isolate geometry.** Two loose edges on different tags will still merge and split if they touch, even when one tag is turned off.
- **The golden tag rule:** Leave all raw edges and faces untagged (`Layer0` / `Untagged`). Assign tags only to **groups and component instances** (and annotations like dimensions or section planes).

### Materials and Textures (Front and Back)
- Every face has independent **front** and **back** material slots. Textures carry UV mapping and a real-world tile width/height.
- **Material inheritance:** If a face's side has no material assigned, SketchUp displays the material painted on its enclosing group or component instance (walking up the hierarchy). An explicit face material always overrides the container's material.
- Keep front faces facing outward so front materials, shadows, solid volumes, and exporters behave consistently.

### Scenes, Styles, Section Planes, Annotations, and Attributes
- **Scenes (Pages):** Named saved states storing camera position/projection, hidden tags, active section planes, shadow settings, and style overrides.
- **Styles:** Visual display settings (edge visibility, profiles, front/back default face colors, background, x-ray, hidden-line, monochrome).
- **Section planes:** Non-destructive cut planes that slice the display of their editing context (model root or inside a specific group/component).
- **Dimensions and text:** Linear dimensions and leader/screen text annotations; they live inside the root or inside a definition like other entities.
- **Attribute dictionaries:** Arbitrary named key/value maps attached to the model, definitions, instances, faces, edges, materials, or tags. Dynamic Components, geolocation (`GeoReference`), BIM metadata (`bim`), and SAIE's entity tracker (`su_mcp_bridge`) all use attribute dictionaries.

### Units
- **Internal storage is always inches.** Regardless of what unit system a user chooses in *Model Info → Units* (millimeters, meters, architectural feet/inches), SketchUp stores coordinates in inches, areas in square inches, and volumes in cubic inches.
- **SAIE convention:** All SAIE modeling tools accept and report linear dimensions in **millimeters** (and `file_quantities` reports `m²`, `m`, and `m³` alongside `mm` and `in`), with one documented exception: `create_dimension` takes `[x, y, z]` coordinates in **inches**.

---

## 2. What SketchUp's Own Tools Do to Model Structure

Understanding how native SketchUp tools mutate the entity graph helps you diagnose existing `.skp` files and plan clean edits:

- **Line / Rectangle / Circle / Arc:** Create loose edges and coplanar faces in the active editing context; split any existing loose edge they cross.
- **Push/Pull:** Extrudes a single planar face along its normal, creating new side faces and moving the original face; pushing cleanly through to a parallel opposite face cuts an opening.
- **Follow Me:** Sweeps a 2D face profile along a path of connected edges (useful for moldings, gutters, pipes).
- **Move / Rotate / Scale:** On a group or component instance, these modify only the instance's transform matrix (leaving definition geometry intact). On loose geometry, they deform connected faces. Scaling by `-1` or using *Flip* creates a mirrored transform (`det < 0`).
- **Make Group / Make Component / Explode / Make Unique:** *Make Group* and *Make Component* wrap selected entities in a new definition + instance. *Explode* removes the container wrapper and dumps its contents back into sticky loose geometry (and pushes container materials/tags down onto unpainted/untagged faces). *Make Unique* forks a shared component definition so further edits stop propagating to sibling instances.
- **Solid Tools (Union, Subtract, Intersect, Trim, Outer Shell, Split):** Operate only on **closed manifold solids**—containers holding only edges and faces (no nested groups/instances, no loose stray edges) where every edge bounds **exactly two faces**.
- **Paint Bucket:** Paints front/back of clicked faces, or paints a whole group/component container (coloring all unpainted faces inside it).

For the full tool-by-tool table and diagnostic checklist, read `reference-tools-and-pitfalls.md`.

---

## 3. Common Ways a SketchUp Model Goes Wrong

When auditing an existing `.skp` file or checking your own work, look for these six failure modes:

1. **Loose geometry stuck together:** Unwrapped walls, slabs, and roofs merged into one sticky mesh—moving one part tears adjacent geometry apart and breaks per-element counts and volumes.
2. **Reversed faces:** Back (blue-grey) faces pointing outward—causes missing/wrong textures, inverted normals in GLB/IFC/STL exports, and inconsistent solid behavior.
3. **Raw geometry on named tags:** Individual faces or edges assigned to tags instead of `Layer0` / `Untagged`—hiding a tag does not delete anything, but it hides those edges (making faces on other tags look open), while moving visible geometry still drags the hidden edges along with it.
4. **Everything on one tag / unnamed groups:** Flat lists of `Group#1`, `Group#2` on `Layer0` make schedules, clash review, and selective visibility impossible.
5. **Components made unique by accident:** Identical repeated items (columns, trusses, doors) forked into separate definitions, inflating file size and breaking instance-count takeoffs (`instance_counts_by_definition`).
6. **Non-manifold "almost solids":** A tiny gap, stray internal face, loose edge, or nested group inside a container stops SketchUp (and `file_quantities`) from reporting a solid volume.

---

## 4. Choosing Between File Mode (`file_*`) and Live Tools

SAIE has **two operating modes**. Pick the right one before calling any tool:

### Use File Mode (`file_*` MCP tools / `saie file ...`) when:
- **SketchUp is not running** (or not installed)—file mode runs directly against `.skp` bytes on disk via OpenSKP without opening the WebSocket bridge.
- **Inspecting another `.skp` file on disk** without closing or disturbing the model currently open in SketchUp.
- **Getting whole-model counts, hierarchies, or builder quantities** (`file_info`, `file_tree`, `file_inspect`, `file_quantities`): file mode reads *every* entity in the file—including hand-drawn geometry and third-party components that do not carry SAIE's `ai_id` tracking attribute. (By contrast, live `scene_summary` and `deep_scan` report `ai_id`-tracked entities.) `file_quantities` breaks down `face_area_by_material`, `face_area_by_tag`, `edge_length_by_tag`, `instance_counts_by_definition`, and `solid_volumes`.
- **Checking file provenance** (`file_provenance`: save versions, GUIDs, timestamps, embedded paths, geolocation, plugin dictionaries).
- **Comparing two `.skp` files or revisions** (`file_compare`: names every part that was added, removed, moved, turned, renamed, hidden or changed in tag, material or attributes; diffs definitions, instance counts per definition, scenes, materials and colors, tags, total face area per material and per tag, and world bounds—matched by names and content, never internal IDs).
- **Changing a few parts of an existing `.skp`** (`file_edit`: move, turn, rename, repaint, retag or delete named parts into a new file, with everything else kept as it was). Prefer it to building a received model again, which loses what SAIE cannot read. Read the names and paths with `file_tree` first. When it answers that a name fits several parts or that a component is placed more than once, ask the user which one is meant unless it is clear; do not simply pass `all` or `in_all_copies`.
- **Scrubbing provenance metadata before sharing** (`file_scrub`: previews with `dry_run=True` or writes a scrubbed copy via OpenSKP without ever overwriting the input file).
- **Exporting to interchange formats** (`file_export`: `glb`, `obj`, `stl`, `ply`, `ifc` [IFC4], `dae`, `kmz`, `json`, `dxf`—writes to a separate output path and never overwrites the input `.skp`). For a model with many copies choose `glb` with `instanced=True` or `dxf`, which store a component once; a file over 100 MB is only written with `allow_large=True`, so ask the user first.
- **Writing a new `.skp` directly from declarative geometry (`file_build` / `saie file build`):** write walls, floors, roofs, stairs and railings as `parts` (`{"type": "wall", "path": [...], "thickness", "height", "openings": [{"kind": "door"|"window"|"opening", "segment", "at", ...}]}`), `{"type": "floor", "outline"}`, `{"type": "roof", "form": "flat"|"shed"|"gable"|"hip"|"free", ...}`; a wall with `"up_to"` ends at a roof; `{"type": "stair", "up_to": "<floor name>", "start"|"end", "direction", "turns"?, "railing"?}` with `"holes": ["<stair name>"]` on that floor; `{"type": "railing", "path", "on": "<floor or stair name>"}`), which gives mitred corners, real openings, doors, windows, valleys, gable walls and tags. Parts are shortcuts, not limits: an opening takes any `outline` and any own `component`, a `free` roof any folded surface, a stair any `step_outlines`, a railing any own post, and when someone wants a shape no part offers (curved, leaning, free-form), build it from `shapes` or `faces` and mix it with parts; never talk the user into a plainer shape. Prefer ready-made `shapes` (`box`, `extrude` with holes/oblique vectors, `cylinder`, `cone`, `sphere`, `revolve`, `sweep`, and `member` for beams, columns and studs by section name such as `"IPE 200"`, `"W8x31"`, `"600S162-54"` or `"2x6"`; never list a standard profile's points yourself), `array` on instances (`linear`, `grid`, `radial`), and textured materials (`texture: {path, width_mm, height_mm}`) over hand-listing raw vertex triangles; pass `dry_run=True` (`--dry-run`) to validate faces, holes, shapes, and references first, or pass `plan_path` for large JSON files on disk (`overwrite=True` / `--overwrite` to replace an existing `.skp`; open in SketchUp with `open_file` if live editing is needed).
- **Seeing a `.skp` model visually without SketchUp** (`file_view`: renders parallel-projection PNGs—`top`, `bottom`, `front`, `back`, `left`, `right`, and all 8 `iso_*` corners—using a depth buffer, front/back materials with their textures, transparency, shading, and model edges on top, with optional `target`/`tag` zoom, `include_hidden`, and `cut_z_mm` / `cut_plane` section cuts; returns the PNG inline plus overall width, depth, and height in mm). Always look at the model with `file_view` after building or editing a `.skp` offline.
- **Importing a `.glb`, `.gltf`, or `.obj` mesh into a single-component `.skp`** (`file_import_mesh`: scales units to mm with explicit unit override, places origin at bottom centre, merges coplanar same-material triangles into clean faces, softens curved edges within a configurable dihedral angle, keeps material names/colours, refuses Draco/meshopt/skins/morphs cleanly, and never overwrites unless `overwrite=True`). For when to bring in meshes from outside generators, see [docs/OPTIONAL_GENERATORS.md](../../docs/OPTIONAL_GENERATORS.md).
- **Indexing and searching a local `.skp` component library** (`library_index(folder)` builds a cached JSON index of every `.skp` under a user-specified folder with bounds, origin alignment, face count, definitions, tags, materials, and preview thumbnails; `library_search(query, folder=...)` matches words and size ranges offline).
- **Searching and fetching CC0 public assets** (`asset_search` and `asset_fetch` query only Poly Haven and ambientCG public REST JSON APIs—strictly CC0 1.0, never 3D Warehouse—download into a user-specified folder, keep `source_url`, `author`, and `licence` in component `saie_asset` attributes and `manifest.json`, and convert 3D meshes to `.skp` via `file_import_mesh`).

### Use Live SketchUp Mode (bridge-backed tools) when:
- **Creating, modifying, or deleting geometry** in SketchUp (`build_live`, `create_wall`, `cut_opening`, `cut_openings`, `create_slab`, `create_roof`, `place_component`, `create_primitive`, `batch_operations`, `upsert_material`, `upsert_layer`, `undo`).
- **Controlling the camera, selection, or isolation** (`orbit_view`, `zoom_extents`, `set_camera`, `select_entity`, `isolate_entity`, `show_all`).
- **Seeing the model visually** (`view_snapshot` for inline AI inspection, `capture_view`, `capture_canonical`, `capture_hq_render`, `start_live_view`, `generate_walkthrough`).
- **Reading/writing live BIM attributes or checking the open model for clashes** (`set_entity_attribute`, `set_entity_attributes_bulk`, `find_entities_by_attribute`, `detect_clashes`).
- **Verifying what you built directly from the saved `.skp` bytes** (`verify_saved`: saves a temporary `.skp` copy through the bridge, parses it with OpenSKP, and compares placed definition counts, materials, tags, and bounds within a tolerance).
- **Saving or opening files inside SketchUp** (`new_file`, `open_file`, `save_file`, `save_as`). When `new_file` or `open_file` answers `unsaved_changes`, ask the user; send `discard_changes` only after they said so.

---

## 5. Working with SAIE's Live Tools

### Coordinate System and Conventions
- **Units:** Millimeters (`mm`), right-handed Z-up (`+X` = East/width, `+Y` = North/depth, `+Z` = Up/height). Origin `(0, 0, 0)` is the bottom-left corner of the plan.
- **Wall centerlines:** 2D points `[[x1, y1], [x2, y2]]` at `z = 0`. `offset_mm` for openings is measured from the **start** point of the wall's centerline; `offset_mm + width_mm` must be strictly less than the wall length, leaving at least 300 mm clearance from corners unless drawings require otherwise.
- **Roof footprints:** 2D polygon `[[x1, y1], ...]` lifted via `base_z_mm` (normally equal to wall height).
- **Stable `ai_id` naming:** Always assign clear, unique `ai_id` values (e.g., `SLAB_GF`, `W_SOUTH`, `W_INT_1`, `DOOR_FRONT`, `WIN_LIVING_1`, `ROOF_MAIN`, `MAT_WALL`). Never leave `ai_id` blank.

### Disciplined Modelling Loop: Look First → Reuse Ladder → Plan → Named Steps → Verify & See
1. **Look first & follow the reuse ladder** (full guide in [docs/OPTIONAL_GENERATORS.md](../../docs/OPTIONAL_GENERATORS.md)):
   - On an existing file on disk: call `file_info`, then `file_tree` (paged with `limit` and `offset` on large models), then `file_inspect` or `file_quantities`, and call `file_view` (e.g. `iso_se` and `top` with `cut_z_mm`) to inspect it visually without SketchUp.
   - On a live SketchUp session: call `ping` or `scene_summary` (and `deep_scan` with `limit`/`offset` if large), plus `view_snapshot` to see what is currently in the viewport.
   - **Rung 1 — Library & CC0 assets first (before modelling an object, search the library):** if the user has a local `.skp` component folder, run `library_index(folder)` (cached across runs) and `library_search(query, folder=...)` with word keywords and target width/depth/height bounds so you can reuse an existing component via `place_component(definition_path=...)` instead of modelling it from scratch. Never assume or scan a default folder—use the folder the user specifies. If no local component fits, check CC0 public sources (`asset_search` / `asset_fetch` for Poly Haven and ambientCG only).
   - **Rung 2 — Native SAIE / SketchUp tools second:** in an open SketchUp use `build_live` with a `file_build` plan, or for small changes the single tools (`create_wall`, `cut_openings`, `create_slab`, `create_roof`, `create_primitive`, `batch_operations`) or offline `file_build` for clean architectural and prismatic geometry.
   - **Rung 3 — External generator + `file_import_mesh` last:** only use an outside generator when neither Rung 1 nor Rung 2 fits; import its uncompressed `.glb`/`.gltf`/`.obj` with `file_import_mesh` and verify bounds and face counts with `file_info` / `file_inspect`. See [docs/OPTIONAL_GENERATORS.md](../../docs/OPTIONAL_GENERATORS.md) for generator boundaries (Sculta is GPL-3.0 and never bundled/imported; `manifold3d` and `build123d` are Apache-2.0 optional future extras only).
2. **Plan before mutating:** Write down coordinates, wall centerlines, opening offsets, heights, tags, materials, saved scenes (for roof-off / floor-off inspection; a floor plan or section with `cut`), and stable names (`ai_id` in live mode, definition/instance names in file mode) before creating geometry. Verify opening offsets fit inside wall spans.
3. **Build in named, ordered steps:**
   - **Live SketchUp mode** (prefer `batch_operations` for related groups of ops when clean):
     - Ground slab (`create_slab`)
     - Exterior walls first, then interior partitions (`create_wall`)
     - Openings (`cut_opening` for one opening, or `cut_openings` to cut multiple openings on the same wall in a single boolean subtract via `ops.opening.batch_cut`; pass `generate_frame="door"` or `"window"` to build aligned frames in the wall's local coordinate transform)
     - Door/window components (`place_component`)
     - Roof (`create_roof` with `base_z_mm` set to wall head height)
     - Tags/layers (`upsert_layer`, `assign_layer`), materials (`upsert_material`, `assign_material`), and BIM attributes (`set_entity_attributes_bulk`)
   - **Offline file mode (without SketchUp):**
     - Group repeated parts as reusable definitions, put each storey and major system on its own tag (e.g., `Site`, `Ground Floor`, `Upper Floor`, `Roof`), and define saved scenes with `hidden_layers` for roof-off and floor-off views.
     - Build the `.skp` with `file_build` (or `saie file build`) and use `file_import_mesh` for any external mesh component.
4. **Check, look, fix, and look again — with BOTH data and pictures:**
   - **Live SketchUp mode:**
     - Call `verify_model` with all expected `ai_id` values and `deep_scan` (or `detect_clashes`) to verify geometry, bounds, solid status, and overlap freedom.
     - At major milestones, call `verify_saved` with your expected definition instance counts, materials, tags, and bounds to independently cross-check a freshly saved `.skp` copy through OpenSKP.
     - Call `view_snapshot` (inline image) or `capture_view(preset="iso")` / `capture_canonical` to visually confirm openings cut cleanly, roof sits flush at `base_z_mm`, front/back colours face the right way, and no element floats or collides.
   - **Offline file mode (build → look → fix → look again):**
     - **Inspect data:** run `file_info`, `file_quantities`, and `file_tree` (or `file_inspect` on key definitions) to confirm bounds, closed-solid status, instance counts, materials, and tags.
     - **Look at the model from multiple angles:** call `file_view` (or `saie file view`) for exterior corners (`iso_se`, `iso_nw`), elevations (`front`, `back`, `left`, `right`), floor plans (`top` with `cut_z_mm`), saved scenes (`scene="Roof off"` / `scene="Ground floor"`), and tag cutaways (`hide_tags=["Roof", "Upper Floor"]`) so every room, opening, stair, and roof junction is actually seen—not assumed.
     - **Check what a picture hides:** call `file_check` (through the group `check`, or `saie file check`). It lists objects that overlap, objects that float and walls that hover above their support. Decide for each whether it is meant. Check the finished model without `ignore_tags`: only the status `ok` means that everything was checked and nothing was found. If you did leave a tag out, tell the user which one and what `ignored` says it hides.
     - **Check that a person can use it:** call `file_walk` (group `check`, or `saie file walk`). It walks every stair and reports holes in the floor, walls in the way, low headroom and unequal steps. Compare its list with the stairs you built: one that is missing was not walked. Then give it your own lines with `walks`: from the entrance to every room, with closed doors in `ignore_tags`.
     - **Check that the frame fits the building:** when there is a timber or steel frame, call `frame_check` (group `check`, or `saie file frame building.skp frame.skp`). It lists walls without a frame, parts outside, openings without a header and sheets over the stair. It says nothing about strength.
     - **Fix and look again:** whenever a picture shows a defect (floating part, reversed face colour, blocked opening, slab edge showing through a facade, misaligned roof, missing interior piece, or a texture of the wrong size or direction), fix the plan, rebuild with `overwrite=True` (`--overwrite`), and re-run `file_view` on the affected views until every view is clean.
5. **Respect safety defaults:** `execute_ruby` is disabled by default; prefer declarative tools and only use raw Ruby if the user explicitly opted in and no standard tool covers the operation.

### Live Build Show Recipe (Offline Part Files + Batched Live Placement)
When the user wants to **watch** a complex structure assemble live in SketchUp:
1. Build each modular sub-assembly (wall frame, truss, panel, furniture piece) as its own clean `.skp` file offline using `file_build` (and verify it with `file_view` and `geometry_check` warnings first).
2. Place those part files one by one into the live SketchUp viewport using `batch_operations` (`ops.batch`) combining `view.set_camera` + `ops.component.place` + `ops.layer.assign` so the user watches each step land in place in real time.
3. **Definition count note:** SketchUp creates a separate component definition for each loaded `.skp` file. If the same steel or timber profile appears inside many separate part files, it becomes one definition per file (for example, 255 definitions instead of 146). When minimizing definition count matters, reuse one loaded component definition with multiple `ops.component.place` calls or build the full assembly into a single `.skp` with shared definitions.
