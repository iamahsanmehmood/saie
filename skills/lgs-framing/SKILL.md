---
name: lgs-framing
description: General light gauge steel (cold-formed steel / LGS / CFS) framing knowledge for inspecting, auditing, or reasoning about 3D framing models and drawings: member names and roles, panelised hierarchy, the inward-facing envelope rule and stud-in-track seating, opening framing (conventional header-and-jack vs trussed head), mechanical connections and fabrication features, roof trusses (common, truncated hip girder, jack), staged ground-up build sequence, and relational checks before finishing. Read before inspecting or auditing any cold-formed steel framing model.
---

# Light Gauge Steel (LGS / CFS) Framing

Read this skill before inspecting, auditing, or discussing any light gauge steel (cold-formed steel, CFS / LGS) framing model or framing layout. Companion reference tables live in [reference-sections-and-checks.md](reference-sections-and-checks.md) (MCP resource `saie://skills/lgs-framing/reference-sections-and-checks.md`).

> **Scope boundary:** This skill covers **structural vocabulary, geometric rules, and audit checks** only. It does **not** size members for load or encode any proprietary framing algorithm or manufacturer rule set. Structural adequacy (member gauge, spacing, bracing, tie-downs, wind/seismic/snow loads) must always be verified by a qualified structural engineer under the governing cold-formed steel standard (such as AISI S100/S240, AS/NZS 4600, or Eurocode 3 Part 1-3).

---

## 1. Member Names, Section Shapes, and Roles

Cold-formed steel framing bends thin sheet steel into open profiles whose stiffness comes from folded **webs**, **flanges**, and stiffening **lips**.

### Section Shapes & Thickness Naming
- **C-section (lipped channel):** Web + 2 flanges + 2 inward return lips. Primary framing member for studs, joists, rafters, headers, noggins, and truss webs.
- **U-track (un-lipped channel):** Web + 2 flat legs (no return lips). Used for bottom/top wall tracks, deflection head tracks, rim/edge tracks, and sill tracks in stud-and-track systems.
- **Hat / top-hat section:** Crown + 2 webs + 2 outward wings + 2 lips. Common for roof/ceiling battens, furring channels, and some roof/floor truss chords.
- **Z-section:** Web + 2 flanges + 2 opposed lips so consecutive spans can lap neatly over supports. Used for roof purlins and wall girts.
- **Face-count invariant (for closed extruded 3D geometry):** An extruded closed-loop thin-walled section with $p$ flat segments (panels) has $2p + 2$ outline vertices and **$2p + 4$ faces** (2 end caps + outer and inner faces of every segment):
  - U-track ($p = 3$): **10 faces**
  - C-section or Z-section ($p = 5$): **14 faces**
  - Hat section ($p = 7$): **18 faces**
  - A 6-face rectangular prism is a placeholder solid box, not an open cold-formed profile.
- **Steel thickness naming:** Specify **base metal thickness (BMT) in mm** (e.g., `0.75 mm`, `1.00 mm`, `1.20 mm`, `1.60 mm`) or **mils** (thousandths of an inch, e.g., `33 mil`, `43 mil`, `54 mil`, `68 mil`, `97 mil`). Avoid relying on bare wire gauge numbers alone because gauge conventions vary and are easily confused with mil values.

### Wall Framing Members
| Member | Typical Profile | Structural Role |
|---|---|---|
| **Bottom plate / bottom track** | U-track or C | Anchored to slab or floor deck; locates the wall and ties stud bases together. |
| **Top plate / top track** | U-track or C | Caps the wall head; ties stud tops and distributes roof or upper-floor loads into studs. |
| **Common stud** | C | Vertical member with its **web perpendicular to the wall face** (strong axis resists out-of-plane wind bending while carrying axial gravity load). |
| **End / corner stud** | C | Closes each panel end and transfers corner/junction loads between abutting wall panels. |
| **Pack / built-up stud** | Back-to-back or boxed C pair/group | Concentrated vertical support under heavy point loads (girder trusses, primary beams, wide-opening headers). |
| **Noggin (nog / horizontal blocking)** | C or U | Horizontal restraint at mid-height (or regular vertical intervals) that braces stud flanges against rotation and weak-axis buckling. |
| **Lateral brace / bridging** | Flat strap or C channel | Ties stud flanges together along a wall run between noggins or across unbraced spans. |
| **In-plane racking bracing** | Flat X-strap (tension) or structural sheathing / K-bracing | Resists lateral wind and seismic shear in the plane of the wall. |
| **Gable / raked stud** | C | Vertical studs cut to follow a sloped roof gable above the wall plate. |

