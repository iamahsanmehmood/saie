# Optional Outside Generators & the Reuse Ladder

SAIE is designed to keep SketchUp models lightweight, clean, and true to architectural/CAD structure. Generating bespoke 3D meshes from scratch is the **last resort**, not the default.

This document defines SAIE's **reuse ladder** (reuse before generating) and documents the licensing, capabilities, and integration boundaries of optional external 3D generators.

> **Scope note:** None of the external generators below are bundled with or imported by SAIE. SAIE remains MIT-licensed with no GPL dependencies, and nothing here generates structural framing automatically (checks and vocabulary only).

---

## 1. The Reuse Ladder (Reuse Before Generating)

Before creating any 3D object or architectural component from scratch, climb this three-rung ladder in order and stop at the earliest rung that meets the brief:

| Rung | Strategy | SAIE Tools | When to Use |
|---|---|---|---|
| **1. Reuse** | **Search local `.skp` library, then CC0 public assets** | `library_index`, `library_search`, `asset_search`, `asset_fetch`, `place_component` | Always check first for furniture, fixtures, doors, windows, appliances, plants, vehicles, and PBR materials. Search the user-specified `.skp` library folder first; if nothing fits, search CC0 sources (**Poly Haven** and **ambientCG** only — never 3D Warehouse). |
| **2. Native tools** | **Model directly with SAIE live tools or offline `file_build`** | `create_wall`, `cut_opening`, `cut_openings`, `create_slab`, `create_roof`, `create_primitive`, `batch_operations`, `file_build` | Architectural shells, rooms, slabs, pitched/gable/hip roofs, openings, cabinetry, site pads, and any clean planar/prismatic geometry where shared SketchUp definitions, exact dimensions, and low face counts matter. |
| **3. Generate & import** | **Run an outside generator and import via `file_import_mesh`** | External tool → `.glb`/`.gltf`/`.obj` → `file_import_mesh` → `file_info` / `file_inspect` | Only when no reusable asset exists **and** native planar tools cannot cleanly express the shape (for example, filleted architectural hardware, sculpted fittings, or complex Boolean solids). |

### Why This Order Matters
- **Clean SketchUp topology:** Native and curated `.skp` components use planar polygons, real shared component definitions, and low edge counts. Blindly generating dense triangle meshes bloats `.skp` files and degrades SketchUp viewport performance.
- **Provenance and licensing:** Local libraries and CC0 fetches (`asset_fetch`) carry explicit `source_url`, `author`, and `licence` metadata (`saie_asset` attributes + `manifest.json`).
- **Predictable post-import cleanup:** When Rung 3 is genuinely needed, passing the exported mesh through `file_import_mesh` normalizes coordinates to `mm`, sets the component origin to bottom centre, welds duplicate vertices, merges coplanar same-material triangles back into clean SketchUp faces, and softens curved edges within a configurable dihedral threshold (`soften_angle_deg`).

---

## 2. Optional Outside Generators

SAIE intentionally keeps its core install lean and MIT-clean. Three external generators are evaluated below along with their licences, strengths, and boundaries.

### Comparison Summary

| Generator | Licence | Geometry Kernel | Bundled / Imported by SAIE? | How It Fits with SAIE |
|---|---|---|---|---|
| **Sculta** *(formerly Forma)* | **GPL-3.0-or-later** | Faceted polyhedral meshes only | **Never** (strictly forbidden by GPL copyleft boundary) | User runs separately as an external CLI/tool and imports its `.glb`/`.obj` via `file_import_mesh`. |
| **manifold3d** | **Apache-2.0** | Watertight manifold triangle meshes (C++ CSG) | **Not bundled** (candidate optional extra only if a future PR needs it) | Fast, guaranteed-manifold mesh Booleans (union/difference/intersection), extrusions, and hulls. |
| **build123d** | **Apache-2.0** *(Python library; wraps OpenCASCADE / OCCT)* | Exact analytic B-rep CAD | **Not bundled** (candidate optional extra only if a future PR needs it) | Parametric CAD parts with true fillets, chamfers, revolves, sweeps, and lofts, exported to mesh for `file_import_mesh`. |

---

