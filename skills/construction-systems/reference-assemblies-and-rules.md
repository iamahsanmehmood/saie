# Construction Systems — Assembly Comparison & Sourced Rule Tables Reference

Companion reference for [SKILL.md](SKILL.md) (`saie://skills/construction-systems`). Every numeric threshold below matches SAIE's machine-readable rule tables under `rules/` (`lgs_framing.json`, `timber_framing.json`, `openings_and_clearances.json`, `concrete.json`, `masonry.json`) and cites a **free-to-read public source**, edition, and section.

---

## 1. Side-by-Side Assembly Comparison (LGS, Timber, Concrete, Masonry)

| Aspect | Cold-Formed Steel (LGS) | Timber (Platform Frame) | Cast / Precast Concrete | Masonry (CMU / Brick / Cavity) |
|---|---|---|---|---|
| **Primary structural action** | Folded thin-wall steel studs/joists in bending & compression | Dimension lumber studs/joists in compression & bending | Monolithic concrete (compression) + steel rebar/mesh (tension) | Modular masonry units in compression + grouted cores / bond beams |
| **Typical wall thickness** | `89–150 mm` frame (`350S`–`600S`) | `89 mm` (`2×4`) or `140 mm` (`2×6`) frame | `>= 152 mm` reinforced / `>= 191 mm` plain foundation wall (`IRC 2021`) | `>= 203 mm` nominal single-wythe CMU (`IRC 2021`), or 2 × `>= 90 mm` leaves + `>= 50 mm` cavity (`UK AD-A`) |
| **Opening head support** | Box/C/L-header or trussed head; `>= 1` king/side, `>= 38.1 mm` bearing (`AISI S230-19`) | Built-up/solid lintel on jack studs (`>= 38 mm` `<= 3 m`, `>= 76 mm` `> 3 m`, `CMHC 2014`) | Reinforced concrete lintel beam / thickened header zone | Steel, concrete, or reinforced masonry lintel (`>= 100 mm` `<= 1.2 m`, `>= 150 mm` `> 1.2 m`, `UK AD-A`) |
| **Movement joints** | Deflection heads / panel joints | Framing tolerances | Slab control joints (`<= 6000 mm`, `CMHC 2014`), construction & isolation joints | Vertical articulation joints (`<= 5000–6000 mm`, width `>= 10 mm`, aligned with slab joints, `NCC 2022`) |
| **Moisture control** | Sarking / vapor barrier / thermal break | Housewrap / sill gasket | Under-slab DPM, foundation wall membrane, perimeter footing drain | Base DPC, cavity air gap `>= 50 mm`, cavity trays/flashings, weepholes |
| **SketchUp modelling unit** | Named wall panels & truss groups of C/U members | Named wall frames & floor/roof groups of studs/joists | Closed manifold solids grouped **by pour** (footings, slab, walls, rebar) | Closed manifold solids grouped **by wall panel / cavity leaf**, plus lintel & bond-beam solids |

---

## 2. Sourced Rule Tables Summary (`rules/*.json`)

Every row below is loaded directly by `check_rules_list` and the offline `check_*` tools. Paid/paywalled standards (such as ACI 318/332, TMS 402/602, AS 2870/3600/3700, EN 1992/1996, CSA A23.3/S304) are intentionally excluded.

### Table A — Cold-Formed Steel Framing (`rules/lgs_framing.json`)

