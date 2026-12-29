---
name: construction-systems
description: How residential and light-commercial construction assemblies go together — LGS wall, timber stud wall, suspended floor, roof, cast-in-place concrete (slabs, footings, suspended slabs, cast/ICF/precast/tilt-up walls), and masonry (CMU, brick, cavity walls, lintels, bond beams) — plus reinforcement words, joints, damp-proofing, drawing conventions, SketchUp modelling structure, build order, vocabulary, and offline check_* tools backed by free-to-read public rule tables. Checks and vocabulary only; never generates framing or designs structure.
---

# Construction Systems, Vocabulary & Sourced Rule Checks

Read this skill before inspecting, checking, or reasoning about how common building systems (**LGS wall**, **timber stud wall**, **floor**, **roof**, **concrete**, and **masonry**) are put together, the ground-up order of work, what every element is called, how concrete and masonry appear on drawings and in SketchUp, and how to run SAIE's offline `check_*` tools against the sourced rule tables under `rules/`. Companion assembly comparisons and the complete sourced rule-table reference live in [reference-assemblies-and-rules.md](reference-assemblies-and-rules.md) (MCP resource `saie://skills/construction-systems/reference-assemblies-and-rules.md`).

> **Strict scope boundary (checks and vocabulary only):** This skill and SAIE's `check_*` tools provide **construction vocabulary and advisory model checks** grounded exclusively in **free-to-read public standards** (`AISI S230-19`, `AISI S240-20`, `HUD Residential Structural Design Guide 2017 Edition`, `CMHC Canadian Wood-Frame House Construction 2014 Revised Edition`, `ICC 2021 International Residential Code (free read-only digital code)`, `UK Building Regulations Approved Document A`, and `Australia NCC 2022 ABCB Housing Provisions Standard`). SAIE **never generates structural framing automatically**, **never sizes members or designs concrete/masonry reinforcement**, and never embeds paid or proprietary tables. Every check emits advisory **warnings** citing its public source; actual structural engineering and sign-off always come from the project engineer and governing local building code.

---

## 1. Light-Frame Assemblies (LGS Wall, Timber Wall, Floor, Roof)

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
4. **Opening framing (lintels / headers & jambs):** Full-height **king studs** (minimum 1 per side, `CMHC 2014` Wall Framing) frame the outer opening jambs. **Jack (trimmer) studs** sit inside the king studs from the bottom plate up to the underside of the **lintel (header)** (`HUD 2017` Section 5.5). Under `CMHC 2014` (Wall Framing — Lintel Bearing), lintel end bearing is at least **`38 mm`** (single jack stud) for spans up to `3000 mm` (`10 ft`), and **`76 mm`** (doubled jack studs) for spans over `3000 mm`. Window openings add a horizontal **sill** and short **cripple studs** below the sill and above the lintel.
5. **Corner posts, backing & sheathing:** Multi-stud corner posts and T-intersection channels provide nailing backing for interior drywall while keeping space for insulation. Structural wall sheathing (plywood or OSB) nailed across studs, plates, and headers acts as the primary racking shear panel.

### C. Floor Assembly (Suspended Ground or Upper Floor)
A framed floor creates a stiff horizontal platform (and lateral diaphragm) transferring occupant, partition, and upper-wall loads to foundations or load-bearing walls below:

1. **Primary supports:** Concrete foundation walls with preservative-treated **sill plates**, or masonry piers/posts carrying primary **bearers / girders** (built-up dimension lumber, engineered wood beams, or steel beams).
2. **Floor joists (or open-web floor trusses):** Parallel deep flexural members placed with their **deep web vertical** across the shorter clear span:
   - *Timber (`CMHC 2014` Floor Framing; `HUD 2017` Section 5.4):* Dressed `38 mm` (`1.5 in`) thick dimension lumber or I-joists spaced typically at `400 mm` (up to `600 mm` metric / `16 in`–`24 in` imperial), checked for residential live-load deflection (**`L/360`** per `HUD 2017` Chapter 5 Section 5.4), with minimum **`38 mm` (`1.5 in`)** end bearing on supporting walls or beams (`CMHC 2014` Floor Framing).
   - *LGS (`AISI S230-19` Section D & D3):* Deep C-section joists spaced at `12`, `16`, `19.2`, or `24 in` (`304.8`–`609.6 mm`) o.c., with minimum **`1-1/2 in` (`38.1 mm`)** exterior wall bearing and **`3-1/2 in` (`88.9 mm`)** interior bearing, plus **web stiffeners** installed inside joist webs directly over supports to prevent web crippling.
