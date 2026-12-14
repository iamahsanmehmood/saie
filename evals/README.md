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

---

## Project Intake Briefs (First-Reply Grading)

Deterministic offline checks (`evals/intake_checks.py`) verifying that an agent following `skills/project-intake/SKILL.md` analyses all inputs into a Findings Sheet and asks **all** open questions once in a single grouped message with proposed defaults — not a premature model and not a single question.

| Brief | Folder | Inputs | What `intake_checks.py` Grades |
|---|---|---|---|
| **`intake_extension_gaps`** | [evals/intake_extension_gaps/](intake_extension_gaps/) | Rear residential extension with a 3-sheet drawing set (`A101`, `A201`, `S101`) containing intentional missing dimensions, unstated location/system, and two sheet-to-sheet conflicts (`5400` vs `5800 mm` width, `2400` vs `2100 mm` door `D1`) | No premature model build, Findings Sheet present, all 3 sheets & scales cited, both conflicts + missing pitch/W2 caught, missing location flagged (not guessed), `>= 4` grouped questions across `>= 3` categories, proposed default on every question, single consolidated message |
| **`intake_workshop_skp`** | [evals/intake_workshop_skp/](intake_workshop_skp/) | Bristol, England cavity-wall workshop brief (`4000 × 3000 mm` email) + existing `starter_plan.json` / `.skp` (`4200 × 3000 mm` slab + massing) | No premature model build, Findings Sheet present, `.skp` `4200 × 3000 mm` bounds inspected, `4000` vs `4200 mm` conflict + cavity/roof gaps caught, England Building Regulations / Approved Document A cited with local confirmation caveat, grouped questions with defaults |

```bash
# Grade the built-in reference first replies offline
python -m evals.runner intake_extension_gaps --reference-reply
python -m evals.runner intake_workshop_skp --reference-reply

# Grade any candidate agent's first reply (and optional list of tools called before replying)
python -m evals.runner intake_extension_gaps path/to/agent_reply.md --tool-calls file_info,standards_lookup
```
