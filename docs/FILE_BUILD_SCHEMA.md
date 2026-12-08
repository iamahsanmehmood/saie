# `file_build` Geometry Plan Schema

Reference for the JSON plan accepted by the `file_build` MCP tool (`su_mcp_bridge.core.file_mode.file_build`) and `saie file build <plan.json> <out.skp>`.

Machine-readable JSON Schema (Draft 2020-12): [docs/file_build_plan.schema.json](file_build_plan.schema.json).

---

## Design & Scope

`file_build(plan, out_path, overwrite=False)` writes a complete native SketchUp (`.skp`) file directly on disk using OpenSKP's public writer (`openskp.create_vff()` or `openskp.create()`), with **no SketchUp instance running**.

- **Pure geometry contract:** A plan declares explicit materials, tags, reusable definitions, placed instances with transforms, faces (including inner cutout holes), optional scenes, and optional attribute dictionaries. It does **not** automatically frame walls, size members, or apply domain-specific generation rules.
- **Fast large-model authoring:** Because reusable components are defined once and placed via lightweight transform instances, an agent can emit thousands of members in a single tool call and then inspect (`file_info`, `file_quantities`, `file_tree`), export (`file_export`), or open (`open_file`) the resulting `.skp`.
- **Fail-fast validation:** The entire plan is validated before creating directories or writing bytes. Unknown keys, non-finite numbers (`NaN` / `Infinity`), faces or holes with fewer than 3 points, unknown material/tag/definition references, singular transforms, and cyclic definition nesting all return clear JSON-path error messages.
- **Overwrite safety:** `file_build` refuses to overwrite an existing file at `out_path` unless `overwrite=True` (or `--overwrite` in CLI) is explicitly passed.

---

## Top-Level Fields

| Field | Type | Default | Description |
|---|---|---|---|
| `units` | `"mm"` \| `"m"` \| `"in"` | `"mm"` | Coordinate unit for all `points`, `holes`, `translation`, `eye`, `target`, and `ortho_height`. Converted internally to SketchUp inches (`1 in = 25.4 mm`). |
| `format` | `"vff"` \| `"classic"` | `"vff"` | Target `.skp` container: `"vff"` (SketchUp 2021+, default) or `"classic"` (SketchUp 2017). |
| `attributes` | `{dict_name: {key: val}}` | `{}` | Optional model-level attribute dictionaries. |
| `materials` | `list[Material]` | `[]` | Named materials with `color` (`[r, g, b]`, `[r, g, b, a]`, or `"#RRGGBB"`) and optional `opacity` (`0.0–1.0`). |
| `tags` | `list[str \| Tag]` | `[]` | Named tags (layers). Each item may be a plain string or `{name, color?, hidden?, attributes?}`. `"Layer0"` always exists implicitly. |
| `definitions` | `list[Definition]` | `[]` | Reusable component or group definitions. May reference other definitions acyclically in any order (emitted in topological order automatically). |
| `faces` | `list[Face]` | `[]` | Optional root-level loose faces. |
| `instances` | `list[Instance]` | `[]` | Root-level placed instances referencing declared `definitions`. |
| `scenes` | `list[Scene]` | `[]` | Optional saved camera scenes. |

At least one root `face` or one root `instance` is required, and every declared `definition` must contain at least one `face` or one child `instance`.

---

## Object Specifications

### Material
```json
{ "name": "Steel", "color": [150, 160, 170], "opacity": 1.0 }
```
- Required: `name` (unique non-empty string), `color` (`[r, g, b]` / `[r, g, b, a]` ints 0–255, or hex string `"#RRGGBB"` / `"RRGGBB"` / `"#RRGGBBAA"`).
- Optional: `opacity` (`0.0 <= opacity <= 1.0`), `attributes`.

### Tag
```json
{ "name": "Studs", "color": [90, 140, 200], "hidden": false }
```
Or simply `"Studs"` as a string inside `tags`. `"Layer0"` is built in.

