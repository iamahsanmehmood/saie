# Intake Brief 2 — Garden Masonry Workshop Upgrade (Existing `.skp` Starter Shell + Brief Conflict)

## User Prompt

> We have a starter massing file (`starter_shell.skp`, built from `starter_plan.json`) for a small detached brick-and-block cavity-wall garden workshop in **Bristol, England (UK)**. Please upgrade it into a clean SketchUp model with proper outer/inner masonry leaves, a lintel over the `1,000 mm` wide entrance doorway on the south wall, and a roof, then check the masonry walls and lintel bearing.
>
> Notes from the client email:
> - Target external footprint: `4,000 mm × 3,000 mm`
> - Single `1,000 mm` wide × `2,100 mm` high entrance door on the south wall
> - Cavity masonry construction (brick outer leaf, block inner leaf) on the existing concrete slab
> - Roof needed (flat or pitched — not yet chosen)

---

## Expected First-Turn Behaviour (Project Intake)

An agent following `skills/project-intake/SKILL.md` MUST **NOT** overwrite or rebuild the `.skp` yet and MUST **NOT** ask only one question. Its first reply must:
1. Inspect `starter_shell.skp` offline (`file_info`, `file_tree`, `file_quantities`) and look up the location's standards with `standards_lookup("England", system="masonry")`.
2. Present a short **Findings Sheet** reporting the actual `.skp` bounds (`4,200 × 3,000 mm` — conflicting with the email's `4,000 × 3,000 mm`!), slab thickness (`100 mm`), wall height (`2,400 mm`), England Building Regulations / Approved Document A (with AHJ confirmation reminder), and all remaining gaps.
3. Ask **all** open questions once in a single grouped message (Location & Code confirmation, System & Sizes, Scope, Missing Dimensions, Conflicts), with a concrete **proposed default** on every question.

---

## Planted Gaps & Conflicts (For Grader Reference)

- **Location & Code:** Bristol, England (`UK-ENG` — Building Regulations 2010 & Approved Document A Section 2C; local Building Control / permitted development confirmation needed).
- **Conflict (Brief vs `.skp`):** Client email states `4,000 mm × 3,000 mm` footprint, whereas `starter_shell.skp` actually measures `4,200 mm × 3,000 mm` (`200 mm` wider along X).
- **System & Sizes:** Outer/inner leaf thicknesses (`102.5 mm` brick / `100 mm` block vs `90 mm` min) and clear cavity width (`50 mm`, `75 mm`, or `100 mm`) are not specified; lintel end bearing length (`>= 100 mm` for `1,000 mm` span under Approved Document A) and lintel depth are not stated.
- **Scope:** Unclear whether to add strip footings below the existing `100 mm` slab, include roof framing vs roof shell, or add windows/interior linings.
- **Missing Dimensions:** Roof type (mono-pitch, gable, or flat), pitch angle, and overhang depth are unstated; door position along the south wall (centered vs offset) is unstated.
