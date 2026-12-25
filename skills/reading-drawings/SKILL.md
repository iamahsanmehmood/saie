---
name: reading-drawings
description: How a construction drawing set is organised (title blocks, revisions, sheet index, plans, elevations, sections, details, schedules, structural layouts, scales, grids, levels, dimension chains, tags, symbols, line types) and how to analyse one rigorously without inventing quantities or hiding contradictions. Read before interpreting, measuring, or modelling from any architectural or structural drawing set.
---

# Reading Construction Drawings

Read this skill before interpreting, measuring, verifying, or modelling from any architectural or structural drawing set. Companion lookup tables (discipline prefixes, abbreviations, metric/imperial scales, line-type and hatch glossary, cross-sheet audit checklist) live in [reference-symbols-and-checklists.md](reference-symbols-and-checklists.md) (MCP resource `saie://skills/reading-drawings/reference-symbols-and-checklists.md`).

> **Use `drawing_read(path)` on PDF and DXF files first:** When the user provides `.pdf` or `.dxf` drawing files, call SAIE's offline `drawing_read(path)` tool (CLI: `saie drawing read <path>`) instead of relying only on screenshots or rendered images.
> - On **PDF** files, `drawing_read` extracts per-page text, dimension strings, scale notes, title-block fields, sheet index entries, paper size, and vector line segments (in mm) when CAD vectors exist — and flags `is_likely_scanned: true` when the PDF is a raster scan requiring visual inspection.
> - On **DXF** files, `drawing_read` extracts units (`$INSUNITS`), layers, lines, polylines, `DIMENSION` measurements/overrides, blocks & placed `INSERT` attributes (title blocks, door/window tags), `TEXT`/`MTEXT`, layouts, and extents directly from the CAD data.
> - **To see a sheet, call `drawing_view(path, page)`**, for scans and wherever a dimension is unclear. Look at the whole page first, then at one `region` after another until every number can be read. Never guess a number from a small picture. `lines=true` gives exact line positions.
> - **Calibrate each view once** with 3 to 6 known points far apart, such as grid crossings, and check `largest_point_error_mm`. Written dimensions win over measured ones.
> - **After building, call `drawing_compare`** (through the group `check`) for every plan and elevation. Correct what is listed under `off`, or note why it differs, and compare again. Then go through `not_in_model`: look at each place with `drawing_view` and decide whether something was forgotten.
> - Combine `drawing_read` output with `project-intake` to build your Findings Sheet before asking your grouped intake questions.

---

## 1. Five Non-Negotiable Method Rules

These rules govern every drawing analysis, takeoff, and pre-modelling review:

1. **Read the whole set before measuring anything.** Open every sheet—cover, index, general notes, legends, schedules, plans, elevations, sections, details, and structural sheets—before recording a single dimension. Critical constraints (wall build-ups, ceiling steps, structural lintels, datum definitions, exclusions) frequently sit in notes, schedules, or detail sheets that an index title does not advertise.
2. **Never invent a quantity.** Every figure you report must trace to either (a) a printed (figured) dimension quoted verbatim with its sheet number and location, or (b) a measurement taken on a view whose scale you have proven. Never guess an unshown height, thickness, or count, and never type a hand-guessed total—sum recorded items explicitly.
3. **Prove the scale per view before scaling anything.** Do not blindly trust the scale printed in a title block. Drawings are routinely reprinted "fit to page", reduced from A1 to A3, or contain multiple details at different scales. Verify each view against its longest overall printed dimension chain (and graphic scale bar if present). Whenever a printed dimension covers a run, **the printed dimension governs over any scaled length**.
4. **Report what the drawing cannot prove as *Not Known*, with the reason.** A missing elevation, an unlabelled wall type, an unscheduled opening, or a footing cut off at a break line cannot be turned into a fact by assumption. List every gap explicitly under **Not Known** with why the set cannot establish it.
5. **Report contradictions between sheets; never resolve them silently.** If a floor plan, elevation, section, schedule, or structural sheet disagree (for example, a window width on the plan vs the window schedule, or a ceiling height on an elevation vs a section), quote **both** sheets and values verbatim and flag the conflict for the designer or engineer. Never silently pick one and move on.

> **General precedence note (context only):** Industry drawing contracts normally treat figured dimensions as governing over scaled lengths, large-scale details over small-scale plans, schedules/specifications over general labels, and structural sheets over architectural backgrounds for structural member sizing. Even when precedence points to a likely intent, **still report every discrepancy explicitly** so the responsible professional confirms it.

