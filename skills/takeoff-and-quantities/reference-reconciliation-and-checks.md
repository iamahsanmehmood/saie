# Takeoff & Quantities — Tool Field Map & Reconciliation Reference

Companion reference for `skills/takeoff-and-quantities/SKILL.md`.

---

## 1. `file_quantities` Output Field Map & Measurement Watch-Outs

| Field in `file_quantities(path)` | What It Measures | Watch-Out Before Reporting |
|---|---|---|
| `totals.total_face_area_m2` | Sum of net areas of all placed faces (holes subtracted, world-scaled) | Closed 3D solids contribute **all faces** (front + back + edges + ends), not single-sided plan or elevation area |
| `totals.total_edge_length_m` | Sum of world lengths of all placed edges | Shared edges between adjacent faces inside one definition are counted once; abutting faces in separate groups contribute their own edges |
| `totals.solid_count` / `total_solid_volume_m3` | Exact closed manifold volume of leaf groups/components (world-scaled by `\|det3\|`) | Excludes open single-face sheets, non-manifold "almost solids", and parent container groups that hold nested children |
| `face_area_by_material` | Face count and area grouped by effective front material (face material, else inherited container material, else `"<default>"`) | Any non-zero `"<default>"` area means unpainted geometry—inspect with `file_tree`/`file_inspect` before signing off |
| `face_area_by_tag` | Face count and area grouped by effective tag (entity tag, else inherited container tag, else `"Layer0"`) | Sum across tags must equal `totals.total_face_area_m2` and sum across materials |
| `edge_length_by_tag` | Edge count and total length grouped by effective tag | Useful for linear framing/trim checks only when geometry is clean wire/edge representations; 3D solid edges sum all 12 edges of a box |
| `instance_counts_by_definition` | Recursive placed instance count per definition name | Check for accidental *Make Unique* splits (`Beam`, `Beam#1`, `Beam#2`) that hide true total piece counts |
| `hidden_skipped` (when `include_hidden=False`) | Count of hidden instances, faces, and edges excluded | Always run both `include_hidden=True` and `include_hidden=False` to verify hidden items are only non-building helpers |

---

## 2. `file_compare` Output Field Map (Revision Audits)

`file_compare(path_a, path_b)` matches strictly by **names and content** (never internal SketchUp IDs or file GUIDs), so independently saved models or classic-vs-VFF exports with identical geometry report `identical: true`.

| Field in `file_compare(path_a, path_b)` | What It Catches in a Revision |
|---|---|
| `identical` | `true` only when every placed part, definitions, materials, tags, scenes, areas by material/tag, and bounds all match within tolerances. `not_compared` lists what it says nothing about |
| `parts` | Every single part that was added, removed, moved, turned, renamed, hidden, or got another tag, material or attributes, even when no count or area changed |
| `definitions.added` / `removed` / `changed` | New or deleted component types, AND existing definitions whose local geometry (`face_count`, `local_face_area_m2`, `local_bounds_mm`, `is_solid`) changed even if instance count stayed the same |
| `instance_counts_by_definition` | Added/removed types plus exact `before`, `after`, `delta` counts per definition |
| `materials` | Added/removed finishes plus `rgb`, `opacity`, or `texture_filename` changes on existing material names |
| `tags` | Added/removed tags plus visibility (`hidden`) or color changes |
| `face_area_by_material` / `face_area_by_tag` | Exact `before_m2`, `after_m2`, `delta_m2`, and `delta_faces` per finish or discipline tag |
| `bounds_mm` | Overall model footprint/height shifts (`delta_min_mm`, `delta_max_mm`, `delta_size_mm`) |

---

## 3. Pre-Delivery Takeoff Checks Table

| # | Check | Tool / Source | Failure Condition | Required Action |
|---|---|---|---|---|
| **C1** | Scope alignment | Brief + scope notes | Out-of-scope trade counted, or in-scope element missed | Exclude with reason or add and re-run |
| **C2** | Area sum tie-out | `file_quantities` | `sum(face_area_by_material) != sum(face_area_by_tag)` or `!= total_face_area_m2` | Investigate rounding/filtering error before issuing |
| **C3** | Surface vs net area | `file_inspect` + `file_quantities` | 6-face solid surface area reported as single-sided wall/slab/roof area | Report volume (`m³`) or extract single-face net area explicitly |
| **C4** | Hidden-item audit | `file_quantities(include_hidden=True)` vs `False` | Unexplained difference in counts or area | Inspect via `file_tree`; confirm helper vs accidentally hidden element (`CHECK`) |
| **C5** | Untagged / unpainted audit | `file_info` + `file_inspect(path, "root")` | Unexpected `<default>` material area or `root_faces > 0` | Classify geometry or raise `CHECK` with reviewer |
| **C6** | Non-solid audit | `file_tree` (`is_solid`) vs `solid_volumes` | Solid building element missing from `solid_volumes` | Flag non-manifold geometry (`CHECK`); do not invent volume |
| **C7** | Schedule → Model | Drawing schedules vs `instance_counts_by_definition` | Scheduled mark missing or count disagrees | Raise numbered `CHECK` item quoting both schedule and model count |
| **C8** | Model → Schedule | `instance_counts_by_definition` vs schedules | Placed component/opening absent from schedule | Raise numbered `CHECK` item; never drop silently |
| **C9** | Unique-component split | `instance_counts_by_definition` | Identical items split across `Type`, `Type#1`, `Type#2` | Group logically only if verified identical via `file_inspect`, and flag the split |
| **C10** | Revision reconciliation | `file_compare(rev_a, rev_b)` | Unexplained delta in area, count, material, or bounds | Trace every non-zero delta to a documented revision change or raise `CHECK` |

---

## 4. Standard Takeoff Handover Format

Present finished takeoffs in this order so a reviewer can verify every number quickly:

1. **Headline Summary Table:** One total row per item type/material with explicit units (`ea`, `m`, `m²`, `m³`) and source (`file_quantities` / printed dimension).
2. **Schedule Reconciliation:** Bidirectional tie-out showing Schedule Count vs Model Count vs Status (`PASS` / `Excluded` / `CHECK`).
3. **Revision Delta Table (if revising):** `Before | After | Delta | Cause` backed directly by `file_compare`.
4. **Not Measured:** Explicit list of items omitted because the model/drawings cannot prove them, with the reason for each.
5. **Open `CHECK` Items (Numbered):** For each item: what the files show, the exact question, what the takeoff currently assumes, and whether the answer changes the headline totals.