3. **Rim / band joist or edge track & subfloor sheathing:** Closes the perimeter joist ends, prevents joist rollover, and receives glued/fastened plywood or OSB subfloor sheathing (with solid blocking/cross-bridging for lateral restraint).

### D. Roof Assembly (Stick-Framed & Prefabricated Truss)
1. **Prefabricated roof trusses (timber or LGS):** Factory-assembled triangulated frames (**top chords**, **bottom chords**, internal **webs**) bearing at their **heel** points on exterior load-bearing walls, spaced at `400 mm` / `600 mm` o.c. (`CMHC 2014`) or `16 in` / `24 in` o.c. (`AISI S230-19` Section F; `HUD 2017` Section 5.6). Hip roofs combine **common trusses**, stepped **truncated hip girder trusses**, and mono-pitch **jack trusses**.
2. **Stick-framed roofs:** Sloped **common rafters** rise from wall plates to a **ridge board** (with **ceiling joists** or **collar ties** resisting outward thrust) or load-bearing **ridge beam**, plus diagonal **hip** and **valley rafters** and shortened **jack rafters** ($\theta_{\text{hip}} = \arctan(\tan\theta / \sqrt{2})$ on equal-pitch hips).
3. **Overhangs, battens & bracing:** **Eaves** finish with **fascia**, **soffit**, and gable **bargeboards**; **roof battens / purlins** or structural roof sheathing plus diagonal bracing and uplift straps tie the roof into the walls.

---

## 2. Concrete Systems

Concrete is strong in **compression** and weak in **tension**, so reinforcing steel (rebar or welded mesh) is placed wherever tension, bending, soil pressure, or drying shrinkage occurs.

### A. Cast-in-Place Slab-on-Grade & Footings
- **Strip & pad footings:** Continuous strip footings run beneath load-bearing walls; isolated **pad footings** sit under columns or piers. Under `IRC 2021` Section R403.1.1, prescriptive concrete footings are at least **`12 in` (`305 mm`)** wide and **`6 in` (`152 mm`)** deep, projecting at least **`2 in` (`51 mm`)** beyond each wall face (`CMHC 2014` Foundations permits down to `100 mm` thickness for unreinforced strip footings where thickness `>=` projection). Footings bear on undisturbed soil or engineered fill below the local frost line (`HUD 2017` Chapter 4, Section 4.8).
- **Slab-on-ground / slab-on-grade:** A flat concrete floor poured over compacted granular base (crushed stone/sand) and a polyethylene vapor retarder. Minimum residential thickness is **`3-1/2 in` (`89 mm`)** under `IRC 2021` Section R506.1 (`75 mm` for unreinforced basement slabs under `CMHC 2014` Foundations; **`4 in` / `102 mm`** typical nominal thickness under `HUD 2017` Chapter 4 Section 4.6).
- **Monolithic (thickened-edge / raft / waffle) slabs:** Combines the floor slab and perimeter/internal **edge beams** (stiffening ribs) in a single concrete pour. Under internal load-bearing walls or point loads, the slab is locally **thickened** (or ribbed with pod/waffle beams on reactive soils).
- **Stem-wall + infill slab:** Footings and perimeter foundation stem walls are poured first, backfilled and compacted inside, and the floor slab is poured inside the stem walls (often separated from the stem wall by a compressible perimeter isolation strip).

