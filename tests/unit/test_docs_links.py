"""Links between the documents lead somewhere."""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).parents[2]


def test_links_to_files_in_the_repository():
    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / "skills").rglob("*.md")]
    broken = []
    for page in pages:
        text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.DOTALL)
        for target in re.findall(r"\]\(([^)\s#]+)[^)]*\)", text):
            if "://" in target or target.startswith("mailto:"):
                continue
            if not (page.parent / target).exists():
                broken.append(f"{page.relative_to(ROOT).as_posix()}: {target}")
    assert broken == []


def test_one_list_of_work_and_one_of_limits():
    limits = (ROOT / "docs/LIMITATIONS.md").read_text(encoding="utf-8")
    assert "~~" not in limits and "fixed" not in limits.lower().replace("what was fixed", "")
    assert "ROADMAP.md" in limits
    assert not (ROOT / "docs/ISSUES.md").exists()