### A. Sculta (formerly Forma)
- **Project:** `wrong-nebula/sculta` (CLI / WebAssembly `sculta-3d`, pipe-based modeling syntax).
- **Licence:** **GPL-3.0-or-later** (strong copyleft).
- **Geometry limitations:** Operates on **faceted polyhedral meshes only** (not analytic B-rep/NURBS surfaces). Its outputs are triangulated/polyhedral meshes exported as GLB (glTF 2.0), OBJ, STL, 3MF, or faceted STEP.
- **SAIE integration boundary (strict):**
  - Because Sculta is GPL-3.0-or-later and SAIE is MIT-licensed, **SAIE never bundles, vendors, imports, or dynamically links Sculta code**, and never declares Sculta as a Python or npm dependency.
  - A user who chooses to install and run Sculta independently on their own machine may export an uncompressed `.glb` (or `.obj`) file to disk and bring it into SAIE using the standard offline mesh importer:
    ```bash
    saie file import-mesh generated_part.glb generated_part.skp --soften-angle-deg 20
    ```
    or via MCP: `file_import_mesh(mesh_path="generated_part.glb", out_skp="generated_part.skp")`.
  - After import, verify bounds, face counts, and solid status with `file_info` / `file_inspect`.

### B. `manifold3d` (Apache-2.0 — Optional Future Extra Only)
- **Project:** `elalish/manifold` (PyPI: `manifold3d`).
- **Licence:** **Apache-2.0** (permissive; compatible with MIT).
- **What it is good for:**
  - Very fast, topologically guaranteed **watertight CSG Boolean operations** (union, difference, intersection) on manifold triangle meshes, without self-intersections or stray non-manifold edges.
  - Lightweight native wheels compared to full B-rep CAD kernels, plus cross-section extrusions, convex hulls, smooth mesh refinement, and signed-distance-field (SDF) level sets.
- **Best use cases (if a future PR adds it as an optional extra):**
  - Offline solid Boolean cuts or unions when building complex watertight components without a live SketchUp session.
  - Repairing or combining faceted solid parts before exporting clean triangles to `file_import_mesh` / OpenSKP.
- **Current status:** Not a dependency of SAIE today; only add under `[project.optional-dependencies]` if a later PR ships a concrete feature that requires it.

### C. `build123d` (Apache-2.0 — Optional Future Extra Only)
- **Project:** `gumyr/build123d` (PyPI: `build123d`).
- **Licence:** **Apache-2.0** (built on the Open CASCADE Technology / OCCT C++ kernel, which carries a large native binary footprint).
- **What it is good for:**
  - Parametric **exact B-rep CAD modeling** in Python: precise 2D sketches, fillets, chamfers, revolves, sweeps, lofts, counterbored holes, threads, custom extrusions, and mechanical or architectural joinery parts.
  - Native export to engineering formats (**STEP**, **IGES**, **SVG**) as well as tessellated meshes (**STL**, **glTF/GLB**) that can be imported into SketchUp via `file_import_mesh`.
- **Best use cases (if a future PR adds it as an optional extra):**
  - Generating smooth curved/filleted hardware, brackets, railings, or custom architectural fittings where faceted mesh editing is clumsy and exact CAD geometry is needed.
- **Current status:** Not a dependency of SAIE today; because its OCCT dependency is large, it should only ever be considered as a strictly opt-in extra if a future PR requires exact B-rep CAD generation.

---

## 3. Importing External Generator Output into SAIE

Whichever external tool a user runs on Rung 3, follow these checks when bringing its output into SAIE via `file_import_mesh`:

1. **Export format:** Prefer uncompressed **`.glb`** (glTF 2.0 binary, Y-up, meters) or **`.obj` + `.mtl`**. `file_import_mesh` intentionally refuses Draco (`KHR_draco_mesh_compression`), meshopt (`EXT_meshopt_compression`), skeletal `skins`, and morph `targets` with a clear error rather than importing corrupted geometry; disable mesh compression and skinning when exporting.
2. **Units & orientation:** Verify the exporter's unit system (`--input-units mm|cm|m|in|ft`; `file_import_mesh` assumes meters for `.glb` and `.obj` when `input_units="auto"` and reports `assumed_input_units`).
3. **Coplanar face merging & edge softening:** Leave `merge_coplanar=True` (default) so flat faceted planes collapse back into clean SketchUp faces, and tune `soften_angle_deg` (default `20.0°`) so curved cylinders/fillets shade smoothly while crisp architectural corners stay sharp.
4. **Verify before placing:** Inspect the resulting `.skp` with `file_info` and `file_inspect` (confirm real-world `bounds_mm`, face count, and closed solid status) before placing it into a project via `place_component(definition_path=...)`.
