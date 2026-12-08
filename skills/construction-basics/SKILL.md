---
name: construction-basics
description: Building elements from the ground up and build sequence, load-bearing vs non-load-bearing walls, opening framing (headers/lintels, jambs, sills, cripples), floors and roofs (joists, rafters, trusses, pitch, eaves), typical residential dimensions, and general light gauge steel (LGS) framing vocabulary and panelised workflow. Read before interpreting structural terminology, modelling residential buildings, or reasoning about framing concepts.
---

# Construction Basics & Light Gauge Steel Vocabulary

Read this skill to understand how a building goes together from the ground up, how gravity and lateral loads travel through structural elements, what framing members around openings and roofs are called, and how light gauge steel (LGS) framing works in general terms. Companion lookup tables (typical residential dimensions, roof pitch / hip slope conversions, public LGS section designations) live in [reference-residential-and-lgs.md](reference-residential-and-lgs.md) (MCP resource `saie://skills/construction-basics/reference-residential-and-lgs.md`).

> **Scope note:** This skill teaches general construction vocabulary and concepts so an agent can understand drawings, models, and builder terminology. Actual member sizing, connection engineering, and framing design always come from the project's structural engineer and local building codes.

---

## 1. Building Elements from the Ground Up (Build Order)

Buildings are assembled from the bottom up so every element rests on a continuous **load path** down into the ground (gravity loads: self-weight, occupants, snow/roof loads) and resists sideways forces (lateral loads: wind and seismic racking).

1. **Site preparation & setout:** Clearing, earthworks, datum benchmark, batter boards/stringlines establishing building corners and grids.
2. **Foundations / footings & ground floor base:**
   - *Slab-on-ground:* Concrete slab poured over vapor barrier and compacted fill, with perimeter and internal load-bearing edge/stiffening beams (thickenings).
   - *Strip / pad footings + suspended subfloor:* Concrete footings supporting masonry piers or stump posts, carrying primary **bearers** and secondary **floor joists** with structural flooring deck.
3. **Ground-floor load-bearing walls & primary structure:** External walls, internal load-bearing walls, structural columns/posts, and transfer beams. Wall bracing and hold-down anchors tie the frame to the slab/footing against wind uplift and racking.
4. **Non-load-bearing interior partitions:** Room dividers erected after or alongside primary walls, restrained laterally at top and bottom.
5. **Opening framing:** Structural headers/lintels, bearing jambs (jacks), full-height king studs, sills, and cripple studs installed at every door and window location.
6. **Upper floor system (multi-storey):** Floor joists or open-web floor trusses spanning between ground-floor bearing walls/beams, rim/edge boards or tracks closing the perimeter, structural subfloor sheathing, and stair opening trimmers. Upper-storey load-bearing walls stack directly over lower-storey bearing walls or transfer beams.
7. **Roof structure:** Prefabricated roof trusses or stick-framed rafters/ridge/hips/valleys/ceiling joists, roof bracing, purlins or battens, fascia, bargeboards, and eaves soffit framing.
8. **Building envelope ("lock-up"):** Weather-resistant barrier (sarking/housewrap), roof cladding, gutters/downpipes, external windows and doors, external wall cladding or brick veneer.
9. **Services rough-in & interior fit-out:** Plumbing, electrical, HVAC ducting routed through wall cavities/service holes and ceiling/floor zones; thermal and acoustic insulation; plasterboard/gypsum linings; waterproofing, tiling, joinery, and finishes.

---

## 2. Load-Bearing vs Non-Load-Bearing Walls

