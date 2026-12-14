"""evals/runner.py — Shared grading types and CLI runner for offline brief evaluations.

Usage:
    # Grade any candidate .skp against a brief
    python -m evals.runner lgs_wall_panel path/to/model.skp [--json]
    python -m evals.runner single_room_house path/to/model.skp [--json]

    # Build a brief's explicit reference_plan.json via file_build and grade it
    python -m evals.runner lgs_wall_panel --build-reference out/lgs_ref.skp [--overwrite] [--json]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import sys
from collections.abc import Callable
from typing import Any

EVALS_DIR = pathlib.Path(__file__).resolve().parent
AVAILABLE_BRIEFS: tuple[str, ...] = ("lgs_wall_panel", "single_room_house")
INTAKE_BRIEFS: tuple[str, ...] = ("intake_extension_gaps", "intake_workshop_skp")
ALL_BRIEFS: tuple[str, ...] = AVAILABLE_BRIEFS + INTAKE_BRIEFS


@dataclasses.dataclass(frozen=True)
class CheckResult:
    """Single deterministic check result for an evaluated .skp model."""

    name: str
    passed: bool
    detail: str
    actual: Any = None
    expected: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "actual": self.actual,
            "expected": self.expected,
        }


@dataclasses.dataclass(frozen=True)
class EvalReport:
    """Aggregate pass/fail report for one brief run against one .skp file."""

    brief: str
    skp_path: str
    checks: tuple[CheckResult, ...]

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c.passed for c in self.checks)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.checks if c.passed)

    @property
    def failed_count(self) -> int:
        return sum(1 for c in self.checks if not c.passed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "brief": self.brief,
            "skp_path": self.skp_path,
            "passed": self.passed,
            "checks_total": len(self.checks),
            "checks_passed": self.passed_count,
            "checks_failed": self.failed_count,
            "checks": [c.to_dict() for c in self.checks],
        }


def get_brief_dir(brief: str) -> pathlib.Path:
    if brief not in AVAILABLE_BRIEFS:
        raise ValueError(f"Unknown brief {brief!r}; choose from: {', '.join(AVAILABLE_BRIEFS)}")
    return EVALS_DIR / brief


def get_reference_plan_path(brief: str) -> pathlib.Path:
    return get_brief_dir(brief) / "reference_plan.json"


def _get_checker(brief: str) -> Callable[[str | pathlib.Path], EvalReport]:
    if brief == "lgs_wall_panel":
        from evals.lgs_wall_panel.checks import check_lgs_wall_panel

        return check_lgs_wall_panel
    if brief == "single_room_house":
        from evals.single_room_house.checks import check_single_room_house

        return check_single_room_house
    raise ValueError(f"Unknown brief {brief!r}; choose from: {', '.join(AVAILABLE_BRIEFS)}")


def build_reference_skp(
    brief: str,
    out_path: str | pathlib.Path,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Build *brief*'s static ``reference_plan.json`` into *out_path* using ``file_build``."""
    from su_mcp_bridge.core.file_mode import file_build

    plan_path = get_reference_plan_path(brief)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    return file_build(plan, out_path=str(out_path), overwrite=overwrite)


def run_eval(brief: str, skp_path: str | pathlib.Path) -> EvalReport:
    """Run all offline ``file_*`` grading checks for *brief* against *skp_path*."""
    checker = _get_checker(brief)
    return checker(skp_path)


def _format_human(report: EvalReport) -> str:
    status = "PASS" if report.passed else "FAIL"
    lines = [
        f"Eval:   {report.brief}",
        f"Model:  {report.skp_path}",
        f"Result: {status} ({report.passed_count}/{len(report.checks)} checks passed)",
        "",
    ]
    for chk in report.checks:
        mark = "[PASS]" if chk.passed else "[FAIL]"
        lines.append(f"  {mark} {chk.name}: {chk.detail}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run SAIE offline brief evaluations against a .skp model or intake first reply."
    )
    parser.add_argument("brief", choices=ALL_BRIEFS, help="Brief name to evaluate")
    parser.add_argument(
        "target_path",
        nargs="?",
        help="Path to candidate .skp file (model briefs) or candidate reply .md/.txt (intake briefs)",
    )
    parser.add_argument(
        "--build-reference",
        metavar="OUT_SKP",
        help="Model briefs: build reference_plan.json to OUT_SKP via file_build, then grade it",
    )
    parser.add_argument(
        "--reference-reply",
        action="store_true",
        default=False,
        help="Intake briefs: grade the brief's reference_first_reply.md offline",
    )
    parser.add_argument(
        "--tool-calls",
        default="",
        help="Intake briefs: optional comma-separated list of MCP tool names invoked before the reply",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow --build-reference to overwrite an existing OUT_SKP",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    if args.brief in INTAKE_BRIEFS:
        from evals.intake_checks import get_reference_first_reply_path, run_intake_eval

        reply_path: str | pathlib.Path | None = (
            get_reference_first_reply_path(args.brief) if args.reference_reply else args.target_path
        )
        if not reply_path:
            parser.error("Provide path to candidate reply file or pass --reference-reply")
        called = [t.strip() for t in args.tool_calls.split(",") if t.strip()]
        report = run_intake_eval(args.brief, reply_path, tool_calls=called or None)
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(_format_human(report))
        return 0 if report.passed else 1

    target_skp: str | None = args.target_path
    if args.build_reference:
        build_res = build_reference_skp(args.brief, args.build_reference, overwrite=args.overwrite)
        if "error" in build_res:
            if args.json:
                print(json.dumps(build_res, indent=2))
            else:
                print(f"ERROR: {build_res['error']}", file=sys.stderr)
            return 1
        target_skp = build_res["output_path"]

    if not target_skp:
        parser.error("Provide skp_path or --build-reference OUT_SKP")

    report = run_eval(args.brief, target_skp)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(_format_human(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
