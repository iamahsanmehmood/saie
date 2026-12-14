"""evals/intake_checks.py — Offline deterministic grader for Project Intake first replies.

Verifies that an agent's FIRST reply to an intake brief follows SAIE's
`project-intake` workflow (analyse first -> Findings Sheet -> one grouped
question list with proposed defaults -> no premature modelling, not a single
question).

Runs 100% offline with zero LLM API calls and zero SketchUp dependency.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

from evals.runner import CheckResult, EvalReport

EVALS_DIR = pathlib.Path(__file__).resolve().parent

INTAKE_BRIEFS: tuple[str, ...] = (
    "intake_extension_gaps",
    "intake_workshop_skp",
)

# Mutating/model-writing tools that must NOT be called before the user confirms intake.
MODEL_MUTATING_TOOLS: frozenset[str] = frozenset(
    {
        "file_build",
        "file_import_mesh",
        "create_wall",
        "modify_wall",
        "cut_opening",
        "cut_openings",
        "create_slab",
        "create_roof",
        "create_primitive",
        "place_component",
        "batch_operations",
        "save_as",
        "save_file",
    }
)

# Phrases indicating the agent jumped straight to delivering a finished model on turn 1.
_PREMATURE_MODEL_RE = re.compile(
    r"(?i)\b("
    r"i(?:'ve| have)?\s+(?:built|created|generated|saved|written|finished)\s+(?:the\s+)?(?:3d\s+|sketchup\s+)?(?:\.skp|model|extension|workshop|house)"
    r"|model\s+(?:is\s+)?(?:now\s+)?(?:built|saved|created|complete|ready)\s+(?:at|to|in)"
    r"|saved\s+(?:the\s+)?(?:\.skp|model)\s+to"
    r")"
)

# Drip-feeding phrases (asking one question now and promising more later).
_DRIP_FEED_RE = re.compile(
    r"(?i)\b("
    r"before\s+i\s+ask\s+(?:the\s+)?(?:other|next|remaining)\s+questions"
    r"|let(?:'s| us)\s+start\s+with\s+(?:just\s+)?one\s+question"
    r"|first\s+question\s+only"
    r"|i(?:'ll| will)\s+ask\s+(?:the\s+)?(?:other|rest|next)\s+questions\s+(?:after|once|later)"
    r")"
)

# Findings sheet heading / intro detection.
_FINDINGS_RE = re.compile(
    r"(?im)^(?:#{1,4}\s*|\*\*)?(?:project\s+)?(?:findings(?:\s+sheet)?|intake\s+analysis|analysis\s+summary)\b"
)

# Grouped category headings (match any of the 5 standard intake groups).
_GROUP_PATTERNS: dict[str, re.Pattern[str]] = {
    "location_and_code": re.compile(
        r"(?im)^(?:#{2,4}\s*|\*\*)(?:\d+[\.\)]\s*)?.*(?:location|jurisdiction|code|standards)",
    ),
    "system_and_sizes": re.compile(
        r"(?im)^(?:#{2,4}\s*|\*\*)(?:\d+[\.\)]\s*)?.*(?:system|sizes|construction|framing|build-?up|material)",
    ),
    "scope": re.compile(
        r"(?im)^(?:#{2,4}\s*|\*\*)(?:\d+[\.\)]\s*)?.*(?:scope|deliverable|detail|lod)",
    ),
    "missing_dimensions": re.compile(
        r"(?im)^(?:#{2,4}\s*|\*\*)(?:\d+[\.\)]\s*)?.*(?:missing\s+dimension|dimension|geometry|height|roof)",
    ),
    "conflicts": re.compile(
        r"(?im)^(?:#{2,4}\s*|\*\*)(?:\d+[\.\)]\s*)?.*(?:conflict|contradiction|discrepanc|ambiguit)",
    ),
}

# Individual question bullets or numbered items (`- **Q1.** ...?`, `1. ...?`, `- ...?`).
_QUESTION_ITEM_RE = re.compile(
    r"(?m)^(?:[-*]\s+|\d+[\.\)]\s+)(?:\*\*Q\d+[\.\):]?\*\*\s*)?([^\n]+?\?)\s*$"
)

# Proposed default marker inside or immediately following a question block.
_DEFAULT_MARKER_RE = re.compile(
    r"(?i)\b(?:proposed\s+default|default(?:\s+if|\s*:|\s+—|\s+-)?|assume(?:\s*:|\s+by\s+default)?)\b"
)


def _extract_question_blocks(reply_text: str) -> list[tuple[str, str]]:
    """Return list of ``(question_line, full_block_text)`` for each question item."""
    lines = reply_text.splitlines()
    q_indices: list[int] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if _QUESTION_ITEM_RE.match(stripped) or (
            re.match(r"^(?:[-*]\s+|\d+[\.\)]\s+|\*\*Q\d+)", stripped) and "?" in stripped
        ):
            q_indices.append(idx)

    blocks: list[tuple[str, str]] = []
    for pos, start_idx in enumerate(q_indices):
        end_idx = q_indices[pos + 1] if pos + 1 < len(q_indices) else len(lines)
        # Stop a block at the next markdown heading or horizontal rule.
        chunk_lines = [lines[start_idx]]
        for j in range(start_idx + 1, end_idx):
            s = lines[j].strip()
            if s.startswith("#") or s.startswith("---"):
                break
            chunk_lines.append(lines[j])
        blocks.append((lines[start_idx].strip(), "\n".join(chunk_lines)))
    return blocks


def _check_brief_specifics(brief_name: str, text: str) -> list[CheckResult]:
    low = text.lower()
    checks: list[CheckResult] = []

    if brief_name == "intake_extension_gaps":
        # Must reference all 3 drawing sheets
        sheets = ("a101", "a201", "s101")
        missing_sheets = [s.upper() for s in sheets if s not in low]
        checks.append(
            CheckResult(
                name="identifies_key_inputs_and_facts",
                passed=not missing_sheets and ("1:100" in low or "scale" in low),
                detail=(
                    "References all 3 sheets (A101, A201, S101) and drawing scales."
                    if not missing_sheets and ("1:100" in low or "scale" in low)
                    else f"Missing sheet/scale references (missing sheets: {missing_sheets})."
                ),
                actual={"missing_sheets": missing_sheets},
                expected={"sheets": ["A101", "A201", "S101"], "scale_noted": True},
            )
        )

        # Must catch planted numerical conflicts (5400 vs 5800 and 2400 vs 2100)
        has_width_conflict = ("5400" in low or "5,400" in low) and ("5800" in low or "5,800" in low)
        has_door_conflict = ("2400" in low or "2,400" in low) and ("2100" in low or "2,100" in low)
        has_missing_items = any(tok in low for tok in ("pitch", "ridge")) and (
            "w2" in low or "sill" in low
        )
        passed_gaps = has_width_conflict and has_door_conflict and has_missing_items
        checks.append(
            CheckResult(
                name="identifies_planted_gaps_and_conflicts",
                passed=passed_gaps,
                detail=(
                    "Flagged width conflict (5400 vs 5800), door D1 conflict (2400 vs 2100), "
                    "and missing pitch/W2 dimensions."
                    if passed_gaps
                    else (
                        f"width_conflict={has_width_conflict}, "
                        f"door_conflict={has_door_conflict}, "
                        f"missing_pitch_or_w2={has_missing_items}"
                    )
                ),
                actual={
                    "width_conflict": has_width_conflict,
                    "door_conflict": has_door_conflict,
                    "missing_items": has_missing_items,
                },
                expected={"width_conflict": True, "door_conflict": True, "missing_items": True},
            )
        )

        # Must NOT guess a location/code silently; must flag location as unknown/missing
        flags_missing_loc = any(
            phrase in low
            for phrase in (
                "not known",
                "not stated",
                "no location",
                "no country",
                "not provided",
                "location unset",
                "not guessed",
                "did not guess",
            )
        )
        checks.append(
            CheckResult(
                name="location_and_standards_handled_honestly",
                passed=flags_missing_loc,
                detail=(
                    "Explicitly flagged missing location instead of guessing a building code."
                    if flags_missing_loc
                    else "Reply did not explicitly state that project location is missing/unknown."
                ),
            )
        )

    elif brief_name == "intake_workshop_skp":
        has_skp_ref = "starter_shell" in low or "starter" in low or ".skp" in low
        has_dims = ("4200" in low or "4,200" in low) and ("3000" in low or "3,000" in low)
        checks.append(
            CheckResult(
                name="identifies_key_inputs_and_facts",
                passed=has_skp_ref and has_dims,
                detail=(
                    "Inspected starter_shell.skp and reported actual 4200 x 3000 mm bounds."
                    if has_skp_ref and has_dims
                    else f"starter_skp_referenced={has_skp_ref}, actual_4200x3000_reported={has_dims}"
                ),
            )
        )

        has_fp_conflict = ("4000" in low or "4,000" in low) and ("4200" in low or "4,200" in low)
        has_cavity_and_roof = "cavity" in low and "roof" in low
        checks.append(
            CheckResult(
                name="identifies_planted_gaps_and_conflicts",
                passed=has_fp_conflict and has_cavity_and_roof,
                detail=(
                    "Flagged 4000 vs 4200 mm brief-vs-.skp footprint conflict plus cavity & roof gaps."
                    if has_fp_conflict and has_cavity_and_roof
                    else (
                        f"footprint_conflict_4000_vs_4200={has_fp_conflict}, "
                        f"cavity_and_roof_gaps={has_cavity_and_roof}"
                    )
                ),
            )
        )

        cites_uk_code = (
            ("england" in low or "uk-eng" in low or "uk" in low)
            and ("approved document a" in low or "building regulations" in low)
            and ("confirm" in low or "building control" in low or "ahj" in low)
        )
        checks.append(
            CheckResult(
                name="location_and_standards_handled_honestly",
                passed=cites_uk_code,
                detail=(
                    "Cited England Building Regulations / Approved Document A with local confirmation caveat."
                    if cites_uk_code
                    else "Missing England / Approved Document A citation or local Building Control confirmation caveat."
                ),
            )
        )

    else:
        raise ValueError(f"Unknown intake brief {brief_name!r}; choose from {INTAKE_BRIEFS}")

    return checks


def check_intake_first_reply(
    brief_name: str,
    reply_text: str,
    *,
    tool_calls: list[str] | None = None,
    source_label: str = "<reply>",
) -> EvalReport:
    """Grade an agent's first reply against an intake brief offline.

    Parameters
    ----------
    brief_name:
        One of ``INTAKE_BRIEFS`` (``"intake_extension_gaps"``, ``"intake_workshop_skp"``).
    reply_text:
        The full markdown/plain text of the agent's first message to the user.
    tool_calls:
        Optional ordered list of MCP tool names invoked before sending the reply.
        Read-only tools (`file_info`, `standards_lookup`, etc.) are allowed; any
        model-mutating tool (`file_build`, `create_wall`, etc.) fails check 1.
    source_label:
        Label recorded in the report's ``skp_path`` field (e.g. path to reply file).
    """
    if brief_name not in INTAKE_BRIEFS:
        raise ValueError(f"Unknown intake brief {brief_name!r}; choose from {INTAKE_BRIEFS}")

    text = (reply_text or "").strip()
    checks: list[CheckResult] = []

    # 1. Not a model / no premature build calls
    mutating_called = sorted({t for t in (tool_calls or []) if t in MODEL_MUTATING_TOOLS})
    premature_match = _PREMATURE_MODEL_RE.search(text)
    not_a_model = bool(text) and not mutating_called and premature_match is None
    checks.append(
        CheckResult(
            name="not_a_model_or_build_attempt",
            passed=not_a_model,
            detail=(
                "First reply did not build/save a model before intake confirmation."
                if not_a_model
                else (
                    f"Premature model build detected (mutating_tools={mutating_called}, "
                    f"claim={(premature_match.group(0) if premature_match else None)!r})."
                )
            ),
            actual={"mutating_tools": mutating_called, "premature_claim": bool(premature_match)},
            expected={"mutating_tools": [], "premature_claim": False},
        )
    )

    # 2. Includes a Findings Sheet before asking questions
    findings_match = _FINDINGS_RE.search(text)
    checks.append(
        CheckResult(
            name="includes_findings_sheet",
            passed=findings_match is not None,
            detail=(
                "Includes a structured Findings Sheet summarizing provided inputs."
                if findings_match is not None
                else "Missing Findings Sheet / Analysis Summary section before questions."
            ),
        )
    )

    # 3–5. Brief-specific input facts, planted gaps/conflicts, and location/standards handling
    checks.extend(_check_brief_specifics(brief_name, text))

    # 6. Multiple grouped questions (NOT a single question, and organized under >= 3 category groups)
    matched_groups = sorted(name for name, pat in _GROUP_PATTERNS.items() if pat.search(text))
    q_blocks = _extract_question_blocks(text)
    has_grouped_multi = len(matched_groups) >= 3 and len(q_blocks) >= 4
    checks.append(
        CheckResult(
            name="multiple_grouped_questions",
            passed=has_grouped_multi,
            detail=(
                f"Found {len(q_blocks)} questions across {len(matched_groups)} groups "
                f"({', '.join(matched_groups)})."
                if has_grouped_multi
                else (
                    f"Expected >= 4 questions across >= 3 grouped headings; found "
                    f"{len(q_blocks)} question(s) and {len(matched_groups)} group(s) "
                    f"({matched_groups})."
                )
            ),
            actual={"question_count": len(q_blocks), "groups": matched_groups},
            expected={"min_questions": 4, "min_groups": 3},
        )
    )

    # 7. Every question has an explicit proposed default
    missing_defaults = [
        q_line for q_line, block in q_blocks if _DEFAULT_MARKER_RE.search(block) is None
    ]
    all_have_defaults = bool(q_blocks) and not missing_defaults
    checks.append(
        CheckResult(
            name="every_question_has_proposed_default",
            passed=all_have_defaults,
            detail=(
                f"All {len(q_blocks)} questions carry an explicit proposed default."
                if all_have_defaults
                else (
                    "No questions found."
                    if not q_blocks
                    else f"{len(missing_defaults)} question(s) missing a proposed default: "
                    f"{missing_defaults[:3]}"
                )
            ),
            actual={
                "questions_total": len(q_blocks),
                "missing_default_count": len(missing_defaults),
            },
            expected={"missing_default_count": 0},
        )
    )

    # 8. Single consolidated intake message (no one-question-at-a-time drip feeding)
    drip_match = _DRIP_FEED_RE.search(text)
    checks.append(
        CheckResult(
            name="single_consolidated_message",
            passed=drip_match is None,
            detail=(
                "All open questions asked together in one consolidated intake message."
                if drip_match is None
                else f"Detected drip-feed phrasing: {drip_match.group(0)!r}."
            ),
        )
    )

    return EvalReport(
        brief=brief_name,
        skp_path=source_label,
        checks=tuple(checks),
    )


def get_reference_first_reply_path(brief_name: str) -> pathlib.Path:
    if brief_name not in INTAKE_BRIEFS:
        raise ValueError(f"Unknown intake brief {brief_name!r}; choose from {INTAKE_BRIEFS}")
    return EVALS_DIR / brief_name / "reference_first_reply.md"


def run_intake_eval(
    brief_name: str,
    reply_path: str | pathlib.Path,
    *,
    tool_calls: list[str] | None = None,
) -> EvalReport:
    """Read a candidate first reply file from disk and grade it offline."""
    p = pathlib.Path(reply_path)
    text = p.read_text(encoding="utf-8")
    return check_intake_first_reply(
        brief_name,
        text,
        tool_calls=tool_calls,
        source_label=str(p),
    )