| Aspect | Load-Bearing Wall (`LB`) | Non-Load-Bearing Partition (`NLB`) |
|---|---|---|
| **Primary job** | Carries vertical gravity loads from roofs, upper floors, or beams down to footings, and often carries lateral wind/seismic bracing | Divides interior rooms; carries only its own weight plus light fixtures/cabinets |
| **Support underneath** | Sits over a footing, slab thickening/edge beam, lower-storey bearing wall, or structural transfer beam | Can sit anywhere on a floor slab or floor deck |
| **Openings** | Requires an engineered **header / lintel** and bearing jambs sized for the tributary roof/floor load above | Needs only light framing to square the door/window jamb (no heavy gravity load) |
| **How to spot on drawings** | Floor joist or roof truss span arrows land perpendicular to it; structural plans show footings/thickenings beneath it or bracing/tie-down symbols on it | Runs parallel to truss/joist span with no footing thickening below and no roof/floor bearing load assigned |
| **Head connection** | Transfers vertical load directly through the top plate/track | Often uses a deflection/slip head connection under long-span trusses or slabs so ceiling sag does not crush the partition |

---

## 3. Openings and What Frames Them

An opening interrupts regular vertical studs, so surrounding members redirect gravity loads around the void and carry out-of-plane wind loads across the wall height:

```text
   ====== TOP PLATE / TOP TRACK ===========================
      |    cripple    cripple    cripple   |
      |  +------------------------------+  |
      |  |       HEADER / LINTEL        |  |   <-- carries load across opening
      |  +------------------------------+  |
      |  |                              |  |
    king jack                        jack king <-- jacks carry header; kings run full height
      |  |                              |  |
      |  |    +--------------------+    |  |   <-- window SILL (omitted for doors)
      |  |    |  cripple  cripple  |    |  |   <-- lower cripples (windows only)
   ====== BOTTOM PLATE / BOTTOM TRACK =====================
```

- **Header / lintel:** Horizontal structural beam spanning across the top of the opening to carry roof, floor, or wall loads above out to the jambs.
- **Jack stud (trimmer stud):** Short vertical bearing stud running from the bottom plate/track up to the **underside** of the header. This is what directly supports the header's ends.
- **King stud:** Full-height vertical stud standing directly beside the jack stud from bottom plate to top plate, tying the wall together and resisting out-of-plane bending (wind pressure, door slam).
- **Sill (window openings only):** Horizontal member framing the bottom edge of a window opening between the jambs.
- **Cripple studs:** Short infill studs above a header (doors and windows) and below a sill (windows) that maintain the wall's regular stud module for fixing cladding and internal lining.
- **Rough / structural opening vs frame size:** The framed opening (`RO`/`SO`) is slightly larger than the finished door or window unit to leave fitting, plumbing, shimming, and flashing clearance.

---

## 4. Floors and Roofs

### Floor Framing
- **Floor joists:** Deep, narrow flexural members (timber, engineered I-joists, or deep cold-formed steel C-sections) placed at regular centers with their **deep web vertical** (strong axis in bending), spanning the shorter distance between bearing supports.
- **Open-web floor trusses:** Prefabricated parallel-chord trusses used for longer spans and stiff floors; open web bays allow plumbing and HVAC ducts to pass through without notching joists.
- **Rim / edge joist or track:** Perimeter member closing the joist ends and carrying perimeter wall loads.
- **Blocking / bridging / noggins:** Solid blocks or cross-bridging between joists to prevent sideways twisting and share concentrated loads.

### Roof Forms, Members, Pitch, and Eaves
- **Common residential roof forms:**
  - *Flat / low-slope:* Nearly horizontal (still given a slight fall, e.g. 1°–5°, for drainage).
  - *Shed / skillion:* Single sloping plane from one higher wall to a lower opposite wall.
  - *Gable:* Two opposing slopes meeting at a central horizontal **ridge**, creating triangular gable end walls.
  - *Hip:* Slopes down on all four sides; adjacent slopes meet at diagonal **hip** ridges (and inward L-junctions meet at **valleys**).
