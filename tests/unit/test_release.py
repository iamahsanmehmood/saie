"""What a release needs, checked long before the day it is made."""

import re
from pathlib import Path

import pytest

from su_mcp_bridge import __version__

ROOT = Path(__file__).resolve().parents[2]


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "pattern"),
    [
        ("pyproject.toml", r'(?m)^version = "([^"]+)"'),
        (".mcp.json", r'"version": "([^"]+)"'),
        ("ruby_plugin/su_mcp_bridge.rb", r"ex\.version\s*=\s*'([^']+)'"),
        ("ruby_plugin/su_mcp_bridge/main.rb", r"PLUGIN_VERSION\s*=\s*'([^']+)'"),
    ],
)
def test_every_file_has_the_same_version(name, pattern):
    assert re.findall(pattern, _text(name)) == [__version__]


def test_the_release_can_call_the_checks():
    assert "uses: ./.github/workflows/ci.yml" in _text(".github/workflows/release.yml")
    assert re.search(r"(?m)^  workflow_call:", _text(".github/workflows/ci.yml"))


def test_nothing_is_published_without_a_version_tag():
    release = _text(".github/workflows/release.yml")
    for job in ("publish-pypi", "github-release"):
        body = re.split(r"(?m)^  (?=[\w-]+:\n)", release.split(f"\n  {job}:\n")[1])[0]
        condition = re.search(r"(?m)^    if: (.*)$", body)
        assert condition, f"{job} has no condition"
        assert "startsWith(github.ref, 'refs/tags/v')" in condition[1]


def test_there_are_short_release_notes():
    notes = _text(f"docs/releases/{__version__}.md")
    assert 200 < len(notes) < 3000
    assert f"saie-plugin-v{__version__}.rbz" in notes


def test_the_readme_has_full_addresses_on_pypi():
    """PyPI shows README.md alone: a relative picture or link leads nowhere there."""
    settings = _text("pyproject.toml").split("fancy-pypi-readme.substitutions")[1:]
    assert len(settings) == 2
    readme = _text("README.md")
    for part in settings:
        pattern, new = (
            re.search(rf"(?m)^{k} = '(.*)'$", part)[1] for k in ("pattern", "replacement")
        )
        readme = re.sub(pattern, new, readme)
    targets = re.findall(r'\]\(([^)\s]+)|(?:src|href)="([^"]+)"', readme)
    relative = [
        t for pair in targets for t in pair if t and not re.match(r"https?://|#|mailto:", t)
    ]
    assert relative == []
    here = re.findall(r"saie/(?:main|blob/main)/([^)\s\"#]+)", readme)
    assert here
    assert [name for name in here if not (ROOT / name).exists()] == []
