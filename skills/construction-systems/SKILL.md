---
name: construction-systems
description: How light-frame construction assemblies go together (cold-formed steel LGS wall, timber stud wall, suspended floor, and pitched/trussed roof), the ground-up order of work, construction terminology across LGS and timber, and how to audit .skp framing models against SAIE's sourced public rule tables (AISI S230-19, AISI S240-20, HUD 2017, CMHC 2014) using check_* tools. Vocabulary and checks only; never generates framing automatically.
---

# Construction Systems, Vocabulary & Sourced Rule Checks

Read this skill before inspecting, checking, or reasoning about how light-frame residential assemblies (**LGS wall**, **timber stud wall**, **floor**, and **roof**) are put together, the order in which they are built, what every member is called, and how to run SAIE's offline `check_*` tools against the sourced rule tables under `rules/`. Companion assembly comparisons and the complete sourced rule-table reference live in [reference-assemblies-and-rules.md](reference-assemblies-and-rules.md) (MCP resource `saie://skills/construction-systems/reference-assemblies-and-rules.md`).

> **Strict scope boundary (checks and vocabulary only):** This skill and SAIE's `check_*` tools provide **construction vocabulary and advisory model checks** grounded in public standards (`AISI S230-19`, `AISI S240-20`, `HUD Residential Structural Design Guide 2017 Edition`, and `CMHC Canadian Wood-Frame House Construction 2014 Revised Edition`). SAIE **does not generate structural framing automatically**, does **not** size members for load, and never embeds proprietary manufacturer or closed-product framing tables. Every check emits advisory **warnings** citing its public source; actual member sizes, connections, bracing, and sign-off always come from the project's structural engineer and local building code.

---

## 1. How the Four Assemblies Are Put Together

### A. Cold-Formed Steel (LGS / CFS) Wall Assembly
An LGS wall is a thin-walled galvanized steel frame assembled from folded open profiles fastened mechanically with self-drilling screws:

1. **Bottom track (U-section):** Anchored flat to the concrete slab or floor deck with its open legs pointing **upward** (`+Z`). Cut out cleanly across door openings.
2. **Top track (U-section):** Runs continuously across the wall head with its open legs pointing **downward** (`-Z`) to receive the studs and distribute loads from floor joists or roof trusses above.
3. **Vertical studs (C-sections):** Common studs, end/corner studs, and jamb studs slide **inside** both top and bottom tracks (not resting on top of track flanges) with their **solid webs perpendicular to the wall face** so the strong axis resists out-of-plane wind load. Under `AISI S230-19` Table A4-1 & Section E3, prescriptive residential wall studs are spaced at `16 in` (`406.4 mm`) or `24 in` (`609.6 mm`) o.c., with minimum structural designation `350S162-33` (`88.9 mm` / `3.50 in` web depth, `41.3 mm` / `1.625 in` flange width, `33 mil` = `0.84 mm` minimum base steel thickness per `AISI S240-20` Chapters A & B) and prescriptive wall height up to `10 ft` (`3048 mm`).
4. **In-line framing alignment:** Load-bearing LGS studs align vertically with floor joists, rafters, or trusses above and below within a maximum centerline offset of **`3/4 in` (`19.05 mm`)** (`AISI S240-20` Chapter B, Section B1.2.3.1 & Figure B1.2.3-1) unless an engineered load-distribution track/header is provided.
5. **Opening framing (doors & windows):** Regular common studs stop clear of the rough opening (`0 mm` permitted intrusion inside the aperture, `AISI S230-19` Section E7). Each side of the opening has at least one full-height **king stud** (`AISI S230-19` Section E7.4) plus supporting **jack (trimmer) studs** carrying a structural **header** (box, back-to-back, L-header, or panelised trussed head) with minimum `1-1/2 in` (`38.1 mm`) bearing (or engineered clip brackets) at each end. Windows add a horizontal **sill track** and **sill cripple studs**; doors omit the sill. **Head cripple studs** fill above conventional headers.
6. **Horizontal restraint & lateral bracing:** **Noggins** (blocking) or flat-strap/channel bridging restrain stud flanges against twisting and weak-axis buckling; diagonal flat-strap X-bracing, K-bracing, or structural sheathing panels anchored by hold-downs resist in-plane racking shear.
7. **Service punchouts:** Factory web punchouts allow wiring and pipes through the wall cavity, kept at least **`10 in` (`254 mm`)** clear of member ends (`AISI S240-20` Chapters A & B) to preserve web crippling strength.