- **Stick-framed roof members:**
  - *Ridge board / ridge beam:* Horizontal apex member where opposing common rafters meet (a ridge *beam* carries vertical roof load; a non-structural ridge *board* relies on ceiling joists/collar ties to prevent walls spreading outward).
  - *Common rafters:* Sloped members running perpendicular from the wall top plate to the ridge.
  - *Hip rafters & valley rafters:* Deeper sloped members running diagonally (typically 45° in plan on equal-pitch rectangular roofs) from wall corners to the ridge ends. **Key geometric fact:** Because a hip travels `√2` times farther horizontally than a common rafter for the same rise, a hip's slope is always **flatter** than the common roof pitch: `hip_slope = atan(tan(common_pitch) / √2)`.
  - *Jack rafters:* Shortened rafters running parallel to common rafters that terminate against a hip or valley rafter.
  - *Ceiling joists / collar ties:* Horizontal ties resisting outward rafter thrust and supporting the ceiling lining.
  - *Purlins / roof battens:* Horizontal members running across rafters/trusses to carry roof sheeting or tiles.
- **Roof trusses:** Factory-engineered triangular frames built from **top chords** (sloped), **bottom chords** (ceiling plane), and internal **web** members (diagonals and verticals). Trusses bear at their **heel** points on external (and designated internal) bearing walls, typically spanning the full building width without needing interior load-bearing partitions. Hip roofs built with trusses commonly use a stepped-down hip truss set plus short jack trusses.
- **Pitch and eaves:**
  - *Pitch / slope* is expressed in degrees (e.g., `22.5°`), rise-over-run ratio (e.g., `5:12` = 5 units rise per 12 units horizontal run), or percentage (`rise / run × 100%`).
  - *Eaves (overhang)* is the horizontal projection of the roof beyond the exterior wall face, finished with a vertical **fascia** board (supporting the gutter), an underside **soffit** lining, and **bargeboards** on gable ends.

---

## 5. Typical Residential Sizes (Orientation Only)

These typical residential ranges help you sanity-check drawings and catch scale or unit errors (for example, spotting when a `2700 mm` wall was accidentally entered as `270 mm`). **Never substitute these for figures printed on project drawings:**

- **Floor-to-ceiling height:** `2400–3000 mm` (`8'–10'`; `2400–2700 mm` common for standard bedrooms, `2700–3000 mm` for living areas).
- **Wall overall thickness:** Exterior framed + clad wall `140–270 mm` (e.g., `90–140 mm` frame plus cladding or brick veneer cavity); interior partition `90–120 mm` (`70–90 mm` frame plus plasterboard each side).
- **Framing spacing module:** `400 mm`, `450 mm`, or `600 mm` centers (`16"` or `24"` o.c. in imperial regions).
- **Doors:** Standard internal leaf/opening `720–820 mm W × 2040–2100 mm H`; main entry door `820–920 mm W × 2040–2100 mm H`; hallway clear width ≥ `900–1200 mm`.
- **Windows:** Sill heights commonly `750–1050 mm` (higher in bathrooms/kitchen benches, ~`1200–1500 mm`); head height typically aligns with door heads at `2100 mm` or `2400 mm`.
- **Eaves overhang:** Typically `450–600 mm` (zero-lot boundary walls may have `0 mm` overhang / parapet).

See `reference-residential-and-lgs.md` for expanded metric/imperial tables.

---

## 6. Light Gauge Steel (LGS / Cold-Formed Steel) Framing — General Understanding

Light gauge steel (LGS), also called **cold-formed steel (CFS)**, uses thin galvanized steel coil cold-rolled at room temperature into stiff open thin-walled profiles, fastened with **self-drilling screws** or rivets (field welding is rarely used in light residential framing).

### Core LGS Profiles and Member Roles
- **C-section (lipped channel):** Web + two flanges + two stiffening lips. Used for **studs** (vertical wall members, web perpendicular to wall face), **floor joists** (deep C-section, web vertical), **noggins**, **headers**, **rafters**, and **truss webs**.
- **U-section (un-lipped track / channel):** Web + two legs. Used for **bottom track / plate** (sits on slab/deck, legs pointing **up**) and **top track / plate** (wall head, legs pointing **down**).
  - **Nesting principle:** Unlike timber studs that butt flat onto top and bottom plates, LGS **studs slide *inside* the U-tracks**, with the stud flanges fastened through the track legs.
