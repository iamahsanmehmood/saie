"""tests/unit/test_mcp_docs_sync.py — Guard against MCP tool count and name drift.

Verifies that the actual tools registered on the FastMCP / MCPServer instance
match the counts and tool names documented in README.md, .mcp.json,
smithery.yaml, and docs/MCP_TOOLS.md.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from su_mcp_bridge.mcp_server.server import mcp

REPO_ROOT = Path(__file__).resolve().parents[2]


def _registered_tool_names() -> list[str]:
    before, mcp.tool_list = mcp.tool_list, "all"
    try:
        return [t.name for t in asyncio.run(mcp.list_tools())]
    finally:
        mcp.tool_list = before


def _extract_readme_mcp_tools_section(readme_text: str) -> str:
    match = re.search(
        r"^## MCP Tools \((\d+)\)\s*$(.*?)(?=^---|\Z)",
        readme_text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, "Could not find '## MCP Tools (<N>)' section in README.md"
    return match.group(2)


def test_registered_tools_have_unique_names():
    names = _registered_tool_names()
    assert len(names) > 0
    assert len(names) == len(set(names)), "Duplicate MCP tool names registered"


def test_readme_tool_count_matches_registered():
    registered = _registered_tool_names()
    expected = len(registered)
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    heading = re.search(r"^## MCP Tools \((\d+)\)\s*$", readme, flags=re.MULTILINE)
    assert heading is not None, "README.md missing '## MCP Tools (<N>)' heading"
    assert int(heading.group(1)) == expected

    bullet = re.search(r"registers \*\*(\d+)\*\* MCP tools", readme)
    assert bullet is not None, "README.md missing 'registers **<N>** MCP tools' summary"
    assert int(bullet.group(1)) == expected

    intro = re.search(r"The MCP server registers \*\*(\d+)\*\* tools:", readme)
    assert intro is not None, "README.md missing tool section count line"
    assert int(intro.group(1)) == expected


def test_readme_tool_names_match_registered():
    registered = set(_registered_tool_names())
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    section = _extract_readme_mcp_tools_section(readme)

    # Tool names appear on lines immediately following bold category headings,
    # before the blockquote note about execute_ruby.
    listed: list[str] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(">") or stripped.startswith("**"):
            continue
        if stripped.startswith("The MCP server") or stripped.startswith("Full tool reference"):
            continue
        listed.extend(re.findall(r"`([a-z0-9_]+)`", stripped))

    assert len(listed) == len(set(listed)), "Duplicate tool names listed in README.md"
    listed_set = set(listed)
    missing_from_readme = sorted(registered - listed_set)
    extra_in_readme = sorted(listed_set - registered)
    assert not missing_from_readme, (
        f"Registered tools missing from README.md: {missing_from_readme}"
    )
    assert not extra_in_readme, f"Tools listed in README.md but not registered: {extra_in_readme}"


def test_mcp_json_tool_count_matches_registered():
    expected = len(_registered_tool_names())
    manifest = json.loads((REPO_ROOT / ".mcp.json").read_text(encoding="utf-8"))
    desc = manifest.get("description", "")
    match = re.search(r"\b(\d+)\s+MCP tools\b", desc)
    assert match is not None, ".mcp.json description must state '<N> MCP tools'"
    assert int(match.group(1)) == expected


def test_smithery_yaml_tool_count_matches_registered():
    expected = len(_registered_tool_names())
    text = (REPO_ROOT / "smithery.yaml").read_text(encoding="utf-8")
    match = re.search(r"\b(\d+)\s+MCP tools\b", text)
    assert match is not None, "smithery.yaml description must state '<N> MCP tools'"
    assert int(match.group(1)) == expected


def test_docs_mcp_tools_matches_registered():
    registered = set(_registered_tool_names())
    text = (REPO_ROOT / "docs" / "MCP_TOOLS.md").read_text(encoding="utf-8")

    count_match = re.search(r"all \*\*(\d+)\*\* MCP tools", text)
    assert count_match is not None, "docs/MCP_TOOLS.md missing 'all **<N>** MCP tools'"
    assert int(count_match.group(1)) == len(registered)

    documented = re.findall(r"^### `([a-z0-9_]+)\(", text, flags=re.MULTILINE)
    assert len(documented) == len(set(documented)), "Duplicate tool headings in docs/MCP_TOOLS.md"
    doc_set = set(documented)
    assert sorted(registered - doc_set) == [], (
        f"Missing from docs/MCP_TOOLS.md: {sorted(registered - doc_set)}"
    )
    assert sorted(doc_set - registered) == [], (
        f"Extra in docs/MCP_TOOLS.md: {sorted(doc_set - registered)}"
    )


def test_tool_counts_in_the_other_documents():
    """Also where a sentence only mentions the number."""
    names = _registered_tool_names()
    for path in ("CONTRIBUTING.md", "docs/ARCHITECTURE.md", "docs/CAPABILITIES.md"):
        text = (REPO_ROOT / path).read_text(encoding="utf-8")
        found = re.findall(r"\b(\d+) (?:registered |MCP )?tools\b", text)
        assert found, f"{path} gives no number of tools"
        assert {int(n) for n in found} == {len(names)}, path

    on_files = ("file_", "drawing_", "library_", "asset_", "standards_", "check_", "frame_")
    text = (REPO_ROOT / "smithery.yaml").read_text(encoding="utf-8")
    offline = re.search(r"including (\d+) offline", text)
    assert offline is not None
    assert int(offline.group(1)) == sum(n.startswith(on_files) for n in names)

    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = re.search(r"An AI now sees (\d+) tools instead of (\d+).*", changelog)
    assert entry is not None
    listed = len(asyncio.run(mcp.list_tools()))
    assert [int(n) for n in entry.groups()] == [listed, len(names)]
    assert f"lists all {len(names)}." in entry.group(0)


def test_agents_md_names_every_tool_for_files():
    """An agent that reads only AGENTS.md has to learn about all of them."""
    text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    on_files = ("file_", "drawing_", "library_", "asset_", "standards_", "check_", "frame_")
    missing = [n for n in _registered_tool_names() if n.startswith(on_files) and n not in text]
    assert missing == []


def test_check_after_building_means_the_strongest_checks():
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    rule = agents[agents.index("5. **Check after building") : agents.index("6. **Respect")]
    for part in ("`file_check`", "without `ignore_tags`", "`file_walk`", "`drawing_compare`"):
        assert part in rule
    assert "Pictures that you have looked at" in rule
    for part in ("file_check", "without ignore_tags", "file_walk"):
        assert part in (mcp.instructions or "")