---

## 2. What a Construction Drawing Set Contains

A drawing set is a **coordinated multi-view projection** of one 3D building. No single sheet tells the whole story; every sheet type proves certain facts and **cannot** prove others.

### Title Block, Revision Block & Sheet Index
- **Title block** (usually bottom-right or right edge): project title, sheet number, sheet title, stated scale(s) (watch for `As Shown` or `NTS` = Not To Scale), original paper size (e.g., `A1`, `A3`, `ARCH D`), date, issue status (`For Information`, `For Tender`, `For Construction`), and discipline prefix (`A-` architectural, `S-` structural, `C-` civil, `M-`/`E-`/`P-` services).
- **Revision block & clouds:** lists revision letters/numbers (`Rev A`, `Rev 2`), dates, and descriptions; revision clouds with numbered triangles mark what changed on the sheet. Always verify you are reading the **latest revision** across all sheets and flag mixed or superseded revisions.
- **Sheet index / drawing list:** usually on the cover sheet (`A-000` / `G-001`). Use it to verify no sheets are missing from the package you received—if the index lists `A-202 North & West Elevations` and it is absent, that is a concrete gap to report.

### General Notes, Legends & Schedules (Read These First)
- **General notes:** governing standards, default dimensions (`UNO` = Unless Noted Otherwise), material specs, datum definitions, and workmanship/verification notes (`VIF` = Verify In Field).
- **Legends:** wall-type legends (`WT-1`, `WT-2`), symbol keys, hatch patterns, and line-type meanings.
- **Schedules:** tabular specs keyed to callout tags on plans/elevations:
  - *Door and window schedules:* tag (`D01`, `W02`), width × height (check carefully whether numbers are **frame/nominal size**, **rough/structural opening**, or **clear leaf width**!), sill or head height, glazing/hardware, fire rating.
  - *Wall-type schedule:* stud/masonry core thickness, lining layers, insulation, overall finished width, fire/acoustic rating.
  - *Structural schedules (footings, slabs, columns, lintels/beams, trusses):* member marks (`L1`, `B2`, `C1`), section sizes, bearing requirements, notes.

### Core Drawing Types — What Each Proves and Cannot Prove

| Sheet Type | What It Is | What It Proves | What It Cannot Prove Alone |
|---|---|---|---|
| **Site Plan** | Top-down view of the lot and building footprint | Property boundaries, setbacks, north arrow, site contours, finished floor datum (`FFL`/`RL`), orientation, easements | Interior layout, wall heights, structural framing |
| **Floor Plan** | Horizontal cut ~1.0–1.2 m above `FFL`, looking down | Room layout, wall positions and thicknesses (if dimensioned/tagged), door/window locations and swings, grids, overall & chain dimensions, section/detail callouts, dashed overhead lines (beams, eaves, bulkheads) | Wall heights, sill/head heights (unless annotated/scheduled), roof pitch, slab thickness, footing depths |
| **Roof Plan** | Top-down view of roof surfaces (or dashed overlay on floor plan) | Roof geometry (ridges, hips, valleys, gables), eaves overhangs, slope directions & pitch arrows, gutters/downpipes, roof levels | Wall layout below, ceiling framing depth, truss web geometry |
| **Elevations** (`N / S / E / W`) | Orthographic vertical view of each exterior face | Exterior vertical levels (`FFL`, window head/sill, eave/fascia, ridge), roof pitch symbol, exterior openings on that face, exterior cladding/finishes | Wall thicknesses, interior partitions, interior ceiling heights/steps, slab/footing depth, hidden opposite-side faces |
| **Sections** (`A-A`, `B-B`) | Vertical cut through the building along a callout line on the plan | Floor-to-ceiling height, floor-to-floor height, slab/floor buildup, ceiling/roof framing zone, eave soffit, stepped floors, raked ceilings, foundation/wall/roof vertical junctions | Conditions outside the cut plane (always check the section arrow direction on the plan to see which way the view looks) |
| **Enlarged Details** (`1:5`–`1:20`) | Zoomed junction callouts (`3/A-501`) | Exact assembly layers, flashings, sill/head clearances, slab edge thickenings, truss/rafter heel bearings, waterproofing | Where the detail applies globally unless keyed by callouts or `TYP` notes |
| **Structural & Framing Plans** | Foundation, floor framing, wall bracing/framing, and roof framing plans | Load paths, bearing wall locations, span directions (double-headed arrows), beam/lintel marks (`B1`, `L1`), post/column locations, bracing/tie-down locations, truss/joist layout & spacing | Architectural finishes, non-structural joinery (and architectural plans do not govern structural sizing when engineering drawings exist) |