### Floor & Roof Framing Members
| Member | Typical Profile | Structural Role |
|---|---|---|
| **Floor joist** | Deep C | Spans horizontally between load-bearing walls/beams with **web vertical** (strong axis in gravity bending). |
| **Floor truss** | Chords + C webs | Open-web long-span floor assembly allowing plumbing, electrical, and HVAC services through the web. |
| **Rim / edge track** | U-track | Closes joist ends around the floor perimeter and ties the floor diaphragm edge. |
| **Web stiffener** | Short C inside joist web | Prevents local web crippling at concentrated bearing supports (over walls or beams). |
| **Roof truss chords & webs** | C or Hat chords, C webs | Triangulated roof frame carrying roof loads to supporting walls (see Section 5). |
| **Stick roof rafters (ridge, common, hip, jack)** | C (hip deeper than common) | Site- or panel-framed rafters where trusses are not used; web stays vertical. For an equal-pitch hip roof, the hip runs at 45° in plan ($\sqrt{2}$ times the common run for the same rise), so its slope is strictly flatter: $\theta_{\text{hip}} = \arctan(\tan\theta / \sqrt{2})$. |
| **Battens / purlins / girts** | Hat or Z | Span across trusses or rafters to carry roof sheeting, ceiling linings, or wall cladding and restrain top chords laterally. |

---

## 2. Panelised Hierarchy & The Envelope Rule

### Panelised Hierarchy (Never Loose Root Members)
- Cold-formed steel walls are built as **grouped, transportable wall panels** (e.g., `W-1`, `W-2`, ...), and roof trusses as **individual named truss groups** (`RT-1`, `HT-1`, `JT-1`, ...), not dumped as hundreds of loose members at the model root.
- **Walls in different directions are always separate panels** that **butt cleanly at corners**. No member is shared between two panels, and panels are never merged into one combined L- or T-shaped group.
- Keep the panel local frame aligned to the **framing face** (thickness × length × height), not offset by cladding/lining thickness—carrying lining offsets into panel origins causes corner butt joints to miss by the lining thickness.

### The Envelope Rule (Two Halves — Both Must Hold)

#### Half A — Boundary Channels Open Inward
The boundary envelope of a wall panel (bottom plate, top plate, first end stud, last end stud) or a roof truss (bottom chord, top chords, heel verticals) forms a closed perimeter.

> **On every boundary member, the solid web sits on the OUTSIDE of the envelope, and the open channel (flanges and lips) faces INWARD toward the interior of the frame.**

```text
   panel start                                               panel end
    ┌────────────────── top plate (opens DOWN) ──────────────────┐
    │  ┐                                                      ┌  │
  first│                                                      │last
  stud │  opens inward (+length)     ENVELOPE     opens inward│stud
    │  ┘                                                      └  │
    └────────────────── bottom plate (opens UP) ─────────────────┘
```

This generalizes into one **universal plate rule**:
- **A horizontal plate always opens toward the members it receives:**
  - **Bottom plate / bottom chord** opens **upward (`+Z`)** to receive studs or truss webs from above.
  - **Top plate / top chord** opens **downward (`-Z`)** to receive studs or truss webs from below.
  - **Window sill plate** opens **downward (`-Z`)** to receive lower sill cripples from below.
  - **Header plate** (in a trussed opening) opens **upward (`+Z`)** to receive upper header studs/webs from above.

#### Half B — Studs Seat *Inside* Tracks, Never *On* Them
A vertical stud does **not** sit on top of the bottom track's flanges—it slides **inside** both bottom and top tracks so screws can pass through the track legs into the stud flanges:
- Stud bottom sits on the inner web face of the bottom track (`z = track_thickness`, not `z = 0`).
- **Stud cut length** = `wall_height - 2 * track_thickness` (less any specified fabrication clearance).
- **Slip fit:**
  - In a **stud-and-track** system, the track's clear internal width must exceed the stud's outside web depth by a small slip clearance (typically `0.5–3.0 mm` / `0.020–0.125 in`). Tighter binds during assembly; looser rattles and degrades screw fixity.
  - In an **equal-depth single-section** system (where studs and plates share the same nominal web depth), stud ends are **swaged (crimped)** locally so the stud telescopes cleanly inside the plate legs.

> **Verify orientation by geometry, never by assuming a matrix column:** A flipped 2D profile outline can leave every boundary channel facing outward while a naive matrix-axis check still reports "OK", and an inside-out frame looks normal at ordinary zoom. Always verify which side holds the solid web vs the open lip gap—and verify that every instance transform has positive 3×3 determinant (`det > 0`; `det < 0` silently mirrors the member inside-out).

---

## 3. Members Around an Opening (Doors & Windows)

Two standard opening-framing configurations appear in cold-formed steel construction. Recognise which one a drawing or model uses—never mix them blindly.

