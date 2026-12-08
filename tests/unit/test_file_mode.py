"""tests/unit/test_file_mode.py — Offline OpenSKP file mode & saved-model verification tests.

Covers all eight `file_*` tools (`file_info`, `file_tree`, `file_inspect`,
`file_quantities`, `file_export`, `file_provenance`, `file_compare`,
`file_scrub`), the offline comparison engine (`compare_saved_file`) and mocked
live-bridge `verify_saved` MCP tool, the `saie file` CLI subcommands, error
handling (missing, non-.skp, directory, empty, and truncated files),
project-folder export routing across all seven formats, and full MCP stdio
server execution with nothing listening on the SketchUp WebSocket port.

All `.skp` models are constructed programmatically inside the tests using
`openskp.create_vff()` and `openskp.create()` with generic made-up names.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import pathlib
import socket
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import ezdxf
import openskp
import pytest

from su_mcp_bridge.core import project as project_mod
from su_mcp_bridge.core.file_mode import (
    INCHES2_TO_M2,
    INCHES3_TO_M3,
    INCHES_TO_M,
    INCHES_TO_MM,
    SUPPORTED_EXPORT_FORMATS,
    compare_saved_file,
    file_compare,
    file_export,
    file_info,
    file_inspect,
    file_provenance,
    file_quantities,
    file_scrub,
    file_tree,
)
from su_mcp_bridge.mcp_server import server as mcp_server_mod

# ---------------------------------------------------------------------------
# Programmatic .skp model builders (no binary fixtures checked into git)
# ---------------------------------------------------------------------------


def _add_box(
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
    x1, y1, z1 = x0 + dx, y0 + dy, z0 + dz
    faces = [
        [(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)],
        [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)],
        [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)],
        [(x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0)],
        [(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0)],
        [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)],
    ]
    for pts in faces:
        target.add_face(pts, material=material, layer=layer)


def _add_l_prism(
    target: Any,
    height: float,
    material: int | None = None,
    layer: int | None = None,
) -> None:
    """Closed non-convex L-shaped prism: 20x20 minus 10x10 corner -> base area 300 in2."""
    poly = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
    target.add_face([(x, y, 0.0) for x, y in reversed(poly)], material=material, layer=layer)
    target.add_face([(x, y, height) for x, y in poly], material=material, layer=layer)
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        target.add_face(
            [(x0, y0, 0.0), (x1, y1, 0.0), (x1, y1, height), (x0, y0, height)],
            material=material,
            layer=layer,
        )


def _build_vff_building(path: pathlib.Path) -> pathlib.Path:
    """VFF 2025 test building with hole, scaled/rotated components, nested group, hidden helper."""
    b = openskp.create_vff()
    b.set_model_attributes(
        {"building_code": "A100", "stories": 2},
        attribute_dict_name="project_meta",
    )
    m_brick = b.add_material("Brick", (180, 75, 60))
    m_timber = b.add_material("Timber", (160, 115, 70))
    m_conc = b.add_material("Concrete", (140, 140, 140))
    l_walls = b.add_layer("Walls")
    l_posts = b.add_layer("Posts")
    l_hidden = b.add_layer("HiddenHelpers", hidden=True)
    b.add_scene("PlanView", eye=(100, 100, 300), target=(100, 100, 0))
    b.add_scene("IsoView", eye=(250, -250, 200), target=(50, 50, 40))

    # Root floor slab with a 30x30 hole -> 120*80 - 30*30 = 8700 in2
    b.add_face(
        [(0, 0, 0), (120, 0, 0), (120, 80, 0), (0, 80, 0)],
        holes=[[(40, 20, 0), (40, 50, 0), (70, 50, 0), (70, 20, 0)]],
        material=m_conc,
        attributes={"role": "floor_slab"},
        attribute_dict_name="bim",
    )

    with b.add_component_definition(
        "ColumnPost",
        attributes={"section": "100x100"},
        attribute_dict_name="spec",
    ) as d_post:
        _add_box(d_post, 0, 0, 0, 4, 4, 96)

    b.add_instance(
        d_post,
        name="Post_North",
        translation=(10, 10, 0),
        material=m_timber,
        layer=l_posts,
        attributes={"mark": "C1"},
        attribute_dict_name="bim",
    )
    # Non-uniform 1.5x scale along X -> 6 x 4 x 96 in
    b.add_instance(
        d_post,
        name="Post_South",
        translation=(100, 10, 0),
        matrix3x3=(1.5, 0, 0, 0, 1.0, 0, 0, 0, 1.0),
        material=m_timber,
        layer=l_posts,
        attributes={"mark": "C2"},
        attribute_dict_name="bim",
    )

    with b.add_group("WallAssembly", translation=(0, 100, 0), layer=l_walls) as g_asm:
        with g_asm.add_group(
            "BrickPanel", translation=(0, 0, 0), material=m_brick, layer=l_walls
        ) as g_wall:
            _add_box(g_wall, 0, 0, 0, 60, 8, 96)
        g_asm.add_instance(
            d_post,
            name="EmbeddedPost",
            translation=(60, 2, 0),
            matrix3x3=(0, -1, 0, 1, 0, 0, 0, 0, 1),
            material=m_timber,
            layer=l_posts,
        )

    # Hidden non-solid helper group (single open face -> not a closed solid)
    with b.add_group("TempMarker", translation=(200, 0, 0), layer=l_hidden, hidden=True) as g_tmp:
        g_tmp.add_face([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)])

    b.save(str(path))
    return path


def _build_classic_shed(path: pathlib.Path) -> pathlib.Path:
    """Classic SketchUp 2017 MFC test shed with components, group, and root face."""
    b = openskp.create()
    m_siding = b.add_material("Siding", (190, 175, 140))
    m_metal = b.add_material("MetalRoof", (95, 110, 125))
    l_struct = b.add_layer("Structure")
    l_roof = b.add_layer("Roofing")
    b.add_scene("FrontView", eye=(24, -120, 40), target=(24, 18, 30))

    with b.add_component_definition("Rafter") as d_raf:
        _add_box(d_raf, 0, 0, 0, 2, 6, 60)
    with b.add_group("BaseBlock", translation=(0, 0, 0), layer=l_struct) as g_base:
        _add_box(g_base, 0, 0, 0, 48, 36, 12, material=m_siding)

    b.add_instance(d_raf, name="Rafter_1", translation=(0, 0, 48), material=m_siding, layer=l_roof)
    b.add_instance(d_raf, name="Rafter_2", translation=(24, 0, 48), material=m_siding, layer=l_roof)
    b.add_face(
        [(0, 0, 60), (48, 0, 60), (48, 36, 60), (0, 36, 60)],
        material=m_metal,
        attributes={"role": "roof_sheet"},
        attribute_dict_name="bim",
    )
    b.save(str(path))
    return path


def _build_geolocated_l_block(path: pathlib.Path) -> pathlib.Path:
    """VFF 2025 non-convex L-shaped closed solid with GeoReference dictionary."""
    b = openskp.create_vff()
    b.set_model_attributes(
        {
            "UsesGeoReferencing": True,
            "Latitude": 33.6844,
            "Longitude": 73.0479,
            "GeoReferenceNorthAngle": 0.0,
        },
        attribute_dict_name="GeoReference",
    )
    m_stone = b.add_material("Stone", (150, 145, 135))
    l_core = b.add_layer("Core")
    with b.add_group("LBlock", translation=(10, 20, 0), layer=l_core) as g_l:
        _add_l_prism(g_l, height=30.0, material=m_stone)
    b.save(str(path))
    return path


@pytest.fixture()
def vff_building(tmp_path: pathlib.Path) -> pathlib.Path:
    return _build_vff_building(tmp_path / "building.skp")


@pytest.fixture()
def classic_shed(tmp_path: pathlib.Path) -> pathlib.Path:
    return _build_classic_shed(tmp_path / "shed_v17.skp")


@pytest.fixture()
def geo_l_block(tmp_path: pathlib.Path) -> pathlib.Path:
    return _build_geolocated_l_block(tmp_path / "l_block_geo.skp")


@pytest.fixture()
def isolated_project(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    """Create an active SAIE project inside tmp_path without touching user home."""
    active_file = tmp_path / ".active_project"
    monkeypatch.setattr(project_mod, "_ACTIVE_FILE", str(active_file))
    monkeypatch.setattr(project_mod, "_active_project", None)
    ctx = project_mod.create_project("TestJob", base_dir=str(tmp_path / "projects"))
    yield ctx
    monkeypatch.setattr(project_mod, "_active_project", None)


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ---------------------------------------------------------------------------
# 1. file_info
# ---------------------------------------------------------------------------


def test_file_info_vff_building(vff_building: pathlib.Path):
    res = file_info(str(vff_building))
    assert "error" not in res
    assert res["format"] == "vff"
    assert res["sketchup_version"] == "25.0.571"
    assert res["units"] == "Inches"
    assert res["internal_units"] == "inches"

    c = res["counts"]
    assert c["definitions"] == 4
    assert c["component_definitions"] == 1
    assert c["group_definitions"] == 3
    assert c["component_instances"] == 3
    assert c["groups"] == 3
    assert c["instances"] == 6
    assert c["faces"] == 26
    assert c["edges"] == 60
    assert c["materials"] == 3
    assert c["tags"] == 4
    assert c["scenes"] == 2

    # Bounding box: X=[0, 210 in]=5334mm, Y=[0, 108 in]=2743.2mm, Z=[0, 96 in]=2438.4mm
    assert res["bounds_mm"]["min"] == [0.0, 0.0, 0.0]
    assert res["bounds_mm"]["max"] == [5334.0, 2743.2, 2438.4]
    assert res["bounds_mm"]["size"] == [5334.0, 2743.2, 2438.4]
    assert set(res["tags"]) == {"Layer0", "Walls", "Posts", "HiddenHelpers"}
    assert set(res["materials"]) == {"Brick", "Timber", "Concrete"}
    assert res["scenes"] == ["PlanView", "IsoView"]
    assert res["attribute_dictionaries"]["project_meta"] == {
        "building_code": "A100",
        "stories": 2,
    }


def test_file_info_classic_shed(classic_shed: pathlib.Path):
    res = file_info(str(classic_shed))
    assert "error" not in res
    assert res["format"] == "classic"
    assert res["sketchup_version"] == "17.0.1"
    c = res["counts"]
    assert c["component_definitions"] == 1
    assert c["group_definitions"] == 1
    assert c["component_instances"] == 2
    assert c["groups"] == 1
    assert c["faces"] == 19
    assert c["edges"] == 40
    assert c["materials"] == 2
    assert c["tags"] == 3
    assert c["scenes"] == 1
    assert res["bounds_mm"]["min"] == [0.0, 0.0, 0.0]
    assert res["bounds_mm"]["max"] == [
        round(48.0 * INCHES_TO_MM, 4),
        round(36.0 * INCHES_TO_MM, 4),
        round(108.0 * INCHES_TO_MM, 4),
    ]


# ---------------------------------------------------------------------------
# 2. file_tree (hierarchy, paging, filters, transforms)
# ---------------------------------------------------------------------------


def test_file_tree_hierarchy_and_paging(vff_building: pathlib.Path):
    full = file_tree(str(vff_building), include_attrs=True)
    assert "error" not in full
    assert full["page"] == {
        "offset": 0,
        "limit": None,
        "returned": 6,
        "total": 6,
        "has_more": False,
    }
    paths = [n["path"] for n in full["nodes"]]
    assert paths == [
        "Post_North",
        "Post_South",
        "WallAssembly",
        "WallAssembly / EmbeddedPost",
        "WallAssembly / BrickPanel",
        "TempMarker",
    ]
    by_path = {n["path"]: n for n in full["nodes"]}
    assert by_path["WallAssembly"]["depth"] == 0
    assert by_path["WallAssembly"]["counts"]["children"] == 2
    assert by_path["WallAssembly / BrickPanel"]["depth"] == 1
    assert by_path["WallAssembly / EmbeddedPost"]["depth"] == 1
    assert by_path["WallAssembly / EmbeddedPost"]["transform"]["position_mm"] == [
        round(60.0 * INCHES_TO_MM, 4),
        round(102.0 * INCHES_TO_MM, 4),
        0.0,
    ]
    assert by_path["Post_North"]["is_solid"] is True
    assert by_path["TempMarker"]["is_solid"] is False
    assert by_path["TempMarker"]["hidden"] is True
    assert by_path["Post_North"]["attrs"]["instance"]["bim"]["mark"] == "C1"
    assert by_path["Post_North"]["attrs"]["definition"]["spec"]["section"] == "100x100"

    # Paging (2 per page)
    p1 = file_tree(str(vff_building), limit=2, offset=0)
    p2 = file_tree(str(vff_building), limit=2, offset=2)
    p3 = file_tree(str(vff_building), limit=2, offset=4)
    assert p1["page"] == {"offset": 0, "limit": 2, "returned": 2, "total": 6, "has_more": True}
    assert p2["page"] == {"offset": 2, "limit": 2, "returned": 2, "total": 6, "has_more": True}
    assert p3["page"] == {"offset": 4, "limit": 2, "returned": 2, "total": 6, "has_more": False}
    combined = [n["path"] for n in p1["nodes"] + p2["nodes"] + p3["nodes"]]
    assert combined == paths

    # Filters: type_filter and max_depth
    groups_only = file_tree(str(vff_building), type_filter="group")
    assert all(n["kind"] == "group" for n in groups_only["nodes"])
    assert len(groups_only["nodes"]) == 3

    comps_only = file_tree(str(vff_building), type_filter="component")
    assert all(n["kind"] == "component" for n in comps_only["nodes"])
    assert len(comps_only["nodes"]) == 3

    top_only = file_tree(str(vff_building), max_depth=0)
    assert [n["path"] for n in top_only["nodes"]] == [
        "Post_North",
        "Post_South",
        "WallAssembly",
        "TempMarker",
    ]

    assert "error" in file_tree(str(vff_building), type_filter="invalid")
    assert "error" in file_tree(str(vff_building), offset=-1)
    assert "error" in file_tree(str(vff_building), limit=-1)


# ---------------------------------------------------------------------------
# 3. file_inspect (definition, scaled instance, nested path, root with hole)
# ---------------------------------------------------------------------------


def test_file_inspect_definition_instance_and_root(
    vff_building: pathlib.Path,
    classic_shed: pathlib.Path,
):
    # Definition (local space): 4x4x96 in -> area=1568 in2, edge_len=416 in, vol=1536 in3
    defn = file_inspect(str(vff_building), "ColumnPost", kind="definition")
    assert "error" not in defn
    assert defn["match_type"] == "definition"
    assert defn["coordinate_space"] == "local"
    assert defn["is_solid"] is True
    assert defn["counts"]["faces"] == 6
    assert defn["counts"]["edges"] == 12
    assert math.isclose(defn["totals"]["face_area_in2"], 1568.0, rel_tol=1e-5)
    assert math.isclose(defn["totals"]["edge_length_in"], 416.0, rel_tol=1e-5)
    assert math.isclose(defn["volume_in3"], 1536.0, rel_tol=1e-5)
    assert defn["attribute_dictionaries"]["spec"] == {"section": "100x100"}

    # Scaled placed instance (world space): 6x4x96 in -> area=1968 in2, edge_len=424 in, vol=2304 in3
    inst = file_inspect(str(vff_building), "Post_South", kind="instance")
    assert "error" not in inst
    assert inst["match_type"] == "instance"
    assert inst["coordinate_space"] == "world"
    assert inst["tag"] == "Posts"
    assert inst["material"] == "Timber"
    assert math.isclose(inst["totals"]["face_area_in2"], 1968.0, rel_tol=1e-5)
    assert math.isclose(inst["totals"]["edge_length_in"], 424.0, rel_tol=1e-5)
    assert math.isclose(inst["volume_in3"], 2304.0, rel_tol=1e-5)
    assert inst["attribute_dictionaries"]["instance"]["bim"] == {"mark": "C2"}
    assert inst["attribute_dictionaries"]["definition"]["spec"] == {"section": "100x100"}
    assert [m["name"] for m in inst["materials"]] == ["Timber"]

    # Nested group by hierarchy path
    nested = file_inspect(str(vff_building), "WallAssembly / BrickPanel")
    assert "error" not in nested
    assert nested["match_type"] == "instance"
    assert nested["kind"] == "group"
    assert math.isclose(nested["volume_in3"], 60.0 * 8.0 * 96.0, rel_tol=1e-5)

    # Root loose geometry with hole (120*80 - 30*30 = 8700 in2)
    root = file_inspect(str(vff_building), "root")
    assert "error" not in root
    assert root["match_type"] == "root"
    assert root["counts"]["faces"] == 1
    assert root["faces"][0]["hole_count"] == 1
    assert math.isclose(root["faces"][0]["area_in2"], 8700.0, rel_tol=1e-5)
    assert root["faces"][0]["front_material"] == "Concrete"

    # Face-level attribute dictionary on classic v17 model
    classic_root = file_inspect(str(classic_shed), "root")
    assert "error" not in classic_root
    assert classic_root["faces"][0]["attribute_dictionaries"]["bim"] == {"role": "roof_sheet"}

    # Unknown target
    missing = file_inspect(str(vff_building), "DoesNotExist")
    assert "error" in missing
    assert "ColumnPost" in missing["available_definitions"]


# ---------------------------------------------------------------------------
# 4. file_quantities (materials, tags, edges, instances, solids, hidden filter)
# ---------------------------------------------------------------------------


def test_file_quantities_vff_and_hidden_filter(vff_building: pathlib.Path):
    q_all = file_quantities(str(vff_building), include_hidden=True)
    assert "error" not in q_all

    # Expected exact areas in square inches:
    # Concrete (root slab w/ hole): 8700
    # Timber (Post_North 1568 + Post_South 1968 + EmbeddedPost 1568): 5104
    # Brick (BrickPanel 60x8x96): 2*(480 + 5760 + 768) = 14016
    # <default> (TempMarker 10x10): 100
    assert math.isclose(
        q_all["face_area_by_material"]["Concrete"]["area_in2"], 8700.0, rel_tol=1e-5
    )
    assert math.isclose(q_all["face_area_by_material"]["Timber"]["area_in2"], 5104.0, rel_tol=1e-5)
    assert math.isclose(q_all["face_area_by_material"]["Brick"]["area_in2"], 14016.0, rel_tol=1e-5)
    assert math.isclose(
        q_all["face_area_by_material"]["<default>"]["area_in2"], 100.0, rel_tol=1e-5
    )
    assert math.isclose(
        q_all["totals"]["total_face_area_m2"], 27920.0 * INCHES2_TO_M2, rel_tol=1e-5
    )

    # Edge lengths by tag (in):
    # Layer0 (slab outer 400 + hole 120): 520
    # Posts (416 + 424 + 416): 1256
    # Walls (BrickPanel 4*(60+8+96)): 656
    # HiddenHelpers (TempMarker 40): 40
    assert math.isclose(q_all["edge_length_by_tag"]["Layer0"]["length_in"], 520.0, rel_tol=1e-5)
    assert math.isclose(q_all["edge_length_by_tag"]["Posts"]["length_in"], 1256.0, rel_tol=1e-5)
    assert math.isclose(q_all["edge_length_by_tag"]["Walls"]["length_in"], 656.0, rel_tol=1e-5)
    assert math.isclose(
        q_all["edge_length_by_tag"]["HiddenHelpers"]["length_in"], 40.0, rel_tol=1e-5
    )
    assert math.isclose(q_all["totals"]["total_edge_length_m"], 2472.0 * INCHES_TO_M, rel_tol=1e-5)

    # Instance counts by definition
    assert q_all["instance_counts_by_definition"]["ColumnPost"]["count"] == 3
    assert q_all["instance_counts_by_definition"]["BrickPanel"]["count"] == 1
    assert q_all["instance_counts_by_definition"]["WallAssembly"]["count"] == 1
    assert q_all["instance_counts_by_definition"]["TempMarker"]["count"] == 1

    # Solids: 4 closed solids (Post_North 1536, Post_South 2304, EmbeddedPost 1536, BrickPanel 46080)
    # Total = 51456 in3; TempMarker (open face) and WallAssembly (container group) are excluded.
    assert q_all["totals"]["solid_count"] == 4
    assert math.isclose(q_all["totals"]["total_solid_volume_in3"], 51456.0, rel_tol=1e-5)
    assert math.isclose(
        q_all["totals"]["total_solid_volume_m3"], 51456.0 * INCHES3_TO_M3, rel_tol=1e-5
    )

    # Excluding hidden removes TempMarker
    q_vis = file_quantities(str(vff_building), include_hidden=False)
    assert "HiddenHelpers" not in q_vis["face_area_by_tag"]
    assert "<default>" not in q_vis["face_area_by_material"]
    assert q_vis["hidden_skipped"]["instances"] == 1
    assert math.isclose(q_vis["totals"]["total_face_area_in2"], 27820.0, rel_tol=1e-5)


def test_file_quantities_non_convex_solid(geo_l_block: pathlib.Path):
    # L-shaped prism: base area 300 in2, perimeter 80 in, height 30 in
    # Total area = 2*300 + 80*30 = 3000 in2; volume = 300 * 30 = 9000 in3
    qty = file_quantities(str(geo_l_block))
    assert "error" not in qty
    assert qty["totals"]["solid_count"] == 1
    assert math.isclose(qty["totals"]["total_face_area_in2"], 3000.0, rel_tol=1e-5)
    assert math.isclose(qty["totals"]["total_solid_volume_in3"], 9000.0, rel_tol=1e-5)


# ---------------------------------------------------------------------------
# 5. file_export (all 9 OpenSKP 1.8.0 formats with structural read-back)
# ---------------------------------------------------------------------------


def _parse_glb_chunks(glb_bytes: bytes) -> tuple[dict[str, Any], bytes]:
    """Parse a binary glTF 2.0 (.glb) container into (json_dict, bin_bytes)."""
    assert len(glb_bytes) >= 12
    magic, version, total_len = struct.unpack_from("<4sII", glb_bytes, 0)
    assert magic == b"glTF"
    assert version == 2
    assert total_len == len(glb_bytes)

    offset = 12
    json_chunk: dict[str, Any] | None = None
    bin_chunk = b""
    while offset < total_len:
        chunk_len, chunk_type = struct.unpack_from("<II", glb_bytes, offset)
        offset += 8
        payload = glb_bytes[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == 0x4E4F534A:  # JSON
            json_chunk = json.loads(payload.decode("utf-8").rstrip(" \x00"))
        elif chunk_type == 0x004E4942:  # BIN
            bin_chunk = payload
    assert json_chunk is not None, "GLB missing JSON chunk"
    return json_chunk, bin_chunk


def test_file_export_all_nine_formats_with_readback(
    vff_building: pathlib.Path,
    geo_l_block: pathlib.Path,
    isolated_project: project_mod.ProjectContext,
    tmp_path: pathlib.Path,
):
    exports_root = (isolated_project.root / "exports").resolve()
    assert SUPPORTED_EXPORT_FORMATS == (
        "glb",
        "obj",
        "stl",
        "ply",
        "ifc",
        "dae",
        "kmz",
        "json",
        "dxf",
    )

    # 1. GLB (standard + instanced) — parse glTF 2.0 JSON & BIN chunks
    r_glb = file_export(str(vff_building), format="glb")
    assert "error" not in r_glb
    glb_path = pathlib.Path(r_glb["output_path"])
    assert glb_path.parent == exports_root
    gltf_json, gltf_bin = _parse_glb_chunks(glb_path.read_bytes())
    assert gltf_json["asset"]["version"] == "2.0"
    assert len(gltf_json["meshes"]) > 0
    assert len(gltf_json["nodes"]) > 0
    assert len(gltf_json["accessors"]) > 0
    assert len(gltf_bin) >= gltf_json["buffers"][0]["byteLength"]

    r_iglb = file_export(
        str(vff_building),
        format="glb",
        out_path="building_instanced.glb",
        instanced=True,
        units="mm",
    )
    assert "error" not in r_iglb
    assert pathlib.Path(r_iglb["output_path"]).parent == exports_root
    igltf_json, _igltf_bin = _parse_glb_chunks(pathlib.Path(r_iglb["output_path"]).read_bytes())
    assert igltf_json["asset"]["version"] == "2.0"
    assert len(igltf_json["meshes"]) > 0

    # 2. STL (binary & ASCII) — unpack every binary triangle & cross-check ASCII triangle count
    # 4 closed boxes (4 * 12 = 48) + single-sided root slab w/ hole (8) = 56 triangles
    r_stl_bin = file_export(str(vff_building), format="stl", binary_stl=True)
    assert "error" not in r_stl_bin
    stl_bytes = pathlib.Path(r_stl_bin["output_path"]).read_bytes()
    stl_tri_count = struct.unpack("<I", stl_bytes[80:84])[0]
    assert stl_tri_count == 56
    assert len(stl_bytes) == 84 + 50 * stl_tri_count
    for t_idx in range(stl_tri_count):
        floats = struct.unpack_from("<12f", stl_bytes, 84 + 50 * t_idx)
        assert all(math.isfinite(x) for x in floats)

    r_stl_asc = file_export(
        str(vff_building), format="stl", out_path="building_ascii.stl", binary_stl=False
    )
    assert "error" not in r_stl_asc
    stl_asc_lines = pathlib.Path(r_stl_asc["output_path"]).read_text(encoding="utf-8").splitlines()
    assert stl_asc_lines[0].startswith("solid ")
    assert stl_asc_lines[-1].startswith("endsolid")
    asc_facets = sum(1 for ln in stl_asc_lines if ln.strip().startswith("facet normal "))
    assert asc_facets == stl_tri_count

    # 3. OBJ + companion MTL — verify vertex count, face count (64: 48 box + 16 2-sided slab), and MTL
    scene_tri_count = 64
    r_obj = file_export(str(vff_building), format="obj")
    assert "error" not in r_obj
    obj_lines = pathlib.Path(r_obj["output_path"]).read_text(encoding="utf-8").splitlines()
    obj_verts = [ln for ln in obj_lines if ln.startswith("v ")]
    obj_faces = [ln for ln in obj_lines if ln.startswith("f ")]
    obj_usemtls = {ln.split(None, 1)[1].strip() for ln in obj_lines if ln.startswith("usemtl ")}
    assert len(obj_verts) > 0
    assert len(obj_faces) == scene_tri_count
    mtl_files = [p for p in r_obj["sidecar_files"] if p.endswith(".mtl")]
    assert len(mtl_files) == 1
    mtl_lines = pathlib.Path(mtl_files[0]).read_text(encoding="utf-8").splitlines()
    mtl_names = {ln.split(None, 1)[1].strip() for ln in mtl_lines if ln.startswith("newmtl ")}
    assert obj_usemtls.issubset(mtl_names)

    # 4. PLY (ASCII & binary) — parse headers & verify vertex/face body counts
    ply_ascii_path = tmp_path / "out_ascii.ply"
    r_ply_a = file_export(
        str(vff_building), format="ply", out_path=str(ply_ascii_path), binary_ply=False
    )
    assert "error" not in r_ply_a
    ply_lines = ply_ascii_path.read_text(encoding="utf-8").splitlines()
    assert ply_lines[0] == "ply"
    assert "format ascii 1.0" in ply_lines
    end_hdr = ply_lines.index("end_header")
    v_count = next(
        int(ln.split()[2]) for ln in ply_lines[:end_hdr] if ln.startswith("element vertex ")
    )
    f_count = next(
        int(ln.split()[2]) for ln in ply_lines[:end_hdr] if ln.startswith("element face ")
    )
    assert v_count > 0
    assert f_count == scene_tri_count
    assert len(ply_lines) - (end_hdr + 1) == v_count + f_count

    ply_bin_path = tmp_path / "out_bin.ply"
    r_ply_b = file_export(
        str(vff_building), format="ply", out_path=str(ply_bin_path), binary_ply=True
    )
    assert "error" not in r_ply_b
    ply_raw = ply_bin_path.read_bytes()
    hdr_end = ply_raw.index(b"end_header\n") + len(b"end_header\n")
    ply_bin_hdr = ply_raw[:hdr_end].decode("ascii")
    assert "format binary_little_endian 1.0" in ply_bin_hdr
    assert f"element vertex {v_count}" in ply_bin_hdr
    assert f"element face {f_count}" in ply_bin_hdr
    assert len(ply_raw) > hdr_end

    # 5. IFC4 — parse STEP envelope & verify key IFC4 entities
    r_ifc = file_export(str(vff_building), format="ifc")
    assert "error" not in r_ifc
    ifc_text = pathlib.Path(r_ifc["output_path"]).read_text(encoding="utf-8")
    assert ifc_text.lstrip().startswith("ISO-10303-21;")
    assert "FILE_SCHEMA(('IFC4'))" in ifc_text
    assert "IFCPROJECT(" in ifc_text
    assert "IFCBUILDING(" in ifc_text
    assert ("IFCTRIANGULATEDFACESET(" in ifc_text) or ("IFCFACETEDBREP(" in ifc_text)
    assert ifc_text.rstrip().endswith("END-ISO-10303-21;")

    # 6. COLLADA DAE — parse XML tree and verify geometries & visual scene nodes
    r_dae = file_export(str(vff_building), format="dae")
    assert "error" not in r_dae
    dae_root = ET.fromstring(pathlib.Path(r_dae["output_path"]).read_text(encoding="utf-8"))
    assert dae_root.tag.endswith("COLLADA")
    geoms = [el for el in dae_root.iter() if el.tag.endswith("geometry")]
    tris_els = [el for el in dae_root.iter() if el.tag.endswith("triangles")]
    nodes = [el for el in dae_root.iter() if el.tag.endswith("node")]
    assert len(geoms) > 0
    assert sum(int(el.attrib.get("count", "0")) for el in tris_els) == scene_tri_count
    assert len(nodes) > 0

    # 7. KMZ (explicit lat/lon + model's GeoReference) — parse KML and embedded DAE as XML
    r_kmz_err = file_export(str(vff_building), format="kmz")
    assert "error" in r_kmz_err
    r_kmz = file_export(str(vff_building), format="kmz", latitude=48.8584, longitude=2.2945)
    assert "error" not in r_kmz
    with zipfile.ZipFile(r_kmz["output_path"], "r") as zf:
        names = set(zf.namelist())
        assert "doc.kml" in names and "models/model.dae" in names
        kml_root = ET.fromstring(zf.read("doc.kml").decode("utf-8"))
        lat_vals = [
            float(el.text) for el in kml_root.iter() if el.tag.endswith("latitude") and el.text
        ]
        lon_vals = [
            float(el.text) for el in kml_root.iter() if el.tag.endswith("longitude") and el.text
        ]
        assert any(math.isclose(v, 48.8584, abs_tol=1e-4) for v in lat_vals)
        assert any(math.isclose(v, 2.2945, abs_tol=1e-4) for v in lon_vals)
        kmz_dae_root = ET.fromstring(zf.read("models/model.dae").decode("utf-8"))
        assert kmz_dae_root.tag.endswith("COLLADA")

    r_kmz_geo = file_export(str(geo_l_block), format="kmz")
    assert "error" not in r_kmz_geo
    with zipfile.ZipFile(r_kmz_geo["output_path"], "r") as zf:
        kml_geo = ET.fromstring(zf.read("doc.kml").decode("utf-8"))
        assert kml_geo.tag.endswith("kml")

    # 8. JSON — parse exported JSON and verify model metadata & scene hierarchy
    json_out = tmp_path / "building.json"
    r_json = file_export(str(vff_building), format="json", out_path=str(json_out))
    assert "error" not in r_json
    jdata = json.loads(json_out.read_text(encoding="utf-8"))
    assert jdata["sketchup_version"].strip("{}") == "25.0.571"
    assert len(jdata["materials"]) == 3
    assert len(jdata["layers"]) == 4
    assert jdata["total_definitions"] == 4
    assert jdata["total_meshes"] > 0
    assert "scene_hierarchy" in jdata

    # 9. DXF — read back with ezdxf and verify zero audit errors
    r_dxf = file_export(str(vff_building), format="dxf")
    assert "error" not in r_dxf
    dxf_doc = ezdxf.readfile(r_dxf["output_path"])
    msp_entities = list(dxf_doc.modelspace())
    assert len(msp_entities) > 0
    assert dxf_doc.audit().errors == []


def test_file_export_overwrite_guard_and_unknown_format(
    vff_building: pathlib.Path,
    tmp_path: pathlib.Path,
):
    original_sha = hashlib.sha256(vff_building.read_bytes()).hexdigest()

    # Refuses to overwrite the input file via either out_path or output_path
    r_ow1 = file_export(str(vff_building), format="obj", out_path=str(vff_building))
    assert "error" in r_ow1 and "overwrite" in r_ow1["error"].lower()

    r_ow2 = file_export(str(vff_building), format="glb", output_path=str(vff_building))
    assert "error" in r_ow2 and "overwrite" in r_ow2["error"].lower()
    assert hashlib.sha256(vff_building.read_bytes()).hexdigest() == original_sha

    # Refuses unknown format and lists every supported format
    r_unk = file_export(str(vff_building), format="fbx")
    assert "error" in r_unk
    assert r_unk["supported_formats"] == list(SUPPORTED_EXPORT_FORMATS)
    for fmt in SUPPORTED_EXPORT_FORMATS:
        assert fmt in r_unk["error"]

    # Conflicting out_path + output_path or half-supplied KMZ coords rejected
    assert "error" in file_export(
        str(vff_building),
        format="obj",
        out_path=str(tmp_path / "a.obj"),
        output_path=str(tmp_path / "b.obj"),
    )
    assert "error" in file_export(str(vff_building), format="kmz", latitude=10.0)


# ---------------------------------------------------------------------------
# 6. file_provenance
# ---------------------------------------------------------------------------


def test_file_provenance_vff_and_classic(vff_building: pathlib.Path, classic_shed: pathlib.Path):
    pv = file_provenance(str(vff_building))
    assert "error" not in pv
    assert pv["format"] == "vff"
    assert pv["sketchup_version"] == "25.0.571"
    assert pv["file_guid"]
    assert isinstance(pv["items"], list) and len(pv["items"]) > 0
    assert isinstance(pv["derived"], dict)

    pc = file_provenance(str(classic_shed))
    assert "error" not in pc
    assert pc["format"] == "classic"
    assert pc["sketchup_version"] == "17.0.1"


# ---------------------------------------------------------------------------
# 7. Error handling across ALL 6 tools (missing, non-.skp, directory, empty, truncated)
# ---------------------------------------------------------------------------


def _call_each_tool(
    path: str,
    tmp_dir: pathlib.Path,
    valid_other: pathlib.Path,
) -> dict[str, dict[str, Any]]:
    return {
        "file_info": file_info(path),
        "file_tree": file_tree(path),
        "file_inspect": file_inspect(path, "root"),
        "file_quantities": file_quantities(path),
        "file_export": file_export(path, format="obj", output_dir=str(tmp_dir / "out")),
        "file_provenance": file_provenance(path),
        "file_compare_a": file_compare(path, str(valid_other)),
        "file_compare_b": file_compare(str(valid_other), path),
        "file_scrub": file_scrub(path, str(tmp_dir / "scrubbed_err.skp"), dry_run=True),
        "compare_saved_file": compare_saved_file(path, {"tags": ["Layer0"]}),
    }


def test_all_tools_error_on_missing_non_skp_and_damaged_files(
    vff_building: pathlib.Path,
    classic_shed: pathlib.Path,
    tmp_path: pathlib.Path,
):
    missing_path = tmp_path / "does_not_exist.skp"

    non_skp = tmp_path / "notes.txt"
    non_skp.write_text("not a sketchup file", encoding="utf-8")

    empty_skp = tmp_path / "empty.skp"
    empty_skp.write_bytes(b"")

    # Truncate real VFF and classic models in half
    vff_raw = vff_building.read_bytes()
    trunc_vff = tmp_path / "truncated_vff.skp"
    trunc_vff.write_bytes(vff_raw[: len(vff_raw) // 2])

    classic_raw = classic_shed.read_bytes()
    trunc_classic = tmp_path / "truncated_classic.skp"
    trunc_classic.write_bytes(classic_raw[: len(classic_raw) // 2])

    cases = [
        ("missing", str(missing_path), "not found"),
        ("non_skp", str(non_skp), ".skp"),
        ("directory", str(tmp_path), "directory"),
        ("empty", str(empty_skp), "0 bytes"),
        ("truncated_vff", str(trunc_vff), "failed"),
        ("truncated_classic", str(trunc_classic), "failed"),
    ]

    for label, target_path, expected_substr in cases:
        results = _call_each_tool(target_path, tmp_path, valid_other=vff_building)
        for tool_name, res in results.items():
            assert isinstance(res, dict), f"{tool_name} ({label}) did not return dict"
            assert "error" in res and res["error"], (
                f"{tool_name} ({label}) missing clear error: {res}"
            )
            assert expected_substr in res["error"].lower(), (
                f"{tool_name} ({label}) unexpected error message: {res['error']!r}"
            )
            if tool_name == "file_compare_a":
                assert res.get("which") == "path_a"
            elif tool_name == "file_compare_b":
                assert res.get("which") == "path_b"


# ---------------------------------------------------------------------------
# 8. MCP server offline proof (no WebSocket bridge running or touched)
# ---------------------------------------------------------------------------


def test_mcp_tools_direct_never_touch_bridge(
    vff_building: pathlib.Path,
    geo_l_block: pathlib.Path,
    tmp_path: pathlib.Path,
    isolated_project: project_mod.ProjectContext,
    monkeypatch: pytest.MonkeyPatch,
):
    """Calling all 8 file_* MCP tools directly must never instantiate SketchUpWSClient."""
    monkeypatch.setattr(mcp_server_mod, "_client", None)

    def _forbid_bridge(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Offline file_* tool attempted to touch the WebSocket bridge!")

    monkeypatch.setattr(mcp_server_mod, "_get_client", _forbid_bridge)
    monkeypatch.setattr(mcp_server_mod, "_call", _forbid_bridge)

    assert "error" not in json.loads(mcp_server_mod.file_info(str(vff_building)))
    assert "error" not in json.loads(mcp_server_mod.file_tree(str(vff_building), limit=3))
    assert "error" not in json.loads(mcp_server_mod.file_inspect(str(vff_building), "Post_North"))
    assert "error" not in json.loads(mcp_server_mod.file_quantities(str(vff_building)))
    assert "error" not in json.loads(mcp_server_mod.file_export(str(vff_building), format="obj"))
    assert "error" not in json.loads(mcp_server_mod.file_provenance(str(vff_building)))
    cmp_res = json.loads(mcp_server_mod.file_compare(str(vff_building), str(vff_building)))
    assert "error" not in cmp_res and cmp_res["identical"] is True
    scrub_res = json.loads(
        mcp_server_mod.file_scrub(
            str(geo_l_block),
            out_path=str(tmp_path / "direct_scrubbed.skp"),
            dry_run=True,
            remove="all",
        )
    )
    assert "error" not in scrub_res and scrub_res["status"] == "dry_run"
    assert mcp_server_mod._client is None


def test_mcp_server_stdio_works_without_websocket_listener(
    vff_building: pathlib.Path,
    geo_l_block: pathlib.Path,
    tmp_path: pathlib.Path,
):
    """Spawn the real MCP server over stdio with nothing listening on SKETCHUP_PORT."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    dead_port = _unused_local_port()
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(dead_port)
    export_dir = tmp_path / "mcp_exports"
    scrub_out = tmp_path / "mcp_scrubbed.skp"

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
            await session.initialize()
            tools_resp = await session.list_tools()
            names = {t.name for t in tools_resp.tools}
            for expected in (
                "file_info",
                "file_tree",
                "file_inspect",
                "file_quantities",
                "file_export",
                "file_provenance",
                "file_compare",
                "file_scrub",
                "verify_saved",
            ):
                assert expected in names

            def _payload(res: Any) -> dict[str, Any]:
                assert not getattr(res, "is_error", getattr(res, "isError", False))
                return json.loads(res.content[0].text)

            info = _payload(await session.call_tool("file_info", {"path": str(vff_building)}))
            assert info["counts"]["faces"] == 26

            tree = _payload(
                await session.call_tool("file_tree", {"path": str(vff_building), "limit": 2})
            )
            assert tree["page"]["returned"] == 2
            assert tree["page"]["has_more"] is True

            insp = _payload(
                await session.call_tool(
                    "file_inspect", {"path": str(vff_building), "target": "ColumnPost"}
                )
            )
            assert insp["is_solid"] is True

            qty = _payload(await session.call_tool("file_quantities", {"path": str(vff_building)}))
            assert qty["totals"]["solid_count"] == 4

            exp = _payload(
                await session.call_tool(
                    "file_export",
                    {
                        "path": str(vff_building),
                        "format": "stl",
                        "output_dir": str(export_dir),
                    },
                )
            )
            assert exp["status"] == "exported"
            assert pathlib.Path(exp["output_path"]).exists()

            prov = _payload(await session.call_tool("file_provenance", {"path": str(vff_building)}))
            assert prov["format"] == "vff"

            cmp_res = _payload(
                await session.call_tool(
                    "file_compare",
                    {"path_a": str(vff_building), "path_b": str(vff_building)},
                )
            )
            assert cmp_res["identical"] is True

            scrub_res = _payload(
                await session.call_tool(
                    "file_scrub",
                    {
                        "path": str(geo_l_block),
                        "out_path": str(scrub_out),
                        "dry_run": False,
                        "remove": "all",
                    },
                )
            )
            assert scrub_res["status"] == "scrubbed"
            assert scrub_out.exists()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 9. CLI: `saie file <subcommand>` (no SketchUp running)
