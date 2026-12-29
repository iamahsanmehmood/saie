---
name: takeoff-and-quantities
description: Disciplined construction quantity takeoff, schedule reconciliation, revision comparison, and pre-delivery checking using SAIE's offline file_quantities and file_compare tools alongside drawing schedules. Covers the three core takeoff rules, bidirectional schedule tie-outs, 3D surface-area vs net-area distinctions, hidden and non-solid audits, revision delta reporting, and a complete OpenSKP-verified worked example. Read before producing or auditing any quantity takeoff.
---

# Construction Takeoff & Quantities with SAIE

Read this skill before counting members, measuring areas or volumes, reconciling a `.skp` model against schedules, or auditing a revision change. Companion reference tables and checklists live in [reference-reconciliation-and-checks.md](reference-reconciliation-and-checks.md) (MCP resource `saie://skills/takeoff-and-quantities/reference-reconciliation-and-checks.md`).

> **Scope boundary:** This skill teaches **quantity measurement, schedule reconciliation, revision comparison, and quality checks** only. It does **not** supply pricing, unit rates, waste markups, or company-specific estimating rules. Never invent prices or rates unless the user explicitly provides them.

---

## 1. The Three Core Takeoff Rules

1. **Never invent or hand-type a quantity.** Every count, area, length, and volume must come directly from a tool reading the model (`file_quantities`, `file_inspect`, `file_info`, `file_compare`), from a printed dimension quoted verbatim from a drawing, or from a measurement at a proven scale. Let the tools sum—never estimate or type totals by hand.
2. **Schedules govern, and are copied verbatim.** Architectural schedules (doors, windows, finishes) and structural schedules (headers/lintels, columns/pack studs, beams, trusses, footings) belong to the architect or structural engineer. Record schedule designations verbatim and tie counts to them—never silently "correct", complete, or reinterpret a schedule. If a schedule contradicts itself or disagrees with the model or plan, report the contradiction explicitly and stop short of guessing.
3. **What does not tie up is reported, never smoothed over.** Every takeoff ends with an explicit **Checks / Reconciliation** list and a **Not Measured** list (with the reason each item could not be proved). A flagged `CHECK` item takes a reviewer one minute to resolve; a confident wrong number corrupts downstream procurement and fabrication. A takeoff is not complete while any `CHECK` item remains unexplained.

---

## 2. Inputs, Scope, and One-Source-Per-Quantity Discipline

Before running a single quantity query:

- **Lock scope first:** Confirm what is in scope vs excluded (storeys/levels, structural vs architectural trades, existing or masonry walls vs new framing, optional areas such as garages or canopies).
- **Never overwrite received inputs:** Keep original `.skp` models and drawing files untouched. Save every revision beside the prior baseline so `file_compare` can audit every change cleanly.
- **One authoritative source per quantity:** The same wall, beam, or opening often appears on architectural plans, structural framing layouts, slab plans, and 3D `.skp` models. Declare which source governs each quantity, measure it there only, and use the other sources purely for cross-checking—never double-count across views or overlapping layers/tags.
- **State units on every column:** SketchUp stores coordinates internally in inches; SAIE's `file_quantities` outputs `m²`, `m`, and `m³` alongside `mm` and `in`. Always distinguish:
  - **Total 3D surface area** (all 6+ faces of a closed 3D solid, such as both wall faces plus edges/ends),
  - **Single-sided / net elevation or plan area** (e.g., roof sheet area or slab top footprint),
  - **Linear length (`m` / `mm`)**,
  - **Closed manifold solid volume (`m³`)**, and
  - **Piece counts (`ea`)** by definition/mark.

---

## 3. How a Takeoff Ties to Schedules (Bidirectional Reconciliation)

A takeoff is not checked until it reconciles in **both directions**:

### Direction 1: Schedule & Drawings → Model & Takeoff
Every scheduled mark (e.g., door `D1`, window `W2`, column/post `P1`, header/lintel `H1`, beam `B1`, finish `F1`) must map cleanly to one of three buckets:
- **Accounted for:** Matched to its placed instances (`instance_counts_by_definition`) or area/volume line item.
- **Explicitly excluded by scope:** Noted with the scope exclusion reason.
- **`CHECK` (missing from model):** Scheduled on the drawings but absent (or under-counted) in the `.skp` model.

