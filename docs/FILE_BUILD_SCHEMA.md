# `file_build` Geometry Plan Schema

Reference for the JSON plan accepted by the `file_build` MCP tool (`su_mcp_bridge.core.file_mode.file_build`) and `saie file build <plan.json> <out.skp>`.

Machine-readable JSON Schema (Draft 2020-12): [docs/file_build_plan.schema.json](file_build_plan.schema.json).

---

## Design & Scope

`file_build(plan, out_path, overwrite=False)` writes a complete native SketchUp (`.skp`) file directly on disk using OpenSKP's public writer (`openskp.create_vff()` or `openskp.create()`), with **no SketchUp instance running**.

- **Pure geometry contract:** A plan declares explicit materials, tags, reusable definitions, placed instances with transforms, faces (including inner cutout holes), ready-made [building parts](#building-parts-parts), optional scenes, and optional attribute dictionaries. It does **not** automatically frame walls, size members, or check a building code.
- **Fast large-model authoring:** Because reusable components are defined once and placed via lightweight transform instances, an agent can emit thousands of members in a single tool call and then inspect (`file_info`, `file_quantities`, `file_tree`), export (`file_export`), or open (`open_file`) the resulting `.skp`.
- **Fail-fast validation:** The entire plan is validated before creating directories or writing bytes. Unknown keys, non-finite numbers (`NaN` / `Infinity`), faces or holes with fewer than 3 points, collinear/self-intersecting faces, non-coplanar vertices (unless `auto_triangulate=true` without holes), holes outside/crossing the outer boundary or overlapping each other, invalid shape/array/texture inputs, unknown material/tag/definition references, singular transforms, and cyclic definition nesting all return clear JSON-path error messages reported in the plan's declared `units`.
- **Display units:** `units` (`"mm"`, `"m"`, `"in"`) both scales plan coordinates internally to SketchUp inches and configures the output `.skp` model's SketchUp display units (`Millimeter`, `Meter`, `Inches`) for both `"vff"` and `"classic"` formats.
- **Overwrite safety & dry-run:** `file_build` refuses to overwrite an existing file at `out_path` unless `overwrite=True` (or `--overwrite` in CLI) is explicitly passed. Pass `dry_run=True` (or `--dry-run` on CLI, with optional `out_path`) to validate all geometry, shapes, textures, and references without writing any file.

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
| `shapes` | `list[Shape]` | `[]` | Optional root-level ready-made parametric solid shapes (`box`, `extrude`, `cylinder`, `cone`, `sphere`, `revolve`, `sweep`, `member`). |
| `parts` | `list[Part]` | `[]` | Ready-made building parts: walls with doors, windows and openings, floors, roofs, stairs and railings. See [Building parts](#building-parts-parts). |
| `instances` | `list[Instance]` | `[]` | Root-level placed instances referencing declared `definitions` (each optionally expanded via `array`). |
| `scenes` | `list[Scene]` | `[]` | Optional saved camera scenes. |

At least one root `face`, `shape`, `part`, or `instance` is required, and every declared `definition` must contain at least one `face`, `shape`, `part`, or child `instance`.

---

## Object Specifications

### Material
```json
{ "name": "Steel", "color": [150, 160, 170], "opacity": 1.0 }
```
Textured material (real tile size in millimeters; mapped cleanly onto all `shapes` using metric `front_uv` coordinates):
```json
{
  "name": "Brick",
  "texture": { "path": "textures/brick.png", "width_mm": 600, "height_mm": 300 },
  "opacity": 1.0
}
```
- Required: `name` (unique non-empty string) plus at least one of `color` (`[r, g, b]` / `[r, g, b, a]` ints 0–255, or hex string `"#RRGGBB"` / `"RRGGBB"` / `"#RRGGBBAA"`) or `texture` (`{"path": ..., "width_mm"?: number, "height_mm"?: number}`).
- Note on `texture`: supports PNG and JPEG for `"vff"` (and PNG, JPEG, or TIFF for `"classic"`). Relative `path` values resolve relative to `plan_path`'s directory when `plan_path` is used. If only one of `width_mm` or `height_mm` is omitted, it is derived from the image aspect ratio; if both are omitted, `width_mm` defaults to `1000.0` preserving aspect ratio.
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
- `points`: required array of at least **3** finite `[x, y, z]` points. **Faces must be flat (coplanar):** every vertex in `points` and `holes` must lie in the fitted plane (unless `auto_triangulate=true` is set without holes).
- **Point winding order (which way round):** list `points` **counter-clockwise (CCW)** when looking at the **front face** from outside the solid (right-hand rule: curling fingers in vertex order points the thumb out of the front face).
- `holes`: optional array of coplanar inner cutout loops strictly inside the outer polygon (must not cross the outer boundary or intersect each other), each with at least **3** finite `[x, y, z]` points.
- Optional edge & triangulation flags:
  - `soft_edges` (default `false`): hides newly created boundary edges in SketchUp's wireframe display and groups connected faces into a single surface for selection.
  - `smooth_edges` (default `false`): blends vertex normals across newly created shared edges so curved tessellated meshes shade smoothly instead of faceted.
  - `hidden_edges` (default `false`): sets SketchUp's edge hidden flag on newly created edges.
  - `auto_triangulate` (default `false`): subdivides non-planar or complex boundaries into triangles during `.skp` writing (cannot be combined with `holes`).
- Optional metadata/visibility: `material`, `back_material`, `tag`, `hidden`, `attributes`.
- *SketchUp tagging best practice:* leave raw faces on `"Layer0"` (omit `face.tag`) and assign `tag` on enclosing group/component `instances`. OpenSKP writes face layer references into the `.skp` file, and its reader resolves tag names on instances (used by `file_quantities` and `file_tree`).

### Shape (`shapes` array in root or `definition`)
Ready-made parametric solids expanded into exact closed manifold meshes with outward-wound faces, shared canonical vertices, soft/smooth curved seams (with sharp cap rims), and metric texture `front_uv` pins. All common keys `material`, `back_material`, `tag`, `hidden`, `attributes` are optional on every shape.

- **`box`**: `{"type": "box", "origin"?: [x,y,z], "size": [dx,dy,dz], "centered"?: false}` or `{"type": "box", "min": [x0,y0,z0], "max": [x1,y1,z1]}`.
- **`extrude`**: any flat outline in `points` (2D `[[u,v], ...]` with `plane?: "xy"|"xz"|"yz"` and `origin?: [x,y,z]`, or 3D coplanar `[[x,y,z], ...]`), optional `holes`, along either `vector: [vx,vy,vz]` (oblique allowed) or `height` (+ optional `direction`), with optional `smooth?: true`, `smooth_angle_deg?: 35`.
- **`cylinder`**: `{"type": "cylinder", "radius": r, "height": h, "origin"?: [0,0,0], "axis"?: [0,0,1], "segments"?: 24, "smooth"?: true}` or endpoints `"start": [x0,y0,z0], "end": [x1,y1,z1]`.
- **`cone`**: truncated frustum or pointed cone with `radius` / `bottom_radius`, optional `top_radius` (default `0`), `segments` (default `24`), `smooth` (default `true`), and either `height`/`origin`/`axis` or `start`/`end`.
- **`sphere`**: `{"type": "sphere", "radius": r, "center"?: [0,0,0], "segments"?: 24, "rings"?: 12, "smooth"?: true}`.
- **`revolve`**: profile (`[[r, h], ...]` with `r >= 0`, or coplanar half-plane 3D points) revolved around `origin` + `axis` by `angle_deg` (`0 < angle_deg <= 360`, default `360`; `start_angle_deg` optional, `segments` default `24`, `smooth` default `true`). Partial revolves `< 360` include sharp start/end caps.
- **`sweep`**: cross-section (`radius` + optional `segments` default `16`, or 2D `profile` `[[u,v], ...]` + optional `holes`) swept cleanly without twist along 3D `path` (`>= 2` points; `closed?: false`, `up?: [x,y,z]`, `smooth`).
- **`member`**: a straight beam, column or stud with a **named standard section**: `{"type": "member", "section": "IPE 200", "start": [0,0,3000], "end": [4000,0,3000], "align"?: "top", "roll_deg"?: 0, "up"?: [0,0,1]}`. See [Named sections](#named-sections).

#### Named sections

| Write | Section |
|---|---|
| `IPE 200`, `HEA 200`, `HEB 200`, `HEM 200` (also `HE 200 A`) | European I and H sections, EN 10365 |
| `UPE 200`, `UPN 200` | Channels with parallel (EN 10365) and tapered flanges (DIN 1026-1) |
| `L 100x100x10` | Angle in mm. Common equal angles have their EN 10056-1 radii, other sizes have sharp corners |
| `SHS 100x5`, `RHS 200x100x8`, `CHS 114.3x5` | Square, rectangular and round tubes in mm, any size (EN 10210-2 corner radii) |
| `W8x31` | 37 common US wide-flange sections, AISC |
| `HSS6x6x1/4`, `HSS6.625x0.280`, `L4x4x1/4` | US tubes (wall drawn at 0.93 of nominal, as AISC does) and angles (sharp corners), in inches |
| `600S162-54`, `600T125-54` | Cold-formed stud and track by SSMA name, drawn at design thickness: 33 mil = 0.879 mm, 43 = 1.146, 54 = 1.438, 68 = 1.811, 97 = 2.583. A track is named by its inside depth: `600T` is 152.4 mm between its flanges, plus two walls outside, so a `600S` stud fits into it |
| `C 150x50x15x1.5` | Lipped channel: depth, flange, lip, thickness in mm |
| `2x6`, `RECT 45x195` | US lumber at its real dry size, and any rectangle (width x depth, mm) |

- Section sizes are fixed by the name; only `start` and `end` use the plan's units. An unknown name fails before anything is written, and the error lists the nearest sizes.
- Looking from `start` to `end`, the section stands with its depth along `up` (default `[0,0,1]`; for a vertical member `[0,1,0]`). Channels, studs and tracks open to the right, which is the direction `(end - start) x up`; an angle has its corner at the bottom left. `roll_deg` turns the section clockwise around the member, seen from `start`.
- Wall tracks: for a wall running along +Y, `"up": [-1,0,0]` makes the bottom track open upwards and `"up": [1,0,0]` makes the top track open downwards. Along +X, use `[0,1,0]` and `[0,-1,0]`.
- `align` says which point of the section runs along the line: `center` (default, the middle of its bounding box, not its centre of gravity), `top`, `bottom`, `left`, `right`, or a corner such as `top-left`. These sides belong to the section, so they turn with `up` and `roll_deg`. A beam under a floor is `"align": "top"` with the line at the underside of the floor.
- Ends are cut square, also on a sloping member, so a brace drawn between two centre points runs a little past them: shorten it where it meets a column.
- Use one definition per member. A definition that is exactly one `member` gets a `saie_member` attribute dictionary with `section`, `standard`, `length_mm`, `kg_per_m` and `mass_kg` (no mass for timber). The mass uses the published or nominal weight per metre, without end cuts or holes.
- The sections give shape and weight, not strength: an engineer chooses the size.

### Building parts (`parts`)

Describe walls, windows, doors, floors, roofs, stairs and railings by their real sizes and let `file_build` work out the geometry. **Parts are shortcuts, not limits:** `parts`, `shapes`, `faces` and `instances` can be mixed freely in one plan. When no part fits what you want (curved, leaning, stepped, sculpted), build that piece from `shapes` (`extrude` any outline with any holes, `sweep`, `revolve`) or from single `faces`, and keep parts for the rest. Use `parts` in the plan itself, or in a `definition` to place the same storey several times.

```json
{
  "units": "mm",
  "materials": [{ "name": "Render", "color": "#EDE8DC" }, { "name": "Paint", "color": "#F7F5F0" }],
  "parts": [
    {
      "type": "wall", "name": "Outside walls",
      "path": [[0, 0], [9000, 0], [9000, 6000], [0, 6000]], "closed": true, "line": "outside",
      "thickness": 200, "height": 2700, "material": "Render", "inside_material": "Paint",
      "openings": [
        { "kind": "door", "segment": 1, "at": 1000 },
        { "kind": "window", "segment": 1, "at": 3500, "width": 1800, "height": 1200, "sill": 900 },
        { "kind": "window", "segment": 2, "at": "center" },
        { "kind": "window", "at": [2000, 6000] }
      ]
    },
    { "type": "wall", "name": "Inside wall", "path": [[6000, 0], [6000, 6000]], "thickness": 100, "height": 2700,
      "openings": [{ "kind": "door", "at": 2500, "width": 800 }] },
    { "type": "floor", "outline": "Outside walls", "thickness": 200 },
    { "type": "roof", "form": "hip", "outline": "Outside walls", "pitch_deg": 25, "overhang": 500 }
  ]
}
```

**Wall.** One closed solid along the whole path, with mitred corners. Required: `path` (`[x, y]` points), `thickness`, and `height` or `up_to`.
- `closed: true` joins the last point to the first; do not repeat the first point.
- `line` says which face of the wall your points are on: `center` (default), `outside` or `inside` for a closed wall, `left` or `right` (walking along the path) for an open one.
- The **front** is the outside of a closed wall. For an open wall it is the right-hand side walking along the path, or `"front": "left"`. `material` covers the wall, `inside_material` the side away from the front and the room side of window reveals.
- `"up_to": "Roof"` instead of `height` ends the wall at the underside of the roof with that name, whatever its shape: gable walls, walls under a sloping roof, inside walls up to the ridge. The wall may taper to nothing at an eave.
- **Gables in another material:** two walls with the same `path`, `line` and `thickness`: the lower one with `"height": 2600`, the upper one with `"base": 2600, "up_to": "Roof"` and its own `material`. The upper one also closes the wedge between the lower wall and the slope along the eaves.
- **Rounded corners:** `corner_radius` rounds the line your points are on, one number for every corner or a list with one for each path point (`0` stays sharp). Segments keep their numbers, and `at` is still measured from the path point. On the inner side of a radius smaller than the wall is thick the corner stays sharp.
- `base` is the height of the wall's foot and of the finished floor beside it (default `0`).
- `cover_below` extends the wall down below `base`, to hide the edge of the floor slab. End the slab at the wall's inside face; a `floor` with the wall's name as `outline` does.
- **Walls that meet:** draw walls that turn a corner as one wall with a longer path. An open wall that ends inside another wall is shortened to that wall's face when that wall (or two walls on top of each other) is at least as high, so an inside wall can simply run to the centre line of the outside wall. The reply lists this in `notes`. Walls that still overlap give a `warning`.

**Opening** (in `openings`). `kind` is `door`, `window` or `opening` (only the hole).
- `segment`: `1` runs from path point 0 to point 1, `2` from 1 to 2, and so on (not needed when there is only one). `at`: distance from the start of that segment, on your path line, to the near edge of the opening, or `"center"`.
- Often easier: `"at": [x, y]`, the middle of the opening as a point on the wall in plan coordinates. It needs no `segment`.
- `width`, `height`, `sill` (height of the lower edge above `base`). `width` and `height` are the hole in the wall, so the frame (50 mm on each side, or your `frame_width`) is inside them: a 1000 mm door leaves about 890 mm between the frames. Defaults: door 900 x 2100 at the floor, window 1200 x 1200 with sill 900. A plain opening needs its width and height. Defaults that were used are listed in `notes`.
- Leave at least 10 mm of wall beside, above and between openings. For an opening up to the top, end the wall there and start another.
- Door: `hinge` `"left"` (default) or `"right"` seen from the front, `swing` `"in"` (default, away from the front: into the house for an outside wall) or `"out"` (towards the front). For an inside wall drawn from south to north, the front is the east side, so `"in"` opens to the west. Then `open_deg` 0 (closed, default) to 170, `leaves` 1 or 2 (default 2 above 1200 mm), `leaf` `"solid"` or `"glass"`.
- Window: `panes` side by side (default: one for each 1300 mm). A glass front is a window with `"sill": 0`.
- **Any shape of hole:** `"outline": [[x, z], ...]` instead of `width` and `height`, for an `opening` or a `window`: points seen from the front, x to the right and z up (round, arched, triangular). A window gets a frame that follows it, one pane and no handle. `at` and `sill` then refer to its left and lowest point; at the floor it needs one straight bottom edge.
- **Your own door or window:** `"component": "My arched door"` puts any definition of the plan into the hole, for all three kinds. Draw it with its lower left corner at the origin, x to the right, y into the wall and z up, seen from the front; it is not scaled.
- Built-in ones, both: `material` (door leaf or window frame), `frame_material`, `glass_material`, `handle: false`, `name`, `tag`, `frame_width` (default 50 mm), and `setback`, how far the frame stands behind the front of the wall (default: a window in the middle, a door flush with the side it opens to).
- **Around a corner:** `{"kind": "opening", "at": [x, y], "to": [x, y], "height": 2400, "sill": 300}` cuts one hole from `at` to `to`, following the path past one or more corners, sharp or rounded. Both are points on the wall and its two ends. It needs wall below and above it. Fill it with windows of their own (next paragraph) or anything else.

**Window or door without a wall.** `{"type": "window", "from": [x, y], "to": [x, y], "height": 2400}`, or `"type": "door"`: a shop front, a glass corner, a glazed screen between two rooms. Its front runs from `from` to `to` and faces right, or `"front": "left"`; the frame goes `depth` back from there. `base` is the height of its lower edge. All other keys are those of a built-in door or window above.

**Floor.** A flat slab. Required: `outline`.
- `outline`: `[x, y]` points, or the name of a closed wall in the same list; the floor then fills it up to its inside face (`"edge": "outside"` for its outside face).
- `top` is the height of the upper side (default: the foot of the named wall, else 0), `thickness` goes down from there (default 200 mm). `material`, and `underside_material` for the ceiling below. `holes`: outlines for a shaft, or the name of a `stair` in the same list: a hole of its size.

**Roof.** Required: `form`.
- `form`: `flat`, `shed` (one slope), `gable`, `hip`, or `free`.
- `outline`: points, or the name of a closed wall (its outside face). `gable` and `hip` also work on L, T, U and other right-angled outlines, with valleys; `hip` on every outline without inward corners. With `gable`, every wing has its own ridge along its longer side, and a narrower wing ends against the roof of the wider one.
- `material` is the look on top and at the edges, `underside_material` the ceiling and the soffit (default: the same).
- `base` is the height of the roof's **underside at the outline**, at the lowest eave (default: the top of the named wall). `overhang` continues the slope past the outline, so the eave ends lower than `base`. `thickness` is measured square to the slope (default 200 mm) and lies on top. `pitch_deg` defaults to 30.
- `direction`: for `shed` the way down, for `gable` the way one single ridge runs over the whole outline, wings included (default: see above). `through`: a point the ridge of a `gable` passes over, when it is not in the middle.
- `holes`: outlines cut straight down, for a roof window or a chimney.
- `parapet` (flat roofs): `{"height": 400, "thickness": 200, "material"?}` around the edge, on top of the roof.
- **Any other roof:** `"form": "free"` with `"facets"`: the underside as flat polygons `[[x, y, z], ...]` that share their edges (butterfly, mansard, folded, asymmetric). Corners must meet: use the same points on both sides of a fold. `thickness` is then measured straight up. For a curved roof use many narrow facets, or a `shape`.

A house with gable walls:

```json
{ "units": "mm", "parts": [
  { "type": "wall", "name": "Outside", "path": [[0, 0], [9000, 0], [9000, 6000], [0, 6000]], "closed": true,
    "line": "outside", "thickness": 300, "up_to": "Roof", "cover_below": 200 },
  { "type": "floor", "outline": "Outside" },
  { "type": "roof", "name": "Roof", "form": "gable", "outline": "Outside", "base": 2700, "pitch_deg": 38, "overhang": 500 }
] }
```

**Stair.** Required: `rise` (floor to floor) or `up_to` (the name of a floor in the same list), then `direction` with `start` or `end`.
- `start` is the foot of the first step, `end` the point where the stair meets the upper floor; give one of them. `direction` `[dx, dy]` is the way the **first** steps climb. `line` says which side of the stair the point is on, going up: `center` (default), `left` or `right`; use a side to put a stair against a wall.
- `width` (default 1000), `going` (depth of a step, default 270), `steps` (default: as few as keep a step at 180 mm or less), `base` (height of the lower floor, default `0`).
- **How steps are counted:** `steps` are the times you step up. The last one is the edge of the upper floor, so a straight stair of 16 steps has 15 treads and is 15 goings long. The reply says in `notes` where every stair starts, ends and which area it covers.
- **Turns:** `"turns": [{"after": 8, "to": "left"}]` puts a landing where 8 steps have been climbed, counted from the bottom. `to` is `left`, `right`, `straight` (a landing in a long flight, with `length`), `back-left` or `back-right` (one wide landing and back beside the first flight, with `gap` between the flights, default 100), or an angle in degrees from 1 to 135, positive to the left. Any number of turns.
- `"winders": 3` in a turn replaces its landing by 3 tapered steps, which count as steps; a turn back needs an even number.
- `form`: `slab` (default, a concrete stair with a sloping underside, also below tapered steps; `thickness` 150 square to the slope), `solid` (filled down to the floor) or `open` (boards of `thickness` 40 between two stringers). For `open`: `risers: true` closes the steps, `nosing` (default 20), `stringers: false` leaves the boards free.
- **Opening in the upper floor:** give that floor `"holes": ["Stair"]`, the name of the stair. It also works against a wall. One name works in several floors that lie on top of each other. Without it the reply warns that the stair goes through the floor.
- `railing`: `true`, or an object with `sides` (`both` by default, `left` or `right` going up) and the keys of a railing below; its height (default 900) is measured above the edges of the steps.
- `material` (body or boards), `tread_material` (top of every step), `riser_material`, `stringer_material`.
- **Spiral:** `"spiral": {"center": [x, y], "radius": 1000, "start_deg": 0, "turn_deg": 330}` instead of `direction`, `start`, `width`, `going` and `turns`. The first step begins at `start_deg` (0 = +X), a positive `turn_deg` climbs to the left, and more than 360 is fine. It arrives at `start_deg + turn_deg`: the edge of the upper floor or balcony is the line from the centre outwards in that direction. The outer side is `right` when it climbs to the left. `inner_radius` (default 50) becomes a pole up to 200 mm; above that it is an open well with its own railing. `form` is `open` by default; as a `slab` every step is flat underneath.
- **Any other stair:** `"step_outlines": [[[x, y], ...], ...]`, the outline of what you see of every step from above, lowest first, side by side: curved, fanned out, wider at the foot, with landings of any shape. The last one touches the edge of the upper floor. The steps are equally high. With as many `steps` as outlines the last one is level with the upper floor, by default it is one step below. Its railing is a `railing` part with `"on"`: the name of the stair.

**Railing.** Required: `path`, its middle line as `[x, y]` points. `closed: true` joins the ends. Keep it about 50 mm from the edge of a slab.
- **Its height:** `"on": "Upper floor"` puts it on that floor. `"on": "Stair"` lets it climb with the steps under its path, also with free steps; the posts then stand on the steps. Otherwise give `base` (default `0`, so an upstairs railing needs one of these), and `[x, y, z]` points for a slope, such as a ramp.
- **Around a stair opening:** draw the railing on the floor along the open edges and leave out the side where the stair arrives. It starts with its own post beside the last post of the stair's railing.
- `height` (default 1000, top of the handrail), `infill`: `bars` (default), `rails`, `glass` or `none`, with at most `gap` (default 100) between bars or rails.
- Posts stand at ends and corners and at most `post_spacing` (default 1200) apart. `posts: false` and `handrail: false` leave them out; a rail on a wall is `"posts": false, "infill": "none"`.
- **Your own post:** `"post_component": "My newel"` places any definition of the plan at every post, its origin at the foot and x along the railing. It is not scaled: draw it 40 mm less than `height` to meet the underside of the handrail, or taller to stand above it. For your own infill use `"infill": "none"` and place it as `instances`.
- `material`, `handrail_material`, `glass_material`.

A stair to the next floor:

```json
{ "units": "mm", "parts": [
  { "type": "wall", "name": "Outside", "path": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]], "closed": true,
    "line": "outside", "thickness": 300, "height": 2700 },
  { "type": "floor", "name": "Ground floor", "outline": "Outside" },
  { "type": "floor", "name": "Upper floor", "outline": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]], "top": 2950,
    "thickness": 250, "holes": ["Stair"] },
  { "type": "stair", "name": "Stair", "up_to": "Upper floor", "start": [3190, 300], "direction": [1, 0], "line": "right",
    "turns": [{ "after": 14, "to": "left" }], "railing": { "sides": "left" } },
  { "type": "railing", "on": "Upper floor", "path": [[6650, 1840], [6650, 1350], [3140, 1350], [3140, 300]] }
] }
```

**What you get:** a floor is a group on the tag `Floors`, a roof (with its parapet) one on `Roof`, each a closed solid. A wall is a group with the wall's name holding the wall solid (tag `Walls`), the doors (tag `Doors`) and the windows (tag `Windows`); one without a wall is an instance of its own on the same tag. A stair is a group on `Stairs`, every flight, landing and board a closed solid of its own; railings are groups on `Railings`. Equal doors, windows, boards, posts and bars share one component. Tags and materials that the plan does not define are added (`Glass`, `Door Leaf`, `Door Frame`, `Window Frame`, `Handle`); define one with the same name to change its look. Scenes can hide these tags without declaring them. Every part carries a `saie_part` attribute dictionary with its type and sizes (mm, m2; for a roof the area of its slopes).

**Checked for you** (`warnings`): a model with 500,000 or more triangles to draw, with the components that cause it, a door leaf that hits another leaf or stands in a wall as drawn, a wall that runs into a door or window, a floor that runs into a wall, a wall that goes through a roof, a stair with less than 2 m of head room, in a wall or in front of a door, a stair that ends where its floor has no edge, and a railing at another height than the floor under it or through the steps of a stair. Doors whose swings cross, though they are drawn clear of each other, are in `notes`. Clashes with your own `shapes` and `instances` are not checked.

Default sizes are for drawing. Nothing here checks a building code, fire safety or strength.

### Instance
```json
{
  "definition": "Stud_C90",
  "name": "Stud_001",
  "translation": [600, 0, 2],
  "rotation": { "axis": [0, 0, 1], "angle_deg": 90 },
  "scale": [1.0, 1.0, 1.0],
  "array": { "type": "linear", "count": 5, "step": [600, 0, 0] },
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
- `array` (optional repetition with numbered names `{base}_{i}`):
  - `linear`: `{"type": "linear", "count": n, "step": [dx, dy, dz]}`
  - `grid`: `{"type": "grid", "counts": [nx, ny[, nz]], "steps": [[...], [...][, [...]]]}`
  - `radial`: `{"type": "radial", "count": n, "center"?: [0,0,0], "axis"?: [0,0,1], "angle_deg"?: 360, "step_deg"?: deg, "rotate"?: true}`
- Optional: `name`, `material`, `tag`, `hidden`, `attributes`.

### Definition
```json
{
  "name": "Wall_Panel_1",
  "is_group": true,
  "shapes": [ { "type": "box", "size": [2400, 90, 2700] } ],
  "faces": [],
  "instances": [ ... ],
  "attributes": { "bim": { "role": "wall_panel" } }
}
```
- Required: `name` (unique non-empty string) and at least one `face`, `shape`, `part`, or child `instance`.
- Optional: `is_group` (`false` = component, `true` = group), `always_faces_camera`, `shadows_face_sun`, `faces`, `shapes`, `parts`, `instances`, `attributes`.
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
- `fov` is for a perspective view, in degrees. A parallel view (`"perspective": false`) needs `ortho_height` instead: the height of the picture in the plan's units, for example `12000` for a house 10 m high. Without it the view is about 5 m high.
- `cut` slices the model open in this scene, so a floor plan shows cut walls instead of the storey seen from above. Nothing is removed, and the other scenes show the whole model.
  - `"cut": 1200` cuts at that height and keeps what is below.
  - `"cut": {"axis": "y", "value": 3000, "keep": "above"}` is a section across the house (`keep`: `below`, the default, or `above`).
  - `"cut": {"normal": [1, 1, 0], "point": [2000, 0, 0]}` is any other plane; the side the normal points to goes away. `offset`, the distance from the origin along the normal, can replace `point`.
  - SketchUp shows cut walls hollow until "Section Fill" is switched on (View menu).
  - Needs `"format": "vff"` (the default) and an openskp newer than 1.11.0.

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
