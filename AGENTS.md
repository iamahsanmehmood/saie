# AGENTS.md — SAIE Agent Guide

SAIE (SketchUp Automation & Intelligence Engine) gives AI agents both **offline `.skp` file mode** (`file_*` tools via OpenSKP, no SketchUp required) and **live SketchUp 2025 control** over MCP and CLI.

Before calling modeling, inspection, or drawing-analysis tools, read the relevant domain skill(s) below. Every skill lives under `skills/<name>/SKILL.md` in this repository and is also exposed by the MCP server (`saie-mcp`) as both an **MCP prompt** and an **MCP resource**.

---

## Domain Skills — When to Read Which

| Skill | Read When | File Path | MCP Prompt | MCP Resource URI |
|---|---|---|---|---|
| **`sketchup-modelling`** | Before inspecting, auditing, or modifying any `.skp` file or calling SketchUp MCP tools. Covers SketchUp's geometry/container model, tool effects, common model faults, choosing between offline `file_*` tools and live bridge tools, and SAIE's verified step-by-step build loop. | [skills/sketchup-modelling/SKILL.md](skills/sketchup-modelling/SKILL.md) ([reference](skills/sketchup-modelling/reference-tools-and-pitfalls.md)) | `sketchup-modelling` | `saie://skills/sketchup-modelling` |
| **`reading-drawings`** | Before interpreting, measuring, auditing, or modelling from any architectural or structural drawing set (plans, elevations, sections, details, schedules, framing layouts). Teaches how a drawing set fits together, scale verification, closure checks, and strict reporting of contradictions and unknowns. | [skills/reading-drawings/SKILL.md](skills/reading-drawings/SKILL.md) ([reference](skills/reading-drawings/reference-symbols-and-checklists.md)) | `reading-drawings` | `saie://skills/reading-drawings` |
| **`construction-basics`** | Before reasoning about building assembly order, load paths, load-bearing vs non-load-bearing walls, opening framing (headers, jambs, sills, cripples), floors, roofs (rafters, trusses, pitch, eaves), typical residential dimensions, or light gauge steel (LGS) framing terminology. | [skills/construction-basics/SKILL.md](skills/construction-basics/SKILL.md) ([reference](skills/construction-basics/reference-residential-and-lgs.md)) | `construction-basics` | `saie://skills/construction-basics` |

Companion reference sheets are also exposed directly as MCP resources:
- `saie://skills/sketchup-modelling/reference-tools-and-pitfalls.md`
- `saie://skills/reading-drawings/reference-symbols-and-checklists.md`
- `saie://skills/construction-basics/reference-residential-and-lgs.md`

---

## Working Rules for Agents Using SAIE

1. **Read the matching skill first.** If a task involves drawings *and* modelling a building in SketchUp, read `reading-drawings`, `construction-basics`, and `sketchup-modelling` before starting.
2. **Choose offline file mode vs live mode intentionally:**
   - Use **`file_*`** (`file_info`, `file_tree`, `file_inspect`, `file_quantities`, `file_export`, `file_provenance`, `file_compare`, `file_scrub`) when SketchUp is not running, when examining or comparing `.skp` files on disk, when scrubbing provenance metadata into a clean copy, or when you need whole-model counts/takeoffs/exports across every entity (including geometry without SAIE `ai_id` tags).
   - Use **live bridge tools** (`create_wall`, `cut_opening`, `create_slab`, `create_roof`, `view_snapshot`, `deep_scan`, `verify_saved`, etc.) when editing, viewing, or verifying the active SketchUp 2025 session.
3. **Never invent measurements or hide contradictions.** Quote printed dimensions or verified-scale measurements; report missing information as *Not Known* with the reason; flag conflicts between sheets or between model and drawing instead of silently guessing.
4. **Verify after every live build step.** Run `verify_model` / `deep_scan` (and `verify_saved` at major milestones to cross-check the saved `.skp` bytes via OpenSKP) and take a visual check (`view_snapshot` or `capture_view`) rather than assuming geometry succeeded.
5. **Respect safety defaults.** Raw Ruby execution (`execute_ruby`) is disabled by default; do not ask to enable it unless declarative tools genuinely cannot perform the task.