# ---------------------------------------------------------------------------


def _run_cli(*args: str, dead_port: int) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(dead_port)
    return subprocess.run(
        [sys.executable, "-m", "su_mcp_bridge.cli.sb", *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def test_cli_file_subcommands(vff_building: pathlib.Path, tmp_path: pathlib.Path):
    port = _unused_local_port()

    # info (--json and human-readable)
    r = _run_cli("file", "info", str(vff_building), "--json", dead_port=port)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["counts"]["faces"] == 26
    r_hr = _run_cli("file", "info", str(vff_building), dead_port=port)
    assert r_hr.returncode == 0 and "SketchUp 25.0.571" in r_hr.stdout

    # tree
    r = _run_cli("file", "tree", str(vff_building), "--limit", "2", "--json", dead_port=port)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["page"]["returned"] == 2

    # inspect
    r = _run_cli("file", "inspect", str(vff_building), "Post_North", "--json", dead_port=port)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["name"] == "Post_North"

    # quantities
    r = _run_cli(
        "file", "quantities", str(vff_building), "--exclude-hidden", "--json", dead_port=port
    )
    assert r.returncode == 0, r.stderr
    assert "HiddenHelpers" not in json.loads(r.stdout)["face_area_by_tag"]

    # export (ifc, ply, json, plus overwrite guard)
    out_dir = tmp_path / "cli_exports"
    for fmt in ("ifc", "ply", "json"):
        r = _run_cli(
            "file",
            "export",
            str(vff_building),
            "--format",
            fmt,
            "--output-dir",
            str(out_dir),
            "--json",
            dead_port=port,
        )
        assert r.returncode == 0, r.stderr
        exp = json.loads(r.stdout)
        assert exp["status"] == "exported"
        assert pathlib.Path(exp["output_path"]).exists()

    r_exp_ow = _run_cli(
        "file",
        "export",
        str(vff_building),
        "--format",
        "obj",
        "--output",
        str(vff_building),
        dead_port=port,
    )
    assert r_exp_ow.returncode != 0
    assert "overwrite" in r_exp_ow.stderr.lower()

    # provenance
    r = _run_cli("file", "provenance", str(vff_building), "--json", dead_port=port)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["format"] == "vff"

    # compare (--json and human-readable)
    r = _run_cli("file", "compare", str(vff_building), str(vff_building), "--json", dead_port=port)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["identical"] is True
    r_cmp_hr = _run_cli("file", "compare", str(vff_building), str(vff_building), dead_port=port)
    assert r_cmp_hr.returncode == 0 and "Identical:  Yes" in r_cmp_hr.stdout

    # scrub (--dry-run and real scrub + overwrite guard exit code)
    scrub_out = tmp_path / "cli_scrubbed.skp"
    r_dry = _run_cli(
        "file",
        "scrub",
        str(vff_building),
        "--dry-run",
        "--remove",
        "all",
        "--json",
        dead_port=port,
    )
    assert r_dry.returncode == 0, r_dry.stderr
    assert json.loads(r_dry.stdout)["status"] == "dry_run"

    r_scrub = _run_cli(
        "file",
        "scrub",
        str(vff_building),
        str(scrub_out),
        "--remove",
        "all",
        "--json",
        dead_port=port,
    )
    assert r_scrub.returncode == 0, r_scrub.stderr
    assert json.loads(r_scrub.stdout)["status"] == "scrubbed"
    assert scrub_out.exists()

    r_scrub_hr = _run_cli(
        "file",
        "scrub",
        str(vff_building),
        str(tmp_path / "cli_scrubbed_hr.skp"),
        "--dry-run",
        dead_port=port,
    )
    assert r_scrub_hr.returncode == 0 and "Status:     dry_run" in r_scrub_hr.stdout

    # Overwrite refusal returns non-zero
    r_ow = _run_cli("file", "scrub", str(vff_building), str(vff_building), dead_port=port)
    assert r_ow.returncode != 0
    assert "overwrite" in r_ow.stderr.lower()

    # Error exit code on missing file
    r_err = _run_cli("file", "info", str(tmp_path / "missing.skp"), dead_port=port)
    assert r_err.returncode != 0
    assert "ERROR:" in r_err.stderr


# ---------------------------------------------------------------------------
# 10. file_compare (content/name matching, cross-format equality, full diffs)
# ---------------------------------------------------------------------------


def test_file_compare_matches_by_name_and_content_not_internal_ids(tmp_path: pathlib.Path):
    """Two separately built models with different creation order (different IDs/GUIDs) compare identical."""
    path_a = tmp_path / "model_a.skp"
    path_b = tmp_path / "model_b.skp"

    # Model A: create Brick then Timber; Post then Panel
    ba = openskp.create_vff()
    ma_brick = ba.add_material("Brick", (180, 75, 60))
    ma_timber = ba.add_material("Timber", (160, 115, 70))
    la_walls = ba.add_layer("Walls", color=(200, 100, 80))
    la_posts = ba.add_layer("Posts", color=(90, 140, 200))
    with ba.add_component_definition("Post") as da_post:
        _add_box(da_post, 0, 0, 0, 4, 4, 96)
    with ba.add_component_definition("Panel") as da_panel:
        _add_box(da_panel, 0, 0, 0, 48, 6, 96)
    ba.add_instance(da_post, name="P1", translation=(0, 0, 0), material=ma_timber, layer=la_posts)
    ba.add_instance(da_post, name="P2", translation=(48, 0, 0), material=ma_timber, layer=la_posts)
    ba.add_instance(da_panel, name="W1", translation=(4, 0, 0), material=ma_brick, layer=la_walls)
    ba.save(str(path_a))

    # Model B: create Timber then Brick; Panel then Post (different internal IDs & GUIDs!)
    bb = openskp.create_vff()
    mb_timber = bb.add_material("Timber", (160, 115, 70))
    mb_brick = bb.add_material("Brick", (180, 75, 60))
    lb_posts = bb.add_layer("Posts", color=(90, 140, 200))
    lb_walls = bb.add_layer("Walls", color=(200, 100, 80))
    with bb.add_component_definition("Panel") as db_panel:
        _add_box(db_panel, 0, 0, 0, 48, 6, 96)
    with bb.add_component_definition("Post") as db_post:
        _add_box(db_post, 0, 0, 0, 4, 4, 96)
    bb.add_instance(db_panel, name="W1", translation=(4, 0, 0), material=mb_brick, layer=lb_walls)
    bb.add_instance(db_post, name="P2", translation=(48, 0, 0), material=mb_timber, layer=lb_posts)
    bb.add_instance(db_post, name="P1", translation=(0, 0, 0), material=mb_timber, layer=lb_posts)
    bb.save(str(path_b))

    cmp_res = file_compare(str(path_a), str(path_b))
    assert "error" not in cmp_res
    assert cmp_res["identical"] is True
    assert cmp_res["summary"]["identical"] is True
    assert cmp_res["definitions"]["added"] == []
    assert cmp_res["definitions"]["removed"] == []
    assert cmp_res["definitions"]["changed"] == []
    assert cmp_res["instance_counts_by_definition"]["changed"] == {}
    assert cmp_res["materials"]["changed"] == []
    assert cmp_res["tags"]["changed"] == []
    assert cmp_res["bounds_mm"]["changed"] is False


def test_file_compare_classic_vs_vff_identical_geometry(tmp_path: pathlib.Path):
    """Identical content saved as classic v17 and VFF 2025 compares identical."""
    p_classic = tmp_path / "same_v17.skp"
    p_vff = tmp_path / "same_vff.skp"

    for builder, dest in ((openskp.create(), p_classic), (openskp.create_vff(), p_vff)):
        mat = builder.add_material("Paint", (210, 200, 190))
        lay = builder.add_layer("Body", color=(100, 150, 200))
        with builder.add_component_definition("UnitBox") as d_box:
            _add_box(d_box, 0, 0, 0, 20, 10, 30)
        builder.add_instance(d_box, name="Box_1", translation=(0, 0, 0), material=mat, layer=lay)
        builder.save(str(dest))

    cmp_res = file_compare(str(p_classic), str(p_vff))
    assert "error" not in cmp_res
    assert cmp_res["identical"] is True


def test_file_compare_detects_all_diff_categories(tmp_path: pathlib.Path):
    """Detect added/removed/changed definitions, instance counts, materials, tags, areas, and bounds."""
    rev_a = tmp_path / "rev_a.skp"
    rev_b = tmp_path / "rev_b.skp"

    # Revision A
    ba = openskp.create_vff()
    ma_brick = ba.add_material("Brick", (180, 75, 60))
    ma_glass = ba.add_material("Glass", (120, 180, 220), opacity=0.5)
    ma_old = ba.add_material("OldTrim", (90, 90, 90))
    la_walls = ba.add_layer("Walls", color=(180, 75, 60), hidden=False)
    la_posts = ba.add_layer("Posts", color=(120, 120, 120), hidden=False)
    la_old = ba.add_layer("TempTag", hidden=False)

    with ba.add_component_definition("Post") as da_post:
        _add_box(da_post, 0, 0, 0, 4, 4, 80)  # area = 2*(16 + 320 + 320) = 1312 in2
    with ba.add_component_definition("OldBrace") as da_brace:
        _add_box(da_brace, 0, 0, 0, 2, 2, 20)  # area = 2*(4 + 40 + 40) = 168 in2

    ba.add_instance(
        da_post, name="Post_1", translation=(0, 0, 0), material=ma_brick, layer=la_posts
    )
    ba.add_instance(
        da_post, name="Post_2", translation=(40, 0, 0), material=ma_brick, layer=la_posts
    )
    ba.add_instance(da_brace, name="Brace_1", translation=(10, 0, 0), material=ma_old, layer=la_old)
    ba.add_face([(0, 20, 0), (40, 20, 0), (40, 40, 0), (0, 40, 0)], material=ma_glass)
    ba.save(str(rev_a))

    # Revision B:
    # - Post definition made taller (80 -> 100 in) AND 3rd instance added (count 2 -> 3)
    # - OldBrace removed, Beam definition added (1 instance)
    # - Brick RGB changed, Glass opacity changed, OldTrim removed, Steel added
    # - TempTag removed, Roof added, Walls hidden toggled True
    # - Bounds grow in X (to 120 in) and Z (to 100 in)
    bb = openskp.create_vff()
    mb_brick = bb.add_material("Brick", (200, 60, 50))
    mb_glass = bb.add_material("Glass", (120, 180, 220), opacity=0.25)
    mb_steel = bb.add_material("Steel", (80, 95, 110))
    lb_walls = bb.add_layer("Walls", color=(180, 75, 60), hidden=True)
    lb_posts = bb.add_layer("Posts", color=(120, 120, 120), hidden=False)
    lb_roof = bb.add_layer("Roof", color=(50, 90, 140), hidden=False)

    with bb.add_component_definition("Post") as db_post:
        _add_box(db_post, 0, 0, 0, 4, 4, 100)  # area = 2*(16 + 400 + 400) = 1632 in2
    with bb.add_component_definition("Beam") as db_beam:
        _add_box(db_beam, 0, 0, 0, 80, 4, 8)  # area = 2*(320 + 640 + 32) = 1984 in2

    bb.add_instance(
        db_post, name="Post_1", translation=(0, 0, 0), material=mb_brick, layer=lb_posts
    )
    bb.add_instance(
        db_post, name="Post_2", translation=(40, 0, 0), material=mb_brick, layer=lb_posts
    )
    bb.add_instance(
        db_post, name="Post_3", translation=(116, 0, 0), material=mb_brick, layer=lb_posts
    )
    bb.add_instance(
        db_beam, name="Beam_1", translation=(0, 0, 92), material=mb_steel, layer=lb_roof
    )
    bb.add_face([(0, 20, 0), (40, 20, 0), (40, 40, 0), (0, 40, 0)], material=mb_glass)
    # Keep Walls layer referenced by a group? Even without faces it's in model.layers.
    _ = lb_walls
    bb.save(str(rev_b))

    diff = file_compare(str(rev_a), str(rev_b))
    assert "error" not in diff
    assert diff["identical"] is False

    # Definitions
    assert diff["definitions"]["added"] == ["Beam"]
    assert diff["definitions"]["removed"] == ["OldBrace"]
    changed_def_names = {c["name"]: c for c in diff["definitions"]["changed"]}
    assert "Post" in changed_def_names
    assert "local_face_area_m2" in changed_def_names["Post"]["changed_fields"]
    assert "local_bounds_mm" in changed_def_names["Post"]["changed_fields"]

    # Instance counts per definition
    ic = diff["instance_counts_by_definition"]
    assert ic["added"] == {"Beam": {"count": 1, "kind": "component"}}
    assert ic["removed"] == {"OldBrace": {"count": 1, "kind": "component"}}
    assert ic["changed"]["Post"]["before"] == 2
    assert ic["changed"]["Post"]["after"] == 3
    assert ic["changed"]["Post"]["delta"] == 1
    assert ic["total_before"] == 3
    assert ic["total_after"] == 4

    # Materials
    assert diff["materials"]["added"] == ["Steel"]
    assert diff["materials"]["removed"] == ["OldTrim"]
    mat_changes = {c["name"]: c for c in diff["materials"]["changed"]}
    assert mat_changes["Brick"]["changed_fields"] == ["rgb"]
    assert mat_changes["Brick"]["before"]["rgb"] == [180, 75, 60]
    assert mat_changes["Brick"]["after"]["rgb"] == [200, 60, 50]
    assert mat_changes["Glass"]["changed_fields"] == ["opacity"]
    assert math.isclose(mat_changes["Glass"]["before"]["opacity"], 0.5, abs_tol=1e-3)
    assert math.isclose(mat_changes["Glass"]["after"]["opacity"], 0.25, abs_tol=1e-3)

    # Tags
    assert diff["tags"]["added"] == ["Roof"]
    assert diff["tags"]["removed"] == ["TempTag"]
    tag_changes = {c["name"]: c for c in diff["tags"]["changed"]}
    assert tag_changes["Walls"]["changed_fields"] == ["hidden"]
    assert tag_changes["Walls"]["before"]["hidden"] is False
    assert tag_changes["Walls"]["after"]["hidden"] is True

    # Face area by material
    fam = diff["face_area_by_material"]
    assert "Steel" in fam["added"]
    assert math.isclose(fam["added"]["Steel"]["area_m2"], 1984.0 * INCHES2_TO_M2, rel_tol=1e-4)
    assert "OldTrim" in fam["removed"]
    assert math.isclose(fam["removed"]["OldTrim"]["area_m2"], 168.0 * INCHES2_TO_M2, rel_tol=1e-4)
    assert "Brick" in fam["changed"]
    # Brick: before = 2 * 1312 = 2624 in2, after = 3 * 1632 = 4896 in2
    assert math.isclose(fam["changed"]["Brick"]["before_m2"], 2624.0 * INCHES2_TO_M2, rel_tol=1e-4)
    assert math.isclose(fam["changed"]["Brick"]["after_m2"], 4896.0 * INCHES2_TO_M2, rel_tol=1e-4)
    assert "Glass" not in fam["changed"]  # glass face area stayed 800 in2

    # Face area by tag
    fat = diff["face_area_by_tag"]
    assert "Roof" in fat["added"]
    assert "TempTag" in fat["removed"]
    assert "Posts" in fat["changed"]

    # Bounds
    assert diff["bounds_mm"]["changed"] is True
    # X max grew from 44 in to 120 in (+76 in); Z max grew from 80 in to 100 in (+20 in)
    assert math.isclose(diff["bounds_mm"]["delta_max_mm"][0], 76.0 * INCHES_TO_MM, abs_tol=0.05)
    assert math.isclose(diff["bounds_mm"]["delta_max_mm"][2], 20.0 * INCHES_TO_MM, abs_tol=0.05)

    # Validation errors on negative tolerances
    assert "error" in file_compare(str(rev_a), str(rev_b), tolerance_mm=-1.0)
    assert "error" in file_compare(str(rev_a), str(rev_b), area_tolerance_m2=-0.1)


# ---------------------------------------------------------------------------
# 11. file_scrub (dry_run, real scrub, never overwrites input, provenance check)
# ---------------------------------------------------------------------------


def test_file_scrub_dry_run_real_scrub_and_overwrite_guard(
    geo_l_block: pathlib.Path,
    classic_shed: pathlib.Path,
    tmp_path: pathlib.Path,
):
    original_sha = hashlib.sha256(geo_l_block.read_bytes()).hexdigest()

    # 1. Refuses to overwrite input — BOTH on dry_run=False and dry_run=True
    err_same = file_scrub(str(geo_l_block), out_path=str(geo_l_block), dry_run=False)
    assert "error" in err_same and "overwrite" in err_same["error"].lower()

    err_same_dry = file_scrub(str(geo_l_block), out_path=str(geo_l_block), dry_run=True)
    assert "error" in err_same_dry and "overwrite" in err_same_dry["error"].lower()

    # Missing out_path when dry_run=False is rejected
    err_no_out = file_scrub(str(geo_l_block), out_path="", dry_run=False)
    assert "error" in err_no_out and "out_path" in err_no_out["error"]

    # Invalid category returns clear error with valid_categories
    err_cat = file_scrub(str(geo_l_block), dry_run=True, remove=["not_a_real_category"])
    assert "error" in err_cat and "valid_categories" in err_cat

    # 2. dry_run=True writes NOTHING on disk and previews removable items
    dry_dst = tmp_path / "preview_should_not_exist.skp"
    dry_res = file_scrub(str(geo_l_block), out_path=str(dry_dst), dry_run=True, remove="all")
    assert "error" not in dry_res
    assert dry_res["status"] == "dry_run"
    assert dry_res["dry_run"] is True
    assert dry_res["output_written"] is False
    assert dry_res["output_path"] is None
    assert not dry_dst.exists()
    assert dry_res["removed_count"] >= 2
    removed_kinds = {item["kind"] for item in dry_res["removed"]}
    assert "geolocation" in removed_kinds

    # dry_run=True with empty out_path also succeeds without creating any file
    dry_default = file_scrub(str(geo_l_block), dry_run=True, remove="all")
    assert "error" not in dry_default and dry_default["status"] == "dry_run"
    assert not geo_l_block.with_name(f"{geo_l_block.stem}_scrubbed.skp").exists()

    # 3. dry_run=False writes scrubbed copy, preserves input byte-for-byte, removes GeoReference
    clean_dst = tmp_path / "nested_out" / "l_block_clean.skp"
    scrub_res = file_scrub(str(geo_l_block), out_path=str(clean_dst), dry_run=False, remove="all")
    assert "error" not in scrub_res
    assert scrub_res["status"] == "scrubbed"
    assert scrub_res["output_written"] is True
    assert clean_dst.exists()
    assert scrub_res["output_size_bytes"] == clean_dst.stat().st_size

    # Input file is completely untouched
    assert hashlib.sha256(geo_l_block.read_bytes()).hexdigest() == original_sha

    # Provenance confirms geolocation is gone while geometry compares identical!
    prov_before = file_provenance(str(geo_l_block))
    prov_after = file_provenance(str(clean_dst))
    assert any(item["kind"] == "geolocation" for item in prov_before["items"])
    assert not any(item["kind"] == "geolocation" for item in prov_after["items"])
    assert file_compare(str(geo_l_block), str(clean_dst))["identical"] is True

    # 4. Classic v17 scrub works cleanly too
    classic_out = tmp_path / "shed_clean.skp"
    r_classic = file_scrub(
        str(classic_shed), out_path=str(classic_out), dry_run=False, remove="all"
    )
    assert "error" not in r_classic
    assert r_classic["format"] == "classic"
    assert classic_out.exists()


# ---------------------------------------------------------------------------
# 12. compare_saved_file & live-mode verify_saved (mocked bridge)
# ---------------------------------------------------------------------------


def test_compare_saved_file_pass_and_mismatches(vff_building: pathlib.Path):
    # Passing check covering definitions, materials (dict w/ RGB), tags (dict w/ hidden),
    # bounds within tolerance (intentionally perturbed by 0.5mm with 1.0mm tol),
    # counts, face areas, and solid metrics.
    pass_res = compare_saved_file(
        str(vff_building),
        expected={
            "definitions": {
                "ColumnPost": 3,
                "WallAssembly": 1,
                "BrickPanel": 1,
                "TempMarker": 1,
            },
            "strict_definitions": True,
            "materials": {
                "Brick": [180, 75, 60],
                "Timber": {"rgb": [160, 115, 70], "opacity": 1.0},
                "Concrete": None,
            },
            "strict_materials": True,
            "tags": {
                "Walls": False,
                "Posts": {"hidden": False},
                "HiddenHelpers": True,
            },
            "strict_tags": True,
            "bounds_mm": {
                "min": [0.4, -0.3, 0.0],
                "max": [5334.5, 2743.0, 2438.9],
                "size": [5334.0, 2743.2, 2438.4],
            },
            "counts": {"faces": 26, "edges": 60, "instances": 6, "solids": 4},
            "face_area_by_material_m2": {"Concrete": round(8700.0 * INCHES2_TO_M2, 6)},
            "face_area_by_tag_m2": {"Posts": round(5104.0 * INCHES2_TO_M2, 6)},
            "solid_count": 4,
            "total_solid_volume_m3": round(51456.0 * INCHES3_TO_M3, 6),
        },
        tolerance_mm=1.0,
    )
    assert "error" not in pass_res
    assert pass_res["status"] == "verified"
    assert pass_res["passed"] is True
    assert pass_res["checks_failed"] == 0
    assert pass_res["checks_run"] == pass_res["checks_passed"]
    assert pass_res["mismatches"] == []
    assert pass_res["warnings"] == []

    # Mismatch check: wrong definition count, extra strict def, missing material, wrong RGB,
    # missing tag, bounds error > tolerance_mm, wrong solid count, and unknown key warning.
    fail_res = compare_saved_file(
        str(vff_building),
        expected={
            "definitions": {"ColumnPost": 5},
            "strict_definitions": True,
            "materials": {"Brick": [10, 20, 30], "GhostMaterial": [255, 255, 255]},
            "tags": ["Walls", "MissingTag"],
            "bounds_mm": {"max": [5340.0, 2743.2, 2438.4]},  # off by 6.0 mm > 1.0 mm
            "solid_count": 9,
            "bogus_key": 123,
        },
        tolerance_mm=1.0,
    )
    assert "error" not in fail_res
    assert fail_res["status"] == "mismatch"
    assert fail_res["passed"] is False
    assert fail_res["checks_failed"] == len(fail_res["mismatches"])
    mismatch_targets = {(m["category"], m["target"]) for m in fail_res["mismatches"]}
    assert ("definitions", "ColumnPost") in mismatch_targets
    assert ("definitions", "BrickPanel") in mismatch_targets  # strict_definitions caught extra
    assert ("materials", "Brick") in mismatch_targets
    assert ("materials", "GhostMaterial") in mismatch_targets
    assert ("tags", "MissingTag") in mismatch_targets
    assert ("bounds_mm", "max") in mismatch_targets
    assert ("solids", "solid_count") in mismatch_targets
    assert any("bogus_key" in w for w in fail_res["warnings"])

    # Empty expected or non-dict expected returns clear error
    assert "error" in compare_saved_file(str(vff_building), expected={})
    assert "error" in compare_saved_file(str(vff_building), expected={"unknown_only": 1})


def test_verify_saved_mcp_tool_with_mocked_bridge(
    monkeypatch: pytest.MonkeyPatch,
):
    """verify_saved saves a temp copy via lifecycle.save_copy (never save_as), reads via OpenSKP, and cleans up."""
    calls: list[tuple[str, dict[str, Any] | None]] = []
    saved_temp_paths: list[pathlib.Path] = []

    def _fake_call(method: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        calls.append((method, params))
        assert method != "lifecycle.save_as", "verify_saved must NEVER call lifecycle.save_as!"
        if method == "lifecycle.save_copy":
            assert params and params.get("path")
            dest = pathlib.Path(params["path"])
            saved_temp_paths.append(dest)
            _build_vff_building(dest)
            return {"status": "saved", "path": str(dest)}
        raise AssertionError(f"Unexpected bridge method called by verify_saved: {method!r}")

    monkeypatch.setattr(mcp_server_mod, "_call", _fake_call)

    # 1. Passing verification
    res_ok = json.loads(
        mcp_server_mod.verify_saved(
            expected={
                "definitions": {"ColumnPost": 3, "WallAssembly": 1},
                "materials": ["Brick", "Timber", "Concrete"],
                "tags": ["Walls", "Posts"],
                "bounds_mm": {"size": [5334.0, 2743.2, 2438.4]},
            },
            tolerance_mm=0.5,
        )
    )
    assert "error" not in res_ok
    assert res_ok["status"] == "verified"
    assert res_ok["passed"] is True
    assert res_ok["verified_via"] == "bridge_save_copy_and_openskp"
    assert res_ok["temp_copy_cleaned"] is True
    assert "original_model_path" not in res_ok
    called_methods = [m for m, _ in calls]
    assert called_methods == ["lifecycle.save_copy"]
    assert "lifecycle.save_as" not in called_methods
    # Temp file and temp directory were cleaned up
    assert len(saved_temp_paths) == 1
    assert not saved_temp_paths[0].exists()
    assert not saved_temp_paths[0].parent.exists()

    # 2. Failing verification (wrong count)
    calls.clear()
    res_bad = json.loads(
        mcp_server_mod.verify_saved(
            expected={"definitions": {"ColumnPost": 10}},
            tolerance_mm=1.0,
        )
    )
    assert res_bad["status"] == "mismatch"
    assert res_bad["passed"] is False
    assert res_bad["mismatches"][0]["target"] == "ColumnPost"
    assert [m for m, _ in calls] == ["lifecycle.save_copy"]

    # 3. Empty expected fails BEFORE touching the bridge
    calls.clear()
    res_empty = json.loads(mcp_server_mod.verify_saved(expected={}))
    assert "error" in res_empty
    assert calls == []

    # 4. Older Ruby plugin without lifecycle.save_copy returns clear update error & NEVER falls back to save_as
    old_plugin_calls: list[str] = []

    def _old_plugin_call(
        method: str, params: dict[str, Any] | None = None, timeout: float | None = None
    ):
        old_plugin_calls.append(method)
        assert method != "lifecycle.save_as", "Must never fall back to lifecycle.save_as!"
        return {"error": f"Method not found: {method}", "code": -32601}

    monkeypatch.setattr(mcp_server_mod, "_call", _old_plugin_call)
    res_old = json.loads(mcp_server_mod.verify_saved(expected={"tags": ["Layer0"]}))
    assert "error" in res_old
    assert "lifecycle.save_copy" in res_old["error"]
    assert "update" in res_old["error"].lower()
    assert res_old.get("code") == -32601
    assert old_plugin_calls == ["lifecycle.save_copy"]

    # 5. Bridge disconnected error propagates cleanly
    monkeypatch.setattr(
        mcp_server_mod,
        "_call",
        lambda method, params=None, timeout=None: {
            "error": "Cannot connect to SketchUp: connection refused"
        },
    )
    res_conn = json.loads(mcp_server_mod.verify_saved(expected={"tags": ["Layer0"]}))
    assert "error" in res_conn and "Cannot connect to SketchUp" in res_conn["error"]

    # 6. Bridge save_failed surfaces cleanly
    def _save_fail_call(
        method: str, params: dict[str, Any] | None = None, timeout: float | None = None
    ):
        assert method == "lifecycle.save_copy"
        return {"status": "save_failed", "path": (params or {}).get("path", "")}

    monkeypatch.setattr(mcp_server_mod, "_call", _save_fail_call)
    res_sf = json.loads(mcp_server_mod.verify_saved(expected={"tags": ["Layer0"]}))
    assert "error" in res_sf and res_sf.get("save_result", {}).get("status") == "save_failed"
