# Residential Dimensions, Roof Slope & LGS Section Reference

Companion reference for `skills/construction-basics/SKILL.md`.

---

## 1. Typical Residential Dimensions (Metric & Approximate Imperial)

*Orientation ranges only — project drawings and local building codes always govern.*

| Element | Typical Metric (mm) | Approximate Imperial | Notes |
|---|---|---|---|
| Single-storey ceiling height | `2400 – 3000` | `8'-0" – 10'-0"` | `2400–2700` standard; `2700–3000` living areas |
| Floor-to-floor height (2-storey) | `2700 – 3300` | `9'-0" – 11'-0"` | Ceiling height + floor framing + ceiling/floor linings |
| Floor framing zone (joists / trusses) | `200 – 400` | `8" – 16"` | Depends on span and joist vs open-web truss |
| Exterior framed wall core | `89 – 140` | `3-1/2" – 5-1/2"` | Excluding cladding / masonry veneer cavity |
| Exterior wall overall (clad / brick veneer) | `140 – 270` | `5-1/2" – 10-1/2"` | Frame + cavity + external skin + internal lining |
| Interior partition overall | `90 – 120` | `3-1/2" – 4-3/4"` | `70–90 mm` stud + plasterboard each side |
| Stud / joist / rafter spacing | `400 / 450 / 600` | `16" / 24" o.c.` | Regular module for lining and sheathing sheets |
| Roof truss spacing | `600 / 900 / 1200` | `24" o.c.` | Closer spacing under heavy tiles or snow loads |
| Standard entry door | `820–920 W × 2040–2100 H` | `32"–36" × 80"–84"` | Rough opening slightly wider/taller for frame |
| Standard internal door | `720–820 W × 2040–2100 H` | `28"–32" × 80"–84"` | Accessible doors often ≥ `850 mm` clear |
| Window sill height (habitable) | `750 – 1050` | `30" – 42"` | Higher (`1200–1500 mm`) over benches / wet areas |
| Hallway clear width | `≥ 900 – 1200` | `≥ 36" – 48"` | Check local accessibility / egress rules |
| Stair riser / going (tread) | `150–190` rise / `240–300` going | `6"–7.5"` / `9.5"–11.8"` | Must stay uniform across every flight |
| Eaves overhang | `450 – 600` | `18" – 24"` | `0 mm` at zero-lot parapet boundaries |
| Single / double garage (internal) | `3000×6000` / `6000×6000` | `10'×20'` / `20'×20'` | Minimum practical clearances |

---

## 2. Roof Pitch & Hip Slope Conversions

For an equal-pitch rectangular hip roof, the diagonal hip rafter runs at `45°` in plan, so its slope is always flatter than the common rafter pitch: `tan(hip_slope) = tan(common_pitch) / √2`.

| Common Pitch (°) | Ratio (`rise:12`) | Grade (`%`) | Equal-Pitch Hip Slope (°) | Typical Use |
|---|---|---|---|---|
| `5.0°` | `1.05 : 12` | `8.7%` | `3.5°` | Low-slope metal skillion / flat roof |
| `10.0°` | `2.12 : 12` | `17.6%` | `7.1°` | Low-slope skillion / modern roof |
| `15.0°` | `3.22 : 12` | `26.8%` | `10.7°` | Low residential metal roof |
| `18.4°` | `4.00 : 12` | `33.3%` | `13.3°` | Common residential gable/hip (`4:12`) |
| `22.5°` | `4.97 : 12` | `41.4%` | `16.3°` | Classic residential hip/gable |
| `26.6°` | `6.00 : 12` | `50.0%` | `19.5°` | Medium-steep residential (`6:12`) |
| `30.0°` | `6.93 : 12` | `57.7%` | `22.2°` | Steep residential / tiled roof |
| `35.0°` | `8.40 : 12` | `70.0%` | `26.3°` | Steep climate / attic-truss roof |
| `45.0°` | `12.00 : 12` | `100.0%` | `35.3°` | Very steep gable / A-frame |

---

## 3. Public Cold-Formed Steel (LGS) Section Naming & Thicknesses

### Metric Format: `Depth × Flange × Thickness`
- Example: `90 × 40 × 0.75 mm` → `90 mm` web depth, `40 mm` flange width, `0.75 mm` base metal thickness (BMT).
- Common prefix letters in structural notes: `C` = lipped channel/stud, `U` = un-lipped track, `Z` = Z-purlin, `TH` / `Hat` = top-hat batten/chord.

### North American AISI / SSMA Format: `<Depth><Type><Flange>-<Mils>`
- Example: `362S162-43` → `3.625"` deep, `S` = lipped C-stud/joist, `1.625"` flange, `43` mil thickness.
- Profile type letters: `S` = Stud/Joist (C-section), `T` = Track (U-section), `U` = Un-lipped Channel, `F` = Furring (Hat).

| Mil Designation | Traditional Gauge (approx.) | Design Thickness (in) | Design Thickness (mm) | Common General Role |
|---|---|---|---|---|
| `18` / `27` | `25 ga` / `22 ga` | `0.0188"` / `0.0283"` | `0.48` / `0.72` | Interior non-structural drywall partitions, furring |
| `33` | `20 ga` | `0.0346"` | `0.88` | Light structural studs / partitions |
| `43` | `18 ga` | `0.0451"` | `1.15` | Structural residential wall studs, tracks, light trusses |
| `54` | `16 ga` | `0.0566"` | `1.44` | Load-bearing walls, headers, joists, heavy trusses |
| `68` | `14 ga` | `0.0713"` | `1.81` | Heavy load-bearing walls, long-span joists, headers |
| `97` | `12 ga` | `0.1017"` | `2.58` | Heavy beams, transfer headers, structural columns |

*(Values follow standard public AISI / SSMA cold-formed steel designations; always verify exact section properties from the governing regional standard and project engineer.)*