### B. Timber (Wood Light-Frame) Stud Wall Assembly
Modern residential timber walls predominantly use **platform framing** (each storey framed as a wall assembly standing on the completed floor platform below):

1. **Bottom plate (sole plate):** A single horizontal dimension-lumber plate (`38 × 89 mm` nominal 2×4 or `38 × 140 mm` nominal 2×6 per `CMHC 2014` Wall Framing — Platform Construction) nailed to the floor deck or bolted over a sill gasket to a concrete slab. Cut out at door openings after standing the wall.
2. **Vertical wall studs:** Sawn dimension lumber (`38 × 89 mm` or `38 × 140 mm`, face-to-face thickness `38 mm` / `1.5 in`) end-nailed directly between the bottom plate and top plate on a regular module of **`400 mm` or `600 mm` o.c.** (`CMHC 2014` Wall Framing) or **`16 in` (`406.4 mm`) / `24 in` (`609.6 mm`) o.c.** (`HUD 2017` Chapter 5, Table 5.3 & Section 5.5 — the `24 in` ceiling also governs the `Cr = 1.15` repetitive-member load-sharing factor).
3. **Double top plate:** Two stacked `38 mm` horizontal plates capping the studs. The upper plate laps across corners and wall intersections to tie perpendicular walls together and distribute joist/truss loads that fall between studs.
4. **Opening framing (lintels / headers & jambs):** Full-height **king studs** (minimum 1 per side, `CMHC 2014` Wall Framing) frame the outer opening jambs. **Jack (trimmer) studs** sit inside the king studs from the bottom plate up to the underside of the **lintel (header)** — solid or built-up multi-ply lumber on edge (`HUD 2017` Section 5.5). Under `CMHC 2014` (Wall Framing — Lintel Bearing), lintel end bearing is at least **`38 mm`** (single jack stud) for spans up to `3000 mm` (`10 ft`), and **`76 mm`** (doubled jack studs) for spans over `3000 mm`. Window openings add a horizontal **sill** and short **cripple studs** below the sill and above the lintel.
5. **Corner posts, backing & sheathing:** Multi-stud corner posts and T-intersection channels provide nailing backing for interior drywall while keeping space for insulation. Structural wall sheathing (plywood or OSB) nailed across studs, plates, and headers acts as the primary racking shear panel.

### C. Floor Assembly (Suspended Ground or Upper Floor)
A framed floor creates a stiff horizontal platform (and lateral diaphragm) transferring occupant, partition, and upper-wall loads to foundations or load-bearing walls below:

1. **Primary supports:** Concrete foundation walls with preservative-treated **sill plates**, or masonry piers/posts carrying primary **bearers / girders** (built-up dimension lumber, engineered wood beams, or steel beams).
2. **Floor joists (or open-web floor trusses):** Parallel deep flexural members placed with their **deep web vertical** across the shorter clear span:
   - *Timber (`CMHC 2014` Floor Framing; `HUD 2017` Section 5.4):* Dressed `38 mm` (`1.5 in`) thick dimension lumber (e.g., `38 × 184 mm`, `38 × 235 mm`) or I-joists spaced typically at `400 mm` (up to `600 mm` metric / `16 in`–`24 in` imperial), sized for bending, shear, and residential live-load deflection (commonly **`L/360`** per `HUD 2017` Chapter 5 Section 5.4), with minimum **`38 mm` (`1.5 in`)** end bearing on supporting walls or beams (`CMHC 2014` Floor Framing).
   - *LGS (`AISI S230-19` Section D & D3):* Deep C-section joists spaced at `12`, `16`, `19.2`, or `24 in` (`304.8`–`609.6 mm`) o.c., with minimum **`1-1/2 in` (`38.1 mm`)** exterior wall bearing and **`3-1/2 in` (`88.9 mm`)** interior bearing, plus **web stiffeners** installed inside joist webs directly over supports to prevent web crippling.
3. **Rim / band joist or edge track:** Closes the perimeter joist ends around the floor edge, prevents joist rollover, and carries perimeter walls above.
4. **Joist restraint & subfloor sheathing:** Solid blocking, cross-bridging, or strapping stops joists from twisting laterally; tongue-and-groove plywood or OSB subfloor sheets are glued and fastened across the joists to create the working platform and floor diaphragm.