### Configuration A — Conventional Header-and-Jack (Beam) Opening
- **King studs (×2):** Full height (bottom track to top track), flanking both sides of the opening.
- **Jack / trimmer studs (×2, or stacked multiples):** Run from bottom track to the **underside of the header**, screwed web-to-web or flange-to-flange to the king studs; carry vertical gravity loads from the header.
- **Header / lintel:** Deeper C-section, back-to-back C pair, or boxed beam spanning across the opening and bearing on top of the jack studs (or hung from kings via engineered clip angles).
- **Upper cripple studs:** Short studs between header top and top track on the regular wall stud spacing.
- **Window additions:** **Sill track/plate** spanning between kings/jacks at sill height, plus **lower sill cripples** from bottom track up to the sill. (Doors have no sill and no lower cripples.)

### Configuration B — Trussed (Panelised) Opening Head
- **King studs (×2):** Full height, channels opening **away** from the clear opening.
- **Header plate:** Horizontal plate at opening head height (opening upward toward the head truss).
- **Header vertical studs (×2):** Short verticals **above** the header running from header to top plate, seated web-to-web against the king studs (channels opening **toward** the opening).
- **Diagonal web braces (×2):** Inclined members running from the header/jack corners up to a central apex under the top plate, transferring head load into the king studs as a miniature truss (no upper cripples).
- **Window additions:** **Sill plate** (opening downward) at sill height, with regular wall studs cut short below the sill as **sill cripples**.

### Non-Negotiable Opening Rules (Both Configurations)
1. **Omit regular common studs across the opening width**—never leave background studs passing through a door or window void.
2. **Trim horizontal noggins cleanly to stop at the king studs**—checking only a noggin's start coordinate can miss a noggin that starts outside the opening and protrudes into the void.
3. **Keep header/truss apexes strictly inside the panel height**—account for member depth so inclined braces never poke above the top plate.

---

## 4. Connections & Fabrication Features

Light gauge steel residential and light-commercial framing is a **mechanically fastened (screwed, riveted, or clinched) system**, not field-welded. Loads transfer through self-drilling screws across overlapping flanges or webs, or via engineered connectors (clip angles, joist hangers, hold-down brackets, strap ties).

| Joint | Mechanical Connection | What a Clean 3D Model Must Show |
|---|---|---|
| **Stud → track / plate** | Screws through both track legs into stud flanges | Stud nested inside track legs (`z = track_t`), flanges flush against leg inner faces |
| **Stud → noggin** | Screws through noggin tab/web or clip angle | Noggin ends cleanly at the stud flange; never passes through the stud |
| **King ↔ jack / pack stud** | Screws web-to-web (or flange-to-flange) along shared height | Webs flat against each other with zero unintended overlap or gap |
| **Header → jack / king** | Bearing on jack top or screwed clip bracket | Header underside flush with jack top; zero gap and zero interpenetration |
| **Joist → bearing wall** | Screwed through bottom flange to top track + web stiffener | Joist bottom flange seated on top-track plane; web stiffener inside joist web at bearing |
| **Truss → wall top plate** | Heel seated on top plate with uplift clip / hurricane tie | Truss bottom chord bearing squarely on wall top plate |
| **Panel ↔ panel (corner / T)** | End studs screwed together through webs/flanges | Panels butt cleanly without coincident duplicate studs |

**Modelling convention:** Represent connections through **accurate member seating, flush contact, and non-overlapping geometry**, not by modelling thousands of individual screw meshes. Store fastener schedules or non-geometric fabrication data in attribute dictionaries when needed.

### Common Fabrication Features
- **Service holes (web punchouts):** Aligned slots punched along the stud/joist web for electrical and plumbing runs; kept clear of bearing ends (typically at least ~250 mm / 10 in from member ends) so web crippling strength is preserved.
- **Swage / crimp:** Local narrowing of a member's web/flanges at an end so equal-depth sections telescope cleanly.
- **Flange / lip notch:** Local cutout where two perpendicular members cross.
- **Mitre / bevel end cut:** Angled cut on raked studs, hips, valleys, and jack rafters.
- **Dimples:** Pre-formed screw indentations (fabrication metadata, not normally modelled as 3D meshes).

---

## 5. Roof Trusses

Roof trusses follow the same grouped-assembly and inward-envelope discipline as wall panels: each truss is its own named group/component in a local frame (`thickness × span × rise`).

### The Three Standard Roof Truss Families
| Truss Type | Top Chord Profile | Role in a Roof System |
|---|---|---|
| **Common truss** | Two pitched slopes meeting at the ridge apex | Spans full building width across the main roof zone. |
| **Truncated (hip girder) truss** | Two outer pitched slopes + a **flat horizontal top chord** at reduced height (`hip_rise`) | Positioned inward from a hip end at `setback = hip_rise / tan(pitch)` to support the hip-end jack trusses. |
| **Jack (mono-pitch) truss** | Single-slope top chord | Spans from the hip-end exterior wall plate up to the truncated hip girder (or hip beam). |

