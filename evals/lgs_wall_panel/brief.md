# Brief: Small LGS Wall Panel (One Door, One Window)

Build a single cold-formed / light gauge steel (LGS) exterior wall framing panel as a `.skp` model in **millimeters** (right-handed Z-up: `+X` along wall length, `+Y` across wall depth, `+Z` vertical).

Read the `lgs-framing` and `sketchup-modelling` skills before starting.

---

## 1. Overall Panel Dimensions

- **Origin:** `(0, 0, 0)` at the bottom-left corner of the panel.
- **Length (`X`):** `4,800 mm` (`X = 0 .. 4,800 mm`)
- **Depth / Wall thickness (`Y`):** `90 mm` (`Y = 0 .. 90 mm`)
- **Height (`Z`):** `2,700 mm` (`Z = 0 .. 2,700 mm`)
- **Section envelope:** generic `90 mm` deep × `40 mm` wide steel framing members (`120 mm` deep section height for opening headers). Every member must be a clean, closed manifold solid component instance (no loose root geometry, no overlapping member interiors).

---

## 2. Openings (Must Be Clear of Studs, Tracks, and Noggins)

Both opening heads align at **`Z = 2,100 mm`**:

| Opening | Clear `X` span (mm) | Clear `Z` span (mm) | Clear Size (W × H) | Notes |
|---|---|---|---|---|
| **Door (`DOOR_1`)** | `640 .. 1,540` | `0 .. 2,100` | `900 × 2,100 mm` | Bottom track terminates cleanly at the door jambs (`X = 640` and `X = 1,540`) so the doorway threshold is clear from `Z = 0`. |
| **Window (`WIN_1`)** | `2,740 .. 3,940` | `900 .. 2,100` | `1,200 × 1,200 mm` | Sill track top at `Z = 900 mm` (`Z = 860 .. 900 mm`), header bottom at `Z = 2,100 mm`. |

No stud, track, cripple, header, sill, or noggin may intrude into the interior of either clear opening rectangle.

---

## 3. Member Schedule & Grouping

Organize placed component instances onto semantic tags (SketchUp layers) with descriptive member/definition names:

| Role | Tag | Required Count | Specification |
|---|---|---|---|
| **Tracks** | `Tracks` | **3** | 1 full-length top track (`4,800 × 90 × 40 mm` at `Z = 2,660 .. 2,700 mm`) + 2 bottom track segments (`0 .. 640 mm` and `1,540 .. 4,800 mm`, at `Z = 0 .. 40 mm`). |
| **Full-height studs** | `Studs` | **8** | `40 × 90 × 2,620 mm` (`Z = 40 .. 2,660 mm`): 2 end studs (`X = 0, 4,760`), 4 opening jamb studs (`X = 600, 1,540, 2,700, 3,940`), and 2 intermediate field studs (`X = 2,140, 4,360`) keeping all solid bays `<= 600 mm` clear. |
| **Headers** | `Headers_Sills` | **2** | `90 mm` deep × `120 mm` tall (`Z = 2,100 .. 2,220 mm`): 1 door header (`900 mm` span, `X = 640 .. 1,540`) and 1 window header (`1,200 mm` span, `X = 2,740 .. 3,940`). |
| **Window sill** | `Headers_Sills` | **1** | `1,200 × 90 × 40 mm` at `X = 2,740 .. 3,940`, `Z = 860 .. 900 mm`. |
| **Cripple studs** | `Cripples` | **5** | 3 head cripples (`40 × 90 × 440 mm`, `Z = 2,220 .. 2,660 mm`: 1 over door at `X = 1,070`, 2 over window at `X = 3,120` and `3,520`) + 2 sill cripples (`40 × 90 × 820 mm`, `Z = 40 .. 860 mm`, aligned under window at `X = 3,120` and `3,520`). |
| **Horizontal noggins** | `Noggins` | **5** | One mid-height noggin (`90 × 40 mm` at `Z = 1,330 .. 1,370 mm`) in each of the 5 solid bays (`40..600`, `1580..2140`, `2180..2700`, `3980..4360`, `4400..4760`). Zero noggins across openings. |

- **Total framing members:** `24` closed manifold solid instances.
- **Materials:** Assign distinct materials by member category (e.g., `Steel_Track`, `Steel_Stud`, `Steel_Header`, `Steel_Noggin`) so material takeoff totals separate tracks, studs/cripples, headers/sills, and noggins.

---

## 4. Grading Checks (`checks.py`)

A submitted `.skp` passes when all checks in `evals/lgs_wall_panel/checks.py` pass via `file_info`, `file_tree`, `file_inspect`, and `file_quantities`:
1. Overall world bounds match `[0, 0, 0] → [4800, 90, 2700]` mm within tolerance (`<= 2.0 mm`).
2. Zero loose root faces; every framing member is a closed manifold solid (`solid_count == 24`).
3. Exact member counts by role/tag (`3` tracks, `8` full studs, `3` header/sill members = `2` headers + `1` sill, `5` cripples, `5` noggins; total `24`).
4. Both openings (`DOOR_1` and `WIN_1`) are completely clear of all studs, tracks, cripples, headers, sills, and noggins (zero interior AABB intrusion).
5. Member surface areas by tag and total solid steel volume match the analytical framing totals within tolerance.
