## Findings Sheet

- **Inputs Reviewed:**
  - `drawings/A101_floor_plan.txt` — Ground floor plan of the single-storey rear extension showing overall footprint, wall thickness, patio door `D1`, windows `W1`/`W2`, and knock-through opening.
  - `drawings/A201_elevations.txt` — South and East exterior elevations showing eaves height, gable roof form, `400 mm` overhangs, patio door `D1`, and window `W1` (West elevation omitted).
  - `drawings/S101_foundation_notes.txt` — Preliminary structural notes specifying a `100 mm` slab-on-grade and un-dimensioned strip footings, with wall framing and roof framing TBC.
- **Scales & Units:** Millimeters (`mm`); `A101` and `A201` printed at `1:100 @ A3`, `S101` is `NTS` (Not To Scale).
- **Construction System:** Concrete slab-on-grade + strip footings (`S101`), framed stud exterior walls (**timber or LGS TBC**), symmetrical gable roof (**rafters or trusses TBC**).
- **Location & Governing Standards:** **Not Known** — no country, state, or province appears in the brief or title blocks. I have **not guessed** a building code jurisdiction (once you confirm the location, I will run `standards_lookup` and pass `location` to SAIE's `check_*` checks).
- **Clear Dimensions & Quantities:**
  - Extension projection (North-South): `3,600 mm` (consistent on `A101` and `A201`).
  - Exterior wall nominal thickness: `200 mm` (`A101`).
  - Slab-on-grade thickness: `100 mm` over DPM + `150 mm` granular sub-base (`S101`).
  - Eaves height above FFL: `2,550 mm`; eave overhang: `400 mm` (`A201`).
  - Window `W1` (East wall): `1,200 mm` wide × `1,200 mm` high, sill `900 mm` AFFL, head `2,100 mm` AFFL (`A101` + `A201`).
  - Patio door `D1` height: `2,100 mm`; knock-through opening on North wall: `3,000 mm` wide (`A101`/`A201`).
- **Gaps & Conflicts Found:**
  - **Conflict 1 (Overall Width):** `A101` Floor Plan shows `5,400 mm` overall width, whereas `A201` South Elevation shows `5,800 mm`.
  - **Conflict 2 (Patio Door D1 Width):** `A101` Floor Plan shows `D1` as `2,400 mm` wide, whereas `A201` South Elevation shows `2,100 mm` wide.
  - **Gap 1 (Location/Code):** No country/state/province stated.
  - **Gap 2 (Framing System & Sizes):** Wall framing (`timber` vs `LGS`, stud size & spacing) and roof framing (`trusses` vs `rafters`) are TBC.
  - **Gap 3 (Missing Dimensions):** Roof pitch / ridge height omitted on `A201`; floor-to-ceiling height omitted on `A101`; West elevation missing so `W2` height and sill height are omitted; strip footing width and depth omitted on `S101`.
  - **Gap 4 (Scope):** Unclear whether client-review model should be architectural shell only or full framing + foundations.

---

## Questions Before Modelling (Reply "proceed" to accept all proposed defaults, or override any item)

### 1. Location & Code
- **Q1.** What country and state/province is the project located in (so I can look up the governing code via `standards_lookup` and run location-matched `check_*` rules)?
  - **Proposed default:** Leave location unset (`location=None`) and report any checks with source-jurisdiction labels only until you confirm the AHJ.

### 2. System & Sizes
- **Q2.** Should the exterior walls be modelled as timber stud framing or cold-formed steel (LGS), and what nominal stud section/spacing placeholder should be used if framing is modelled?
  - **Proposed default:** Timber stud framing (`38 × 140 mm` nominal 2×6 at `600 mm` o.c. as an unengineered modelling placeholder, not structural design).
- **Q3.** Should the gable roof be modelled as a simple roof envelope, stick-framed rafters, or prefabricated trusses?
  - **Proposed default:** Architectural gable roof shell envelope for client review (no engineered truss layout).

### 3. Scope & Deliverables
- **Q4.** What level of detail should the `.skp` model include (architectural shell only vs full framing + strip footings, and any interior finishes)?
  - **Proposed default:** Architectural shell (100 mm slab, 200 mm exterior walls with punched openings, doors/windows, and gable roof with 400 mm overhangs, clean tags & materials), plus strip footing placeholders only if requested; no interior furniture.

### 4. Missing Dimensions
- **Q5.** What roof pitch (or ridge height) and internal floor-to-ceiling height should be used?
  - **Proposed default:** `25°` symmetrical gable pitch and `2,450 mm` clear ceiling height (matching `2,550 mm` eaves height).
- **Q6.** What sill height and height should be used for kitchen window `W2` (`900 mm` wide on West wall)?
  - **Proposed default:** `1,050 mm` sill AFFL × `1,050 mm` high (aligning `2,100 mm` head height with `W1` and `D1`).
- **Q7.** If footings are included, what strip footing width and depth should be modelled?
  - **Proposed default:** `450 mm` wide × `200 mm` deep concrete strip footing placeholder (subject to local soil/frost engineering).

### 5. Conflicts
- **Q8.** `A101` shows overall extension width **`5,400 mm`** while `A201` shows **`5,800 mm`** — which governs?
  - **Proposed default:** Use **`5,400 mm`** from `A101` Floor Plan.
- **Q9.** `A101` shows patio door `D1` width **`2,400 mm`** while `A201` shows **`2,100 mm`** — which governs?
  - **Proposed default:** Use **`2,400 mm`** from `A101` Floor Plan.

Once you confirm (or reply "proceed with defaults"), I will build the complete `.skp` model and run the offline checks end-to-end without stopping for minor details.
