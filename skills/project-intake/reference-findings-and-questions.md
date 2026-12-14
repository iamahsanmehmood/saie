# Project Intake — Findings Sheet Template, Checklist & Worked Example

Companion reference for `skills/project-intake/SKILL.md` (`saie://skills/project-intake`).

---

## 1. Findings Sheet Template

Include this concise Findings Sheet at the top of your **first reply** before listing your grouped questions:

```markdown
## Findings Sheet

- **Inputs Reviewed:**
  - `brief.md` — <one-line summary>
  - `A101 Floor Plan` — <what it shows>
  - `A201 Elevations` — <what it shows>
  - `existing.skp` (`file_info`) — <actual bounds, instance count, tags>
- **Scales & Units:** <e.g. mm; A101 @ 1:100, A201 @ 1:100; S101 NTS>
- **Construction System:** <e.g. Concrete slab + masonry cavity walls + timber gable roof, OR Not Known>
- **Location & Governing Standards:** <e.g. England (UK-ENG) — Building Regulations 2010 & Approved Document A via `standards_lookup`; confirm local Building Control amendments. OR Not Known (no location provided; did not guess).>
- **Clear Dimensions & Quantities:**
  - <list unambiguous printed dimensions, counts, openings>
- **Gaps & Conflicts Found:**
  - **Gap:** <missing dimension or spec + where it is missing>
  - **Conflict:** <Sheet A says X vs Sheet B says Y>
```

---

## 2. Grouped Questions Template (Every Question Has a Default)

Follow the Findings Sheet immediately in the **same message**:

```markdown
## Questions Before Modelling (Reply "proceed" to accept all defaults, or override any item)

### 1. Location & Code
- **Q1.** What country and state/province is the project in (so I can look up the governing code via `standards_lookup` and apply local `check_*` rules)?
  - **Proposed default:** Leave location unset (`location=None`) and report checks with source-jurisdiction labels only.

### 2. System & Sizes
- **Q2.** Which wall construction system and nominal thickness should be modelled?
  - **Proposed default:** <concrete placeholder thickness/system clearly marked as modelling placeholder, not structural design>.

### 3. Scope & Deliverables
- **Q3.** Should the model include foundations and roof framing, or the architectural shell only?
  - **Proposed default:** Architectural shell (slab, exterior walls with punched openings, roof envelope) saved to `<path>`.

### 4. Missing Dimensions
- **Q4.** What is the sill height of Window W2 (omitted on A101 and A201)?
  - **Proposed default:** 900 mm above finished floor level (matching Window W1).

### 5. Conflicts
- **Q5.** Sheet A101 shows overall width 5,400 mm while Sheet A201 shows 5,800 mm — which governs?
  - **Proposed default:** Use 5,400 mm from the Floor Plan (A101) as governing plan dimension.
```

---

## 3. Anti-Patterns to Avoid

| Anti-Pattern | Why It Fails | What to Do Instead |
|---|---|---|
| **Modelling before intake** | Builds the wrong width, wrong system, or wrong code assumptions and wastes rework. | Inspect all files first; send Findings Sheet + grouped questions before any `file_build` / `create_*` call. |
| **Asking one question at a time** | Forces 5–8 back-and-forth turns before work even starts. | Ask **all** open questions once, grouped into the 5 categories. |
| **Asking open questions with no default** | Forces the user to type long answers for routine choices. | Pair every question with a clear **Proposed default** the user can accept in one word. |
| **Silently guessing a location or missing size** | Applies the wrong country's code or hides an unprinted dimension as fact. | Record *Not Known* in the Findings Sheet and ask with an explicit default. |
| **Hiding sheet conflicts** | Silently picking A101 over A201 leaves an undetected drawing error. | Quote both values and sheet numbers under **Conflicts** and propose which governs. |
| **Stopping mid-build for small details** | Interrupts delivery over trivial tag names, colours, or view presets. | Once intake is confirmed, work end-to-end; stop only for a genuinely new blocking issue and state why. |

---

## 4. When to Pause After Starting Work

Only stop mid-execution if a **new, blocking** problem surfaces that was not visible during intake:
- A referenced file turns out to be corrupted or unreadable.
- Confirmed dimensions are geometrically impossible (e.g., an opening wider than the wall panel containing it).
- A newly supplied revision introduces a direct contradiction.

When pausing, report: (1) what is already completed, (2) the exact new blocker and why it stops progress, and (3) a proposed default resolution so the user can unblock you in one reply.