---

## 3. Scales, Grids, Levels, Dimensions, Tags & Line Types

### Scale
- **Metric ratio:** `1:50` means 1 mm on paper = 50 mm in reality (`1:100` for site/overview plans, `1:50` for residential plans/elevations, `1:20` for sections, `1:10` / `1:5` for details).
- **Imperial architectural scale:** `1/4" = 1'-0"` equals `1:48`; `1/8" = 1'-0"` equals `1:96`; `3/16" = 1'-0"` equals `1:64`.
- **Proving scale:** Measure the drawn length of the longest overall printed dimension chain on the view (say printed `6000 mm` measures `120.0 mm` on the sheet → proven scale = `6000 / 120 = 1:50`). Check a perpendicular overall dimension too to catch non-uniform stretching. Never measure a view marked `NTS`.

### Grids and Levels
- **Grids:** Letters (`A, B, C...`) along one axis and numbers (`1, 2, 3...`) along the other, shown as dash-dot lines terminating in numbered bubbles. Reference locations precisely as e.g. `Grid A–B along Grid 2`.
- **Levels / Datums:** Target-circle level symbols show vertical elevation relative to a datum: `FFL` (Finished Floor Level, often `0.000` or an `RL` reduced level), `SSL` / `TOS` (Structural Slab Level / Top of Slab), `CLG` (Ceiling Level), `TOW` / `T.O.P.` (Top of Wall / Top of Plate). Subtracting two levels gives an exact vertical height—never assume `FFL` equals `SSL` if a screed/tile buildup is shown.

### Dimension Chains and Closure Checks
Plans normally stack **three parallel dimension chains** outside each facade:
1. **Outer chain:** Overall building length (end-to-end).
2. **Middle chain:** Grid spacing, major structural bays, or exterior wall offsets/projections.
3. **Inner chain:** Opening locations (to centerlines or jamb faces) and opening widths, plus interior wall tie-ins.

Always perform two checks on dimension chains:
- **Reference face check:** Determine whether dimensions run to **outside face of framing**, **outside face of cladding/masonry**, or **wall centerline**. A 200 mm exterior wall causes a 200–400 mm error if centerline and outer-face dimensions are mixed.
- **Closure check:** Add every sub-dimension in an inner or middle chain and compare with the outer overall dimension. If they do not sum cleanly, report the arithmetic mismatch—do not silently fudge a segment to make it close.

### Cross-Referencing Callouts and One-Sheet-Per-Quantity Discipline
- **Section cut line:** Thick line with arrows showing viewing direction and a bubble (`A / A-301` = Section A drawn on Sheet `A-301`).
- **Elevation marker:** Circle with directional pointer (`1 / A-201`).
- **Detail callout:** Dashed circle/rectangle around a junction linked to a bubble (`2 / A-501`).
- **Element tags:** Hexagons/circles/rectangles naming doors (`D01`), windows (`W01`), wall types (`WT-1`), lintels (`L1`), beams (`B1`).
- **One sheet per quantity:** The same wall or opening appears on architectural plans, slab plans, electrical plans, and framing plans. Pick **one** authoritative sheet for each quantity (e.g., architectural floor plan for wall layout, schedules for opening specs, structural framing plan for beams/lintels), state which sheet governs, and use other sheets only for cross-checking—never double-count.

### Line Types and Symbols (Core Patterns)
- **Continuous thick line:** Geometry cut directly by the plan or section plane (walls, columns, slab cut profile).
- **Continuous thin line:** Visible edges beyond the cut plane (sills below, furniture, fixtures, roof planes in elevation), dimension lines, leaders, and hatch fills.
- **Dashed line (short/medium dashes):** Hidden or overhead elements—beams, bulkheads, roof eaves/overhangs above the cut plane, or footings below ground.
- **Dash-dot (chain) line:** Centerlines, structural grids, section cut lines, and property boundaries.
- **Break line (zigzag / squiggle):** Part of a repetitive element or site is omitted to save space—never scale across a break line.

---

## 4. Step-by-Step Analysis Workflow

