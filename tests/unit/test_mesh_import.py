"""tests/unit/test_mesh_import.py — Offline GLB & OBJ mesh importer tests.

Covers:
  - Importing synthetic GLB (glTF 2.0 binary) and OBJ (+ MTL) meshes:
      * Cube (12 tris -> 6 merged faces, 0 softened edges, exact bottom-centre bounds & solid volume)
      * 24-sided cylinder (96 tris -> 26 merged faces, 24 softened vertical edges at 15 deg,
        48 sharp rim edges at 90 deg; soften_angle_deg threshold override verified)
      * Chair-like multi-part multi-material shape (72 tris -> 36 faces, 2 materials with
        colours & opacity, node transforms, optional component attributes)
  - Unit reporting (`assumed_input_units`, `input_units_used`) and explicit unit/up-axis overrides.
  - Classic v17 & VFF output formats, `merge_coplanar=False`, and `center_bottom=False`.
  - Overwrite protection (refuses existing `.skp` unless `overwrite=True`) and error validation.
  - Offline MCP tool calls (direct & stdio with no WebSocket bridge) and `saie file import-mesh` CLI.
  - SketchUp 2025 `SketchUpAPI.dll` ctypes open & entity-count verification when installed locally.
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import math
import os
import pathlib
import socket
import struct
import subprocess
import sys
from typing import Any

import numpy as np
import openskp
import pytest

from su_mcp_bridge.core.file_mode import file_info, file_inspect
from su_mcp_bridge.core.mesh_import import file_import_mesh
from su_mcp_bridge.mcp_server import server as mcp_server_mod

SKETCHUP_API_DLL = pathlib.Path(r"C:\Program Files\SketchUp\SketchUp 2025\SketchUp\SketchUpAPI.dll")


# ---------------------------------------------------------------------------
# Synthetic mesh builders (Z-up geometry + Y-up GLB & Z-up OBJ writers)
# ---------------------------------------------------------------------------


def _box_mesh(
    x0: float, y0: float, z0: float, dx: float, dy: float, dz: float
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Return 8 vertices and 12 outward-wound triangles for an axis-aligned box."""
    x1, y1, z1 = x0 + dx, y0 + dy, z0 + dz
    verts = [
        (x0, y0, z0),  # 0
        (x1, y0, z0),  # 1
        (x1, y1, z0),  # 2
        (x0, y1, z0),  # 3
        (x0, y0, z1),  # 4
        (x1, y0, z1),  # 5
        (x1, y1, z1),  # 6
        (x0, y1, z1),  # 7
    ]
    quads = [
        (0, 3, 2, 1),  # bottom (-Z)
        (4, 5, 6, 7),  # top (+Z)
        (0, 1, 5, 4),  # front (-Y)
        (2, 3, 7, 6),  # back (+Y)
        (0, 4, 7, 3),  # left (-X)
        (1, 2, 6, 5),  # right (+X)
    ]
    tris: list[tuple[int, int, int]] = []
    for a, b, c, d in quads:
        tris.append((a, b, c))
        tris.append((a, c, d))
    return verts, tris