| Rule ID | Parameter | Limit | Imperial / Notes | Public Source, Edition & Section |
|---|---|---|---|---|
| `LGS-WALL-SPACING-MAX` | Max prescriptive wall stud spacing o.c. | `<= 609.6 mm` | `24 in` (`16"` / `24"` modules) | AISI S230, 2019 Edition (AISI S230-19), Table A4-1 & Section E3 |
| `LGS-WALL-STUD-DEPTH-MIN` | Min structural stud web depth | `>= 88.9 mm` | `3.50 in` (`350S`) | AISI S230, 2019 Edition (AISI S230-19), Table A4-1 & Section E3 |
| `LGS-WALL-STUD-FLANGE-MIN` | Min structural stud flange width | `>= 41.3 mm` | `1.625 in` (`S162`) | AISI S230, 2019 Edition (AISI S230-19), Table A4-1 & Section E3 |
| `LGS-WALL-STUD-THICKNESS-MIN` | Min base steel thickness (BMT) | `>= 0.84 mm` | `33 mil` (`0.0329 in` min bare steel) | AISI S240, 2020 Edition (AISI S240-20), Chapter A (A3) & Chapter B (B2) |
| `LGS-WALL-HEIGHT-MAX` | Max prescriptive wall stud height | `<= 3048.0 mm` | `10 ft` | AISI S230, 2019 Edition (AISI S230-19), Table A4-1 & Section E3 |
| `LGS-INLINE-TOLERANCE-MAX` | Max in-line framing centerline offset | `<= 19.05 mm` | `3/4 in` | AISI S240, 2020 Edition (AISI S240-20), Chapter B, Section B1.2.3.1 & Fig. B1.2.3-1 |
| `LGS-WEB-PUNCHOUT-END-MIN` | Min distance from member end to web punchout | `>= 254.0 mm` | `10 in` | AISI S240, 2020 Edition (AISI S240-20), Chapter A & Chapter B (Section B1) |
| `LGS-FLOOR-JOIST-SPACING-MAX` | Max prescriptive floor joist spacing o.c. | `<= 609.6 mm` | `24 in` (`12/16/19.2/24"` modules) | AISI S230, 2019 Edition (AISI S230-19), Section D & Section D3 |
| `LGS-FLOOR-BEARING-EXT-MIN` | Min floor joist bearing (exterior wall) | `>= 38.1 mm` | `1-1/2 in` | AISI S230, 2019 Edition (AISI S230-19), Section D3 |
| `LGS-FLOOR-BEARING-INT-MIN` | Min floor joist bearing (interior wall) | `>= 88.9 mm` | `3-1/2 in` | AISI S230, 2019 Edition (AISI S230-19), Section D3 |
| `LGS-ROOF-SPACING-MAX` | Max prescriptive roof rafter / ceiling joist spacing o.c. | `<= 609.6 mm` | `24 in` (`12/16/19.2/24"` modules) | AISI S230, 2019 Edition (AISI S230-19), Section F (Sections F1 & F2) |

### Table B — Timber Light-Frame Construction (`rules/timber_framing.json`)

| Rule ID | Parameter | Limit | Imperial / Notes | Public Source, Edition & Section |
|---|---|---|---|---|
| `TIMBER-WALL-SPACING-MAX-METRIC` | Max standard metric wood wall stud spacing o.c. | `<= 600.0 mm` | `400 mm` / `600 mm` o.c. | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Platform Construction |
| `TIMBER-WALL-SPACING-MAX-US` | Max repetitive-member stud spacing o.c. (`Cr = 1.15`) | `<= 609.6 mm` | `24 in` (`16"` / `24"` o.c.) | HUD Residential Structural Design Guide, 2017 Edition (2nd Ed.), Chapter 5, Table 5.3 & Section 5.5 |
| `TIMBER-WALL-STUD-THICKNESS-MIN` | Min dressed stud thickness (nominal 2 in) | `>= 38.0 mm` | `1.5 in` | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Platform Construction |
| `TIMBER-WALL-STUD-DEPTH-MIN` | Min dressed stud depth (nominal 2×4) | `>= 89.0 mm` | `3.5 in` (`140 mm` for 2×6) | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Platform Construction |
| `TIMBER-FLOOR-JOIST-SPACING-MAX` | Max standard wood floor joist spacing o.c. | `<= 600.0 mm` | `400 mm` typical, up to `600 mm` | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Floor Framing — Floor Joists |
| `TIMBER-FLOOR-JOIST-THICKNESS-MIN` | Min dressed floor joist thickness (nominal 2 in) | `>= 38.0 mm` | `1.5 in` | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Floor Framing — Floor Joists |
| `TIMBER-FLOOR-JOIST-BEARING-MIN` | Min wood floor joist end bearing | `>= 38.0 mm` | `1.5 in` | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Floor Framing — Foundation Wall & Beam-Joist Connection |
| `TIMBER-FLOOR-DEFLECTION-RATIO` | Residential floor live-load deflection limit | `L / 360` | Serviceability ratio | HUD Residential Structural Design Guide, 2017 Edition (2nd Ed.), Chapter 5, Section 5.4 |
| `TIMBER-ROOF-SPACING-MAX` | Max standard wood rafter / truss spacing o.c. | `<= 600.0 mm` | `400 mm` / `600 mm` o.c. | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Ceiling and Roof Framing |