### Face
```json
{
  "points": [[0, 0, 0], [4000, 0, 0], [4000, 3000, 0], [0, 3000, 0]],
  "holes": [[[1000, 1000, 0], [1000, 2000, 0], [2000, 2000, 0], [2000, 1000, 0]]],
  "material": "Concrete",
  "back_material": "Concrete",
  "tag": "Slab"
}
```
- `points`: required array of at least **3** finite `[x, y, z]` points.
- `holes`: optional array of inner cutout loops, each with at least **3** finite `[x, y, z]` points.
- Optional flags: `material`, `back_material`, `tag`, `hidden`, `soft_edges`, `smooth_edges`, `hidden_edges`, `auto_triangulate`, `attributes`.
- *SketchUp tagging best practice:* leave raw faces on `"Layer0"` (omit `face.tag`) and assign `tag` on enclosing group/component `instances`. OpenSKP writes face layer references into the `.skp` file, and its reader resolves tag names on instances (used by `file_quantities` and `file_tree`).

### Instance
```json
{
  "definition": "Stud_C90",
  "name": "Stud_001",
  "translation": [600, 0, 2],
  "rotation": { "axis": [0, 0, 1], "angle_deg": 90 },
  "scale": [1.0, 1.0, 1.0],
  "material": "Steel",
  "tag": "Studs"
}
```
- `definition`: required name of a definition declared in `plan.definitions`.
- `translation`: optional `[tx, ty, tz]` in plan units (default `[0, 0, 0]`).
- Linear transform (choose **either** `matrix3x3` **or** `rotation`/`scale`, never both):
  - `matrix3x3`: 9 finite numbers in **row-major** order `[m00, m01, m02, m10, m11, m12, m20, m21, m22]` (or nested 3×3 `[[...], [...], [...]]`). Must be non-singular (`|det| > 1e-12`).
  - `rotation`: `{"axis": [ax, ay, az], "angle_deg": degrees}` (non-zero axis, right-hand rule).
  - `scale`: non-zero uniform number or `[sx, sy, sz]` (composed as `R @ diag(sx, sy, sz)` when combined with `rotation`).
- Optional: `name`, `material`, `tag`, `hidden`, `attributes`.

### Definition
```json
{
  "name": "Wall_Panel_1",
  "is_group": true,
  "faces": [],
  "instances": [ ... ],
  "attributes": { "bim": { "role": "wall_panel" } }
}
```
- Required: `name` (unique non-empty string) and at least one `face` or one child `instance`.
- Optional: `is_group` (`false` = component, `true` = group), `always_faces_camera`, `shadows_face_sun`, `faces`, `instances`, `attributes`.
- Definitions may reference other definitions in any order; cyclic chains (`A -> B -> A`) are rejected during validation.

### Scene
```json
{
  "name": "IsoView",
  "eye": [6000, -6000, 4000],
  "target": [2500, 0, 1200],
  "up": [0, 0, 1],
  "perspective": true,
  "fov": 35.0,
  "hidden_tags": ["Helpers"]
}
```

---

## Minimal Complete Example

```json
{
  "units": "mm",
  "format": "vff",
  "materials": [
    { "name": "Concrete", "color": [160, 160, 160] },
    { "name": "Steel", "color": "#5A6978" }
  ],
  "tags": ["Slab", "Columns"],
  "definitions": [
    {
      "name": "Post_100x100",
      "faces": [
        { "points": [[0,0,0], [0,100,0], [100,100,0], [100,0,0]] },
        { "points": [[0,0,2400], [100,0,2400], [100,100,2400], [0,100,2400]] },
        { "points": [[0,0,0], [100,0,0], [100,0,2400], [0,0,2400]] },
        { "points": [[0,100,0], [0,100,2400], [100,100,2400], [100,100,0]] },
        { "points": [[0,0,0], [0,0,2400], [0,100,2400], [0,100,0]] },
        { "points": [[100,0,0], [100,100,0], [100,100,2400], [100,0,2400]] }
      ]
    }
  ],
  "faces": [
    {
      "points": [[0,0,0], [4000,0,0], [4000,3000,0], [0,3000,0]],
      "holes": [[[1500,1000,0], [1500,2000,0], [2500,2000,0], [2500,1000,0]]],
      "material": "Concrete",
      "tag": "Slab"
    }
  ],
  "instances": [
    { "definition": "Post_100x100", "name": "Post_1", "translation": [0, 0, 0], "material": "Steel", "tag": "Columns" },
    { "definition": "Post_100x100", "name": "Post_2", "translation": [3900, 0, 0], "material": "Steel", "tag": "Columns" }
  ]
}
```