### Direction 2: Model & Takeoff → Schedule & Drawings
Every placed component, group, material, and tag in the `.skp` model must also trace back to the schedule or drawings:
- An opening or header present in the model but absent from the schedule is a **`CHECK`**—never assume "every scheduled item was counted" means "nothing extra or unscheduled exists in the model".
- Unassigned `<default>` materials, untagged loose root geometry (`file_inspect(path, "root")`), or hidden helper groups must be inspected and either explained (e.g., non-building setting-out grid) or flagged as **`CHECK`**.

### Countable-in-One-Place Rule
- Report each scheduled type's **grand total on one single summary row** (never split the same mark across disconnected sub-rows that make a reviewer think items are missing), backed by a traceable breakdown showing which instances/groups make up that total.
- When raising a `CHECK` item for a reviewer, always state three things plainly: **(1)** what the model and schedule actually show, **(2)** the exact question/discrepancy, and **(3)** what the current takeoff assumes until confirmed (and whether the answer changes the headline numbers).

---

## 4. Measuring with `file_quantities` and Auditing Revisions with `file_compare`

### Step A — Baseline Takeoff (`file_info`, `file_tree`, `file_quantities`)
1. Call `file_info(path)` to check format, units, total counts, tag list, material list, and overall `bounds_mm`.
2. Call **`file_quantities(path, include_hidden=True)`** AND **`file_quantities(path, include_hidden=False)`**:
   - Inspect `instance_counts_by_definition` for piece counts of repeated components (posts, doors, windows, beams, trusses). Watch for accidental *Make Unique* forks (`Post`, `Post#1`, `Post#2`) that split one component's count across multiple definitions.
   - Inspect `face_area_by_material` and `face_area_by_tag` and verify their sums match `totals.total_face_area_m2`.
   - Inspect `solid_volumes` for closed manifold solid volumes (`m³`). Remember: **open faces and nested container groups are not solids** and do not appear in `solid_volumes`—check `file_tree` (`is_solid`) so you never mistake a missing non-solid group for zero volume.
   - Compare `include_hidden=True` vs `include_hidden=False`: if `hidden_skipped` is non-zero, inspect the hidden items with `file_tree` to verify whether they are non-building helpers (exclude with note) or accidentally hidden building elements (`CHECK`).
3. Watch the **3D solid surface-area trap**: For a closed 3D solid box (such as a `4000 × 3000 × 150 mm` slab), `file_quantities` sums all 6 faces (`26.10 m²`), whereas the slab's top plan area is `12.00 m²`. Use `solid_volumes` (`1.80 m³`) for volume, single-face sheets or `file_inspect` face breakdown for one-sided cladding/plan area, and never confuse 6-face surface area with net elevation or floor area.

### Step B — Revision Comparison (`file_compare`)
Whenever a revised `.skp` arrives, run **`file_compare(rev_a_path, rev_b_path)`** (which matches strictly by names and content, never internal IDs):
- Check `identical`: if `true`, parts, geometry, materials, tags, scenes and bounds did not change (`not_compared` names the rest).
- Check `parts` (`added`, `removed`, `changed` with `before` and `after`) for single parts that were moved, renamed or changed; a count or an area does not show this.
- Check `definitions` (`added`, `removed`, `changed`) to see if an existing repeated component changed size or geometry (which changes quantities even when its instance count stayed the same).
- Check `instance_counts_by_definition` (`added`, `removed`, `changed` with exact `before`, `after`, `delta`).
- Check `materials` (`added`, `removed`, `changed` RGB/opacity/texture) and `tags` (`added`, `removed`, `changed`).
- Check `face_area_by_material` and `face_area_by_tag` (`delta_m2`, `delta_faces`) and `bounds_mm` (`delta_size_mm`).
- Present every revision update as a **Before / After / Delta / Reason** table tied directly to `file_compare` and `file_quantities`.

---

## 5. Pre-Delivery Takeoff Checks List

Run every check before handing over numbers:

