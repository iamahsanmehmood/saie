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
import math
import os
import pathlib
import socket
import sys
from typing import Any

import openskp

from su_mcp_bridge.core.file_mode import file_compare, file_quantities
from su_mcp_bridge.core.skills import (
    RESOURCE_SCHEME,
    discover_skills,
    get_skills_dir,
    load_skill,
    parse_front_matter,
)
from su_mcp_bridge.mcp_server.server import mcp

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPECTED_SKILLS = (
    "construction-basics",
    "construction-systems",
    "lgs-framing",
    "project-intake",
    "reading-drawings",
    "sketchup-modelling",
    "takeoff-and-quantities",
)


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
    assert len(skills) == len(EXPECTED_SKILLS)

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

            lgs_prompt = await session.get_prompt("lgs-framing")
            assert "Envelope Rule" in lgs_prompt.messages[0].content.text

            takeoff_read = await session.read_resource(f"{RESOURCE_SCHEME}/takeoff-and-quantities")
            takeoff_text = _extract_resource_text(takeoff_read)
            assert "file_quantities" in takeoff_text and "file_compare" in takeoff_text

            cs_prompt = await session.get_prompt("construction-systems")
            cs_text = cs_prompt.messages[0].content.text
            assert "AISI S230-19" in cs_text and "check_stud_spacing" in cs_text

    asyncio.run(_run())


def _add_box_mm(
    target: Any,
    x0: float,
    y0: float,
    z0: float,
    dx: float,
    dy: float,
    dz: float,
    material: int | None = None,
    layer: int | None = None,
) -> None:
    mm = 1.0 / 25.4
    x0_i, y0_i, z0_i = x0 * mm, y0 * mm, z0 * mm
    x1_i, y1_i, z1_i = (x0 + dx) * mm, (y0 + dy) * mm, (z0 + dz) * mm
    for pts in (
        [(x0_i, y0_i, z0_i), (x0_i, y1_i, z0_i), (x1_i, y1_i, z0_i), (x1_i, y0_i, z0_i)],
        [(x0_i, y0_i, z1_i), (x1_i, y0_i, z1_i), (x1_i, y1_i, z1_i), (x0_i, y1_i, z1_i)],
        [(x0_i, y0_i, z0_i), (x1_i, y0_i, z0_i), (x1_i, y0_i, z1_i), (x0_i, y0_i, z1_i)],
        [(x0_i, y1_i, z0_i), (x0_i, y1_i, z1_i), (x1_i, y1_i, z1_i), (x1_i, y1_i, z0_i)],
        [(x0_i, y0_i, z0_i), (x0_i, y0_i, z1_i), (x0_i, y1_i, z1_i), (x0_i, y1_i, z0_i)],
        [(x1_i, y0_i, z0_i), (x1_i, y1_i, z0_i), (x1_i, y1_i, z1_i), (x1_i, y0_i, z1_i)],
    ):
        target.add_face(pts, material=material, layer=layer)