### Table C — Wall Openings & Clearances (`rules/openings_and_clearances.json`)

| Rule ID | Parameter | Limit | Imperial / Notes | Public Source, Edition & Section |
|---|---|---|---|---|
| `OPENING-CLEAR-APERTURE` | Permitted framing intrusion inside rough opening | `<= 0.0 mm` | `0 in` (clear aperture) | AISI S230, 2019 Edition (AISI S230-19), Section E7 & Section E7.4 |
| `OPENING-HEADER-REQUIRED` | Minimum headers spanning framed wall opening | `>= 1` | `1` header per opening | HUD Residential Structural Design Guide, 2017 Edition (2nd Ed.), Chapter 5, Section 5.5 |
| `OPENING-LGS-KING-STUDS-MIN` | Min full-height king studs per opening jamb (LGS) | `>= 1` per side | `2` total per opening | AISI S230, 2019 Edition (AISI S230-19), Section E7.4 |
| `OPENING-LGS-HEADER-BEARING-MIN` | Min LGS header end bearing / jack support per side | `>= 38.1 mm` | `1-1/2 in` (or clip bracket) | AISI S230, 2019 Edition (AISI S230-19), Section E7 & Section E7.4 |
| `OPENING-TIMBER-KING-STUDS-MIN` | Min full-height king studs per opening jamb (timber) | `>= 1` per side | `2` total per opening | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Wall Openings and Lintels |
| `OPENING-TIMBER-LINTEL-BEARING-SHORT` | Min wood lintel end bearing (span `<= 3000 mm`) | `>= 38.0 mm` | `1.5 in` (single jack stud) | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Lintel Bearing |
| `OPENING-TIMBER-LINTEL-BEARING-LONG` | Min wood lintel end bearing (span `> 3000 mm`) | `>= 76.0 mm` | `3.0 in` (doubled jack studs) | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Lintel Bearing |

### Table D — Prescriptive Residential Concrete (`rules/concrete.json`)