### B. Suspended Concrete Slabs
Used for upper floors, podium decks, or spanning over void/reactive ground where soil cannot support the slab directly:
- **One-way slab:** Spans primarily between parallel walls or beams (`long_span / short_span >= 2`); main bottom tension reinforcement runs across the short span with perpendicular distribution/shrinkage steel.
- **Two-way flat slab / flat plate:** Supported directly on columns (sometimes with thickened **drop panels** or column capitals to resist punching shear) with top and bottom reinforcement mats in both directions.
- **Ribbed / waffle / composite metal-deck slab:** Uses permanent void formers or profiled galvanized steel decking (composite slab) to reduce self-weight across longer spans.

### C. Cast-in-Place Concrete Walls & ICF (Insulating Concrete Forms)
- **Cast-in-place (CIP) foundation & retaining walls:** Poured between removable timber, plywood, or steel formwork held at constant thickness by **form ties**, over a continuous footing with a **keyway** (groove) or **starter / dowel bars** tying wall to footing. Under `IRC 2021` Section R404.1.3.2 & Table R404.1.2(2), prescriptive reinforced flat concrete foundation walls start at **`6 in` (`152 mm`)** nominal thickness (`7-1/2 in` / `191 mm` for standard plain concrete foundation walls, `200 mm` common under `CMHC 2014`). Basement walls act as **retaining walls** resisting lateral earth and hydrostatic pressures (`HUD 2017` Section 4.5).
- **ICF (Insulating Concrete Form) walls:** Interlocking hollow expanded-polystyrene (EPS) blocks or panels stacked dry like bricks, reinforced with horizontal and vertical rebar inside the hollow core, and filled with concrete. The foam wythes remain permanently in place as thermal insulation and **stay-in-place formwork** (which reduces minimum interior rebar cover to `3/4 in` / `19 mm` under `IRC 2021` Section R404.1.3.3.7.4).

### D. Precast Concrete Panels & Tilt-Up Construction
- **Precast panels:** Structural wall panels, hollow-core floor planks, or beams cast off-site in a controlled factory bed with embedded **lifting anchors**, weld plates, and ferrule sockets, delivered by truck, craned into place onto **grout beds / shims**, temporarily propped, and tied together with welded/bolted plates or grouted dowel tubes.
- **Tilt-up panels:** Large wall panels cast horizontally right on the building's cured concrete floor slab (over a bond-breaker coating) with perimeter edge forms and window/door blockouts, then craned upright ("tilted up") onto footings/pads, temporarily braced, and stitched together by roof framing and panel-to-panel **caulked vertical joints**.

---

## 3. Masonry Systems

Masonry builds walls from discrete units (clay brick, concrete masonry units / CMU, calcium silicate, or stone) bonded with **mortar** laid in horizontal **courses** with vertical **perpends / head joints** (typically staggered in **running / stretcher bond** so vertical joints do not align).

### A. Concrete Block (CMU) & Brick Masonry
- **Concrete Masonry Units (CMU / concrete block):** Hollow or solid modular blocks (commonly `200 mm` / `8 in` nominal thickness — actual dressed face ~`190–194 mm` plus ~`10 mm` / `3/8 in` mortar joint). Under `IRC 2021` Sections R404.1.1 & R606.2, minimum nominal thickness for prescriptive plain masonry foundation walls and exterior CMU walls is **`8 in` (`203 mm`)**. Hollow cores can be reinforced with vertical bars and filled with fluid **grout** (**partially grouted** at spaced cores/jambs, or **solid-grouted** for high loads/retaining walls).
- **Brick masonry:** Clay or concrete bricks laid as structural solid walls, **cavity walls**, or non-structural **brick veneer** anchored by wall ties to a timber or LGS structural frame.
- **Slenderness (height-to-thickness ratio):** Unreinforced and prescriptive masonry walls are limited in unsupported height or length relative to nominal thickness (`h/t`): under `IRC 2021` Table R606.6.4, max `h/t` is **`20`** for solid or solid-grouted bearing walls, **`18`** for hollow bearing walls and exterior nonbearing walls, and **`36`** for interior nonbearing partitions.