- **Hat / top-hat section:** Flanged profile commonly used for **roof battens**, **ceiling furring**, and **truss chords** in many residential LGS truss systems.
- **Z-section:** Opposed flanges/lips allowing consecutive roof **purlins** or wall **girts** to lap over supports.

### Key LGS Wall & Roof Terms
- **Noggins (horizontal bridging / dwangs):** Horizontal members fitted between studs (typically at mid-height) to restrain stud flanges against twisting and minor-axis buckling, and to provide backing for linings/fixtures.
- **Headers / lintels & packed jamb studs:** Opening headers in LGS may be deeper single C-sections, back-to-back or boxed C-pairs, or trussed headers; heavy header ends or point loads are carried by **jack studs** and **king studs**—or grouped **packed (built-up) studs** screwed back-to-back/box-style where high axial capacity is required.
- **Cripple studs & sill:** Short studs above headers / below window sills and horizontal sill tracks completing opening frames.
- **Bracing:** Lateral wind/seismic stability is provided by diagonal flat steel **strap / X-bracing** (tension-only), **K-bracing** (diagonal C-struts inside frame bays), or structural sheathing/bracing panels anchored by **hold-down brackets** at panel ends.
- **Service punchouts & web stiffeners:** Pre-punched slots along stud/joist webs let pipes and cables pass cleanly (kept clear of bearing ends); short C-section **web stiffeners** reinforce deep joist webs directly over supports to prevent web crippling.
- **Trusses:** Light steel roof and floor trusses assemble top chords, bottom chords, and C-section webs with screwed gusset or direct flange/web joints.

### How LGS Sections Are Named (Public Industry Conventions)
- **Metric `depth × flange × thickness` (mm):** e.g., `90 × 40 × 0.75` means `90 mm` web depth, `40 mm` flange width, `0.75 mm` base metal thickness (BMT). Common wall framing depths are `70`, `75`, `89/90/92`, `140`, `150 mm`; BMT commonly ranges from `0.55 mm` (light partitions/battens) to `0.75–1.20 mm` (structural residential framing) and `1.50–2.40 mm` (heavy joists/headers/columns).
- **North American AISI / SSMA nomenclature:** e.g., `362S162-43` or `600T125-54`:
  - First 3–4 digits = web depth in **1/100 inch** (`362` = `3.625"`, `600` = `6.000"`).
  - Letter = profile type: `S` = lipped stud/joist (C-section), `T` = track (U-section), `U` = un-lipped channel, `F` = furring/hat.
  - Digits after letter = flange width in **1/100 inch** (`162` = `1.625"`, `125` = `1.250"`).
  - Final number after hyphen = minimum base steel thickness in **mils** (thousandths of an inch: `33` mil ≈ `20 ga` / `0.88 mm`, `43` mil ≈ `18 ga` / `1.15 mm`, `54` mil ≈ `16 ga` / `1.44 mm`, `68` mil ≈ `14 ga` / `1.81 mm`, `97` mil ≈ `12 ga` / `2.58 mm`). Using **mils** or **mm** avoids ambiguity in legacy wire-gauge numbers.

### Factory-Built Panels and Site Erection (General Workflow)
In modern panelised LGS construction, walls and roof trusses are detailed in 3D, broken into transportable numbered **wall panels** and **truss assemblies**, fabricated in a controlled factory environment (cut to length, punched, pre-assembled into frames), bundled and shipped flat-packed to site, lifted and **stood in sequence** onto the slab or floor deck, temporarily propped and plumbed, permanently anchored to the slab/floor, joined panel-to-panel at corners and junctions, and tied together by continuous top plates, floor framing, or roof trusses.