| Rule ID | Parameter | Limit | Imperial / Notes | Free-to-Read Source, Edition & Section |
|---|---|---|---|---|
| `CONC-SLAB-THICKNESS-MIN-IRC` | Min concrete slab-on-ground thickness | `>= 89.0 mm` | `3-1/2 in` | ICC 2021 IRC (free read-only), Chapter 5, Section R506.1 |
| `CONC-SLAB-THICKNESS-MIN-CMHC` | Min unreinforced basement slab thickness | `>= 75.0 mm` | `3 in` | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Foundations — Basement Floor Slabs |
| `CONC-SLAB-THICKNESS-TYP-HUD` | Typical nominal residential slab-on-grade | `102.0 mm` | `4 in` (info reference) | HUD Residential Structural Design Guide, 2017 Edition (2nd Ed.), Chapter 4, Section 4.6 |
| `CONC-SLAB-CONTROL-JOINT-MAX` | Max basement slab control joint spacing | `<= 6000.0 mm` | `20 ft` (approx.) | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Foundations — Basement Floor Slabs |
| `CONC-FOOTING-WIDTH-MIN` | Min continuous concrete footing width | `>= 305.0 mm` | `12 in` | ICC 2021 IRC (free read-only), Chapter 4, Section R403.1.1 |
| `CONC-FOOTING-DEPTH-MIN` | Min continuous concrete footing depth/thickness | `>= 152.0 mm` | `6 in` | ICC 2021 IRC (free read-only), Chapter 4, Section R403.1.1 |
| `CONC-FOOTING-PROJECTION-MIN` | Min footing projection beyond wall face | `>= 51.0 mm` | `2 in` (`<=` thickness) | ICC 2021 IRC (free read-only), Chapter 4, Section R403.1.1 |
| `CONC-FOOTING-DEPTH-MIN-CMHC` | Min unreinforced strip footing thickness | `>= 100.0 mm` | `4 in` | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Foundations — Footings |
| `CONC-FOUND-WALL-THICKNESS-REINF-MIN` | Min reinforced concrete foundation wall thickness | `>= 152.0 mm` | `6 in` nominal | ICC 2021 IRC (free read-only), Chapter 4, Section R404.1.3.2 & Table R404.1.2(2) |
| `CONC-FOUND-WALL-THICKNESS-PLAIN-MIN` | Min plain concrete foundation wall thickness | `>= 191.0 mm` | `7-1/2 in` nominal | ICC 2021 IRC (free read-only), Chapter 4, Sections R404.1.3.2 & R404.1.4.2 |
| `CONC-COVER-EARTH-CAST-MIN` | Min rebar cover cast directly against earth | `>= 75.0 mm` | `3 in` | ICC 2021 IRC (free read-only), Chapter 4, Section R404.1.3.3.7.4 |
| `CONC-COVER-EXPOSED-LARGE-MIN` | Min rebar cover formed, exposed to earth/weather (`#6+`) | `>= 50.0 mm` | `2 in` | ICC 2021 IRC (free read-only), Chapter 4, Section R404.1.3.3.7.4 |
| `CONC-COVER-EXPOSED-SMALL-MIN` | Min rebar cover formed, exposed to earth/weather (`<= #5`) | `>= 38.0 mm` | `1-1/2 in` | ICC 2021 IRC (free read-only), Chapter 4, Section R404.1.3.3.7.4 |
| `CONC-COVER-INTERIOR-MIN` | Min rebar cover formed, interior / stay-in-place | `>= 19.0 mm` | `3/4 in` | ICC 2021 IRC (free read-only), Chapter 4, Section R404.1.3.3.7.4 |

### Table E — Prescriptive Residential Masonry (`rules/masonry.json`)