### D. Roof Assembly (Stick-Framed & Prefabricated Truss)
A roof assembly spans over the building walls to carry roof cladding, wind uplift/downward pressure, and snow loads while shedding rainwater past the eaves:

1. **Prefabricated roof trusses (timber or LGS):** Factory-assembled triangulated frames made of sloped **top chords**, horizontal **bottom chords** (forming the ceiling plane), and internal **web** diagonals/verticals. Trusses bear at their **heel** points on exterior load-bearing walls (and designated internal girders), typically spaced at `400 mm` or `600 mm` o.c. (`CMHC 2014` Ceiling and Roof Framing) or `16 in` / `24 in` o.c. (`AISI S230-19` Section F; `HUD 2017` Section 5.6). Hip roofs combine **common trusses**, stepped **truncated hip girder trusses**, and mono-pitch **jack trusses**.
2. **Stick-framed roofs (rafters & ceiling joists):** Site-cut sloped **common rafters** rise from the wall top plate (notched with a **birdsmouth** seat cut in timber, or seated via bearing clip in LGS) to a central horizontal **ridge board** (with **ceiling joists** or **collar ties** tying opposing rafters against outward wall spread) or a load-bearing **ridge beam**. Diagonal **hip** and **valley rafters** receive shortened **jack rafters**. Because an equal-pitch hip travels $\sqrt{2}$ times farther in plan than a common rafter for the same rise, its slope is always flatter: $\theta_{\text{hip}} = \arctan(\tan\theta / \sqrt{2})$.
3. **Overhangs, battens & bracing:** **Eaves** project beyond the wall face and finish with **fascia** boards, **soffit** linings, and gable **bargeboards**. Horizontal **roof battens / purlins** or structural roof sheathing (OSB/plywood) tie rafters/trusses together laterally; diagonal wind bracing and hurricane ties/uplift straps tie the roof down into the wall framing to complete the continuous uplift load path.

---

## 2. Order of Work (Ground-Up Build Sequence)

Every stage depends on the stage below it being level, square, braced, and anchored before the next load is added:

1. **Setout & Foundations:** Establish site datum, building corners, grids, footings, and slab-on-ground (or foundation walls/piers).
2. **Ground Floor Structure (if suspended):** Install sill plates, posts, primary girders/bearers, floor joists, rim joists/edge tracks, blocking/bridging, and structural subfloor platform.
3. **Load-Bearing Walls & Openings:** Mark stud layout and opening locations on plates/tracks; frame perimeter and interior load-bearing walls with king studs, jack studs, headers, sills, cripples, and noggins; plumb, temporarily brace, anchor bottom plates/tracks to slab/floor, and install permanent racking bracing/sheathing and hold-downs.
4. **Non-Load-Bearing Partitions:** Stand internal room-divider walls cleanly against bearing walls (with deflection/slip head connections where required under long-span trusses or floor slabs).
5. **Upper Floor Platform (multi-storey):** Place upper floor joists/trusses in-line over lower load-bearing walls (within `19.05 mm` / `3/4 in` for LGS in-line framing per `AISI S240-20` B1.2.3.1), add web stiffeners/blocking and subfloor sheathing, then stack upper-storey load-bearing walls directly above lower-storey bearing walls or transfer beams.
6. **Roof Structure & Lateral Bracing:** Lift and fasten roof trusses (or frame ceiling joists, ridge, rafters, hips, valleys, and collar ties); install permanent roof bracing, uplift tie-downs, roof battens/sheathing, fascia, and eaves framing.
7. **Envelope Lock-Up:** Install weather-resistant membrane/sarking, roofing, gutters, exterior doors/windows, and external wall cladding.
8. **Services Rough-In & Interior Fit-Out:** Route plumbing, electrical, and HVAC through designated service zones/web punchouts (respecting end clearances), insulate cavities, fix interior linings, waterproof wet areas, and complete finishes.

---

## 3. Construction Vocabulary (Side-by-Side Glossary)

