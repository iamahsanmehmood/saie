"""tests/unit/test_file_mode.py — Offline OpenSKP file mode tests.

Covers all six read-only `file_*` tools, the `saie file` CLI subcommands,
error handling (missing, non-.skp, directory, empty, and truncated files),
project-folder export routing across all seven formats, and full MCP stdio
server execution with nothing listening on the SketchUp WebSocket port.

All `.skp` models are constructed programmatically inside the tests using
`openskp.create_vff()` and `openskp.create()` with generic made-up names.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import pathlib
import socket
import struct
import subprocess
import sys
import zipfile
from typing import Any

import openskp
import pytest

from su_mcp_bridge.core import project as project_mod
from su_mcp_bridge.core.file_mode import (
    INCHES2_TO_M2,
    INCHES3_TO_M3,
    INCHES_TO_M,
    INCHES_TO_MM,
    file_export,
    file_info,
    file_inspect,
    file_provenance,
    file_quantities,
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
# 5. file_export (all 7 formats + project folder routing)
# ---------------------------------------------------------------------------


def test_file_export_all_seven_formats(
    vff_building: pathlib.Path,
    geo_l_block: pathlib.Path,
    isolated_project: project_mod.ProjectContext,
):
    exports_root = (isolated_project.root / "exports").resolve()

    # GLB (default routed into active project exports/ folder)
    r_glb = file_export(str(vff_building), format="glb")
    assert "error" not in r_glb
    glb_path = pathlib.Path(r_glb["output_path"])
    assert glb_path.parent == exports_root
    assert glb_path.read_bytes()[:4] == b"glTF"
    assert r_glb["size_bytes"] > 0

    # GLB instanced mode
    r_iglb = file_export(
        str(vff_building),
        format="glb",
        output_path="building_instanced.glb",
        instanced=True,
        units="mm",
    )
    assert "error" not in r_iglb
    assert pathlib.Path(r_iglb["output_path"]).parent == exports_root
    assert pathlib.Path(r_iglb["output_path"]).read_bytes()[:4] == b"glTF"

    # IFC4
    r_ifc = file_export(str(vff_building), format="ifc")
    assert "error" not in r_ifc
    ifc_text = pathlib.Path(r_ifc["output_path"]).read_text(encoding="utf-8")
    assert "ISO-10303-21;" in ifc_text
    assert "FILE_SCHEMA(('IFC4'))" in ifc_text

    # COLLADA DAE
    r_dae = file_export(str(vff_building), format="dae")
    assert "error" not in r_dae
    dae_text = pathlib.Path(r_dae["output_path"]).read_text(encoding="utf-8")
    assert "<COLLADA" in dae_text and "</COLLADA>" in dae_text

    # KMZ with explicit coordinates (non-geolocated model)
    r_kmz_err = file_export(str(vff_building), format="kmz")
    assert "error" in r_kmz_err
    r_kmz = file_export(str(vff_building), format="kmz", latitude=48.8584, longitude=2.2945)
    assert "error" not in r_kmz
    with zipfile.ZipFile(r_kmz["output_path"], "r") as zf:
        names = set(zf.namelist())
        assert "doc.kml" in names
        assert "models/model.dae" in names

    # KMZ using model's own GeoReference dictionary (no explicit lat/lon)
    r_kmz_geo = file_export(str(geo_l_block), format="kmz")
    assert "error" not in r_kmz_geo
    with zipfile.ZipFile(r_kmz_geo["output_path"], "r") as zf:
        assert "doc.kml" in zf.namelist()

    # DXF
    r_dxf = file_export(str(vff_building), format="dxf")
    assert "error" not in r_dxf
    dxf_text = pathlib.Path(r_dxf["output_path"]).read_text(encoding="utf-8")
    assert "SECTION" in dxf_text and "ENTITIES" in dxf_text and "EOF" in dxf_text

    # OBJ + companion MTL
    r_obj = file_export(str(vff_building), format="obj")
    assert "error" not in r_obj
    obj_text = pathlib.Path(r_obj["output_path"]).read_text(encoding="utf-8")
    assert "v " in obj_text and "f " in obj_text
    assert any(p.endswith(".mtl") for p in r_obj["sidecar_files"])

    # STL (binary and ASCII)
    r_stl_bin = file_export(str(vff_building), format="stl", binary_stl=True)
    assert "error" not in r_stl_bin
    stl_bytes = pathlib.Path(r_stl_bin["output_path"]).read_bytes()
    tri_count = struct.unpack("<I", stl_bytes[80:84])[0]
    assert tri_count > 0
    assert len(stl_bytes) == 84 + 50 * tri_count

    r_stl_asc = file_export(
        str(vff_building), format="stl", output_path="building_ascii.stl", binary_stl=False
    )
    assert "error" not in r_stl_asc
    assert pathlib.Path(r_stl_asc["output_path"]).read_text(encoding="utf-8").startswith("solid ")

    # Validation errors
    assert "error" in file_export(str(vff_building), format="fbx")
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


def _call_each_tool(path: str, tmp_dir: pathlib.Path) -> dict[str, dict[str, Any]]:
    return {
        "file_info": file_info(path),
        "file_tree": file_tree(path),
        "file_inspect": file_inspect(path, "root"),
        "file_quantities": file_quantities(path),
        "file_export": file_export(path, format="obj", output_dir=str(tmp_dir / "out")),
        "file_provenance": file_provenance(path),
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
        results = _call_each_tool(target_path, tmp_path)
        for tool_name, res in results.items():
            assert isinstance(res, dict), f"{tool_name} ({label}) did not return dict"
            assert "error" in res and res["error"], (
                f"{tool_name} ({label}) missing clear error: {res}"
            )
            assert expected_substr in res["error"].lower(), (
                f"{tool_name} ({label}) unexpected error message: {res['error']!r}"
            )


# ---------------------------------------------------------------------------
# 8. MCP server offline proof (no WebSocket bridge running or touched)
# ---------------------------------------------------------------------------


def test_mcp_tools_direct_never_touch_bridge(
    vff_building: pathlib.Path,
    isolated_project: project_mod.ProjectContext,
    monkeypatch: pytest.MonkeyPatch,
):
    """Calling all 6 file_* MCP tools directly must never instantiate SketchUpWSClient."""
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
    assert mcp_server_mod._client is None


def test_mcp_server_stdio_works_without_websocket_listener(
    vff_building: pathlib.Path,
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

    # export
    out_dir = tmp_path / "cli_exports"
    r = _run_cli(
        "file",
        "export",
        str(vff_building),
        "--format",
        "ifc",
        "--output-dir",
        str(out_dir),
        "--json",
        dead_port=port,
    )
    assert r.returncode == 0, r.stderr
    exp = json.loads(r.stdout)
    assert exp["status"] == "exported"
    assert pathlib.Path(exp["output_path"]).exists()

    # provenance
    r = _run_cli("file", "provenance", str(vff_building), "--json", dead_port=port)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["format"] == "vff"

    # Error exit code on missing file
    r_err = _run_cli("file", "info", str(tmp_path / "missing.skp"), dead_port=port)
    assert r_err.returncode != 0
    assert "ERROR:" in r_err.stderr