def test_takeoff_and_quantities_worked_example_matches_openskp(tmp_path: pathlib.Path):
    """Build the Pavilion Rev A and Rev B worked example with OpenSKP and verify every quoted figure."""
    mm = 1.0 / 25.4
    rev_a = tmp_path / "pavilion_rev_a.skp"
    rev_b = tmp_path / "pavilion_rev_b.skp"

    # Revision A
    ba = openskp.create_vff()
    m_conc = ba.add_material("Concrete", (160, 160, 160))
    m_steel = ba.add_material("Steel", (90, 105, 120))
    m_roof = ba.add_material("MetalRoof", (110, 125, 135))
    l_slab = ba.add_layer("Slab")
    l_cols = ba.add_layer("Columns")
    l_roof = ba.add_layer("Roof")
    l_help = ba.add_layer("Helpers", hidden=True)

    with ba.add_group("Slab_GF", layer=l_slab, material=m_conc) as g_slab:
        _add_box_mm(g_slab, 0, 0, 0, 4000, 3000, 150)
    with ba.add_component_definition("Post_100x100") as d_post:
        _add_box_mm(d_post, 0, 0, 0, 100, 100, 2400)
    for idx, (px, py) in enumerate([(0, 0), (3900, 0), (0, 2900), (3900, 2900)], start=1):
        ba.add_instance(
            d_post,
            name=f"Post_{idx}",
            translation=(px * mm, py * mm, 150 * mm),
            material=m_steel,
            layer=l_cols,
        )
    with ba.add_group("Roof_Deck", layer=l_roof, material=m_roof) as g_roof:
        g_roof.add_face(
            [
                (0.0, 0.0, 2550 * mm),
                (4000 * mm, 0.0, 2550 * mm),
                (4000 * mm, 3000 * mm, 2550 * mm),
                (0.0, 3000 * mm, 2550 * mm),
            ]
        )
    with ba.add_group("SettingOut_Grid", layer=l_help, hidden=True) as g_help:
        g_help.add_face(
            [(0.0, 0.0, 0.0), (500 * mm, 0.0, 0.0), (500 * mm, 500 * mm, 0.0), (0.0, 500 * mm, 0.0)]
        )
    ba.save(str(rev_a))

    # Revision B
    bb = openskp.create_vff()
    mb_conc = bb.add_material("Concrete", (160, 160, 160))
    mb_steel = bb.add_material("Steel", (90, 105, 120))
    mb_roof = bb.add_material("MetalRoof", (70, 85, 95))
    mb_timber = bb.add_material("Timber", (165, 120, 75))
    lb_slab = bb.add_layer("Slab")
    lb_cols = bb.add_layer("Columns")
    lb_roof = bb.add_layer("Roof")
    lb_beams = bb.add_layer("Beams")

    with bb.add_group("Slab_GF", layer=lb_slab, material=mb_conc) as g_slab_b:
        _add_box_mm(g_slab_b, 0, 0, 0, 5000, 3000, 150)
    with bb.add_component_definition("Post_100x100") as d_post_b:
        _add_box_mm(d_post_b, 0, 0, 0, 100, 100, 2400)
    for idx, (px, py) in enumerate(
        [(0, 0), (2450, 0), (4900, 0), (0, 2900), (2450, 2900), (4900, 2900)], start=1
    ):
        bb.add_instance(
            d_post_b,
            name=f"Post_{idx}",
            translation=(px * mm, py * mm, 150 * mm),
            material=mb_steel,
            layer=lb_cols,
        )
    with bb.add_component_definition("EdgeBeam_100x200") as d_beam:
        _add_box_mm(d_beam, 0, 0, 0, 5000, 100, 200)
    bb.add_instance(
        d_beam,
        name="Beam_South",
        translation=(0.0, 0.0, 2550 * mm),
        material=mb_timber,
        layer=lb_beams,
    )
    bb.add_instance(
        d_beam,
        name="Beam_North",
        translation=(0.0, 2900 * mm, 2550 * mm),
        material=mb_timber,
        layer=lb_beams,
    )
    with bb.add_group("Roof_Deck", layer=lb_roof, material=mb_roof) as g_roof_b:
        g_roof_b.add_face(
            [
                (0.0, 0.0, 2750 * mm),
                (5000 * mm, 0.0, 2750 * mm),
                (5000 * mm, 3000 * mm, 2750 * mm),
                (0.0, 3000 * mm, 2750 * mm),
            ]
        )
    bb.save(str(rev_b))

    # Verify Rev A quantities (all vs visible)
    qa_all = file_quantities(str(rev_a), include_hidden=True)
    qa_vis = file_quantities(str(rev_a), include_hidden=False)
    assert qa_all["totals"]["total_instances"] == 7
    assert qa_all["totals"]["face_count"] == 32
    assert qa_all["totals"]["edge_count"] == 68
    assert math.isclose(qa_all["totals"]["total_face_area_m2"], 42.27, abs_tol=1e-6)
    assert qa_all["totals"]["solid_count"] == 5
    assert math.isclose(qa_all["totals"]["total_solid_volume_m3"], 1.896, abs_tol=1e-6)
    assert math.isclose(qa_all["face_area_by_material"]["Concrete"]["area_m2"], 26.10, abs_tol=1e-6)
    assert math.isclose(qa_all["face_area_by_material"]["Steel"]["area_m2"], 3.92, abs_tol=1e-6)
    assert math.isclose(
        qa_all["face_area_by_material"]["MetalRoof"]["area_m2"], 12.00, abs_tol=1e-6
    )
    assert math.isclose(qa_all["face_area_by_material"]["<default>"]["area_m2"], 0.25, abs_tol=1e-6)
    assert qa_all["instance_counts_by_definition"]["Post_100x100"]["count"] == 4

    assert qa_vis["totals"]["total_instances"] == 6
    assert qa_vis["totals"]["face_count"] == 31
    assert qa_vis["totals"]["edge_count"] == 64
    assert math.isclose(qa_vis["totals"]["total_face_area_m2"], 42.02, abs_tol=1e-6)
    assert qa_vis["hidden_skipped"]["instances"] == 1

    # Verify Rev B quantities & file_compare(Rev A, Rev B)
    qb_all = file_quantities(str(rev_b), include_hidden=True)
    assert qb_all["totals"]["total_instances"] == 10
    assert qb_all["totals"]["solid_count"] == 9
    assert math.isclose(qb_all["totals"]["total_face_area_m2"], 59.36, abs_tol=1e-6)
    assert math.isclose(qb_all["totals"]["total_solid_volume_m3"], 2.594, abs_tol=1e-6)

    diff = file_compare(str(rev_a), str(rev_b))
    assert diff["identical"] is False
    assert diff["definitions"]["added"] == ["EdgeBeam_100x200"]
    assert diff["definitions"]["removed"] == ["SettingOut_Grid"]
    assert diff["instance_counts_by_definition"]["changed"]["Post_100x100"]["delta"] == 2
    assert diff["materials"]["added"] == ["Timber"]
    assert diff["materials"]["changed"][0]["name"] == "MetalRoof"
    assert diff["materials"]["changed"][0]["before"]["rgb"] == [110, 125, 135]
    assert diff["materials"]["changed"][0]["after"]["rgb"] == [70, 85, 95]
    assert diff["tags"]["added"] == ["Beams"]
    assert diff["tags"]["removed"] == ["Helpers"]
    assert math.isclose(diff["face_area_by_material"]["total_delta_m2"], 17.09, abs_tol=1e-6)
    assert diff["bounds_mm"]["delta_size_mm"] == [1000.0, 0.0, 200.0]

    # Confirm the skill document quotes the exact verified numbers
    skill_text = load_skill("takeoff-and-quantities").raw_text
    for expected_token in (
        "file_quantities",
        "file_compare",
        "42.270000",
        "42.020000",
        "59.36",
        "+17.09",
        "1.896000",
        "2.594",
        "+0.698",
        "EdgeBeam_100x200",
        "Post_100x100",
    ):
        assert expected_token in skill_text, f"Worked example missing {expected_token!r}"