def _cylinder_mesh(
    radius: float,
    height: float,
    segments: int = 24,
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Return outward-wound triangulated cylinder in Z-up space."""
    ox, oy, oz = offset
    verts: list[tuple[float, float, float]] = [
        (ox, oy, oz),  # 0: bottom centre
        (ox, oy, oz + height),  # 1: top centre
    ]
    for i in range(segments):
        ang = 2.0 * math.pi * i / segments
        verts.append((ox + radius * math.cos(ang), oy + radius * math.sin(ang), oz))
    for i in range(segments):
        ang = 2.0 * math.pi * i / segments
        verts.append((ox + radius * math.cos(ang), oy + radius * math.sin(ang), oz + height))

    bot_start = 2
    top_start = 2 + segments
    tris: list[tuple[int, int, int]] = []
    for i in range(segments):
        nxt = (i + 1) % segments
        b0, b1 = bot_start + i, bot_start + nxt
        t0, t1 = top_start + i, top_start + nxt
        # Bottom cap (-Z)
        tris.append((0, b1, b0))
        # Top cap (+Z)
        tris.append((1, t0, t1))
        # Side quad split into 2 tris
        tris.append((b0, b1, t1))
        tris.append((b0, t1, t0))
    return verts, tris


def _z_up_to_y_up(verts: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Inverse of (x, -z, y): Z-up (x, y, z) -> glTF Y-up (x, z, -y)."""
    return [(x, z, -y) for x, y, z in verts]


def _write_glb(
    out_path: pathlib.Path,
    parts: list[dict[str, Any]],
    materials: list[dict[str, Any]] | None = None,
) -> pathlib.Path:
    """Write a valid glTF 2.0 binary (.glb) from parts with vertices, triangles, optional translation/material."""
    bin_buf = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []

    def _pad4() -> None:
        while len(bin_buf) % 4 != 0:
            bin_buf.append(0)

    for idx, part in enumerate(parts):
        pos = np.asarray(part["vertices"], dtype="<f4")
        tris = np.asarray(part["triangles"], dtype="<u4").reshape(-1)

        _pad4()
        pos_off = len(bin_buf)
        pos_bytes = pos.tobytes()
        bin_buf.extend(pos_bytes)
        pos_bv = len(buffer_views)
        buffer_views.append(
            {"buffer": 0, "byteOffset": pos_off, "byteLength": len(pos_bytes), "target": 34962}
        )
        pos_acc = len(accessors)
        accessors.append(
            {
                "bufferView": pos_bv,
                "componentType": 5126,
                "count": int(len(pos)),
                "type": "VEC3",
                "min": [float(v) for v in pos.min(axis=0)],
                "max": [float(v) for v in pos.max(axis=0)],
            }
        )

        _pad4()
        idx_off = len(bin_buf)
        idx_bytes = tris.tobytes()
        bin_buf.extend(idx_bytes)
        idx_bv = len(buffer_views)
        buffer_views.append(
            {"buffer": 0, "byteOffset": idx_off, "byteLength": len(idx_bytes), "target": 34963}
        )
        idx_acc = len(accessors)
        accessors.append(
            {
                "bufferView": idx_bv,
                "componentType": 5125,
                "count": int(len(tris)),
                "type": "SCALAR",
            }
        )

        prim: dict[str, Any] = {"attributes": {"POSITION": pos_acc}, "indices": idx_acc, "mode": 4}
        if part.get("material") is not None:
            prim["material"] = int(part["material"])
        meshes.append({"name": part.get("name", f"mesh_{idx}"), "primitives": [prim]})

        node: dict[str, Any] = {"mesh": idx}
        if part.get("translation") is not None:
            node["translation"] = [float(v) for v in part["translation"]]
        nodes.append(node)

    _pad4()
    gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "buffers": [{"byteLength": len(bin_buf)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    if materials:
        gltf["materials"] = materials

    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    json_hdr = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bin_hdr = struct.pack("<II", len(bin_buf), 0x004E4942)

    out_path.write_bytes(header + json_hdr + json_bytes + bin_hdr + bytes(bin_buf))
    return out_path


def _write_obj_and_mtl(
    out_obj: pathlib.Path,
    parts: list[dict[str, Any]],
    materials: dict[str, tuple[tuple[float, float, float], float]] | None = None,
) -> pathlib.Path:
    """Write a Wavefront .obj (and optional companion .mtl) from Z-up triangle parts."""
    lines = ["# Synthetic test mesh"]
    if materials:
        mtl_name = f"{out_obj.stem}.mtl"
        lines.append(f"mtllib {mtl_name}")
        mtl_lines: list[str] = []
        for mname, ((r, g, b), alpha) in materials.items():
            mtl_lines.append(f"newmtl {mname}")
            mtl_lines.append(f"Kd {r:.6f} {g:.6f} {b:.6f}")
            mtl_lines.append(f"d {alpha:.6f}")
        (out_obj.parent / mtl_name).write_text("\n".join(mtl_lines) + "\n", encoding="utf-8")

    v_offset = 1
    for part in parts:
        if part.get("material"):
            lines.append(f"usemtl {part['material']}")
        for x, y, z in part["vertices"]:
            lines.append(f"v {x:.8f} {y:.8f} {z:.8f}")
        for a, b, c in part["triangles"]:
            lines.append(f"f {a + v_offset} {b + v_offset} {c + v_offset}")
        v_offset += len(part["vertices"])

    out_obj.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_obj


def _build_chair_parts_m() -> list[dict[str, Any]]:
    """Build a 6-part chair in meters (450 x 450 x 900 mm): 4 legs + seat + backrest."""
    # Legs: 0.05 x 0.05 x 0.45 m, corners of a 0.45 x 0.45 m footprint offset by (1.0, 2.0, 0.5)
    ox, oy, oz = 1.0, 2.0, 0.5
    specs = [
        ("Leg_FL", (ox + 0.00, oy + 0.00, oz + 0.00), (0.05, 0.05, 0.45), "Oak_Wood", 0),
        ("Leg_FR", (ox + 0.40, oy + 0.00, oz + 0.00), (0.05, 0.05, 0.45), "Oak_Wood", 0),
        ("Leg_BL", (ox + 0.00, oy + 0.40, oz + 0.00), (0.05, 0.05, 0.45), "Oak_Wood", 0),
        ("Leg_BR", (ox + 0.40, oy + 0.40, oz + 0.00), (0.05, 0.05, 0.45), "Oak_Wood", 0),
        ("Seat", (ox + 0.00, oy + 0.00, oz + 0.45), (0.45, 0.45, 0.04), "Seat_Fabric", 1),
        ("Backrest", (ox + 0.00, oy + 0.41, oz + 0.49), (0.45, 0.04, 0.41), "Oak_Wood", 0),
    ]
    parts = []
    for name, (x0, y0, z0), (dx, dy, dz), mat_name, mat_idx in specs:
        verts, tris = _box_mesh(x0, y0, z0, dx, dy, dz)
        parts.append(
            {
                "name": name,
                "vertices": verts,
                "triangles": tris,
                "material": mat_name,
                "material_idx": mat_idx,
            }
        )
    return parts


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _count_soft_and_sharp_edges(skp_path: pathlib.Path) -> tuple[int, int, int]:
    """Parse *skp_path* with OpenSKP and return (total_edges, soft_edges, sharp_edges) on the component."""
    model = openskp.SkpFile(str(skp_path)).parse()
    defs = list(model.definitions.values())
    assert len(defs) == 1
    comp = defs[0]
    edges = list(comp.edges.values()) if isinstance(comp.edges, dict) else list(comp.edges)
    soft = sum(1 for e in edges if e.soft and e.smooth)
    sharp = sum(1 for e in edges if not e.soft and not e.smooth)
    return len(edges), soft, sharp


# ---------------------------------------------------------------------------
# 1. Cube: GLB (Y-up meters) & OBJ (Z-up with cm override + MTL colour)
# ---------------------------------------------------------------------------


def test_import_cube_glb_and_obj_with_unit_override(tmp_path: pathlib.Path):
    # Offset 1m cube in Z-up -> converted to glTF Y-up
    v_z, tris = _box_mesh(2.0, 4.0, 1.0, 1.0, 1.0, 1.0)
    glb_path = _write_glb(
        tmp_path / "unit_cube.glb",
        [{"name": "Cube", "vertices": _z_up_to_y_up(v_z), "triangles": tris, "material": 0}],
        materials=[
            {
                "name": "Clay_Red",
                "pbrMetallicRoughness": {"baseColorFactor": [0.8, 0.2, 0.1, 1.0]},
            }
        ],
    )
    out_glb_skp = tmp_path / "cube_from_glb.skp"
    res = file_import_mesh(str(glb_path), str(out_glb_skp))
    assert "error" not in res, res
    assert res["status"] == "imported"
    assert res["source_format"] == "glb"
    assert res["assumed_input_units"] == "m"
    assert res["input_units_used"] == "m"
    assert res["up_axis_used"] == "y"
    assert res["origin_placement"] == "bottom_center"
    assert res["counts"]["input_triangles"] == 12
    assert res["counts"]["output_faces"] == 6
    assert res["counts"]["softened_edges"] == 0
    assert res["materials"] == ["Clay_Red"]

    b = res["bounds_mm"]
    assert b["min"] == pytest.approx([-500.0, -500.0, 0.0], abs=0.05)
    assert b["max"] == pytest.approx([500.0, 500.0, 1000.0], abs=0.05)
    assert b["size"] == pytest.approx([1000.0, 1000.0, 1000.0], abs=0.05)

    # Read back with SAIE file_info & file_inspect
    info = file_info(str(out_glb_skp))
    assert info["counts"]["component_definitions"] == 1
    assert info["counts"]["instances"] == 1
    assert info["counts"]["faces"] == 6
    assert info["bounds_mm"]["min"] == pytest.approx([-500.0, -500.0, 0.0], abs=0.05)
    assert info["bounds_mm"]["max"] == pytest.approx([500.0, 500.0, 1000.0], abs=0.05)

    insp = file_inspect(str(out_glb_skp), target="unit_cube")
    assert insp["is_solid"] is True
    assert insp["volume_m3"] == pytest.approx(1.0, abs=1e-4)
    assert insp["materials"][0]["name"] == "Clay_Red"
    assert insp["materials"][0]["rgb"] == [204, 51, 26]

    total_e, soft_e, sharp_e = _count_soft_and_sharp_edges(out_glb_skp)
    assert (total_e, soft_e, sharp_e) == (12, 0, 12)

    # OBJ cube authored in centimetres (100 x 100 x 100 cm) with explicit input_units="cm" override
    v_cm, tris_cm = _box_mesh(10.0, 20.0, 30.0, 100.0, 100.0, 100.0)
    obj_path = _write_obj_and_mtl(
        tmp_path / "cube_cm.obj",
        [{"vertices": v_cm, "triangles": tris_cm, "material": "Steel_Blue"}],
        materials={"Steel_Blue": ((50 / 255.0, 120 / 255.0, 210 / 255.0), 1.0)},
    )
    out_obj_skp = tmp_path / "cube_from_obj.skp"
    res_obj = file_import_mesh(
        str(obj_path), str(out_obj_skp), input_units="cm", component_name="SteelCube"
    )
    assert "error" not in res_obj, res_obj
    assert res_obj["assumed_input_units"] == "m"
    assert res_obj["input_units_used"] == "cm"
    assert res_obj["up_axis_used"] == "z"
    assert res_obj["component_name"] == "SteelCube"
    assert res_obj["counts"]["output_faces"] == 6
    assert res_obj["bounds_mm"]["size"] == pytest.approx([1000.0, 1000.0, 1000.0], abs=0.05)
    assert res_obj["bounds_mm"]["min"] == pytest.approx([-500.0, -500.0, 0.0], abs=0.05)

    insp_obj = file_inspect(str(out_obj_skp), target="SteelCube")
    assert insp_obj["is_solid"] is True
    assert insp_obj["volume_m3"] == pytest.approx(1.0, abs=1e-4)
    assert insp_obj["materials"][0]["name"] == "Steel_Blue"
    assert insp_obj["materials"][0]["rgb"] == [50, 120, 210]


# ---------------------------------------------------------------------------
# 2. Cylinder: coplanar caps/sides merged + dihedral edge softening threshold
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["vff", "classic"])
def test_import_cylinder_merges_faces_and_softens_curved_edges(tmp_path: pathlib.Path, fmt: str):
    # 24-sided cylinder: radius 0.25m, height 1.0m (96 tris -> 26 faces; vertical dihedral = 15 deg)
    v_z, tris = _cylinder_mesh(radius=0.25, height=1.0, segments=24, offset=(0.7, -0.3, 0.4))
    glb_path = _write_glb(
        tmp_path / f"cyl_{fmt}.glb",
        [{"name": "Cylinder", "vertices": _z_up_to_y_up(v_z), "triangles": tris, "material": 0}],
        materials=[
            {
                "name": "Brushed_Aluminum",
                "pbrMetallicRoughness": {"baseColorFactor": [0.75, 0.78, 0.82, 1.0]},
            }
        ],
    )
    out_skp = tmp_path / f"cyl_{fmt}.skp"
    res = file_import_mesh(str(glb_path), str(out_skp), soften_angle_deg=20.0, format=fmt)
    assert "error" not in res, res
    assert res["counts"]["input_triangles"] == 96
    assert res["counts"]["output_faces"] == 26  # 1 top 24-gon + 1 bottom 24-gon + 24 side quads
    assert res["counts"]["softened_edges"] == 24  # 24 vertical edges (15 deg <= 20 deg)
    assert res["bounds_mm"]["min"] == pytest.approx([-250.0, -250.0, 0.0], abs=0.1)
    assert res["bounds_mm"]["max"] == pytest.approx([250.0, 250.0, 1000.0], abs=0.1)
    assert res["bounds_mm"]["size"] == pytest.approx([500.0, 500.0, 1000.0], abs=0.1)

    total_e, soft_e, sharp_e = _count_soft_and_sharp_edges(out_skp)
    assert total_e == 72  # 24 top rim + 24 bottom rim + 24 vertical edges
    assert soft_e == 24
    assert sharp_e == 48

    insp = file_inspect(str(out_skp), target=f"cyl_{fmt}")
    assert insp["counts"]["faces"] == 26
    assert insp["is_solid"] is True
    expected_vol_m3 = 0.5 * 24 * (0.25**2) * math.sin(2.0 * math.pi / 24) * 1.0
    assert insp["volume_m3"] == pytest.approx(expected_vol_m3, abs=1e-4)

    # Lowering soften_angle_deg below 15 deg keeps all 72 edges sharp
    out_sharp = tmp_path / f"cyl_sharp_{fmt}.skp"
    res_sharp = file_import_mesh(str(glb_path), str(out_sharp), soften_angle_deg=10.0, format=fmt)
    assert res_sharp["counts"]["output_faces"] == 26
    assert res_sharp["counts"]["softened_edges"] == 0
    assert _count_soft_and_sharp_edges(out_sharp) == (72, 0, 72)


# ---------------------------------------------------------------------------
# 3. Chair-like shape: multi-part, node transforms, multi-material, attributes
# ---------------------------------------------------------------------------


def test_import_chair_multi_part_materials_and_attributes(tmp_path: pathlib.Path):
    chair_parts = _build_chair_parts_m()

    # GLB with a root node translation (1.0, 0.5, -2.0) to exercise glTF node transforms
    glb_parts = []
    for p in chair_parts:
        # Express each part locally relative to (1.0, 2.0, 0.5) and re-apply via node translation
        shifted = [(x - 1.0, y - 2.0, z - 0.5) for x, y, z in p["vertices"]]
        glb_parts.append(
            {
                "name": p["name"],
                "vertices": _z_up_to_y_up(shifted),
                "triangles": p["triangles"],
                "material": p["material_idx"],
                "translation": [1.0, 0.5, -2.0],
            }
        )
    glb_mats = [
        {
            "name": "Oak_Wood",
            "pbrMetallicRoughness": {
                "baseColorFactor": [180 / 255.0, 130 / 255.0, 80 / 255.0, 1.0]
            },
        },
        {
            "name": "Seat_Fabric",
            "pbrMetallicRoughness": {
                "baseColorFactor": [60 / 255.0, 95 / 255.0, 145 / 255.0, 0.85]
            },
        },
    ]
    chair_glb = _write_glb(tmp_path / "dining_chair.glb", glb_parts, materials=glb_mats)
    chair_glb_skp = tmp_path / "dining_chair_glb.skp"

    attrs = {"saie_source": {"licence": "CC0", "author": "TestMaker"}}
    res_glb = file_import_mesh(str(chair_glb), str(chair_glb_skp), attributes=attrs)
    assert "error" not in res_glb, res_glb
    assert res_glb["counts"]["input_triangles"] == 72
    assert res_glb["counts"]["output_faces"] == 36
    assert res_glb["counts"]["softened_edges"] == 0
    assert set(res_glb["materials"]) == {"Oak_Wood", "Seat_Fabric"}
    assert res_glb["bounds_mm"]["min"] == pytest.approx([-225.0, -225.0, 0.0], abs=0.1)
    assert res_glb["bounds_mm"]["max"] == pytest.approx([225.0, 225.0, 900.0], abs=0.1)
    assert res_glb["bounds_mm"]["size"] == pytest.approx([450.0, 450.0, 900.0], abs=0.1)

    insp = file_inspect(str(chair_glb_skp), target="dining_chair")
    assert insp["counts"]["faces"] == 36
    mats_by_name = {m["name"]: m for m in insp["materials"]}
    assert mats_by_name["Oak_Wood"]["rgb"] == [180, 130, 80]
    assert mats_by_name["Seat_Fabric"]["rgb"] == [60, 95, 145]
    assert mats_by_name["Seat_Fabric"]["opacity"] == pytest.approx(0.85, abs=0.01)
    assert insp["attribute_dictionaries"]["definition"]["saie_source"]["licence"] == "CC0"
    assert insp["attribute_dictionaries"]["definition"]["saie_source"]["author"] == "TestMaker"
    assert insp["attribute_dictionaries"]["instance"]["saie_source"]["licence"] == "CC0"

    # Same chair as OBJ + MTL
    chair_obj = _write_obj_and_mtl(
        tmp_path / "dining_chair.obj",
        chair_parts,
        materials={
            "Oak_Wood": ((180 / 255.0, 130 / 255.0, 80 / 255.0), 1.0),
            "Seat_Fabric": ((60 / 255.0, 95 / 255.0, 145 / 255.0), 0.85),
        },
    )
    chair_obj_skp = tmp_path / "dining_chair_obj.skp"
    res_obj = file_import_mesh(str(chair_obj), str(chair_obj_skp))
    assert "error" not in res_obj, res_obj
    assert res_obj["counts"]["output_faces"] == 36
    assert res_obj["bounds_mm"]["size"] == pytest.approx([450.0, 450.0, 900.0], abs=0.1)
    assert set(res_obj["materials"]) == {"Oak_Wood", "Seat_Fabric"}


def test_import_coplanar_face_with_hole_and_glb_roundtrip(tmp_path: pathlib.Path):
    """Coplanar triangles around an opening merge into 1 face with 1 hole; GLB export round-trips."""
    from su_mcp_bridge.core.file_mode import file_export

    # Flat 2m x 2m plate with a 1m x 1m centre cutout, triangulated into 8 coplanar triangles
    verts = [
        (0.0, 0.0, 0.0),  # 0 outer BL
        (2.0, 0.0, 0.0),  # 1 outer BR
        (2.0, 2.0, 0.0),  # 2 outer TR
        (0.0, 2.0, 0.0),  # 3 outer TL
        (0.5, 0.5, 0.0),  # 4 inner BL
        (1.5, 0.5, 0.0),  # 5 inner BR
        (1.5, 1.5, 0.0),  # 6 inner TR
        (0.5, 1.5, 0.0),  # 7 inner TL
    ]
    tris = [
        (0, 1, 5),
        (0, 5, 4),
        (1, 2, 6),
        (1, 6, 5),
        (2, 3, 7),
        (2, 7, 6),
        (3, 0, 4),
        (3, 4, 7),
    ]
    plate_obj = _write_obj_and_mtl(
        tmp_path / "plate_hole.obj", [{"vertices": verts, "triangles": tris}]
    )
    plate_skp = tmp_path / "plate_hole.skp"
    res = file_import_mesh(str(plate_obj), str(plate_skp))
    assert "error" not in res, res
    assert res["counts"]["input_triangles"] == 8
    assert res["counts"]["output_faces"] == 1
    insp = file_inspect(str(plate_skp), target="plate_hole")
    # Net area: 2m*2m - 1m*1m = 3.0 m2
    assert insp["totals"]["face_area_m2"] == pytest.approx(3.0, abs=1e-4)

    # Round-trip: OpenSKP's GLB exporter emits separate front & back primitives (16 tris -> 2 faces)
    rt_glb = tmp_path / "plate_rt.glb"
    exp = file_export(str(plate_skp), format="glb", out_path=str(rt_glb), units="mm")
    assert "error" not in exp, exp
    rt_skp = tmp_path / "plate_rt.skp"
    res_rt = file_import_mesh(str(rt_glb), str(rt_skp), input_units="mm")
    assert "error" not in res_rt, res_rt
    assert res_rt["counts"]["input_triangles"] == 16
    assert res_rt["counts"]["output_faces"] == 2
    assert res_rt["bounds_mm"]["size"] == pytest.approx([2000.0, 2000.0, 0.0], abs=0.2)


# ---------------------------------------------------------------------------
# 4. Options (`merge_coplanar=False`, `center_bottom=False`) & guards
# ---------------------------------------------------------------------------


def test_import_options_overwrite_protection_and_validation(tmp_path: pathlib.Path):
    v_z, tris = _box_mesh(1.0, 2.0, 3.0, 0.5, 0.5, 0.5)
    obj_path = _write_obj_and_mtl(tmp_path / "box.obj", [{"vertices": v_z, "triangles": tris}])

    # merge_coplanar=False keeps all 12 triangles; center_bottom=False preserves [1000..1500] bounds
    out_raw = tmp_path / "box_raw.skp"
    res_raw = file_import_mesh(
        str(obj_path), str(out_raw), merge_coplanar=False, center_bottom=False
    )
    assert "error" not in res_raw, res_raw
    assert res_raw["counts"]["output_faces"] == 12
    assert res_raw["origin_placement"] == "original"
    assert res_raw["bounds_mm"]["min"] == pytest.approx([1000.0, 2000.0, 3000.0], abs=0.05)

    # Never overwrite existing out_skp by default (SHA-256 stays identical)
    sha_before = hashlib.sha256(out_raw.read_bytes()).hexdigest()
    err_ow = file_import_mesh(str(obj_path), str(out_raw))
    assert "error" in err_ow and "overwrite" in err_ow["error"].lower()
    assert hashlib.sha256(out_raw.read_bytes()).hexdigest() == sha_before

    # Explicit overwrite=True succeeds
    res_ow = file_import_mesh(str(obj_path), str(out_raw), overwrite=True)
    assert "error" not in res_ow and res_ow["counts"]["output_faces"] == 6

    # Validation errors
    assert "error" in file_import_mesh("", str(tmp_path / "a.skp"))
    assert "error" in file_import_mesh(str(obj_path), "")
    assert "error" in file_import_mesh(str(tmp_path / "missing.glb"), str(tmp_path / "a.skp"))
    bad_ext = tmp_path / "mesh.stl"
    bad_ext.write_text("solid x\nendsolid x\n", encoding="utf-8")
    assert "error" in file_import_mesh(str(bad_ext), str(tmp_path / "a.skp"))
    assert "error" in file_import_mesh(str(obj_path), str(tmp_path / "not_skp.glb"))
    assert "error" in file_import_mesh(str(obj_path), str(tmp_path / "u.skp"), input_units="km")
    assert "error" in file_import_mesh(str(obj_path), str(tmp_path / "u.skp"), up_axis="x")
    assert "error" in file_import_mesh(
        str(obj_path), str(tmp_path / "u.skp"), soften_angle_deg=-1.0
    )

    bad_glb = tmp_path / "corrupt.glb"
    bad_glb.write_bytes(b"NOT_A_GLB_FILE_AT_ALL")
    assert "error" in file_import_mesh(str(bad_glb), str(tmp_path / "bad.skp"))


def test_import_gltf_external_bin_and_refuses_unsupported_features(tmp_path: pathlib.Path):
    """External .gltf + .bin imports cleanly; Draco, meshopt, skins, and morph targets are refused."""
    v_z, tris = _box_mesh(0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    pos = np.asarray(_z_up_to_y_up(v_z), dtype="<f4")
    idx = np.asarray(tris, dtype="<u4").reshape(-1)
    bin_bytes = pos.tobytes() + idx.tobytes()
    (tmp_path / "cube.bin").write_bytes(bin_bytes)

    base_gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0}, "indices": 1, "mode": 4, "material": 0}
                ]
            }
        ],
        "materials": [
            {
                "name": "Textured_Wood",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.7, 0.5, 0.3, 1.0],
                    "baseColorTexture": {"index": 0},
                },
            }
        ],
        "buffers": [{"byteLength": len(bin_bytes), "uri": "cube.bin"}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos.tobytes())},
            {"buffer": 0, "byteOffset": len(pos.tobytes()), "byteLength": len(idx.tobytes())},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3"},
            {"bufferView": 1, "componentType": 5125, "count": len(idx), "type": "SCALAR"},
        ],
    }

    # Valid .gltf + .bin imports cleanly and emits texture warning
    valid_gltf = tmp_path / "cube.gltf"
    valid_gltf.write_text(json.dumps(base_gltf), encoding="utf-8")
    out_skp = tmp_path / "cube_gltf.skp"
    res = file_import_mesh(str(valid_gltf), str(out_skp))
    assert "error" not in res, res
    assert res["source_format"] == "gltf"
    assert res["counts"]["output_faces"] == 6
    assert any("baseColorTexture" in w for w in res["warnings"])

    # 1. Refuse KHR_draco_mesh_compression
    draco_gltf = json.loads(json.dumps(base_gltf))
    draco_gltf["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    p_draco = tmp_path / "draco.gltf"
    p_draco.write_text(json.dumps(draco_gltf), encoding="utf-8")
    err_draco = file_import_mesh(str(p_draco), str(tmp_path / "draco.skp"))
    assert "error" in err_draco and "KHR_draco_mesh_compression" in err_draco["error"]

    # 2. Refuse EXT_meshopt_compression on bufferView
    meshopt_gltf = json.loads(json.dumps(base_gltf))
    meshopt_gltf["bufferViews"][0]["extensions"] = {"EXT_meshopt_compression": {}}
    p_meshopt = tmp_path / "meshopt.gltf"
    p_meshopt.write_text(json.dumps(meshopt_gltf), encoding="utf-8")
    err_meshopt = file_import_mesh(str(p_meshopt), str(tmp_path / "meshopt.skp"))
    assert "error" in err_meshopt and "EXT_meshopt_compression" in err_meshopt["error"]

    # 3. Refuse skinned/rigged meshes
    skin_gltf = json.loads(json.dumps(base_gltf))
    skin_gltf["skins"] = [{"joints": [0]}]
    p_skin = tmp_path / "skin.gltf"
    p_skin.write_text(json.dumps(skin_gltf), encoding="utf-8")
    err_skin = file_import_mesh(str(p_skin), str(tmp_path / "skin.skp"))
    assert "error" in err_skin and "skin" in err_skin["error"].lower()

    # 4. Refuse morph targets
    morph_gltf = json.loads(json.dumps(base_gltf))
    morph_gltf["meshes"][0]["primitives"][0]["targets"] = [{"POSITION": 0}]
    p_morph = tmp_path / "morph.gltf"
    p_morph.write_text(json.dumps(morph_gltf), encoding="utf-8")
    err_morph = file_import_mesh(str(p_morph), str(tmp_path / "morph.skp"))
    assert "error" in err_morph and "morph" in err_morph["error"].lower()


# ---------------------------------------------------------------------------
# 5. Offline MCP tool (direct + stdio) and `saie file import-mesh` CLI
# ---------------------------------------------------------------------------


def test_file_import_mesh_mcp_direct_and_cli_offline(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    v_z, tris = _box_mesh(0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    glb_path = _write_glb(
        tmp_path / "cube.glb",
        [{"vertices": _z_up_to_y_up(v_z), "triangles": tris}],
    )

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Offline file_import_mesh touched WebSocket bridge!")

    monkeypatch.setattr(mcp_server_mod, "_get_client", _forbid)
    monkeypatch.setattr(mcp_server_mod, "_call", _forbid)

    out_mcp = tmp_path / "mcp_cube.skp"
    res = json.loads(mcp_server_mod.file_import_mesh(str(glb_path), str(out_mcp)))
    assert "error" not in res and res["counts"]["output_faces"] == 6

    # CLI with dead port
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())
    out_cli = tmp_path / "cli_cube.skp"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "import-mesh",
            str(glb_path),
            str(out_cli),
            "--name",
            "CliCube",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    cli_data = json.loads(proc.stdout)
    assert cli_data["component_name"] == "CliCube"
    assert cli_data["counts"]["output_faces"] == 6

    # Second CLI call without --overwrite exits non-zero
    proc_ow = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "import-mesh",
            str(glb_path),
            str(out_cli),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc_ow.returncode != 0
    assert "overwrite" in proc_ow.stderr.lower()


def test_file_import_mesh_mcp_stdio_offline(tmp_path: pathlib.Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    v_z, tris = _cylinder_mesh(radius=0.2, height=0.8, segments=16)
    obj_path = _write_obj_and_mtl(tmp_path / "post.obj", [{"vertices": v_z, "triangles": tris}])
    out_skp = tmp_path / "post.skp"

    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env | {"SAIE_MCP_TOOLS": "all"},
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            assert "file_import_mesh" in names

            res = await session.call_tool(
                "file_import_mesh",
                {"mesh_path": str(obj_path), "out_skp": str(out_skp), "soften_angle_deg": 25.0},
            )
            data = json.loads(res.content[0].text)
            assert data["status"] == "imported"
            assert data["counts"]["output_faces"] == 18  # 2 caps + 16 sides
            assert data["counts"]["softened_edges"] == 16  # 22.5 deg <= 25 deg

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 6. SketchUp 2025 SketchUpAPI.dll ctypes verification (when installed)
# ---------------------------------------------------------------------------


def test_imported_meshes_open_in_sketchup_c_api_if_installed(tmp_path: pathlib.Path):
    """Verify cube, cylinder, and chair .skp outputs open cleanly in SketchUp 2025's C API."""
    if sys.platform != "win32" or not SKETCHUP_API_DLL.is_file():
        pytest.skip("SketchUp 2025 SketchUpAPI.dll not installed on this runner")

    # Build cube, cylinder, and chair meshes and import them
    v_cube, t_cube = _box_mesh(1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
    cube_glb = _write_glb(
        tmp_path / "cube.glb", [{"vertices": _z_up_to_y_up(v_cube), "triangles": t_cube}]
    )
    cube_skp = tmp_path / "cube.skp"
    assert "error" not in file_import_mesh(str(cube_glb), str(cube_skp))

    v_cyl, t_cyl = _cylinder_mesh(radius=0.25, height=1.0, segments=24)
    cyl_glb = _write_glb(
        tmp_path / "cyl.glb", [{"vertices": _z_up_to_y_up(v_cyl), "triangles": t_cyl}]
    )
    cyl_skp = tmp_path / "cyl.skp"
    assert "error" not in file_import_mesh(str(cyl_glb), str(cyl_skp), soften_angle_deg=20.0)

    chair_obj = _write_obj_and_mtl(
        tmp_path / "chair.obj",
        _build_chair_parts_m(),
        materials={
            "Oak_Wood": ((0.7, 0.5, 0.3), 1.0),
            "Seat_Fabric": ((0.2, 0.4, 0.6), 0.85),
        },
    )
    chair_skp = tmp_path / "chair.skp"
    assert "error" not in file_import_mesh(str(chair_obj), str(chair_skp))

    # Open all three with SketchUpAPI.dll via ctypes (no SketchUp GUI)
    su = ctypes.CDLL(str(SKETCHUP_API_DLL))

    class SURef(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p)]

    su.SUInitialize.restype = None
    su.SUTerminate.restype = None
    su.SUModelCreateFromFileWithStatus.argtypes = [
        ctypes.POINTER(SURef),
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    su.SUModelCreateFromFileWithStatus.restype = ctypes.c_int
    su.SUModelGetNumComponentDefinitions.argtypes = [SURef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUModelGetNumComponentDefinitions.restype = ctypes.c_int
    su.SUModelGetComponentDefinitions.argtypes = [
        SURef,
        ctypes.c_size_t,
        ctypes.POINTER(SURef),
        ctypes.POINTER(ctypes.c_size_t),
    ]
    su.SUModelGetComponentDefinitions.restype = ctypes.c_int
    su.SUComponentDefinitionGetEntities.argtypes = [SURef, ctypes.POINTER(SURef)]
    su.SUComponentDefinitionGetEntities.restype = ctypes.c_int
    su.SUEntitiesGetNumFaces.argtypes = [SURef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUEntitiesGetNumFaces.restype = ctypes.c_int
    su.SUEntitiesGetNumEdges.argtypes = [SURef, ctypes.c_bool, ctypes.POINTER(ctypes.c_size_t)]
    su.SUEntitiesGetNumEdges.restype = ctypes.c_int
    su.SUEntitiesGetEdges.argtypes = [
        SURef,
        ctypes.c_bool,
        ctypes.c_size_t,
        ctypes.POINTER(SURef),
        ctypes.POINTER(ctypes.c_size_t),
    ]
    su.SUEntitiesGetEdges.restype = ctypes.c_int
    su.SUEdgeGetSoft.argtypes = [SURef, ctypes.POINTER(ctypes.c_bool)]
    su.SUEdgeGetSoft.restype = ctypes.c_int
    su.SUEdgeGetSmooth.argtypes = [SURef, ctypes.POINTER(ctypes.c_bool)]
    su.SUEdgeGetSmooth.restype = ctypes.c_int
    su.SUModelGetEntities.argtypes = [SURef, ctypes.POINTER(SURef)]
    su.SUModelGetEntities.restype = ctypes.c_int
    su.SUEntitiesGetNumInstances.argtypes = [SURef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUEntitiesGetNumInstances.restype = ctypes.c_int
    su.SUModelRelease.argtypes = [ctypes.POINTER(SURef)]
    su.SUModelRelease.restype = ctypes.c_int

    expected_specs = [
        # (path, expected_faces, expected_edges, expected_soft_edges)
        (cube_skp, 6, 12, 0),
        (cyl_skp, 26, 72, 24),
        # 6 prisms * 12 edges - 1 edge shared between seat top-back & backrest bottom-back = 71
        (chair_skp, 36, 71, 0),
    ]

    su.SUInitialize()
    try:
        for skp_file, exp_faces, exp_edges, exp_soft in expected_specs:
            model = SURef()
            load_status = ctypes.c_int(-1)
            rc = su.SUModelCreateFromFileWithStatus(
                ctypes.byref(model),
                str(skp_file).encode("utf-8"),
                ctypes.byref(load_status),
            )
            assert rc == 0 and load_status.value == 0, (
                f"{skp_file.name}: rc={rc}, status={load_status.value}"
            )

            n_defs = ctypes.c_size_t(0)
            assert su.SUModelGetNumComponentDefinitions(model, ctypes.byref(n_defs)) == 0
            assert n_defs.value == 1

            defs = (SURef * 1)()
            got = ctypes.c_size_t(0)
            assert su.SUModelGetComponentDefinitions(model, 1, defs, ctypes.byref(got)) == 0
            assert got.value == 1

            def_ents = SURef()
            assert su.SUComponentDefinitionGetEntities(defs[0], ctypes.byref(def_ents)) == 0
            n_faces = ctypes.c_size_t(0)
            assert su.SUEntitiesGetNumFaces(def_ents, ctypes.byref(n_faces)) == 0
            assert n_faces.value == exp_faces, (
                f"{skp_file.name}: SketchUp C API reported {n_faces.value} faces, expected {exp_faces}"
            )

            n_edges = ctypes.c_size_t(0)
            assert su.SUEntitiesGetNumEdges(def_ents, False, ctypes.byref(n_edges)) == 0
            assert n_edges.value == exp_edges
            edges_arr = (SURef * n_edges.value)()
            got_e = ctypes.c_size_t(0)
            assert (
                su.SUEntitiesGetEdges(
                    def_ents, False, n_edges.value, edges_arr, ctypes.byref(got_e)
                )
                == 0
            )
            soft_cnt = 0
            smooth_cnt = 0
            for idx in range(got_e.value):
                is_soft = ctypes.c_bool(False)
                is_smooth = ctypes.c_bool(False)
                assert su.SUEdgeGetSoft(edges_arr[idx], ctypes.byref(is_soft)) == 0
                assert su.SUEdgeGetSmooth(edges_arr[idx], ctypes.byref(is_smooth)) == 0
                if is_soft.value:
                    soft_cnt += 1
                if is_smooth.value:
                    smooth_cnt += 1
            assert soft_cnt == exp_soft and smooth_cnt == exp_soft, (
                f"{skp_file.name}: soft={soft_cnt}, smooth={smooth_cnt}, expected {exp_soft}"
            )

            root_ents = SURef()
            assert su.SUModelGetEntities(model, ctypes.byref(root_ents)) == 0
            n_insts = ctypes.c_size_t(0)
            assert su.SUEntitiesGetNumInstances(root_ents, ctypes.byref(n_insts)) == 0
            assert n_insts.value == 1

            assert su.SUModelRelease(ctypes.byref(model)) == 0
    finally:
        su.SUTerminate()