| Rule ID | Parameter | Limit | Imperial / Notes | Free-to-Read Source, Edition & Section |
|---|---|---|---|---|
| `MAS-FOUND-WALL-THICKNESS-MIN` | Min plain masonry foundation wall nominal thickness | `>= 203.0 mm` | `8 in` nominal | ICC 2021 IRC (free read-only), Chapter 4, Section R404.1.1 & Table R404.1.1(1) |
| `MAS-EXT-WALL-THICKNESS-MIN` | Min single-wythe exterior CMU wall nominal thickness | `>= 203.0 mm` | `8 in` nominal | ICC 2021 IRC (free read-only), Chapter 6, Section R606.2 |
| `MAS-CAVITY-LEAF-THICKNESS-MIN` | Min individual leaf thickness in a cavity wall | `>= 90.0 mm` | `3.5 in` (approx.) | UK Approved Document A (2004 ed., 2010 & 2013 amd.), Section 2C |
| `MAS-CAVITY-WIDTH-MIN` | Min clear cavity width between masonry leaves | `>= 50.0 mm` | `2 in` (approx.) | UK Approved Document A (2004 ed., 2010 & 2013 amd.), Section 2C |
| `MAS-HT-RATIO-BEARING-SOLID-MAX` | Max `h/t` ratio (bearing solid / solid-grouted) | `<= 20` | Slenderness ratio | ICC 2021 IRC (free read-only), Chapter 6, Section R606.6.4 & Table R606.6.4 |
| `MAS-HT-RATIO-BEARING-HOLLOW-MAX` | Max `h/t` ratio (bearing hollow / exterior nonbearing) | `<= 18` | Slenderness ratio | ICC 2021 IRC (free read-only), Chapter 6, Section R606.6.4 & Table R606.6.4 |
| `MAS-HT-RATIO-NONBEARING-INT-MAX` | Max `h/t` ratio (nonbearing interior partition) | `<= 36` | Slenderness ratio | ICC 2021 IRC (free read-only), Chapter 6, Section R606.6.4 & Table R606.6.4 |
| `MAS-LINTEL-BEARING-SHORT-MIN` | Min masonry lintel end bearing (span `<= 1200 mm`) | `>= 100.0 mm` | `4 in` (approx.) | UK Approved Document A (2004 ed., 2010 & 2013 amd.), Section 2C, Para. 2C24(a) |
| `MAS-LINTEL-BEARING-LONG-MIN` | Min masonry lintel end bearing (span `> 1200 mm`) | `>= 150.0 mm` | `6 in` (approx.) | UK Approved Document A (2004 ed., 2010 & 2013 amd.), Section 2C, Para. 2C24(a) |
| `MAS-CONTROL-JOINT-SPACING-NO-OPEN-MAX` | Max articulation joint spacing (no openings / `< 900×900`) | `<= 6000.0 mm` | `20 ft` (approx.) | Australia NCC 2022 ABCB Housing Provisions, Part 5.6, Clause 5.6.8 |
| `MAS-CONTROL-JOINT-SPACING-WITH-OPEN-MAX` | Max articulation joint spacing (openings `> 900×900`) | `<= 5000.0 mm` | `16.4 ft` (approx.) | Australia NCC 2022 ABCB Housing Provisions, Part 5.6, Clause 5.6.8 |
| `MAS-CONTROL-JOINT-WIDTH-MIN` | Min clear width of vertical articulation joint | `>= 10.0 mm` | `3/8 in` (approx.) | Australia NCC 2022 ABCB Housing Provisions, Part 5.6, Clause 5.6.8 |

---

## 3. Jurisdiction Lookup & Quick Audit Workflow (`standards_lookup` + `check_*`)

```text
0. standards_lookup("California", system="concrete")                     # Governing code, standards, free/paid, AHJ notice
1. check_rules_list(system="concrete", location="US")                    # Review sourced US concrete rules
2. check_stud_spacing("wall.skp", system="lgs_wall", location="US")      # LGS/timber stud spacing & height
3. check_opening_clearances("wall.skp", system="lgs_wall", location="US")# Apertures, headers, kings, bearing
4. check_framing_members("wall.skp", system="lgs_wall", location="US")   # Stud sizes, floor/roof spacing, det < 0
5. check_concrete_elements("foundations.skp", location="US")             # Slab thickness, footings, wall thickness, rebar cover
6. check_masonry_elements("masonry.skp", cavity=True, location="UK")     # Cavity leaf thickness, cavity gap, lintel bearing
```

CLI equivalents (no SketchUp running):
```bash
saie check standards "California" --system concrete
saie check rules --system concrete --location US
saie check stud-spacing wall.skp --system lgs_wall --location US
saie check opening-clearances wall.skp --system lgs_wall --location US
saie check framing-members wall.skp --system lgs_wall --location US
saie check concrete foundations.skp --exposure formed_exposed_small --wall-type reinforced --location US
saie check masonry masonry.skp --wall-type bearing_hollow --cavity --location UK
```
