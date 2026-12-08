# Brief: Small Single-Room House (Walls, Gable Roof, One Door, Two Windows)

Build a small single-room residential shell as a `.skp` model in **millimeters** (right-handed Z-up: `+X` East, `+Y` North, `+Z` Up).

Read the `construction-basics` and `sketchup-modelling` skills before starting.

---

## 1. Footprint, Levels & Envelope

- **Wall exterior footprint:** `6,000 mm` East–West (`X = 0 .. 6,000 mm`) × `4,000 mm` North–South (`Y = 0 .. 4,000 mm`).
- **Floor slab (`Tag: Slab`, `Material: Concrete`):**
  - `6,000 × 4,000 × 150 mm` (`Z = 0 .. 150 mm`), closed manifold solid (`24.0 m²` plan area, `3.60 m³` volume).
- **Exterior walls (`Tag: Walls`, `Material: Wall_Plaster`):**
  - Wall thickness: `200 mm`.
  - Wall height above finished floor: `2,700 mm` (`Z = 150 .. 2,850 mm`).
  - Four walls seated flush on the slab with non-overlapping butt corners:
    - **South wall:** `X = 0 .. 6,000 mm`, `Y = 0 .. 200 mm`, `Z = 150 .. 2,850 mm`
    - **North wall:** `X = 0 .. 6,000 mm`, `Y = 3,800 .. 4,000 mm`, `Z = 150 .. 2,850 mm`
    - **West wall:** `X = 0 .. 200 mm`, `Y = 200 .. 3,800 mm`, `Z = 150 .. 2,850 mm`
    - **East wall:** `X = 5,800 .. 6,000 mm`, `Y = 200 .. 3,800 mm`, `Z = 150 .. 2,850 mm`
  - Two **gable end walls** (`Tag: Walls`, `Material: Wall_Plaster`) closing the attic triangles above the West (`X = 0 .. 200`) and East (`X = 5,800 .. 6,000`) walls from `Z = 2,850 mm` up to the roof ridge underside at `Y = 2,000 mm`, `Z = 4,004.7 mm`.

---

## 2. Openings (One Door, Two Windows)

Punch clean voids through the walls (net wall areas must reflect the cutouts) and place a perimeter frame (`50 mm` member thickness, clear interior aperture) in each opening on `Tag: Openings`:

| Opening | Host Wall | Clear Wall Cutout `X` (mm) | Clear Wall Cutout `Z` (mm) | Size (W × H) | Sill Above Floor |
|---|---|---|---|---|---|
| **Door (`Door_Front`)** | South wall | `1,000 .. 1,900` | `150 .. 2,250` | `900 × 2,100 mm` | `0 mm` (`Z = 150`) |
| **South window (`Window_South`)** | South wall | `3,400 .. 4,600` | `1,050 .. 2,250` | `1,200 × 1,200 mm` | `900 mm` (`Z = 1,050`) |
| **North window (`Window_North`)** | North wall | `2,400 .. 3,600` | `1,050 .. 2,250` | `1,200 × 1,200 mm` | `900 mm` (`Z = 1,050`) |

- All three openings have a common head height of `2,100 mm` above finished floor (`Z = 2,250 mm`).
- **Openings count:** `1` door frame + `2` window frames (`3` total instances on `Tag: Openings`).

---

## 3. Symmetrical Gable Roof (`Tag: Roof`, `Material: Roof_Cladding`)

- **Ridge orientation:** runs East–West along `Y = 2,000 mm`.
- **Pitch:** **`30.0°`** on both South and North slopes (`tan(30°) = 0.57735`).
- **Ridge rise above wall top (`Z = 2,850 mm`):** `2,000 × tan(30°) = 1,154.7 mm` → ridge underside at `Z = 4,004.7 mm`.
- **Overhang:** `400 mm` horizontal overhang on all four sides (`X = -400 .. 6,400 mm`, `Y = -400 .. 4,400 mm`).
- **Roof thickness:** `150 mm` vertical thickness (`Z_ridge_top = 4,154.7 mm`, `Z_eave_bot = 2,619.1 mm`, `Z_eave_top = 2,769.1 mm`).
- **Roof structure:** `2` closed manifold solid slope assemblies (`Roof_Slope_South`, `Roof_Slope_North`) meeting cleanly along the ridge at `Y = 2,000 mm`.

---

## 4. Grading Checks (`checks.py`)

A submitted `.skp` passes when all checks in `evals/single_room_house/checks.py` pass via `file_info`, `file_tree`, `file_inspect`, and `file_quantities`:
1. Overall world bounds match `[-400, -400, 0] → [6400, 4400, 4154.7]` mm within tolerance (`<= 5.0 mm`).
2. Zero loose root faces; every structural element is a closed manifold solid (`solid_count == 12`).
3. Counts per element category: `1` slab (`Slab`), `6` wall solids (`4` walls + `2` gable ends on `Walls`), `2` roof slopes (`Roof`), and `3` opening frames (`1` door + `2` windows on `Openings`).
4. Wall openings verified: `Wall_South` and `Wall_North` faces contain punched openings (`hole_count >= 1` for window faces), net wall solid volume matches the punched wall volume (`9.414 m³` for the 4 main walls), and opening frame bounds align with the briefed door and window positions.
5. Roof pitch verified directly from `file_inspect` face normals on both roof slopes: South and North slopes both measure **`30.0° ± 0.5°`** (with opposing Y normal signs).
6. Total surface areas by tag (`Slab`, `Walls`, `Roof`, `Openings`) and total solid volumes match the brief's analytical targets within tolerance.
