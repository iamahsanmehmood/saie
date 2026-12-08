# LGS Framing — Sections, Slopes & Verification Reference

Companion reference for `skills/lgs-framing/SKILL.md`.

---

## 1. Open Cold-Formed Steel Section Geometry Invariant

For any closed 2D thin-walled profile extruded linearly along its length (`local +Z`) with $p$ flat wall segments (panels):

- Outline vertex count = $2p + 2$
- Closed solid face count = **$2p + 4$** (2 end caps + outer face and inner face of every panel)

| Section | Panels ($p$) | Outline Vertices | Closed Faces | Typical Framing Uses |
|---|---|---|---|---|
| **U-track** | 3 (web + 2 legs) | 8 | **10** | Bottom track, top track, deflection head track, rim track, sill track |
| **C-section** | 5 (web + 2 flanges + 2 lips) | 12 | **14** | Studs, joists, noggins, headers, rafters, king/jack studs, truss webs |
| **Z-section** | 5 (web + 2 flanges + 2 opposed lips) | 12 | **14** | Roof purlins, wall girts (lapped across supports) |
| **Hat / top-hat** | 7 (crown + 2 webs + 2 wings + 2 lips) | 16 | **18** | Roof/ceiling battens, furring channels, truss chords |
| *(Placeholder box)* | — | 4 | **6** | Not an open cold-formed section; flag if open-section detail was requested |

---

## 2. Steel Thickness Reference (Mil, Gauge, Inches, Metric BMT)

Always record **metric BMT (mm)** or **mil** (thousandths of an inch). Wire gauge numbers vary by standard and are frequently mislabelled as mil values in third-party catalogs.

| Designation (mil) | Approximate US Gauge | Design Thickness (in) | Design Thickness (mm) | Common Framing Role |
|---|---|---|---|---|
| **18 mil** | 25 ga (non-structural) | 0.0188 | 0.48 | Light interior drywall partitions only |
| **30 / 33 mil** | 20 ga | 0.0312 / 0.0346 | 0.79 / 0.88 | Interior partitions, light non-load-bearing framing |
| **43 mil** | 18 ga | 0.0451 | 1.15 | Structural load-bearing wall studs, light trusses |
| **54 mil** | 16 ga | 0.0566 | 1.44 | Heavy structural studs, headers, floor joists |
| **68 mil** | 14 ga | 0.0713 | 1.81 | Deep floor joists, multi-storey bearing walls, heavy headers |
| **97 mil** | 12 ga | 0.1017 | 2.58 | Heavy transfer beams, deep headers, high-load studs |

Metric cold-formed steel markets also specify nominal BMT directly in millimeters (commonly `0.55`, `0.75`, `0.95`, `1.00`, `1.15`, `1.20`, `1.50`, `1.60`, `1.90`, `2.40 mm`). Confirm thickness from the project's structural specification—never assume a thickness.

---

## 3. Hip Roof vs Common Rafter Slope Table (Equal-Pitch Rectangular Roof)

On an equal-pitch hip roof over a rectangle $L \times W$ ($L \ge W$):
- Ridge height above plate: $h = (W / 2) \cdot \tan\theta$
- Ridge length: $L - W$
- Hip plan angle: $45^\circ$ (hip plan run = $\sqrt{2} \times$ common plan run)
- **Hip slope angle:** $\theta_{\text{hip}} = \arctan(\tan\theta / \sqrt{2})$ (always flatter than the common pitch $\theta$)

| Common Pitch ($\theta$) | $\tan\theta$ | Common Slope Factor ($\sqrt{1 + \tan^2\theta}$) | Hip Slope Angle ($\theta_{\text{hip}}$) | Hip Length / Common Run ($\sqrt{2 + \tan^2\theta}$) |
|---|---|---|---|---|
| **15°** | 0.2679 | 1.0353 | **10.73°** | 1.4394 |
| **20°** | 0.3640 | 1.0642 | **14.43°** | 1.4603 |
| **22.5°** | 0.4142 | 1.0824 | **16.32°** | 1.4736 |
| **25°** | 0.4663 | 1.1034 | **18.25°** | 1.4891 |
| **30°** | 0.5774 | 1.1547 | **22.21°** | 1.5275 |
| **35°** | 0.7002 | 1.2208 | **26.34°** | 1.5781 |
| **45°** | 1.0000 | 1.4142 | **35.26°** | 1.7321 |

For a **hip girder truss** roof with reduced hip girder rise $h_{\text{girder}}$, the girder setback from the hip end wall is:
$$\text{setback} = \frac{h_{\text{girder}}}{\tan\theta}$$

---

## 4. Pre-Handover Relational Verification Matrix (with SAIE Tools)

| Check ID | Defect to Catch | How to Check in File Mode (`file_*`) | How to Check in Live Mode |
|---|---|---|---|
| **L1 — Envelope direction** | Bottom plate/chord opening down, top plate/chord opening up, end stud opening out | `file_inspect(path, "<panel>/<member>")`: verify face normals & vertex bounds put solid web on exterior face | `isolate_entity` + `view_snapshot` zoomed on panel/truss corner |
| **L2 — Envelope containment** | Noggin, header brace, or truss web protruding outside panel/truss bounds | Compare child `bounds_mm` vs parent panel/truss `bounds_mm` in `file_tree` | `detect_clashes` + orthographic elevation `capture_view` |
| **L3 — Joint seating** | Stud sitting *on* track (`length = H` or floating) instead of *inside* (`H - 2*t`); floating truss web | `file_inspect` stud `bounds_mm` Z min/max vs bottom/top plate Z bands | `view_snapshot` zoomed on stud-to-track and web-to-chord nodes |
| **L4 — Clear openings** | Common stud or untrimmed noggin intruding into a door/window clear void | Check member `bounds_mm` ranges inside panel via `file_tree` | Isolate panel (`isolate_entity`) + elevation `view_snapshot` |
| **L5 — Mirrored instances** | Instance transform with $\det < 0$ (inside-out normals, broken IFC/STL export) | Compute 3×3 determinant of `world_matrix_mm` from `file_tree` | Check shading inversion or verify via `verify_saved` + `file_tree` |
| **L6 — Duplicate / clashing members** | Overlapping corner studs or double-placed panels | Inspect `instance_counts_by_definition` in `file_quantities` and coincident `position_mm` in `file_tree` | `detect_clashes(tolerance_mm=1.0)` |
| **L7 — Hierarchy & reuse** | Loose members at model root or every stud made into a unique definition | `file_info` (`root_faces`, `root_edges`, `definitions` vs `instances`); `file_quantities` (`instance_counts_by_definition`) | `scene_summary` / `deep_scan` + `verify_saved` |
| **L8 — Whole-model bounds** | Panel/truss shifted off-grid or wrong roof rise | `file_info` (`bounds_mm`) and `file_compare` against prior revision | `verify_saved({"bounds_mm": ..., "definitions": ...})` |