```text
  hip end wall       setback               main roof               setback       hip end wall
  |<--- jack zone --->|<----------------- common trusses ----------------->|<--- jack zone --->|
                 TRUNCATED HIP GIRDER                               TRUNCATED HIP GIRDER
```

### Truss Envelope & Bracing Discipline
- **Bottom chord** opens **upward (`+Z`)** into the truss to receive the web members; **top chords** open **downward** into the truss; **heel verticals** open inward along the span.
- Every diagonal web member must reach cleanly from chord to chord forming a continuous triangulated path (no floating web ends, no web tips piercing outside the chord envelope).
- Slender steel truss chords require continuous lateral restraint—top-chord battens/purlins, bottom-chord ceiling battens/ties, web lateral braces, and inter-truss blocking where specified by engineering.

---

## 6. Staged Build Order (Ground-Up)

Assemble and verify cold-formed steel framing in stages—never dump an entire multi-panel structure in one unchecked pass:

1. **Stage 0 — Resolve drawings & brief:** Lock plan dimensions, storey heights, wall heights, load-bearing vs partition walls, opening locations/widths/heads/sills, roof geometry, and pitch. State every missing item as *Not Known*; never invent engineering sizes.
2. **Stage 1 — Verify sections & clearances:** Confirm every stud/track pairing (slip clearance or swaged fit) before building panels.
3. **Stage 2 — Coordinate openings before wall infill:** Define opening extents first so wall builders omit common studs inside opening bands and trim noggins to king studs.
4. **Stage 3 — Load-bearing wall panels:** Build perimeter and interior bearing panels first (bottom plate → top plate → end/common studs → opening assemblies → noggins → bracing), establishing primary vertical and lateral load paths.
5. **Stage 4 — Non-load-bearing partitions:** Frame internal partitions cleanly to butt against bearing walls (using deflection head tracks beneath trusses/slabs where specified so roof/floor movement does not load partitions).
6. **Stage 5 — Floor / ceiling framing:** Place joists or floor trusses with webs vertical, rim tracks around the perimeter, and web stiffeners at bearing walls. On multi-storey buildings, stack upper load-bearing walls directly over lower load-bearing walls.
7. **Stage 6 — Roof framing & bracing:** Place common trusses, truncated hip girders, and jack trusses (or ridge, hips, commons, and jacks for stick framing), plus roof/ceiling bracing and blocking.
8. **Stage 7 — Relational validation & visual inspection:** Run all checks in Section 7 before declaring the model complete.

---

## 7. Checks Before Finishing (Validate Relationally, Not Just Per-Member)

Individual member checks (face count, positive length, solid status) can all pass while an entire frame is disassembled, mirrored, or inside-out. Before signing off any cold-formed steel framing model, run **relational checks** across joints and assemblies:

1. **Envelope direction:** Verify boundary plates, chords, and end studs open **inward** toward the frame interior (by inspecting geometry, not trusting an unverified matrix convention).
2. **Envelope containment:** Verify every internal member (studs, noggins, header braces, truss webs) fits within its parent panel or truss bounding box (`file_inspect` / `file_tree`)—nothing pokes past top/bottom plates or outer chord faces.
3. **Joint seating:** Verify stud cut lengths equal `wall_height - 2 * track_t` (or match swaged seating), headers sit flush on jacks/brackets, and truss web diagonals meet both chords without gaps.
4. **Clear openings:** Verify zero common studs or untrimmed noggins cross any door or window clear void.
5. **Transform orientation (`det > 0`):** Inspect `world_matrix_mm` in `file_tree`—flag any instance with negative 3×3 determinant (`det < 0`, mirrored inside-out).
6. **Zero duplicate members & clashes:** Check corner butt joints for duplicated studs; run `file_check` (`detect_clashes` in live mode) and check `instance_counts_by_definition` in `file_quantities`.
7. **Hierarchy & component reuse:** Verify panels and trusses are grouped cleanly (`file_info`: minimal `root_faces`/`root_edges`) and repeated identical members share component definitions (`instances / definitions` reuse ratio is healthy rather than `1:1`).
8. **Whole-model bounds & visual confirmation:** Check `bounds_mm` against the architectural/structural brief (and `verify_saved` in live mode), then visually inspect canonical elevations and at least one isolated panel (`view_snapshot` or `capture_view(isolate=True)`).

If any check fails, **report the exact panel/truss and defect**—never describe a model with failing joint or envelope checks as complete.
