---
name: project-intake
description: Mandatory workflow before modelling, auditing, or estimating any project — analyse every provided input first (brief, drawings, .skp files, photos) into a Findings Sheet, ask all open questions once in a single grouped message with proposed defaults, then execute end-to-end without stopping for small decisions.
---

# Project Intake — Analyse First, Ask Once, Then Work

Before creating or modifying any model geometry, follow this three-step intake loop on every project. Never jump straight into building from an incomplete or contradictory brief, and never drip-feed questions one at a time.

---

## Step 1 — Analyse Everything First (Before Any Modelling)

Read **every** input the user gave you using SAIE's read-only tools before writing a single geometry call:
- **Brief & emails/notes:** Extract stated dimensions, construction system, deliverables, location, and constraints.
- **Drawings & schedules:** Read every sheet carefully (plan, elevation, section, detail, framing layout, door/window schedule). Note printed scales, unit system, and title-block dates/revisions. Cross-check overall dimensions against chains and sheet-to-sheet matches (see `reading-drawings`).
- **Existing `.skp` files:** Inspect them offline with `file_info`, `file_tree`, `file_inspect`, `file_quantities`, and `file_view` (or `scene_summary` / `deep_scan` / `view_snapshot` if live) to record actual modelled bounds, visual layout, counts, tags, and discrepancies against the brief.
- **Photos / reference images:** Note visible system cues (e.g., cavity brick, timber stud, LGS track, gable vs hip roof, slab edge) without inventing unseen dimensions.
- **Project location & standards:** If the user named a country, state, or province, call `standards_lookup(location, system)` to identify the governing model building code, residential/structural standards, free-to-read access, and AHJ local-amendment caveat. If no location was given, record **Location: Not Known** — never guess a jurisdiction.

Write a short, structured **Findings Sheet** containing:
1. **Inputs Reviewed:** Every file, drawing sheet, `.skp` model, and photo inspected, with a one-line summary of what each shows.
2. **Scales & Units:** Stated drawing scales and units (and whether scale was verified or unstated).
3. **Construction System:** Confirmed system (LGS, timber, concrete, masonry, hybrid) or *Not Known / TBC*.
4. **Location & Governing Standards:** Location and `standards_lookup` summary (with AHJ confirmation reminder), or *Not Known*.
5. **Clear Dimensions & Quantities:** Footprint, heights, openings, member counts, or areas that are unambiguously stated and consistent.
6. **Gaps & Conflicts:** Every missing dimension, unstated specification, or contradiction between sheets/brief/model — quoted verbatim with sheet names.

---

## Step 2 — Ask ALL Questions Once, Grouped, With Proposed Defaults

Immediately after the Findings Sheet — in the **same single message** — ask **every** open question grouped under clear headings:

1. **Location & Code** — Project country / state / province, code edition, and local amendments to confirm.
2. **System & Sizes** — Wall, floor, roof, slab, or footing construction system, thicknesses, member sections, and spacings.
3. **Scope & Deliverables** — What to include or omit (massing vs framed solids, foundations, roof structure, interior partitions, tags/materials, takeoff vs `.skp` output path).
4. **Missing Dimensions** — Any unprinted height, sill/head level, wall thickness, overhang, footing depth, or opening size.
5. **Conflicts & Ambiguities** — Every discrepancy between plan, elevation, section, schedule, brief, or existing `.skp` file.

**Hard rules for the question list:**
- **One message only:** Put every question in one consolidated message. Never ask a single question now and save others for later turns.
- **Proposed default on every question:** Every question MUST carry a concrete **Proposed default** (for example: *"Default: use 5,400 mm from Sheet A101 Floor Plan"*) so the user can simply reply *"proceed with defaults"* or override only the items they want changed.
- **No premature modelling:** Do NOT call `file_build`, `create_wall`, `create_slab`, `create_roof`, or other model-mutating tools before receiving the user's answers (unless the user explicitly instructed you to skip questions and proceed with stated defaults, or the brief is 100% complete with zero gaps and zero conflicts).
- **Never size structure or invent numbers:** Proposed defaults for structural sizes must be clearly labelled as **unengineered modelling placeholders** pending the user's or engineer's confirmation, never as structural design.

---

## Step 3 — Work Without Stopping for Small Things

Once the user confirms defaults or answers your grouped questions:
- **Execute end-to-end** without pausing for minor, non-blocking decisions (tag naming conventions, helper geometry order, camera presets, export subfolder names, minor styling).
- **Verify as you build** using SAIE's offline `file_*` / `check_*` tools (passing `location` when known) and visually inspect the finished `.skp` with `file_view` (e.g. `iso_se`, `front`, and `top` with `cut_z_mm`), or live `verify_model` / `view_snapshot` tools.
- **Ask again ONLY when something new and blocking appears** (for example, a newly discovered geometric impossibility, a damaged/unreadable file, or a newly introduced contradiction that cannot be resolved from the confirmed answers). When you must pause, state clearly **why it blocks continuing** and propose a concrete default fix.

---

## Companion Reference

See `skills/project-intake/reference-findings-and-questions.md` (`saie://skills/project-intake/reference-findings-and-questions.md`) for the Findings Sheet template, grouped question checklist, anti-patterns to avoid, and worked intake examples.