1. **Scope & exclusions stated:** Every in-scope and out-of-scope trade/element is named up front.
2. **Internal area tie-out:** `sum(face_area_by_material) == sum(face_area_by_tag) == totals.total_face_area_m2`.
3. **3D surface area vs net area verified:** No 6-face solid surface area is mislabelled as a single-sided plan, roof, or cladding area.
4. **Hidden entities audited:** Both `include_hidden=True` and `include_hidden=False` were run; every skipped entity is identified and classified (helper vs accidentally hidden building element).
5. **`<default>` material & `Layer0` root geometry audited:** Any `<default>` material area or `root_faces` / `root_edges` is inspected via `file_inspect(path, "root")` and explained or flagged as `CHECK`.
6. **Non-solid containers audited:** Every `is_solid: false` container in `file_tree` is verified (expected open sheet like roofing vs broken non-manifold solid that should have had a volume).
7. **Schedule ↔ model bidirectional tie-out:** Every scheduled mark is accounted for in one summary row, and no unscheduled model component is silently omitted.
8. **Unique-component split check:** No repeated item was accidentally forked into `Name#1`, `Name#2` definitions.
9. **Revision delta audited (if revising):** `file_compare(baseline, revision)` explains 100% of count, area, material, tag, and bounds deltas.
10. **Open `CHECK` & `Not Measured` items surfaced first:** No invented numbers, no unstated assumptions, no guessed rates.

---

## 6. Worked Example: Pavilion Takeoff & Revision Audit (OpenSKP-Verified)

This worked example uses two small `.skp` models (`pavilion_rev_a.skp` and `pavilion_rev_b.skp`) built with OpenSKP's writer and verified directly in SAIE's unit test suite (`tests/unit/test_skills.py`).

### Revision A — Model Description & Schedule
- **Slab (`Slab_GF`, closed solid group, tag `Slab`, material `Concrete` RGB `[160, 160, 160]`):** `4000 × 3000 × 150 mm` at `(0, 0, 0)`.
- **Steel Posts (`Post_100x100`, closed solid component, tag `Columns`, material `Steel` RGB `[90, 105, 120]`):** `100 × 100 × 2400 mm`, 4 instances (`Post_1..Post_4`) at the slab corners, `z = 150..2550 mm`.
- **Roof Sheet (`Roof_Deck`, single open face group, tag `Roof`, material `MetalRoof` RGB `[110, 125, 135]`):** `4000 × 3000 mm` at `z = 2550 mm` (open 1-face sheet, intentionally non-solid).
- **Hidden Helper (`SettingOut_Grid`, hidden group on hidden tag `Helpers`, unpainted `<default>`):** 1 face `500 × 500 mm` at `z = 0`.
- **Structural Schedule (Rev A):** `Slab_GF` = `1.80 m³` concrete (`12.00 m²` plan); `Post_100x100` = `4 ea`; `Roof_Deck` = `12.00 m²` metal roofing.

### Step 1 — Run `file_quantities("pavilion_rev_a.skp")`
Running both `include_hidden=True` and `include_hidden=False` returns:

| Metric | `include_hidden=True` | `include_hidden=False` | Notes |
|---|---:|---:|---|
| Total instances | 7 | 6 | 1 hidden instance skipped (`SettingOut_Grid`) |
| Total faces / edges | 32 / 68 | 31 / 64 | `SettingOut_Grid` accounts for 1 face, 4 edges |
| Total face area (`m²`) | `42.270000` | `42.020000` | Delta = `0.250000 m²` (`500 × 500 mm` helper) |
| Closed solids (`count` / `m³`) | `5` / `1.896000` | `5` / `1.896000` | 1 slab (`1.800`) + 4 posts (`4 × 0.024 = 0.096`) |

**Breakdown by Material & Tag (Rev A, `include_hidden=True`):**

| Material | Tag | Faces | 3D Face Area (`m²`) | Solid Volume (`m³`) | Takeoff Interpretation |
|---|---|---:|---:|---:|---|
| `Concrete` | `Slab` | 6 | `26.100000` | `1.800000` | Closed 6-face solid (`2×(12+0.6+0.45) = 26.10 m²`); plan footprint is `12.00 m²` (top face only) |
| `Steel` | `Columns` | 24 | `3.920000` | `0.096000` | `Post_100x100`: `4 ea` (`0.98 m²` & `0.024 m³` per post) |
| `MetalRoof` | `Roof` | 1 | `12.000000` | *(non-solid)* | Single-sided roof sheet (`4.0 × 3.0 m`); correctly absent from `solid_volumes` |
| `<default>` | `Helpers` | 1 | `0.250000` | *(non-solid)* | **CHECK resolved:** hidden `SettingOut_Grid` — non-building helper, excluded from visible takeoff |
| **Total (all)** | — | **32** | **`42.270000`** | **`1.896000`** | Sum by material (`42.27`) == sum by tag (`42.27`) == `total_face_area_m2` |
| **Total (visible)** | — | **31** | **`42.020000`** | **`1.896000`** | Matches Rev A schedule: `4` posts, `1.80 m³` concrete slab, `12.00 m²` roofing |