| Role | LGS / Cold-Formed Steel Word | Timber / Wood-Frame Word | Plain Meaning |
|---|---|---|---|
| Lower horizontal wall cap | **Bottom track** (U-section, legs up) | **Bottom plate / sole plate** | Anchored to slab or floor deck; locates wall base. |
| Upper horizontal wall cap | **Top track** (U-section, legs down) | **Top plate** (typically double) | Caps wall head and distributes loads from above. |
| Regular vertical wall post | **Common stud** (C-section) | **Common stud** (`38×89` / `38×140`) | Carries vertical gravity and out-of-plane wind load. |
| Full-height opening flanker | **King stud** | **King stud** | Runs full height beside opening jamb for wind stiffness. |
| Header support post | **Jack stud** (or trimmer / pack stud) | **Jack stud / trimmer stud** | Runs from bottom plate/track to underside of header. |
| Horizontal beam over opening | **Header / lintel** (box, back-to-back, L, or trussed) | **Header / lintel** (solid or multi-ply) | Transfers wall/floor/roof loads around opening to jambs. |
| Window base member | **Sill track / sill plate** | **Rough sill** | Frames bottom edge of window rough opening. |
| Short infill vertical | **Cripple stud** (head / sill cripple) | **Cripple stud** | Maintains regular stud spacing above headers / below sills. |
| Mid-height horizontal tie | **Noggin / bridging channel** | **Noggin / dwang / solid blocking** | Restrains stud flanges laterally and backs linings. |
| Floor primary beam | **Steel bearer / primary beam** | **Girder / bearer** | Carries floor joists between piers, posts, or walls. |
| Floor spanning member | **Floor joist** (deep C) / **floor truss** | **Floor joist** / **I-joist** / **truss** | Spans between supports with deep web vertical. |
| Floor perimeter closure | **Rim track / edge track** | **Rim joist / band joist** | Closes joist ends around the floor perimeter. |
| Joist end reinforcement | **Web stiffener** | **Solid blocking / squash block** | Prevents local web crushing over bearing supports. |
| Sloped roof member | **Rafter** / **truss top chord** | **Rafter** / **truss top chord** | Carries roof cladding/battens down to wall plates. |
| Horizontal ceiling/tie member | **Ceiling joist** / **truss bottom chord** | **Ceiling joist / collar tie / bottom chord** | Resists outward rafter thrust and carries ceiling lining. |
| Cladding support strip | **Roof batten / purlin** (Hat or Z) | **Roof batten / purlin** | Runs across rafters/trusses to fix roofing sheets/tiles. |

---

## 4. Auditing `.skp` Models with SAIE's Sourced `check_*` Tools

SAIE ships machine-readable sourced rule tables in `rules/` (`lgs_framing.json`, `timber_framing.json`, `openings_and_clearances.json`) and four **offline, check-only** tools (no SketchUp needed; never modifies or generates geometry):

1. **`check_rules_list(system="all", category="all")`** — Inspect the sourced rule rows, limits, conditions, editions, and sections before running checks.
2. **`check_stud_spacing(path, system="lgs_wall", max_spacing_mm=None, wall_axis="auto", tolerance_mm=15.0)`** — Reads a `.skp` via OpenSKP, groups vertical framing studs per wall run, separates built-up pairs and header-bridged opening bays from regular bays, and reports any regular stud bay exceeding the sourced spacing limit (or wall stud exceeding prescriptive height limits) as a **warning** with exact `rule_id`, `source`, `edition`, and `section`.
3. **`check_opening_clearances(path, system="lgs_wall", openings=None, tolerance_mm=1.0)`** — Reads a `.skp` (using either explicit `openings` boxes or auto-detected header/opening assemblies) and reports **warnings** for any framing member intruding into a rough opening aperture, missing headers, missing flanking king studs, or undersized header end bearing — each citing the exact rule row from `rules/openings_and_clearances.json`.
4. **`check_framing_members(path, system="lgs_wall", tolerance_mm=1.0)`** — Checks stud cross-section minimums (web depth, flange width / lumber thickness), floor joist or roof rafter/truss spacing limits, and detects negatively scaled (mirrored) framing instances (`det < 0`).

### How to Interpret Warnings
- Every finding is returned as an advisory **`warning`**, never as an automatic edit or engineering rejection.
- Always report the exact `rule_id`, `source`, `edition`, `section`, measured value, and offending instance `path` from the tool output.
- If a model intentionally follows a different regional code or engineered detail (for example, `40 mm` metric steel stud flanges under a regional metric profile vs North American `41.3 mm` `350S162`, or clip-hung panelised headers instead of top-bearing headers), report the warning transparently along with the project's governing specification rather than hiding it.