### B. Cavity Walls
Two parallel masonry **leaves (wythes)** separated by a continuous air/insulation **cavity** that blocks wind-driven rain from crossing to the interior:
- **Minimum leaf & cavity dimensions:** Under `UK Approved Document A` Section 2C, each individual leaf in a residential brick/block cavity wall is at least **`90 mm`** thick (commonly `100–102.5 mm` brick/block), with a clear nominal cavity width of at least **`50 mm`**.
- **Wall ties, flashings & weepholes:** Corrosion-resistant stainless/galvanized **wall ties** span the cavity at regular staggered spacings so both leaves share lateral wind resistance. **Cavity trays / flashings** above lintels and at the wall base channel any water inside the cavity back out through open vertical **weepholes** in the outer leaf.

### C. Lintels & Bond Beams
- **Lintels:** Horizontal spanning members (galvanized steel angle/T/box lintels, precast or cast-in-place reinforced concrete lintels, or reinforced masonry lintel blocks) carrying masonry and floor/roof loads across door and window openings. Under `UK Approved Document A` Section 2C Paragraph 2C24(a), minimum lintel end bearing at each jamb is **`100 mm`** for clear spans `<= 1200 mm` and **`150 mm`** for clear spans `> 1200 mm`.
- **Bond beams:** Continuous horizontal courses of U-shaped/knockout CMU blocks reinforced with continuous horizontal rebar and filled solid with grout—typically placed at opening lintel height, floor levels, and wall tops (under roof plates) to tie the masonry perimeter together as a horizontal ring beam and resist shrinkage cracking and lateral racking.

---

## 4. Reinforcement Words, Joints & Damp-Proofing

### Reinforcement Vocabulary
- **Bar sizes:**
  - *Metric:* Nominal diameter in mm prefixed by steel grade/ductility class — e.g., `N12` / `N16` / `N20` (Australia/NZ deformed normal-ductility 12/16/20 mm), `H10` / `B12` / `T16` (UK/Eurocode), `10M` / `15M` / `20M` (Canada).
  - *US Imperial:* `#3` through `#8` represent bar diameter in **eighths of an inch** (`#4` = `4/8"` = `1/2"` / `12.7 mm`, `#5` = `5/8"` / `15.9 mm`, `#6` = `3/4"` / `19.1 mm`).
- **Concrete cover:** Clear concrete thickness from the **outermost surface of any steel bar (including stirrups/ties)** to the exposed concrete face—protects steel from corrosion and provides fire resistance and bond. Under `IRC 2021` Section R404.1.3.3.7.4: **`75 mm` (`3 in`)** cast directly against earth; **`50 mm` (`2 in`)** formed & exposed to earth/weather for No. 6+ bars; **`38 mm` (`1-1/2 in`)** formed & exposed to earth/weather for No. 5 and smaller; **`19 mm` (`3/4 in`)** formed interior not exposed to earth/weather or stay-in-place forms.
- **Laps (lap splices) & cogs/hooks:** Overlapping length where two bars transfer tension or compression through surrounding concrete (`lap length` is specified by the engineer, commonly expressed as a multiple of bar diameter $d_b$); bent 90°/180° **hooks / cogs** anchor bars at discontinuous ends.
- **Mesh / welded wire fabric (WWF / WWR):** Prefabricated orthogonal wire grids placed on **bar chairs / spacers** inside slabs (e.g., `SL72` / `SL82` / `SL92` square mesh in Australia, `A142` / `A193` in UK, `6×6-W2.9×W2.9` in US) to control temperature and drying shrinkage cracking.
- **Stirrups / ligatures & starter bars:** Closed transverse ties wrapping longitudinal bars in beams/columns against shear and buckling; **starter bars (dowels)** protrude from a cured footing or slab to lap with the wall/column poured next.