1. **Inventory & Revision Check:** List every sheet number, title, revision, date, and stated scale; compare against the sheet index to spot missing sheets or mixed revisions.
2. **Read Notes, Legends & Schedules First:** Extract datum definitions, default specs (`UNO`), wall-type build-ups, and every door/window/structural schedule row verbatim.
3. **Verify Scales per View:** Check the longest X and Y printed dimensions on each view you plan to measure. Record proven scale vs stated scale.
4. **Analyse Plans → Elevations → Sections → Details → Structural:** Map each element across views: horizontal footprint from plans, exterior heights/openings from elevations, vertical build-ups and framing depths from sections, junction rules from details, load paths and structural sizes from structural sheets.
5. **Run Cross-Checks:** Check dimension chain closure, plan-to-schedule tag counts and sizes, elevation-to-section height agreement, and architectural-to-structural wall alignment.
6. **Produce a Three-Part Findings Report:**
   - **Proven Facts** (each value tied to its sheet, view, and quoted dimension or proven-scale measurement)
   - **Contradictions** (both sheets and conflicting values quoted verbatim)
   - **Not Known / Cannot Be Proven** (every needed value absent from the set, with the specific reason)

---

## 5. Worked Example — Analysing a Single-Room Building Set

Below is a complete walkthrough on a fictional three-sheet drawing set for a detached single-room garden studio, showing exactly what an agent **can prove**, **must flag as a contradiction**, and **must report as not known**.

### The Drawing Set (Described in Words)
- **Sheet `A-101` — Floor Plan (`Rev B`, stated scale `1:50` at A3, North points straight up):**
  - Rectangular single-room studio on Grids `1–2` (West–East) and `A–B` (South–North).
  - **Outer dimension chains** (explicitly noted *"Dimensions to outside face of framed wall, cladding excluded, UNO"*):
    - South & North outer chains: `6000 mm` overall.
    - West & East outer chains: `4200 mm` overall.
  - **South inner chain** (left to right from SW outer corner): `1200` → `900` (door `D1`, swings inward) → `1500` → `1800` (window `W1`) → `600`.
  - **East inner chain** (bottom to top from SE outer corner): `1500` → `1200` (window `W2`) → `1500`.
  - **West and North walls:** drawn solid with no opening symbols and no inner opening dimensions.
  - **Wall-type tag** on all four perimeter walls: `WT-1`. The Wall Legend on `A-101` defines `WT-1` as *"140 mm framed stud wall + 13 mm internal plasterboard + external cladding (type/thickness by others)"*.
  - **Dashed perimeter line** offset outside all four walls labelled *"Roof overhang 450 mm typ."*
  - **Section callout** `A / A-301` cuts North–South through the middle of the room, arrows pointing East.
  - **Door & Window Schedule on `A-101`:**
    - `D1`: External hinged entry door, `900 W × 2100 H` (structural opening), sill `0`.
    - `W1`: Aluminum awning window, `1500 W × 1200 H` (structural opening), sill `900`.
    - `W2`: Aluminum fixed window, `1200 W × 1200 H` (structural opening), sill `900`.
  - **General Notes on `A-101`:** *"All dimensions in mm UNO. Structural framing sizes, lintels, roof trusses, and footings to structural engineer's drawings (not included in this architectural issue)."*
- **Sheet `A-201` — South & East Elevations (`Rev B`, stated scale `1:50` at A3):**
  - **South Elevation:** shows `D1` and `W1`, datum markers `FFL 0.000`, window/door head datum `+2100`, eave/fascia underside `+2700`, and a horizontal ridge line at `+3450`.
  - **East Elevation:** shows `W2` and the **gable** roof profile centered over the `4200 mm` width, with ridge datum `+3450` and a printed roof slope note `20°`.
  - **North and West Elevations:** *not included* in this 3-sheet package.
- **Sheet `A-301` — Section A-A (`Rev B`, stated scale `1:20` at A3):**
  - Cut runs South–North across the `4200 mm` span, looking East (so East wall with `W2` is seen in background elevation).
  - Shows **100 mm thick concrete slab-on-ground** with top surface at `FFL 0.000` (`TOS 0.000`) and perimeter edge thickening marked *"Edge beam — see Structural"* (footing depth cut off with a break line).
  - Shows perimeter walls `WT-1` (`140 mm` stud zone) rising from `FFL 0.000` to **top of wall plate `+2700`**, flat ceiling lining at `CLG +2700`, and an unlabelled triangular hatched roof-truss zone above `+2700` rising to ridge `+3450` with `450 mm` horizontal eaves overhang on both South and North walls.

### Worked Analysis Output

