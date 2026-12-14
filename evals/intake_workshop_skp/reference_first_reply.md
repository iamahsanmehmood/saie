## Findings Sheet

- **Inputs Reviewed:**
  - `brief.md` (client email notes) — Detached cavity-wall masonry garden workshop in Bristol, England with a `1,000 × 2,100 mm` south entrance door and a roof to be added.
  - `starter_shell.skp` (inspected offline via `file_info` / `file_tree`) — Contains `2` closed solid instances in `mm`: `Existing_Concrete_Slab` (`4,200 × 3,000 × 100 mm`, `z = 0..100 mm`) and `Starter_Massing_Block` (`4,200 × 3,000 × 2,400 mm`, `z = 100..2,500 mm`), total bounding box `4,200 × 3,000 × 2,500 mm`.
- **Scales & Units:** Millimeters (`mm`), 1:1 3D model geometry in `starter_shell.skp` (no 2D drawings supplied).
- **Construction System:** Concrete slab-on-grade (`100 mm`) + brick outer leaf / block inner leaf cavity masonry walls + lintelled doorway + roof (roof form TBC).
- **Location & Governing Standards (`standards_lookup("England", system="masonry")`):**
  - **Jurisdiction:** `UK-ENG` (England, United Kingdom).
  - **Building Code in Force:** Building Regulations 2010 (England) & **Approved Document A: Structure** (free PDF on `gov.uk`; Section 2C covers cavity masonry leaf thickness `>= 90 mm`, clear cavity width `>= 50 mm`, and lintel end bearing `>= 100 mm` for spans `<= 1,200 mm`). Structural engineering design uses **BS EN 1996-1-1** (Eurocode 6 + UK National Annex, paid BSI standard).
  - **AHJ Caveat:** Local Building Control / Bristol City Council permitted-development and Building Regulations exemptions vary by floor area and boundary distance — please confirm with local Building Control.
- **Clear Dimensions & Quantities:**
  - Workshop depth (North-South): `3,000 mm` (consistent between email and `starter_shell.skp`).
  - Existing slab thickness: `100 mm`; starter wall height above slab: `2,400 mm`.
  - South entrance door rough opening: `1,000 mm` wide × `2,100 mm` high (requires `>= 100 mm` lintel end bearing each side under Approved Document A Section 2C Para. 2C24(a)).
- **Gaps & Conflicts Found:**
  - **Conflict 1 (Footprint Width):** Client email specifies `4,000 × 3,000 mm`, whereas `starter_shell.skp` actually measures **`4,200 × 3,000 mm`** (`200 mm` wider along X).
  - **Gap 1 (Wall Build-Up):** Outer brick leaf thickness, inner block leaf thickness, clear cavity width, and lintel depth/bearing length are not specified.
  - **Gap 2 (Roof Form & Dimensions):** Roof type (flat vs mono-pitch vs gable), pitch/fall, and overhang depth are omitted.
  - **Gap 3 (Door Placement):** Horizontal position of the `1,000 mm` door along the south wall is not stated.
  - **Gap 4 (Scope):** Unclear whether to add new strip footings below the existing slab, include windows, or model roof rafters vs a roof shell.

---

## Questions Before Modelling (Reply "proceed" to accept all proposed defaults, or override any item)

### 1. Location & Code
- **Q1.** Should I run SAIE's offline masonry checks against `location="England"` (Approved Document A Section 2C) and treat this as an outbuilding subject to your local Building Control confirmation?
  - **Proposed default:** Yes — apply `location="England"` for `check_masonry_elements` (leaf `>= 90 mm`, cavity `>= 50 mm`, lintel bearing `>= 100 mm`), noting local Building Control confirmation is required.

### 2. System & Sizes
- **Q2.** What brick/block leaf thicknesses, clear cavity width, and lintel end bearing should be modelled?
  - **Proposed default:** `102.5 mm` brick outer leaf + `75 mm` clear cavity + `100 mm` block inner leaf (`277.5 mm` total wall) with `150 mm` lintel end bearing each side and `215 mm` lintel height (modelling placeholder exceeding Approved Document A minimums; confirm with engineer/manufacturer).

### 3. Scope & Deliverables
- **Q3.** Should we keep the existing `100 mm` slab as-is (no new strip footings), omit windows, and model a clean roof shell (no internal rafters)?
  - **Proposed default:** Keep existing `100 mm` slab, model cavity walls + lintelled doorway + roof shell (no windows or footings), and save to a new `.skp` without overwriting `starter_shell.skp`.

### 4. Missing Dimensions
- **Q4.** What roof form, pitch/fall, and eave overhang should be used?
  - **Proposed default:** Symmetrical `20°` gable roof with `300 mm` eave/verge overhangs (keeping total ridge height well below `3.5 m` — adjust if `2.5 m` boundary height limit applies).
- **Q5.** Where along the south wall should the `1,000 × 2,100 mm` entrance door be placed?
  - **Proposed default:** Centered on the south wall.

### 5. Conflicts
- **Q6.** The email states **`4,000 × 3,000 mm`**, while `starter_shell.skp` measures **`4,200 × 3,000 mm`** — which footprint width governs?
  - **Proposed default:** Keep **`4,200 × 3,000 mm`** to match the existing poured slab in `starter_shell.skp`.

Once you reply (or say "proceed with defaults"), I will build the updated cavity-wall workshop `.skp` and run `check_masonry_elements(..., location="England")` end-to-end without pausing for minor choices.
