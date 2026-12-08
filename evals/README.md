# Offline Brief Evaluations (`evals/`)

Deterministic, offline benchmarks for measuring how accurately an AI agent builds a `.skp` model from a written brief. Every checker reads a candidate `.skp` directly from disk using SAIE's offline OpenSKP tools (`file_info`, `file_tree`, `file_inspect`, `file_quantities`) — **no running SketchUp instance is required**.

---

## Briefs Included

| Brief | Folder | Scope | What `checks.py` Grades |
|---|---|---|---|
| **`lgs_wall_panel`** | [evals/lgs_wall_panel/](lgs_wall_panel/) | 4,800 × 90 × 2,700 mm cold-formed steel wall panel with 1 door and 1 window | Overall bounds, zero loose root geometry, 100% closed solids (`24` members), counts per role (tracks, full studs, headers, sill, head/sill cripples, noggins), zero member intrusion inside the clear door and window openings, zero member-to-member overlaps, surface areas by tag, and total steel volume |
| **`single_room_house`** | [evals/single_room_house/](single_room_house/) | 6,000 × 4,000 mm single-room house with floor slab, 4 walls, 2 gable ends, 30° gable roof with 400 mm overhangs, 1 door, and 2 windows | Overall bounds, zero loose root geometry, 100% closed solids (`12` elements), counts per element category, punched wall openings (`hole_count >= 1` and net wall volumes) + opening frame alignment, symmetrical `30.0° ± 0.5°` roof pitch verified from inspected face normals, surface areas by tag, and total solid volume |

Each brief directory contains:
- `brief.md` — the written task specification handed to an agent.
- `checks.py` — deterministic grading checks built on `su_mcp_bridge.core.file_mode`.
- `reference_plan.json` — a static, explicit `file_build` JSON plan (see [docs/FILE_BUILD_SCHEMA.md](../docs/FILE_BUILD_SCHEMA.md)) that lists every member's geometry explicitly (no automatic framing logic) and passes all checks in CI.

---

## How to Run an Agent Against a Brief

1. **Give the agent the brief and the SAIE MCP server (`saie-mcp`)**:
   - Provide the full contents of `evals/<brief>/brief.md` as the task prompt.
   - Instruct the agent to read the relevant domain skills first (`sketchup-modelling`, plus `lgs-framing` for `lgs_wall_panel` or `construction-basics` for `single_room_house`) and save its output `.skp` to a target path (either offline via `file_build` or live in SketchUp via `save_as`).
2. **Grade the resulting `.skp` offline**:

```bash
python -m evals.runner lgs_wall_panel path/to/agent_output.skp
python -m evals.runner single_room_house path/to/agent_output.skp
```

Add `--json` for machine-readable CI/harness output. The command exits `0` when all checks pass and `1` if any check fails.

---

## Building and Grading the Reference Plans

You can build either explicit reference plan with `saie file build` (or `--build-reference`) and grade it immediately:

```bash
# Option A: Build with the SAIE CLI, then grade
saie file build evals/lgs_wall_panel/reference_plan.json out/lgs_ref.skp
python -m evals.runner lgs_wall_panel out/lgs_ref.skp

# Option B: Build and grade in one command
python -m evals.runner lgs_wall_panel --build-reference out/lgs_ref.skp --overwrite
python -m evals.runner single_room_house --build-reference out/house_ref.skp --overwrite
```
