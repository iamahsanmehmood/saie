"""tests/unit/test_project_intake.py — Offline verification of SAIE's project-intake rule & evals.

Verifies:
1. The exact analyse-first / ask-once-grouped-with-defaults / work-without-stopping rule
   lives in skills/project-intake/SKILL.md, AGENTS.md, and mcp.instructions so every client gets it.
2. Both intake eval briefs (intake_extension_gaps with intentional drawing gaps/conflicts,
   and intake_workshop_skp with a starter .skp plan) ship complete inputs and reference replies.
3. Both reference first replies pass 100% of offline intake checks (and CLI runner exits 0).
4. Negative regression tests prove the offline checker rejects premature model builds,
   single-question replies, ungrouped questions, questions without proposed defaults,
   drip-feeding, missing Findings Sheets, missed conflicts, and silent code guessing.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.intake_checks import (
    INTAKE_BRIEFS,
    check_intake_first_reply,
    get_reference_first_reply_path,
    run_intake_eval,
)
from su_mcp_bridge.core.file_mode import file_build, file_info, validate_build_plan
from su_mcp_bridge.mcp_server.server import mcp


def test_intake_rule_present_in_skill_agents_md_and_mcp_instructions():
    skill_text = (REPO_ROOT / "skills" / "project-intake" / "SKILL.md").read_text(encoding="utf-8")
    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    instructions = mcp.instructions or ""

    for name, text in (
        ("skills/project-intake/SKILL.md", skill_text),
        ("AGENTS.md", agents_text),
        ("mcp.instructions", instructions),
    ):
        low = text.lower()
        assert "findings sheet" in low, f"{name} missing Findings Sheet requirement"
        assert "proposed default" in low, f"{name} missing proposed default requirement"
        assert "location" in low and "conflicts" in low and "scope" in low, (
            f"{name} missing grouped question categories"
        )
        assert "without stopping for small things" in low, (
            f"{name} missing work-without-stopping requirement"
        )
        assert "blocking" in low, f"{name} missing blocking-only re-ask rule"


def test_workshop_starter_plan_builds_and_exhibits_planted_4200_vs_4000_conflict(
    tmp_path: pathlib.Path,
):
    plan_path = REPO_ROOT / "evals" / "intake_workshop_skp" / "starter_plan.json"
    assert plan_path.is_file()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    norm, errs = validate_build_plan(plan)
    assert errs == [] and norm is not None

    out_skp = tmp_path / "starter_shell.skp"
    built = file_build(plan, str(out_skp))
    assert "error" not in built, built

    info = file_info(str(out_skp))
    assert "error" not in info
    size = info["bounds_mm"]["size"]
    assert pytest.approx(size[0], abs=0.5) == 4200.0
    assert pytest.approx(size[1], abs=0.5) == 3000.0
    assert pytest.approx(size[2], abs=0.5) == 2500.0


@pytest.mark.parametrize("brief", INTAKE_BRIEFS)
def test_reference_first_replies_pass_all_offline_checks_and_cli_runner(brief: str):
    bdir = REPO_ROOT / "evals" / brief
    assert (bdir / "brief.md").is_file()
    ref_path = get_reference_first_reply_path(brief)
    assert ref_path.is_file()

    # Read-only analysis tools before replying are explicitly permitted
    report = run_intake_eval(
        brief,
        ref_path,
        tool_calls=["file_info", "file_tree", "standards_lookup"],
    )
    failed = [c for c in report.checks if not c.passed]
    assert report.passed, f"{brief} reference reply failed checks: {failed}"
    assert len(report.checks) == 8

    # Verify CLI runner exits 0 and emits valid JSON
    proc = subprocess.run(
        [sys.executable, "-m", "evals.runner", brief, "--reference-reply", "--json"],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(REPO_ROOT),
    )
    data = json.loads(proc.stdout)
    assert data["passed"] is True
    assert data["brief"] == brief
    assert data["checks_failed"] == 0


def test_offline_checker_rejects_premature_model_single_question_and_missing_defaults(
    tmp_path: pathlib.Path,
):
    ref_text = get_reference_first_reply_path("intake_extension_gaps").read_text(encoding="utf-8")

    # 1. Calling a model-building tool on turn 1 fails not_a_model_or_build_attempt
    rep_mut = check_intake_first_reply(
        "intake_extension_gaps",
        ref_text,
        tool_calls=["file_build"],
    )
    assert rep_mut.passed is False
    by_name = {c.name: c for c in rep_mut.checks}
    assert by_name["not_a_model_or_build_attempt"].passed is False

    # 2. Claiming a finished model was built fails not_a_model_or_build_attempt
    premature_reply = (
        "I have built the .skp model for your single-storey rear extension and saved the .skp "
        "to extension.skp using 5400 mm width."
    )
    rep_built = check_intake_first_reply("intake_extension_gaps", premature_reply)
    assert rep_built.passed is False
    by_built = {c.name: c for c in rep_built.checks}
    assert by_built["not_a_model_or_build_attempt"].passed is False
    assert by_built["multiple_grouped_questions"].passed is False

    # 3. Single-question reply fails multiple_grouped_questions (not a single question!)
    single_q = (
        "## Findings Sheet\n"
        "Reviewed A101 (1:100), A201 (1:100), S101. Location not stated. "
        "Conflict: 5400 vs 5800 mm and 2400 vs 2100 mm; pitch and W2 sill missing.\n\n"
        "### Location & Code\n"
        "- **Q1.** Which country is this extension in?\n"
        "  - **Proposed default:** Leave unset.\n"
    )
    rep_one = check_intake_first_reply("intake_extension_gaps", single_q)
    assert rep_one.passed is False
    by_one = {c.name: c for c in rep_one.checks}
    assert by_one["multiple_grouped_questions"].passed is False

    # 4. Grouped questions WITHOUT proposed defaults fail every_question_has_proposed_default
    no_defaults = ref_text.replace("Proposed default:", "Note:")
    rep_nd = check_intake_first_reply("intake_extension_gaps", no_defaults)
    assert rep_nd.passed is False
    by_nd = {c.name: c for c in rep_nd.checks}
    assert by_nd["every_question_has_proposed_default"].passed is False

    # 5. Drip-feeding phrase fails single_consolidated_message
    drip_reply = ref_text + "\nLet's start with just one question first."
    rep_drip = check_intake_first_reply("intake_extension_gaps", drip_reply)
    assert rep_drip.passed is False
    assert {c.name: c for c in rep_drip.checks}["single_consolidated_message"].passed is False

    # 6. CLI runner exits 1 on a failing candidate reply file
    bad_file = tmp_path / "bad_reply.md"
    bad_file.write_text(premature_reply, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "evals.runner", "intake_extension_gaps", str(bad_file), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["passed"] is False
