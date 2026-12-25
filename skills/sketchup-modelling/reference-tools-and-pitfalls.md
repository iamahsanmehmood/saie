# SketchUp Tools, Pitfalls & SAIE Reference

Companion reference for `skills/sketchup-modelling/SKILL.md`.

---

## 1. Native SketchUp Tools and Structural Effects

| SketchUp Tool | Structural Effect on the Model | Watch-Out |
|---|---|---|
| **Line / Rectangle / Circle / Arc** | Adds loose edges and coplanar faces inside the active context; auto-splits intersecting loose edges | Drawing outside a group merges new edges into existing loose geometry |
| **Push/Pull** | Extrudes one planar face along its normal into a 3D volume | Pushing against a non-parallel face will not cut through; pulling a face inside-out leaves reversed normals |
| **Follow Me** | Sweeps a 2D face profile along an edge path | Small radii (< 1 mm segments) can drop tiny faces due to SketchUp's vertex-merge tolerance (~0.001 in) |
| **Move / Rotate** | Updates an instance's 4×4 transform; on loose geometry, drags connected edges/faces | Accidentally moving a loose edge skews adjacent walls/floors |
| **Scale / Flip** | Updates an instance's transform; scaling by `-1` mirrors it (`det < 0`) | Non-uniform scaling distorts material texture tiling unless definition is scaled inside edit mode |
| **Offset** | Creates a parallel coplanar loop inside or outside a face | Produces inner loops (holes) if the inner face is deleted |
| **Make Group** | Wraps selection into a unique container (`is_group = True`) | Unnamed groups appear as generic `Group#N` in `file_tree` |
| **Make Component** | Creates a shared `Definition` + placed `Instance` | Editing one instance edits all copies; use *Make Unique* only when intentional |
| **Explode** | Dissolves a group/component into loose geometry in the parent context | Unpainted faces inherit the exploded container's material; untagged faces inherit the container's tag |
| **Solid Tools** (`Union`, `Subtract`, `Trim`, `Intersect`, `Outer Shell`) | Boolean operation between two closed manifold solids | Fails if either solid has stray edges, holes, internal faces, or nested groups; turns components into groups |
| **Paint Bucket** | Assigns a material to a face's front/back or to a container instance | Painting a container hides face-level overrides; back-painted faces can still look painted in viewport while normals are reversed |
| **Tags (Layers) panel** | Toggles visibility of assigned entities | Assigning raw edges/faces to tags causes invisible sticky interactions |
| **Section Plane** | Adds a visual cut plane scoped to its active editing context | Does not split or delete geometry; only affects display and scenes |
| **Tape Measure / Guides** | Adds construction lines and points (guides) | Guides expand `bounds` unless deleted or hidden; they have no area or volume |
| **Purge Unused** | Removes unplaced definitions, unused materials, tags, and styles | Unplaced definitions still appear in `file_info.counts.definitions` until purged |

---

## 2. Diagnosing Model Faults with SAIE Tools

| Fault | How to Detect in File Mode | How to Detect in Live Mode | Fix Strategy |
|---|---|---|---|
| **Loose geometry at root** | `file_info`: high `root_faces` / `root_edges` alongside few `instances`; `file_inspect(path, "root")` | `scene_summary` shows low `ai_entity_total` while `view_snapshot` shows lots of geometry | Wrap distinct elements into named groups/components |
| **Non-manifold solid** | `file_tree`: `is_solid: false`; `file_quantities`: container absent from `solid_volumes` | `deep_scan`: `is_solid: false`, `volume_mm3: 0` | Remove nested containers, stray edges, internal partition faces, and close boundary gaps |
| **Mirrored instance (`det < 0`)** | `file_tree`: determinant of upper-left 3×3 of `world_matrix_mm` is negative | Visual shading inversion or negative solid volume | Replace mirror with proper rotation or orient faces outward inside a dedicated definition |
| **Broken component reuse** | `file_quantities`: `instance_counts_by_definition` shows many `count: 1` definitions with identical sizes (`Box`, `Box#1`, `Box#2`) | `deep_scan`: inflated `definitions_count` | Reuse one shared component definition across identical placements |
| **Heavy model in a small file** | `file_build` / `file_info`: `weight.heavy`, causes in `weight.heaviest` (a detailed part with many copies) | Slow orbiting | Simplify that component, for example a texture instead of modelled bars, unless the detail is wanted |
| **Missing tags / flat hierarchy** | `file_info`: `tags` has only `["Layer0"]`; `file_tree`: `max_depth_seen: 0` and generic names | `scene_summary`: single layer `Layer0` | Create semantic tags (`upsert_layer`) and assign groups/components (`assign_layer`) |
| **Unexpected overlaps / clashes** | Compare `bounds_mm` in `file_tree` | `detect_clashes(tolerance_mm=1.0)` | Adjust wall centerlines, slab Z elevation, or component placement |

---

## 3. SAIE Default Residential Dimensions & Naming Reference

Use these **only as stated defaults** when a user prompt does not specify dimensions (always follow project drawings when drawings are provided):

| Element | Default (mm) | Notes |
|---|---|---|
| Exterior wall thickness | 200 | Typical insulated / cavity residential wall |
| Interior partition thickness | 100 | Non-load-bearing framed + lined wall |
| Single-storey wall height | 2800–3000 | Floor-to-ceiling / top-of-wall |
| Standard door opening | 900 W × 2100 H, sill 0 | Keep ≥ 300 mm from wall corner |
| Standard window opening | 1200 W × 1200 H, sill 900 | Large window: 1800 W × 1500 H, sill 750 |
| Roof overhang (eaves) | 500 | Beyond exterior wall face |
| Hallway clear width | ≥ 1200 | Minimum circulation width |

### Recommended `ai_id` Prefixes
- **Slabs:** `SLAB_GF`, `SLAB_L1`, `SLAB_CEILING`
- **Exterior walls:** `W_SOUTH`, `W_NORTH`, `W_EAST`, `W_WEST` (or `W_EXT_1`, ...)
- **Interior partitions:** `W_INT_1`, `W_INT_2`, ...
- **Openings:** `DOOR_FRONT`, `DOOR_BED1`, `WIN_LIVING_1`, `WIN_BED1_1`
- **Roofs:** `ROOF_MAIN`, `ROOF_GARAGE`
- **Materials / Layers:** `MAT_WALL`, `MAT_ROOF`, `MAT_FLOOR`, `MAT_GLASS`; layers by storey/discipline (`GF_Walls`, `Roof`, `Openings`)

### Known Live-Bridge Caveats
- **Sequential boolean cuts on one wall:** Cutting a second or third opening into the same wall group can occasionally fail in SketchUp's boolean engine (see `docs/LIMITATIONS.md`). Check each cut with `verify_model` and `view_snapshot`, or keep long multi-opening elevations segmented cleanly.
- **Large models:** Always pass `limit` and `offset` on `deep_scan` and `file_tree` (e.g., `limit=50`) instead of fetching thousands of entities in one response.