#### 1. Scale & Closure Checks
- **South inner chain closure (`A-101`):** `1200 + 900 + 1500 + 1800 + 600 = 6000 mm` — closes cleanly to the `6000 mm` outer chain.
- **East inner chain closure (`A-101`):** `1500 + 1200 + 1500 = 4200 mm` — closes cleanly to the `4200 mm` outer chain.
- **Scale check:** Before scaling any undimensioned feature on `A-101`, measure the drawn `6000 mm` South outer chain (at true `1:50` it must equal `120.0 mm`) and the `4200 mm` East outer chain (`84.0 mm`). On `A-301` (`1:20`), verify the `2700 mm` floor-to-ceiling height equals `135.0 mm`.
- **Roof geometry arithmetic check (`A-201` / `A-301`):** Half-span across the `4200 mm` building width is `2100 mm`. From top of wall (`+2700`) to ridge (`+3450`) is `750 mm` rise. `atan(750 / 2100) = 19.65°`, which matches the `20°` rounded slope note within typical drafting rounding (note the exact `750 mm` datum rise governs the height; if a true `20.0°` pitch were held from wall outer face, rise would be `2100 × tan(20°) = 764 mm` — flag the `14 mm` rounding note when detailing the truss heel).

#### 2. What Can Be Proven (with Source)
- **Building footprint (to outside face of wall framing):** `6000 mm (W–E) × 4200 mm (S–N)` = `25.20 m²` gross framed footprint (`A-101` outer chains and dimension note).
- **Interior clear room dimensions (between plasterboard faces):** wall frame `140 mm` + internal plasterboard `13 mm` = `153 mm` per side → `6000 − 2(153) = 5694 mm` (W–E) × `4200 − 2(153) = 3894 mm` (S–N) = `22.17 m²` net internal floor area (`A-101` outer chains + `WT-1` wall legend).
- **Floor-to-ceiling / top-of-wall height:** `2700 mm` (`FFL 0.000` to `CLG +2700` / top of wall `+2700`, confirmed on both `A-201` and `A-301`).
- **Concrete slab thickness (main field):** `100 mm` (`A-301` section label).
- **Roof form and overhang:** Gable roof with ridge running West–East at `+3450`, eaves overhang `450 mm` on all four sides (`A-101` dashed perimeter note, `A-201`, `A-301`).
- **Confirmed openings:**
  - `D1` on South wall: `900 W × 2100 H`, sill `0`, starting `1200 mm` from SW outer corner (`A-101` plan + schedule + `A-201`).
  - `W2` on East wall: `1200 W × 1200 H`, sill `900`, head `+2100`, starting `1500 mm` from SE outer corner (`A-101` plan + schedule + `A-201` + `A-301`).

#### 3. Contradictions to Report (Do NOT Resolve Silently)
- **Window `W1` width conflict (`A-101` plan chain vs `A-101` schedule):** The South wall inner dimension chain prints `1800 mm` for `W1` (and sums cleanly to `6000 mm`), whereas the Door & Window Schedule on the same sheet lists `W1` as `1500 W × 1200 H`. **Action:** Quote both figures (`1800 mm` on plan chain vs `1500 mm` in schedule) and request confirmation from the architect before ordering or cutting `W1`.
- **Ridge height vs roof pitch (`A-201` / `A-301`):** Ridge datum `+3450` above `+2700` top-of-wall yields `750 mm` rise (`19.65°` over `2100 mm` half-span) vs printed `20°` pitch (`764 mm` rise, `+3464` ridge — a `14 mm` difference, or dependent on heel height). Flag for truss/rafter detailing confirmation.

#### 4. Not Known / Cannot Be Proven from This Set (with Reasons)
- **Structural member sizes, stud/truss spacing, material (timber vs steel), and lintel sizes over `D1`, `W1`, `W2`:** Explicitly excluded by General Notes (*"to structural engineer's drawings, not included"*).
- **Edge-beam / footing depth and reinforcement:** Cut off at a break line on `A-301` and deferred to missing structural drawings.
- **External cladding type and thickness (and thus finished external dimensions):** `WT-1` legend states *"external cladding (type/thickness by others)"* and outer chains exclude cladding.
- **North and West exterior finishes, downpipes, or high-level vents above the plan cut plane:** North and West elevations are missing from the drawing package; `A-101` only proves no openings exist at the `~1.0–1.2 m` plan cut height, not high-level windows or gable vents.
- **Site datum (`RL`), wind classification, soil class, and property setbacks:** No site plan or engineering specification is included.
- **Electrical, lighting, plumbing, and insulation R-values:** No MEP sheets or energy specification are included.
