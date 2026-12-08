"""tests/unit/test_skills.py — Verify SAIE domain skills, AGENTS.md, and MCP wiring.

Checks that:
1. Every skill under ``skills/<name>/SKILL.md`` has valid YAML front matter
   (``name`` matching the directory and a non-empty ``description``).
2. Every skill is exposed by the MCP server as BOTH an MCP prompt and an MCP
   resource (plus companion reference files as MCP resources).
3. ``AGENTS.md`` at the repo root lists every skill by name, file path, prompt
   name, and resource URI.
4. The MCP server's ``instructions`` point clients at the skills and ``AGENTS.md``.
5. Real stdio MCP clients can list and read every skill prompt and resource
   without a running SketchUp bridge.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import socket
import sys

from su_mcp_bridge.core.skills import (
    RESOURCE_SCHEME,
    discover_skills,
    get_skills_dir,
    load_skill,
    parse_front_matter,
)
from su_mcp_bridge.mcp_server.server import mcp

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPECTED_SKILLS = ("construction-basics", "reading-drawings", "sketchup-modelling")


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _extract_resource_text(read_result) -> str:
    """Handle both mcp 2.x list[ReadResourceContents] and mcp 1.x return shapes."""
    if isinstance(read_result, str):
        return read_result
    if isinstance(read_result, (list, tuple)) and read_result:
        first = read_result[0]
        if hasattr(first, "content"):
            return str(first.content)
        if hasattr(first, "text"):
            return str(first.text)
        return str(first)
    if hasattr(read_result, "contents") and read_result.contents:
        first = read_result.contents[0]
        if hasattr(first, "text"):
            return str(first.text)
        if hasattr(first, "content"):
            return str(first.content)
    raise AssertionError(f"Unexpected read_resource return shape: {read_result!r}")


def test_skills_directory_and_front_matter():
    skills_dir = get_skills_dir()
    assert skills_dir == REPO_ROOT / "skills"

    skills = discover_skills()
    names = tuple(s.name for s in skills)
    assert names == EXPECTED_SKILLS

    for skill in skills:
        assert skill.path.parent.name == skill.name
        assert skill.description
        assert len(skill.body) > 500
        assert len(skill.references) >= 1, f"{skill.name} should have a companion reference file"
        meta, _body = parse_front_matter(skill.raw_text)
        assert meta["name"] == skill.name
        assert meta["description"] == skill.description
        assert load_skill(skill.name).path == skill.path


def test_every_skill_registered_as_mcp_prompt_and_resource():
    skills = discover_skills()
    assert len(skills) >= 3

    prompts = asyncio.run(mcp.list_prompts())
    prompt_names = {p.name for p in prompts}

    resources = asyncio.run(mcp.list_resources())
    resource_uris = {str(r.uri) for r in resources}

    for skill in skills:
        # Prompt registered and readable
        assert skill.name in prompt_names, f"Skill {skill.name!r} missing as MCP prompt"
        prompt_res = asyncio.run(mcp.get_prompt(skill.name))
        assert len(prompt_res.messages) >= 1
        assert prompt_res.messages[0].content.text == skill.raw_text

        # Primary skill resource registered and readable
        expected_uri = f"{RESOURCE_SCHEME}/{skill.name}"
        assert expected_uri in resource_uris, f"Skill {skill.name!r} missing as MCP resource"
        res_text = _extract_resource_text(asyncio.run(mcp.read_resource(expected_uri)))
        assert res_text == skill.raw_text

        # Companion reference resources registered and readable
        for ref in skill.references:
            assert ref.resource_uri in resource_uris, (
                f"Companion reference {ref.resource_uri!r} missing as MCP resource"
            )
            ref_text = _extract_resource_text(asyncio.run(mcp.read_resource(ref.resource_uri)))
            assert ref_text == ref.raw_text


def test_agents_md_lists_every_skill():
    agents_md = REPO_ROOT / "AGENTS.md"
    assert agents_md.is_file(), "AGENTS.md must exist at the repo root"
    text = agents_md.read_text(encoding="utf-8")

    for skill in discover_skills():
        assert skill.name in text, f"AGENTS.md missing skill name {skill.name!r}"
        assert f"skills/{skill.name}/SKILL.md" in text, (
            f"AGENTS.md missing path skills/{skill.name}/SKILL.md"
        )
        assert skill.resource_uri in text, f"AGENTS.md missing resource URI {skill.resource_uri!r}"
        for ref in skill.references:
            assert ref.resource_uri in text, (
                f"AGENTS.md missing reference resource URI {ref.resource_uri!r}"
            )


def test_mcp_instructions_point_to_skills_and_agents_md():
    instructions = mcp.instructions or ""
    assert "AGENTS.md" in instructions
    for skill in discover_skills():
        assert skill.name in instructions, f"mcp.instructions missing skill {skill.name!r}"
        assert skill.resource_uri in instructions, (
            f"mcp.instructions missing resource URI {skill.resource_uri!r}"
        )


def test_mcp_server_stdio_exposes_skill_prompts_and_resources_offline():
    """Spawn the real MCP server over stdio with no SketchUp bridge and read skills."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env,
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            init = await session.initialize()
            assert init.instructions and "reading-drawings" in init.instructions

            prompts_resp = await session.list_prompts()
            prompt_names = {p.name for p in prompts_resp.prompts}
            for name in EXPECTED_SKILLS:
                assert name in prompt_names

            prompt_result = await session.get_prompt("reading-drawings")
            assert len(prompt_result.messages) == 1
            assert "Worked Example" in prompt_result.messages[0].content.text

            resources_resp = await session.list_resources()
            res_uris = {str(r.uri) for r in resources_resp.resources}
            for name in EXPECTED_SKILLS:
                assert f"{RESOURCE_SCHEME}/{name}" in res_uris

            read_resp = await session.read_resource(f"{RESOURCE_SCHEME}/construction-basics")
            assert "Light Gauge Steel" in _extract_resource_text(read_resp)

    asyncio.run(_run())
