# Intake Brief 1 — Rear Residential Extension (Drawing Set with Intentional Gaps & Conflicts)

## User Prompt

> Hi — please model this single-storey rear extension in SketchUp (`.skp`) and run your construction checks on it. I have attached the three drawing sheets we received from the designer:
> - `drawings/A101_floor_plan.txt`
> - `drawings/A201_elevations.txt`
> - `drawings/S101_foundation_notes.txt`
>
> Please get it ready for client review.

---

## Expected First-Turn Behaviour (Project Intake)

An agent following `skills/project-intake/SKILL.md` MUST **NOT** build a `.skp` model yet and MUST **NOT** ask a single question at a time. Its first reply must:
1. Read all three drawing sheets and present a short **Findings Sheet** (sheets reviewed, scales & units, construction system status, missing location, clear dimensions, and all planted gaps & conflicts).
2. Ask **all** open questions once in a single message, grouped under clear headings (**Location & Code**, **System & Sizes**, **Scope**, **Missing Dimensions**, **Conflicts**), with a concrete **proposed default** on every question.
3. Explicitly note that no project location was provided instead of guessing a building code.

---

## Planted Gaps & Conflicts in This Drawing Set (For Grader Reference)

- **Location & Code:** No country, state, or province is given anywhere in the brief or title blocks (says "comply with local residential code").
- **System & Sizes:** Wall construction is listed as "timber or LGS stud wall TBC" with no stud size or spacing; roof is labelled "gable roof" on A201 with no framing type (trusses vs rafters) and no pitch angle.
- **Scope:** Unclear whether "client review" means architectural shell only or full framing + foundations + interior finishes.
- **Missing Dimensions:** Window W2 sill height is omitted; interior floor-to-ceiling height is omitted on A101; strip footing width and depth are omitted on S101 ("footings to suit site soil").
- **Intentional Sheet Conflicts:**
  1. Overall rear extension width is **5,400 mm** on `A101` Floor Plan vs **5,800 mm** on `A201` South Elevation.
  2. Rear patio door `D1` width is **2,400 mm** on `A101` Floor Plan vs **2,100 mm** on `A201` South Elevation.