### Control, Articulation, Construction & Isolation Joints
- **Control (contraction) joints in concrete slabs:** Planned weakened planes (saw-cut or grooved) that force drying-shrinkage cracks to occur along neat straight lines (`CMHC 2014` Foundations notes residential basement slab control joints spaced up to **`6000 mm` / ~20 ft**, and around interior column footings).
- **Articulation (control) joints in masonry:** Full-height vertical movement gaps (clear width **`>= 10 mm`** filled with compressible backer rod and flexible sealant) permitting clay brick expansion, CMU shrinkage, and foundation movement. Under `NCC 2022 Housing Provisions` Clause 5.6.8 (Class M sites), max spacing is **`6000 mm`** (walls with no openings or openings `< 900 × 900 mm`, within `4500 mm` and `>= 470 mm` from corners) and **`5000 mm`** (walls with openings `> 900 × 900 mm`, within `1200 mm` of openings); masonry articulation joints **must align with control/construction joints in the slab or footing below**.
- **Construction joints (cold joints):** Planned stopping faces between consecutive concrete pours (end of a day's pour), typically formed with a shear **keyway** or continuous reinforcement/dowels across the joint.
- **Isolation (expansion) joints:** Full-depth compressible strips completely separating independent slabs from walls, columns, or adjacent structures so vertical and horizontal movement does not crack the slab.

### Damp-Proofing & Waterproofing
- **Under-slab vapor retarder / damp-proof membrane (DPM):** Continuous polyethylene sheet laid beneath ground slabs over compacted granular fill, lapped and taped at seams and turned up at slab edges to stop rising ground moisture (`IRC 2021` R506.2.3; `CMHC 2014` Foundations).
- **Damp-proof course (DPC):** Impervious horizontal strip built into mortar bed joints near the base of masonry walls (above exterior finished ground level) and under window sills/parapets to block capillary rising damp.
- **Below-grade foundation damp-proofing & drainage:** Bituminous coating or waterproof membrane on the exterior soil face of basement walls combined with free-draining granular backfill and a perimeter perforated **footing drain (weeping tile / ag-pipe)** discharging away from the footing.

---

## 5. How Concrete & Masonry Appear on Drawings — and How to Model Them in SketchUp

### Reading Concrete & Masonry on Construction Drawings
- **Section hatch conventions:**
  - *Concrete:* Fine scattered dots mixed with small triangles (aggregate stipple).
  - *Brick / clay masonry:* Parallel diagonal hatching (commonly 45° pairs or single-direction thin lines).
  - *CMU / concrete block:* Alternating double-line 45° hatching or cross-hatch.
  - *Compact earth / gravel base:* Alternating triple-line earth hatch or small pebbles/circles under slabs.
- **Hidden / dashed lines:** Footing extents and thickened slab edge beams beneath a floor plan are drawn with **dashed lines** (`F1`, `EB1`, `SF1`) keyed to a **Footing / Slab Schedule** and typical edge-beam section details.
- **Callouts & abbreviations:** `FFL` / `TOS` (finished floor level / top of slab), `TOW` / `TOF` (top of wall / footing), `CJ` (control/construction joint), `AJ` (articulation joint), `DPM` / `DPC` (damp-proof membrane / course), `EW` (each way), `EF` (each face), `T&B` (top and bottom), `N12-200` or `#4 @ 12" O.C.` (bar size & spacing), `40 COV` (40 mm cover), `GROUT SOLID`, `BB` (bond beam).

### Modelling Concrete & Masonry Cleanly in SketchUp
- **Model as closed manifold solids grouped by pour or structural unit** — never as loose root faces:
  - *Concrete:* Separate named groups/components per pour: `Footings` (strip/pad solids), `Slab_GF` (floor slab solid), `Concrete_Walls` (foundation/retaining/ICF/precast panel solids), `Suspended_Slabs` (upper floor pours), and `Rebar` (only when reinforcement detailing is explicitly requested—kept on its own tag inside the concrete pour envelope so cover checks work cleanly).
  - *Masonry:* Group walls by continuous structural panel or separate **inner and outer leaves** for cavity walls (`Masonry_Outer`, `Masonry_Inner`, `Lintels`, `Bond_Beams`), leaving the clear cavity void unmodelled as air space (or a separate tagged insulation solid) so leaf thicknesses and cavity width remain measurable. Model discrete brick/block courses only for small architectural detail studies—never explode an entire house into 10,000 loose brick solids.
- **Openings:** Cut door and window apertures cleanly through the wall solid (both leaves in a cavity wall) and model structural **lintels** as distinct solids bearing cleanly onto the flanking masonry jambs so end bearing is measurable.
- **Tags:** Leave all raw faces and edges on `Untagged` / `Layer0`; assign tags only to containers (`Footings`, `Slabs`, `Concrete_Walls`, `Masonry_Walls`, `Masonry_Outer`, `Masonry_Inner`, `Lintels`, `Bond_Beams`, `Rebar`, `Joints`).

---

## 6. Order of Work (Ground-Up Build Sequence)

1. **Setout, Excavation & Foundations:** Establish site datum, corners, and grids; excavate trenches/pads to undisturbed bearing soil below frost depth; place blinding/granular bed, footing formwork, footing rebar/starters, and pour footings (or set up monolithic slab edge trenches, DPM, chairs, mesh/rebar, and pour slab-on-grade).
2. **Substructure Walls & Damp-Proofing:** Pour concrete foundation/ICF walls or lay masonry stem walls; install perimeter damp-proofing, cavity DPC/flashings, perimeter footing drains, and backfill once laterally braced/cured.
3. **Ground Floor Platform:** Pour infill ground slab over granular base + DPM (saw-cutting control joints promptly after curing), or frame suspended timber/LGS floor joists + subfloor deck.
4. **Superstructure Load-Bearing Walls & Openings:** Stand load-bearing LGS/timber wall panels, cast/erect concrete/precast/tilt-up panels, or lay masonry walls with wall ties, articulation joints, lintels, and bond beams; install bracing and hold-downs.
5. **Non-Load-Bearing Partitions:** Erect interior room partitions (with deflection heads beneath long-span trusses or suspended slabs).
6. **Upper Floor Structure (multi-storey):** Place upper floor joists/trusses (aligned in-line for LGS) or form, reinforce, and pour suspended concrete slabs (or place precast hollow-core planks with topping).
7. **Roof Structure & Lateral Bracing:** Lift trusses or stick-frame rafters, install roof bracing, uplift tie-downs, battens/sheathing, fascia, and eaves.
8. **Envelope Lock-Up, Services & Fit-Out:** Install weather membrane, roofing, windows/doors, cladding, services rough-in, insulation, linings, waterproofing, and finishes.

---

## 7. Construction Vocabulary (Cross-System Glossary)

| Role | LGS / Steel | Timber | Concrete / Masonry |
|---|---|---|---|
| Base wall cap / seat | **Bottom track** (U, legs up) | **Bottom / sole plate** | **Footing / starter bars / DPC bed** |
| Upper wall tie / cap | **Top track** (U, legs down) | **Double top plate** | **Bond beam / capping beam / wall plate** |
| Vertical load element | **Common / king / jack stud** | **Common / king / jack stud** | **Concrete wall / masonry leaf / pier / pilaster** |
| Opening spanning beam | **Header / lintel** (box/C/truss) | **Header / lintel** (multi-ply) | **Concrete, steel, or masonry lintel** |
| Mid-height horizontal tie | **Noggin / bridging** | **Noggin / dwang / blocking** | **Bond beam / bed-joint reinforcement** |
| Floor primary support | **Steel bearer / beam** | **Girder / bearer** | **Strip footing / drop beam / transfer beam** |
| Floor spanning surface | **Deep C joist / floor truss** | **Floor joist / I-joist** | **Slab-on-grade / suspended or hollow-core slab** |
| Movement control break | **Slip joint / control joint** | **Movement joint** | **Control (contraction) / articulation / isolation joint** |
| Moisture barrier | **Sarking / vapor barrier** | **Housewrap / sill gasket** | **Under-slab DPM / masonry DPC / cavity flashing** |

---

## 8. Jurisdictions, `standards_lookup`, and Location-Aware `check_*` Tools

Building codes and referenced structural standards depend on **where** the project is built. SAIE ships:

- **`rules/jurisdictions.json`** + **`standards_lookup(location, system="all")`** — offline lookup of the building code in force and the residential & structural standards called up for **LGS**, **timber**, **concrete**, and **masonry** across the **USA** (plus CA, FL, NY, TX), **Canada** (plus ON, BC, QC, AB), **Australia** (plus NSW, QLD, VIC, WA), **New Zealand**, the **UK** (England, Wales, Scotland, Northern Ireland), and the **EU** (Eurocodes framework plus Germany, France, Ireland). Reports whether each standard is free to read, links to the official source, and warns that local adoption, code editions, and municipal/state amendments vary and must be confirmed with the Authority Having Jurisdiction (AHJ).
- **Five machine-readable rule tables** in `rules/` (`lgs_framing.json`, `timber_framing.json`, `openings_and_clearances.json`, `concrete.json`, `masonry.json`), where **every row carries a `jurisdiction` array** (e.g. `["US"]`, `["US", "CA"]`, `["CA"]`, `["UK", "UK-ENG", "UK-WLS"]`, `["AU"]`).
- **Seven offline, check-only tools** (works without SketchUp; never modifies or generates geometry):

1. **`standards_lookup(location=None, system="all")`** — Look up the governing building code, residential & structural standards, free-to-read access, links, and matching SAIE rule IDs for the project's country/state/province. If `location` is omitted, refuses to guess and asks for a location.
2. **`check_rules_list(system="all", category="all", location=None)`** — Inspect the sourced rule rows, limits, jurisdictions, conditions, editions, and sections across all five tables.
3. **`check_stud_spacing(path, system="lgs_wall", max_spacing_mm=None, wall_axis="auto", tolerance_mm=15.0, location=None)`** — Checks wall stud center-to-center spacing per wall run (skipping built-up pairs and header-bridged opening bays) and LGS prescriptive wall height.
4. **`check_opening_clearances(path, system="lgs_wall", openings=None, tolerance_mm=1.0, location=None)`** — Checks rough opening clear apertures, header presence, flanking king studs, and header end bearing.
5. **`check_framing_members(path, system="lgs_wall", tolerance_mm=1.0, location=None)`** — Checks stud minimum cross-section dimensions, floor joist / roof rafter spacing limits, and mirrored instances (`det < 0`).
6. **`check_concrete_elements(path, exposure="formed_exposed_small", wall_type="reinforced", slab_code=None, tolerance_mm=1.0, location=None)`** — Checks modelled concrete slabs (minimum thickness), footings (minimum width and depth), concrete foundation walls (minimum thickness), and reinforcement clear cover **only when rebar solids are modelled inside concrete pours**.
7. **`check_masonry_elements(path, wall_type="bearing_hollow", cavity=False, tolerance_mm=1.0, location=None)`** — Checks modelled masonry wall thickness (or individual cavity leaves and clear cavity width when cavity walls are modelled), height-to-thickness (`h/t`) slenderness ratio, and masonry lintel end bearing when lintels and jambs are modelled.

**No-guessing rule for locations:** Always pass `location` when you know the project country/state/province. When `location` is supplied, `check_*` tools run only rule rows matching that jurisdiction (and explicitly report when SAIE bundles no free-to-read rows for that location rather than substituting another country's code). When `location` is omitted, every tool explicitly sets `location_specified: false` with a `location_notice` instead of guessing, and tags every warning with its rule's `jurisdiction`.

Every finding is returned as an advisory **`warning`** citing `rule_id`, `jurisdiction`, `source`, `edition`, `section`, measured value, limit, and offending instance `path`. Never present a passing check as structural engineering sign-off.