### Step 2 — Revision B Arrives: Run `file_compare("pavilion_rev_a.skp", "pavilion_rev_b.skp")`
In Revision B, the pavilion is extended `+1000 mm` along `+X` (to `5000 × 3000 mm`), two mid-bay posts are added (`4 → 6`), two timber edge beams (`EdgeBeam_100x200`, `5000 × 100 × 200 mm`, material `Timber`, tag `Beams`) are added between `z = 2550..2750 mm`, the roof deck lifts to `z = 2750 mm` and extends to `5000 × 3000 mm` with a darker charcoal `MetalRoof` color (`[110, 125, 135] → [70, 85, 95]`), and the hidden `SettingOut_Grid` helper is removed.

`file_compare` and `file_quantities("pavilion_rev_b.skp")` confirm every delta exactly:

| Item / Category | Rev A (All) | Rev B (All) | Delta | `file_compare` Evidence |
|---|---:|---:|---:|---|
| World bounds (`size` mm) | `[4000, 3000, 2550]` | `[5000, 3000, 2750]` | `[+1000, 0, +200]` | `bounds_mm.changed = true` (`+1000 mm` length, `+200 mm` beam depth) |
| `Post_100x100` count | `4 ea` | `6 ea` | `+2 ea` | `instance_counts_by_definition.changed["Post_100x100"]` |
| `EdgeBeam_100x200` count | `0 ea` | `2 ea` | `+2 ea` | `definitions.added = ["EdgeBeam_100x200"]`, `tags.added = ["Beams"]` |
| `SettingOut_Grid` count | `1 ea` | `0 ea` | `-1 ea` | `definitions.removed = ["SettingOut_Grid"]`, `tags.removed = ["Helpers"]` |
| `Concrete` (`Slab`) area / vol | `26.10 m²` / `1.800 m³` | `32.40 m²` / `2.250 m³` | `+6.30 m²` / `+0.450 m³` | `definitions.changed`: `Slab_GF` (`4000 → 5000 mm`) |
| `Steel` (`Columns`) area / vol | `3.92 m²` / `0.096 m³` | `5.88 m²` / `0.144 m³` | `+1.96 m²` / `+0.048 m³` | `+2` posts × `0.98 m²` / `0.024 m³` |
| `Timber` (`Beams`) area / vol | `0.00 m²` / `0.000 m³` | `6.08 m²` / `0.200 m³` | `+6.08 m²` / `+0.200 m³` | `materials.added = ["Timber"]`; `2` beams × `3.04 m²` / `0.100 m³` |
| `MetalRoof` (`Roof`) area | `12.00 m²` | `15.00 m²` | `+3.00 m²` | `definitions.changed`: `Roof_Deck`; `materials.changed`: `MetalRoof` RGB `[110,125,135] → [70,85,95]` |
| `<default>` (`Helpers`) area | `0.25 m²` | `0.00 m²` | `-0.25 m²` | `face_area_by_material.removed["<default>"]` |
| **Grand Total Surface Area** | **`42.27 m²`** | **`59.36 m²`** | **`+17.09 m²`** | `+6.30 + 1.96 + 6.08 + 3.00 - 0.25 = +17.09 m²` (exact tie-out) |
| **Grand Total Solid Volume** | **`1.896 m³`** (`5` solids) | **`2.594 m³`** (`9` solids) | **`+0.698 m³`** (`+4` solids) | `+0.450 + 0.048 + 0.200 = +0.698 m³` (exact tie-out) |

### Step 3 — Handover Summary & Open Checks
- **Headline Rev B quantities:** `2.250 m³` concrete slab (`15.00 m²` plan footprint), `6 ea` `Post_100x100` (`0.144 m³`), `2 ea` `EdgeBeam_100x200` (`0.200 m³`), `15.00 m²` `MetalRoof` sheeting (finish color updated to RGB `[70, 85, 95]`).
- **Not Measured:** Fasteners, base plates, roof purlins/flashing, and foundation piers (not modelled in the `.skp` files).
- **Open `CHECK` items:** Confirm with the architect/engineer that the `MetalRoof` color change (`[110, 125, 135] → [70, 85, 95]`) and the added `EdgeBeam_100x200` timber beams match the updated Rev B structural and finishes schedules.
