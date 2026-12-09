# Construction Systems — Assembly Comparison & Sourced Rule Tables Reference

Companion reference for [SKILL.md](SKILL.md) (`saie://skills/construction-systems`). Every numeric threshold below matches SAIE's machine-readable rule tables under `rules/` (`lgs_framing.json`, `timber_framing.json`, `openings_and_clearances.json`) and cites its public source, edition, and section.

---

## 1. Side-by-Side Assembly Comparison (LGS vs Timber Light-Frame)

| Aspect | Cold-Formed Steel (LGS / CFS) | Timber (Wood Platform Frame) |
|---|---|---|
| **Primary material** | Galvanized cold-rolled steel sheet (C, U, Hat, Z open sections) | Sawn dimension lumber (`38 × 89 mm`, `38 × 140 mm`, joists) or engineered wood |
| **Fastening** | Self-drilling screws, rivets, clip angles, strap ties | Nails, structural screws, joist hangers, metal framing connectors |
| **Stud-to-plate joint** | Studs **slide inside** U-track legs; screwed through legs | Studs **butt flat** onto single sole plate and under double top plate; end-nailed |
| **Vertical load path** | Strict **in-line framing** (`<= 19.05 mm` / `3/4 in` centerline offset per `AISI S240-20` B1.2.3.1) unless a load-distribution track/header is engineered | Double top plate distributes moderate offsets between joists/trusses and studs |
| **Opening head support** | Box / back-to-back / L-header or trussed head; minimum `1` king stud per side (`AISI S230-19` E7.4); bearing `>= 38.1 mm` (`1-1/2 in`) or engineered clip brackets | Built-up or solid wood lintel on jack studs (`>= 38 mm` bearing for span `<= 3000 mm`, `>= 76 mm` for span `> 3000 mm`, `CMHC 2014`); minimum `1` king stud per side |
| **Floor joist bearing** | `>= 38.1 mm` (`1-1/2 in`) exterior, `>= 88.9 mm` (`3-1/2 in`) interior (`AISI S230-19` D3), with web stiffeners at supports | `>= 38 mm` (`1.5 in`) on supporting walls or beams (`CMHC 2014` Floor Framing) |
| **Service routing** | Factory web punchouts kept `>= 254 mm` (`10 in`) from member ends (`AISI S240-20` Chapters A & B) | Bored holes/notches strictly limited by code zone rules; open-web trusses preferred for large ducts |

---

## 2. Sourced Rule Tables Summary (`rules/*.json`)

Every row below is loaded directly by `check_rules_list`, `check_stud_spacing`, `check_opening_clearances`, and `check_framing_members`.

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

### Table C — Openings & Clearances (`rules/openings_and_clearances.json`)

| Rule ID | Parameter | Limit | Imperial / Notes | Public Source, Edition & Section |
|---|---|---|---|---|
| `OPENING-CLEAR-APERTURE` | Permitted framing intrusion inside rough opening | `<= 0.0 mm` | `0 in` (clear aperture) | AISI S230, 2019 Edition (AISI S230-19), Section E7 & Section E7.4 |
| `OPENING-HEADER-REQUIRED` | Minimum headers spanning framed wall opening | `>= 1` | `1` header per opening | HUD Residential Structural Design Guide, 2017 Edition (2nd Ed.), Chapter 5, Section 5.5 |
| `OPENING-LGS-KING-STUDS-MIN` | Min full-height king studs per opening jamb (LGS) | `>= 1` per side | `2` total per opening | AISI S230, 2019 Edition (AISI S230-19), Section E7.4 |
| `OPENING-LGS-HEADER-BEARING-MIN` | Min LGS header end bearing / jack support per side | `>= 38.1 mm` | `1-1/2 in` (or clip bracket) | AISI S230, 2019 Edition (AISI S230-19), Section E7 & Section E7.4 |
| `OPENING-TIMBER-KING-STUDS-MIN` | Min full-height king studs per opening jamb (timber) | `>= 1` per side | `2` total per opening | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Wall Openings and Lintels |
| `OPENING-TIMBER-LINTEL-BEARING-SHORT` | Min wood lintel end bearing (span `<= 3000 mm`) | `>= 38.0 mm` | `1.5 in` (single jack stud) | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Lintel Bearing |
| `OPENING-TIMBER-LINTEL-BEARING-LONG` | Min wood lintel end bearing (span `> 3000 mm`) | `>= 76.0 mm` | `3.0 in` (doubled jack studs) | CMHC Canadian Wood-Frame House Construction, 2014 Revised Edition (Metric), Wall Framing — Lintel Bearing |

---

## 3. Quick Audit Workflow with `check_*` Tools

```text
1. check_rules_list(system="lgs_wall")              # Review sourced rules & thresholds
2. check_stud_spacing("wall.skp", system="lgs_wall") # Check center-to-center stud bays & height
3. check_opening_clearances("wall.skp", system="lgs_wall") # Check apertures, headers, king studs, bearing
4. check_framing_members("wall.skp", system="lgs_wall")    # Check stud/joist/rafter sizes & det > 0
```

CLI equivalents (no SketchUp running):
```bash
saie check rules --system lgs_wall
saie check stud-spacing wall.skp --system lgs_wall
saie check opening-clearances wall.skp --system lgs_wall
saie check framing-members wall.skp --system lgs_wall
```
