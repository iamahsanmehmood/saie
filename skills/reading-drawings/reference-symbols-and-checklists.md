# Construction Drawing Symbols, Scales & Audit Checklists

Companion reference for `skills/reading-drawings/SKILL.md`.

---

## 1. Common Sheet Discipline Prefixes

| Prefix | Discipline | Typical Content |
|---|---|---|
| `G-` / `T-` | General / Title | Cover sheet, drawing index, legends, code summary |
| `C-` | Civil | Site grading, drainage, stormwater, utilities, earthworks |
| `A-` | Architectural | Site plan, floor plans, roof plan, elevations, sections, details, schedules |
| `S-` | Structural | Footings/slabs, framing plans, bracing/tie-down, beams/lintels, structural details |
| `M-` | Mechanical / HVAC | Ductwork, air conditioning, ventilation |
| `E-` | Electrical | Power, lighting, switchboards, data |
| `P-` / `H-` | Plumbing / Hydraulic | Water supply, sanitary waste, roof drainage |

---

## 2. Standard Drawing Abbreviations

| Abbreviation | Meaning | Reading Watch-Out |
|---|---|---|
| `FFL` | Finished Floor Level | Includes floor finish (tile/timber/screed); may sit above `SSL` |
| `SSL` / `TOS` | Structural Slab Level / Top of Slab | Raw concrete top surface |
| `CLG` | Ceiling Level | Underside of ceiling lining |
| `TOW` / `TOP` | Top of Wall / Top of Plate | Structural wall head height |
| `RL` | Reduced Level | Elevation above a survey datum (e.g., sea level or site benchmark) |
| `NGL` / `FGL` | Natural / Finished Ground Level | Site earth elevation before / after grading |
| `UNO` | Unless Noted Otherwise | Applies globally until a specific note overrides it |
| `TYP` | Typical | Applies to identical unlabelled conditions of the same type |
| `NTS` | Not To Scale | **Never** measure lengths from this view |
| `VIF` / `SIM` | Verify In Field / Similar | Field-check required (`VIF`); `SIM` means mirrored or minor variant |
| `EQ` | Equal | Space divided into equal bays (check count of bays carefully) |
| `O.C.` / `CTS` | On Center / Centers | Center-to-center spacing (e.g., `450 CTS`, `16" O.C.`) |
| `RO` / `SO` | Rough Opening / Structural Opening | Framed opening size before door/window frame is fitted |
| `CL` / `℄` | Centerline | Axis of symmetry or wall/beam center |
| `BOS` / `TOS` | Bottom / Top of Steel | Structural steel beam elevation reference |
| `LB` / `NLB` | Load-Bearing / Non-Load-Bearing | Structural role of a wall |

---

## 3. Metric & Imperial Scale Quick Reference

| Metric Scale | 10 mm on Paper = | Common Use | Nearest Imperial Equivalent |
|---|---|---|---|
| `1:500` / `1:200` | 5.0 m / 2.0 m | Large site plans, master plans | `1" = 40'-0"` (`1:480`) / `1" = 20'-0"` (`1:240`) |
| `1:100` | 1.0 m (`1000 mm`) | Small site plans, overview floor plans, elevations | `1/8" = 1'-0"` (`1:96`) |
| `1:50` | 0.5 m (`500 mm`) | Detailed residential floor plans, elevations, framing plans | `1/4" = 1'-0"` (`1:48`) |
| `1:20` | 0.2 m (`200 mm`) | Building sections, room layouts, wet areas | `1/2" = 1'-0"` (`1:24`) |
| `1:10` | 0.1 m (`100 mm`) | Enlarged junction details | `1" = 1'-0"` (`1:12`) |
| `1:5` | 0.05 m (`50 mm`) | Fine assembly, flashing, and connection details | `3" = 1'-0"` (`1:4`) |

> **Paper resize warning:** Printing an `A1` drawing at `1:50` onto `A3` paper shrinks every linear dimension by exactly `1 / 2` (effective scale becomes `1:100`), while the title block still says `1:50`. Always prove scale against a long printed dimension chain on the actual sheet/image in front of you.

---

## 4. Line-Type and Material Hatch Glossary

| Graphic | Typical Meaning |
|---|---|
| **Thick solid line** | Cut walls, columns, slab profiles, structural steel cut in section |
| **Thin solid line** | Projections beyond cut plane (window sills, steps, roof fascia in elevation), dimensions, leaders |
| **Medium dashed line** | Overhead elements above cut plane (beams, bulkheads, eaves overhang, lintels) or hidden footings below |
| **Dash-dot (chain) line** | Structural grid lines, centerlines, symmetry axes, boundary lines |
| **Double zigzag break line** | Shortened view—content omitted between breaks; do not measure across |
| **45° parallel diagonal hatch** | Masonry / brickwork (general cut) or generic solid wall fill |
| **Stippled dots + small triangles** | Cast-in-place concrete in section |
| **Cross-hatched / batt loops** | Thermal or acoustic insulation in wall/ceiling cavities |
| **Crossed X inside a rectangle** | Continuous timber framing member cut in cross-section (plates, joists, rafters) |
| **Double-headed arrow on plan** | Span direction of floor joists, roof rafters, trusses, or one-way slabs |

---

## 5. Cross-Sheet Audit Checklist

Run this checklist before finalizing any drawing analysis or starting a 3D model:

- [ ] **Completeness:** Every sheet listed in the sheet index is present, or missing sheets are logged under *Not Known*.
- [ ] **Revisions:** Latest revision dates match across architectural and structural sets; superseded sheets are excluded or noted.
- [ ] **Datum alignment:** `FFL`, `SSL`, `CLG`, `TOW`, and ridge levels agree between elevations and sections.
- [ ] **Dimension closure:** Every inner/middle dimension chain sums to its outer overall dimension, and the reference face (framing vs finish vs centerline) is identified.
- [ ] **Scale proof:** Every view measured graphically has a verified X and Y scale from printed overall dimensions.
- [ ] **Schedule parity:** Every door, window, wall-type, and beam/lintel tag on plans appears in its schedule with matching count and size—every mismatch is logged under *Contradictions*.
- [ ] **Architectural vs Structural alignment:** Bearing walls, columns, slab edges, and major openings align between `A-` and `S-` sheets; conflicts are logged, never silently overwritten.
- [ ] **One-sheet-per-quantity:** Each measured quantity is sourced from a single designated authoritative sheet to prevent double-counting.
- [ ] **Explicit gaps:** Every assumption or missing fact is separated cleanly into *Not Known (with reason)*.
