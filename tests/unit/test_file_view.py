"""tests/unit/test_file_view.py — Pixel-level proof tests for offline file_view(path, view).

Verifies:
- Exact projected corner pixel positions for boxes of known size across cardinal and
  all 8 isometric parallel-projection views.
- Per-pixel depth-buffer occlusion (box-in-front-of-box AND interlocking crossed plates
  that triangle sorting cannot render correctly).
- Front vs back material colours on single-sided faces.
- Depth-tested transparency (blending in front of opaque geometry, hidden behind it).
- Mirrored component transforms (det(M) < 0) preserving outward front material & shading.
- Section-plane clipping (cut_z_mm and cut_plane) revealing interior and wall openings.
- Hidden entities and hidden tags omitted by default and shown when include_hidden=True.
- Saved SketchUp scenes (`scene=...`) applying `hidden_layers` and saved cameras
  (perspective & parallel `ortho_height`) as well as `view` + `scene` combinations.
- Explicit `hide_tags` exclusion (including nested child tags and CLI `--hide-tag`).
- Isolation and tight zoom by component target or tag.
- Immunity to openskp #903 (nested parts under far-away rotated components).
- Triangle-limit refusal and validation errors.
- Offline MCP stdio (inline PNG ImageContent + TextContent with overall_dimensions_mm)
  and `saie file view` CLI.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import os
import pathlib
import socket
import subprocess
import sys
from typing import Any

import numpy as np
import pytest
from PIL import Image

from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.file_view import SUPPORTED_VIEWS, file_view
from su_mcp_bridge.mcp_server import server as mcp_server_mod

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _box_faces(
    x0: float,
    y0: float,
    z0: float,
    x1: float,
    y1: float,
    z1: float,
    *,
    material: str | None = None,
    back_material: str | None = None,
    tag: str | None = None,
) -> list[dict[str, Any]]:
    """Return 6 outward-facing (CCW) faces for an axis-aligned box."""
    quads = [
        # Bottom (-Z)
        [[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]],
        # Top (+Z)
        [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]],
        # South / Front (-Y)
        [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]],
        # North / Back (+Y)
        [[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]],
        # West / Left (-X)
        [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]],
        # East / Right (+X)
        [[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]],
    ]
    out: list[dict[str, Any]] = []
    for pts in quads:
        f: dict[str, Any] = {"points": pts}
        if material is not None:
            f["material"] = material
        if back_material is not None:
            f["back_material"] = back_material
        if tag is not None:
            f["tag"] = tag
        out.append(f)
    return out


def _project_point(
    camera: dict[str, Any], pt_mm: tuple[float, float, float]
) -> tuple[float, float]:
    right = np.array(camera["right"], dtype=np.float64)
    up = np.array(camera["up"], dtype=np.float64)
    p = np.array(pt_mm, dtype=np.float64)
    u = float(np.dot(p, right))
    v = float(np.dot(p, up))
    cx, cy = camera["center_px"]
    mu, mv = camera["center_uv_mm"]
    s = float(camera["scale_px_per_mm"])
    return cx + (u - mu) * s, cy - (v - mv) * s


def _png_array(res: dict[str, Any]) -> np.ndarray:
    img = Image.open(io.BytesIO(res["png_bytes"])).convert("RGB")
    return np.asarray(img, dtype=np.uint8)


# ---------------------------------------------------------------------------
# 1. Exact corner pixel positions across cardinal & all 8 isometric views
# ---------------------------------------------------------------------------


def test_known_box_corner_pixel_positions_and_all_views(tmp_path: pathlib.Path):
    """Verify projected corner pixel positions and overall dimensions across every preset."""
    skp = tmp_path / "known_box.skp"
    plan = {
        "units": "mm",
        "materials": [{"name": "PureRed", "color": [230, 30, 30]}],
        "definitions": [
            {
                "name": "Box1000x600x400",
                "faces": _box_faces(0, 0, 0, 1000, 600, 400, material="PureRed"),
            }
        ],
        "instances": [
            {"definition": "Box1000x600x400", "name": "MainBox", "translation": [0, 0, 0]}
        ],
    }
    assert "error" not in file_build(plan, out_path=str(skp))

    bg = np.array([255, 255, 255], dtype=np.uint8)
    corners = [(x, y, z) for x in (0.0, 1000.0) for y in (0.0, 600.0) for z in (0.0, 400.0)]

    # Check cardinal views (exact rectangular pixel footprints)
    for view_name in ("top", "bottom", "front", "back", "left", "right"):
        res = file_view(
            str(skp),
            view=view_name,
            width=400,
            height=300,
            show_dimensions=False,
            show_edges=False,
            background="#ffffff",
            return_bytes=True,
        )
        assert "error" not in res, res
        assert res["overall_dimensions_mm"] == {
            "width_mm": 1000.0,
            "depth_mm": 600.0,
            "height_mm": 400.0,
        }
        arr = _png_array(res)
        proj = [_project_point(res["camera"], c) for c in corners]
        xs = [p[0] for p in proj]
        ys = [p[1] for p in proj]
        exp_x0, exp_x1 = min(xs), max(xs)
        exp_y0, exp_y1 = min(ys), max(ys)

        non_bg = np.any(arr != bg, axis=2)
        ys_nz, xs_nz = np.nonzero(non_bg)
        assert ys_nz.size > 100
        # Rendered pixel bounding box must match projected corners within 1.5 px
        assert abs(float(xs_nz.min()) - exp_x0) <= 1.5
        assert abs(float(xs_nz.max()) - exp_x1) <= 1.5
        assert abs(float(ys_nz.min()) - exp_y0) <= 1.5
        assert abs(float(ys_nz.max()) - exp_y1) <= 1.5

        # Just inside each corner must be red-tinted; just outside (4 px) must be white bg
        for cx_px, cy_px in ((exp_x0 + 4, exp_y0 + 4), (exp_x1 - 4, exp_y1 - 4)):
            pix = arr[int(cy_px), int(cx_px)]
            assert int(pix[0]) > int(pix[1]) + 60 and int(pix[0]) > int(pix[2]) + 60
        assert np.array_equal(arr[max(0, int(exp_y0) - 4), int(0.5 * (exp_x0 + exp_x1))], bg)
        assert np.array_equal(arr[min(299, int(exp_y1) + 4), int(0.5 * (exp_x0 + exp_x1))], bg)

    # Check all 8 isometric corners render cleanly with projected hull matching rendered bbox
    iso_views = [v for v in SUPPORTED_VIEWS if v.startswith("iso_")]
    assert len(iso_views) == 8
    for view_name in iso_views:
        res = file_view(
            str(skp),
            view=view_name,
            width=360,
            height=280,
            show_dimensions=False,
            background="#ffffff",
            return_bytes=True,
        )
        assert "error" not in res, res
        arr = _png_array(res)
        proj = [_project_point(res["camera"], c) for c in corners]
        exp_x0, exp_x1 = min(p[0] for p in proj), max(p[0] for p in proj)
        exp_y0, exp_y1 = min(p[1] for p in proj), max(p[1] for p in proj)
        non_bg = np.any(arr != bg, axis=2)
        ys_nz, xs_nz = np.nonzero(non_bg)
        assert abs(float(xs_nz.min()) - exp_x0) <= 2.0
        assert abs(float(xs_nz.max()) - exp_x1) <= 2.0
        assert abs(float(ys_nz.min()) - exp_y0) <= 2.0
        assert abs(float(ys_nz.max()) - exp_y1) <= 2.0


# ---------------------------------------------------------------------------
# 2. Depth buffer occlusion (box-in-front AND interlocking crossed plates)
# ---------------------------------------------------------------------------


def test_depth_buffer_occlusion_boxes_and_interlocking_plates(tmp_path: pathlib.Path):
    """Verify per-pixel depth buffer hides back boxes and resolves interlocking plates."""
    # Case A: Small red box at Y=0..200 in front of large blue box at Y=500..700
    skp_boxes = tmp_path / "occlusion_boxes.skp"
    plan_boxes = {
        "units": "mm",
        "materials": [
            {"name": "Red", "color": [230, 30, 30]},
            {"name": "Blue", "color": [30, 60, 230]},
        ],
        "definitions": [
            {"name": "BackBlue", "faces": _box_faces(0, 500, 0, 1000, 700, 1000, material="Blue")},
            {"name": "FrontRed", "faces": _box_faces(300, 0, 300, 700, 200, 700, material="Red")},
        ],
        # Intentionally place BackBlue AFTER FrontRed to ensure depth buffer (not draw order) decides
        "instances": [
            {"definition": "FrontRed", "name": "RedBox", "translation": [0, 0, 0]},
            {"definition": "BackBlue", "name": "BlueBox", "translation": [0, 0, 0]},
        ],
    }
    assert "error" not in file_build(plan_boxes, out_path=str(skp_boxes))

    # Front view (-Y -> +Y): center sees Red; left/right flanks see Blue
    res_f = file_view(
        str(skp_boxes),
        view="front",
        width=400,
        height=400,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    arr_f = _png_array(res_f)
    cx, cy = _project_point(res_f["camera"], (500, 100, 500))
    lx, ly = _project_point(res_f["camera"], (100, 600, 500))
    p_center = arr_f[int(cy), int(cx)]
    p_flank = arr_f[int(ly), int(lx)]
    assert int(p_center[0]) > int(p_center[2]) + 80, f"Expected red in front center, got {p_center}"
    assert int(p_flank[2]) > int(p_flank[0]) + 80, f"Expected blue on flank, got {p_flank}"

    # Back view (+Y -> -Y): Blue completely hides Red at center
    res_b = file_view(
        str(skp_boxes),
        view="back",
        width=400,
        height=400,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    arr_b = _png_array(res_b)
    bcx, bcy = _project_point(res_b["camera"], (500, 600, 500))
    p_back = arr_b[int(bcy), int(bcx)]
    assert int(p_back[2]) > int(p_back[0]) + 80, f"Expected blue hiding red from back, got {p_back}"

    # Case B: Two intersecting tilted plates sharing the exact same centroid (triangle sorting fails!)
    skp_cross = tmp_path / "crossed_plates.skp"
    plan_cross = {
        "units": "mm",
        "materials": [
            {"name": "Red", "color": [230, 30, 30]},
            {"name": "Green", "color": [30, 210, 50]},
        ],
        "faces": [
            # Red plate slopes from Y=0 at X=0 to Y=1000 at X=1000 (closer on left X<500)
            {
                "points": [[0, 0, 0], [1000, 1000, 0], [1000, 1000, 800], [0, 0, 800]],
                "material": "Red",
                "back_material": "Red",
            },
            # Green plate slopes from Y=1000 at X=0 to Y=0 at X=1000 (closer on right X>500)
            {
                "points": [[0, 1000, 0], [1000, 0, 0], [1000, 0, 800], [0, 1000, 800]],
                "material": "Green",
                "back_material": "Green",
            },
        ],
    }
    assert "error" not in file_build(plan_cross, out_path=str(skp_cross))
    res_c = file_view(
        str(skp_cross),
        view="front",
        width=400,
        height=300,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    arr_c = _png_array(res_c)
    left_px = _project_point(res_c["camera"], (200, 200, 400))
    right_px = _project_point(res_c["camera"], (800, 200, 400))
    p_left = arr_c[int(left_px[1]), int(left_px[0])]
    p_right = arr_c[int(right_px[1]), int(right_px[0])]
    assert int(p_left[0]) > int(p_left[1]) + 60, f"Expected Red winning on left, got {p_left}"
    assert int(p_right[1]) > int(p_right[0]) + 60, f"Expected Green winning on right, got {p_right}"


# ---------------------------------------------------------------------------
# 3. Front vs back material colors, transparency, and mirrored component
# ---------------------------------------------------------------------------


def test_front_back_materials_transparency_and_mirrored_component(tmp_path: pathlib.Path):
    """Verify front/back face colors, alpha blending, and mirrored (det<0) components."""
    # A. Single planar face: front = Red (facing -Y), back = Blue (facing +Y)
    skp_fb = tmp_path / "front_back.skp"
    plan_fb = {
        "units": "mm",
        "materials": [
            {"name": "FrontRed", "color": [235, 30, 30]},
            {"name": "BackBlue", "color": [30, 50, 235]},
        ],
        "faces": [
            {
                # Right-hand rule: (1000,0,0) x (0,0,1000) = (0, -1, 0) => front faces -Y (front view)
                "points": [[0, 0, 0], [1000, 0, 0], [1000, 0, 1000], [0, 0, 1000]],
                "material": "FrontRed",
                "back_material": "BackBlue",
            }
        ],
    }
    assert "error" not in file_build(plan_fb, out_path=str(skp_fb))

    rf = file_view(
        str(skp_fb),
        view="front",
        width=240,
        height=240,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    rb = file_view(
        str(skp_fb),
        view="back",
        width=240,
        height=240,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    pf = _png_array(rf)[120, 120]
    pb = _png_array(rb)[120, 120]
    assert int(pf[0]) > int(pf[2]) + 80, f"Front view should show FrontRed, got {pf}"
    assert int(pb[2]) > int(pb[0]) + 80, f"Back view should show BackBlue, got {pb}"

    # B. Transparency: Cyan glass (opacity=0.45) at Y=0 in front of Red solid at Y=400
    skp_tr = tmp_path / "transparent.skp"
    plan_tr = {
        "units": "mm",
        "materials": [
            {"name": "RedSolid", "color": [240, 20, 20]},
            {"name": "GlassCyan", "color": [20, 220, 240], "opacity": 0.45},
        ],
        "faces": [
            {
                "points": [[0, 400, 0], [1000, 400, 0], [1000, 400, 1000], [0, 400, 1000]],
                "material": "RedSolid",
                "back_material": "RedSolid",
            },
            {
                "points": [[250, 0, 250], [750, 0, 250], [750, 0, 750], [250, 0, 750]],
                "material": "GlassCyan",
                "back_material": "GlassCyan",
            },
        ],
    }
    assert "error" not in file_build(plan_tr, out_path=str(skp_tr))

    # From front: glass is in front of red => blended pixel has BOTH strong R and strong B/G
    rt_f = file_view(
        str(skp_tr),
        view="front",
        width=300,
        height=300,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    assert rt_f["counts"]["transparent_triangles"] == 2
    arr_tf = _png_array(rt_f)
    p_blend = arr_tf[150, 150]
    p_unblended = arr_tf[150, 45]
    assert int(p_unblended[0]) > 150 and int(p_unblended[2]) < 40
    assert int(p_blend[0]) > 60 and int(p_blend[2]) > 50, (
        f"Expected cyan-over-red blend, got {p_blend}"
    )

    # From back: red is in front of glass => glass is hidden, center stays pure red
    rt_b = file_view(
        str(skp_tr),
        view="back",
        width=300,
        height=300,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    p_hidden_glass = _png_array(rt_b)[150, 150]
    assert int(p_hidden_glass[0]) > 150 and int(p_hidden_glass[2]) < 40

    # C. Mirrored component (scale=[-1, 1, 1], det(M) < 0): exterior stays Red (front), NOT Blue (back)
    skp_mir = tmp_path / "mirrored.skp"
    plan_mir = {
        "units": "mm",
        "materials": [
            {"name": "FrontRed", "color": [235, 30, 30]},
            {"name": "BackBlue", "color": [30, 50, 235]},
        ],
        "definitions": [
            {
                "name": "PaintedBox",
                "faces": _box_faces(
                    100, 0, 0, 600, 500, 500, material="FrontRed", back_material="BackBlue"
                ),
            }
        ],
        "instances": [
            {
                "definition": "PaintedBox",
                "name": "MirroredBox",
                "translation": [0, 0, 0],
                "scale": [-1.0, 1.0, 1.0],
            }
        ],
    }
    assert "error" not in file_build(plan_mir, out_path=str(skp_mir))
    rm = file_view(
        str(skp_mir),
        view="iso_se",
        width=360,
        height=300,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    assert "error" not in rm, rm
    # Mirrored X range must be [-600, -100]
    assert math.isclose(rm["bounds_mm"]["min"][0], -600.0, abs_tol=0.5)
    assert math.isclose(rm["bounds_mm"]["max"][0], -100.0, abs_tol=0.5)
    arr_m = _png_array(rm)
    cx_m, cy_m = _project_point(rm["camera"], (-350, 250, 250))
    pm = arr_m[int(cy_m), int(cx_m)]
    assert int(pm[0]) > int(pm[2]) + 60, f"Mirrored box exterior must render FrontRed, got {pm}"


# ---------------------------------------------------------------------------
# 4. Opening seen through a section cut (cut_z_mm & cut_plane)
# ---------------------------------------------------------------------------


def test_section_cut_reveals_floor_and_wall_opening(tmp_path: pathlib.Path):
    """Cutting a roofed room at mid-height reveals the interior floor and wall opening."""
    skp = tmp_path / "cut_room.skp"
    # 3000 x 2000 x 2600 mm room: green floor, brown roof, grey south wall split around a
    # 1000 mm wide door opening X=[1000..2000] Z=[0..2100] with header above Z=2100.
    plan = {
        "units": "mm",
        "materials": [
            {"name": "FloorGreen", "color": [50, 190, 70]},
            {"name": "WallGrey", "color": [175, 175, 175]},
            {"name": "RoofBrown", "color": [150, 65, 45]},
        ],
        "definitions": [
            {"name": "Floor", "faces": _box_faces(0, 0, 0, 3000, 2000, 100, material="FloorGreen")},
            {
                "name": "Roof",
                "faces": _box_faces(0, 0, 2500, 3000, 2000, 2600, material="RoofBrown"),
            },
            # South wall left pier X=0..1000, right pier X=2000..3000, header X=1000..2000 Z=2100..2500
            {"name": "WallL", "faces": _box_faces(0, 0, 100, 1000, 200, 2500, material="WallGrey")},
            {
                "name": "WallR",
                "faces": _box_faces(2000, 0, 100, 3000, 200, 2500, material="WallGrey"),
            },
            {
                "name": "Header",
                "faces": _box_faces(1000, 0, 2100, 2000, 200, 2500, material="WallGrey"),
            },
        ],
        "instances": [
            {"definition": "Floor", "name": "Floor_1", "translation": [0, 0, 0]},
            {"definition": "Roof", "name": "Roof_1", "translation": [0, 0, 0]},
            {"definition": "WallL", "name": "Wall_L", "translation": [0, 0, 0]},
            {"definition": "WallR", "name": "Wall_R", "translation": [0, 0, 0]},
            {"definition": "Header", "name": "Header_1", "translation": [0, 0, 0]},
        ],
    }
    assert "error" not in file_build(plan, out_path=str(skp))

    # Uncut top view: roof hides everything (brown at center and over doorway)
    r_uncut = file_view(
        str(skp),
        view="top",
        width=400,
        height=300,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    arr_u = _png_array(r_uncut)
    px_door_u = _project_point(r_uncut["camera"], (1500, 100, 100))
    pu = arr_u[int(px_door_u[1]), int(px_door_u[0])]
    assert int(pu[0]) > int(pu[1]) + 30, f"Uncut top view should see brown roof, got {pu}"

    # Cut at Z <= 1200 mm: roof and door header removed; floor green shows clearly inside the opening!
    r_cut = file_view(
        str(skp),
        view="top",
        width=400,
        height=300,
        cut_z_mm=1200.0,
        show_dimensions=False,
        show_edges=False,
        return_bytes=True,
    )
    assert "error" not in r_cut, r_cut
    assert r_cut["overall_dimensions_mm"]["height_mm"] == 1200.0
    assert r_cut["uncut_bounds_mm"]["size"] == [3000.0, 2000.0, 2600.0]
    assert r_cut["cut"]["cut_edge_count"] > 0
    arr_c = _png_array(r_cut)
    # In the door opening (X=1500, Y=100), green floor is unobstructed
    px_open = _project_point(r_cut["camera"], (1500, 100, 100))
    po = arr_c[int(px_open[1]), int(px_open[0])]
    assert int(po[1]) > int(po[0]) + 60, (
        f"Door opening through cut should show green floor, got {po}"
    )

    # Also test general cut_plane (axis='x', value_mm=1500, keep='below')
    r_x = file_view(
        str(skp),
        view="front",
        width=300,
        height=240,
        cut_plane={"axis": "x", "value_mm": 1500.0, "keep": "below"},
        return_bytes=True,
    )
    assert "error" not in r_x, r_x
    assert math.isclose(r_x["overall_dimensions_mm"]["width_mm"], 1500.0, abs_tol=0.5)


# ---------------------------------------------------------------------------
# 5. Hidden filtering, target/tag zoom, openskp #903 far-away nested, triangle cap
# ---------------------------------------------------------------------------


def test_hidden_filter_target_tag_zoom_far_nested_and_triangle_limit(tmp_path: pathlib.Path):
    """Verify hidden skipping, target/tag zoom, openskp #903 immunity, and max_triangles."""
    skp = tmp_path / "scene_filters.skp"
    plan = {
        "units": "mm",
        "tags": ["VisibleTag", {"name": "HiddenTag", "hidden": True}],
        "materials": [
            {"name": "Red", "color": [220, 40, 40]},
            {"name": "Blue", "color": [40, 80, 220]},
        ],
        "definitions": [
            {"name": "SmallCube", "faces": _box_faces(0, 0, 0, 200, 200, 200, material="Red")},
            {"name": "TallPost", "faces": _box_faces(0, 0, 0, 100, 100, 1000, material="Blue")},
            {
                "name": "FarParent",
                "instances": [
                    {"definition": "SmallCube", "name": "NestedChild", "translation": [500, 0, 0]}
                ],
            },
        ],
        "instances": [
            {
                "definition": "SmallCube",
                "name": "VisCube",
                "translation": [0, 0, 0],
                "tag": "VisibleTag",
            },
            {
                "definition": "TallPost",
                "name": "HiddenPost",
                "translation": [5000, 0, 0],
                "tag": "HiddenTag",
            },
        ],
    }
    assert "error" not in file_build(plan, out_path=str(skp))

    # Hidden tag omitted by default -> bounds are just VisCube (200x200x200)
    r_vis = file_view(str(skp), view="iso_se", width=320, height=240)
    assert "error" not in r_vis
    assert r_vis["overall_dimensions_mm"] == {
        "width_mm": 200.0,
        "depth_mm": 200.0,
        "height_mm": 200.0,
    }
    assert r_vis["counts"]["skipped_hidden"] >= 1

    # include_hidden=True reveals HiddenPost at X=5000..5100, Z=0..1000
    r_all = file_view(str(skp), view="iso_se", width=320, height=240, include_hidden=True)
    assert "error" not in r_all
    assert r_all["overall_dimensions_mm"] == {
        "width_mm": 5100.0,
        "depth_mm": 200.0,
        "height_mm": 1000.0,
    }

    # Zoom to single target (HiddenPost with include_hidden=True)
    r_tgt = file_view(str(skp), view="front", target="HiddenPost", include_hidden=True)
    assert "error" not in r_tgt
    assert r_tgt["overall_dimensions_mm"] == {
        "width_mm": 100.0,
        "depth_mm": 100.0,
        "height_mm": 1000.0,
    }

    # Zoom to single tag
    r_tag = file_view(str(skp), view="front", tag="VisibleTag")
    assert "error" not in r_tag
    assert r_tag["overall_dimensions_mm"] == {
        "width_mm": 200.0,
        "depth_mm": 200.0,
        "height_mm": 200.0,
    }

    # Triangle limit refusal
    r_lim = file_view(str(skp), view="iso_se", max_triangles=5)
    assert "error" in r_lim
    assert "max_triangles" in r_lim["error"]

    # openskp #903 regression: nested child under far-away rotated parent at [50000, 20000, 0]
    skp_far = tmp_path / "far_nested.skp"
    plan_far = {
        "units": "mm",
        "definitions": [
            {"name": "InnerBox", "faces": _box_faces(0, 0, 0, 100, 100, 100)},
            {
                "name": "Outer",
                "instances": [
                    {"definition": "InnerBox", "name": "Inner1", "translation": [500, 0, 0]}
                ],
            },
        ],
        "instances": [
            {
                "definition": "Outer",
                "name": "FarOuter",
                "translation": [50000, 20000, 0],
                "rotation": {"axis": [0, 0, 1], "angle_deg": 90},
            }
        ],
    }
    assert "error" not in file_build(plan_far, out_path=str(skp_far))
    r_far = file_view(str(skp_far), view="top", width=240, height=240, return_bytes=True)
    assert "error" not in r_far, r_far
    assert r_far["bounds_mm"]["min"] == [49900.0, 20500.0, 0.0]
    assert r_far["bounds_mm"]["max"] == [50000.0, 20600.0, 100.0]
    assert r_far["overall_dimensions_mm"] == {
        "width_mm": 100.0,
        "depth_mm": 100.0,
        "height_mm": 100.0,
    }


# ---------------------------------------------------------------------------
# 6. Offline MCP tool (inline PNG + text) and `saie file view` CLI
# ---------------------------------------------------------------------------


def test_file_view_mcp_stdio_and_cli_offline(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify MCP file_view returns inline PNG + JSON text and CLI writes PNG with no SketchUp."""
    skp = tmp_path / "panel.skp"
    plan = json.loads(
        (REPO_ROOT / "evals" / "lgs_wall_panel" / "reference_plan.json").read_text(encoding="utf-8")
    )
    assert "error" not in file_build(plan, out_path=str(skp))

    # Direct MCP call must never touch WebSocket bridge
    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Offline file_view attempted to touch WebSocket bridge!")

    monkeypatch.setattr(mcp_server_mod, "_get_client", _forbid)
    monkeypatch.setattr(mcp_server_mod, "_call", _forbid)

    direct_ret = mcp_server_mod.file_view(str(skp), view="iso_se", width=320, height=240)
    assert isinstance(direct_ret, list) and len(direct_ret) == 2
    meta = json.loads(direct_ret[1])
    assert meta["overall_dimensions_mm"] == {
        "width_mm": 4800.0,
        "depth_mm": 90.0,
        "height_mm": 2700.0,
    }

    # Real MCP stdio call over subprocess with dead SKETCHUP_PORT
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    dead_port = _unused_local_port()
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(dead_port)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")

    async def _run_stdio() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env,
        )
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            call_res = await session.call_tool(
                "file_view", {"path": str(skp), "view": "front", "width": 320, "height": 240}
            )
            assert not getattr(call_res, "is_error", getattr(call_res, "isError", False))
            assert len(call_res.content) == 2
            img_part, text_part = call_res.content[0], call_res.content[1]
            assert img_part.type == "image"
            assert getattr(img_part, "mime_type", getattr(img_part, "mimeType", "")) == "image/png"
            raw_png = base64.b64decode(img_part.data)
            assert raw_png[:8] == b"\x89PNG\r\n\x1a\n"
            with Image.open(io.BytesIO(raw_png)) as im:
                assert im.size == (320, 240)
            payload = json.loads(text_part.text)
            assert payload["overall_dimensions_mm"] == {
                "width_mm": 4800.0,
                "depth_mm": 90.0,
                "height_mm": 2700.0,
            }

    asyncio.run(_run_stdio())

    # CLI `saie file view`
    out_png = tmp_path / "cli_view.png"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "view",
            str(skp),
            "--view",
            "iso_se",
            "--width",
            "320",
            "--height",
            "240",
            "--out",
            str(out_png),
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    cli_data = json.loads(proc.stdout)
    assert out_png.is_file()
    assert cli_data["overall_dimensions_mm"] == {
        "width_mm": 4800.0,
        "depth_mm": 90.0,
        "height_mm": 2700.0,
    }


# ---------------------------------------------------------------------------
# 7. Saved scenes (camera + hidden_layers) and explicit hide_tags
# ---------------------------------------------------------------------------


def test_saved_scenes_and_hide_tags(tmp_path: pathlib.Path):
    """Saved scenes apply their camera and hidden_layers; hide_tags hides tagged subtrees."""
    skp = tmp_path / "two_storey_scenes.skp"
    plan = {
        "units": "mm",
        "materials": [
            {"name": "RoofGreen", "color": [30, 190, 50]},
            {"name": "BedroomRed", "color": [225, 35, 35]},
            {"name": "KitchenBlue", "color": [35, 90, 230]},
            {"name": "SlabGrey", "color": [180, 180, 180]},
        ],
        "tags": ["Roof", "Upper Floor", "Ground Floor", "Furniture", "Kitchen"],
        "definitions": [
            {
                "name": "RoofSlab",
                "faces": _box_faces(0, 0, 6000, 4000, 3000, 6300, material="RoofGreen"),
            },
            {
                "name": "Bed",
                "faces": _box_faces(1000, 800, 3200, 3000, 2200, 3800, material="BedroomRed"),
            },
            {
                "name": "UpperSlab",
                "faces": _box_faces(0, 0, 3000, 4000, 3000, 3200, material="SlabGrey"),
            },
            {
                "name": "UpperFloorGroup",
                "is_group": True,
                "instances": [
                    {"definition": "UpperSlab", "name": "UpperSlabInst", "translation": [0, 0, 0]},
                    # Child tagged "Furniture" inside parent tagged "Upper Floor":
                    # hiding "Upper Floor" must hide this nested child too.
                    {
                        "definition": "Bed",
                        "name": "MasterBed",
                        "translation": [0, 0, 0],
                        "tag": "Furniture",
                    },
                ],
            },
            {
                "name": "KitchenIsland",
                "faces": _box_faces(1000, 800, 200, 3000, 2200, 1100, material="KitchenBlue"),
            },
            {
                "name": "GroundSlab",
                "faces": _box_faces(0, 0, 0, 4000, 3000, 200, material="SlabGrey"),
            },
            {
                "name": "GroundFloorGroup",
                "is_group": True,
                "instances": [
                    {
                        "definition": "GroundSlab",
                        "name": "GroundSlabInst",
                        "translation": [0, 0, 0],
                    },
                    {
                        "definition": "KitchenIsland",
                        "name": "Island",
                        "translation": [0, 0, 0],
                        "tag": "Kitchen",
                    },
                ],
            },
        ],
        "instances": [
            {"definition": "GroundFloorGroup", "name": "GroundFloor", "tag": "Ground Floor"},
            {"definition": "UpperFloorGroup", "name": "UpperFloor", "tag": "Upper Floor"},
            {"definition": "RoofSlab", "name": "RoofMain", "tag": "Roof"},
        ],
        "scenes": [
            {
                "name": "01 Upper floor, roof off",
                "eye": [2000, -1500, 9500],
                "target": [2000, 1500, 3500],
                "up": [0, 0.85, 0.52],
                "perspective": True,
                "fov": 45.0,
                "hidden_tags": ["Roof"],
            },
            {
                "name": "02 Ground plan",
                "eye": [2000, 1500, 15000],
                "target": [2000, 1500, 0],
                "up": [0, 1, 0],
                "perspective": False,
                "ortho_height": 4500.0,
                "hidden_tags": ["Roof", "Upper Floor"],
            },
        ],
    }
    assert "error" not in file_build(plan, out_path=str(skp))

    def _center_rgb(res: dict[str, Any]) -> np.ndarray:
        arr = _png_array(res)
        h, w, _ = arr.shape
        return arr[h // 2, w // 2].astype(int)

    # Default top view sees green roof covering everything below
    res_full = file_view(
        str(skp),
        "top",
        width=320,
        height=240,
        show_edges=False,
        show_dimensions=False,
        return_bytes=True,
    )
    assert "error" not in res_full
    rgb_full = _center_rgb(res_full)
    assert rgb_full[1] > rgb_full[0] + 60 and rgb_full[1] > rgb_full[2] + 60, rgb_full

    # Saved scene "01 Upper floor, roof off" (case-insensitive) hides Roof and reveals red bed
    res_upper = file_view(
        str(skp),
        scene="01 upper floor, roof off",
        width=320,
        height=240,
        show_edges=False,
        show_dimensions=False,
        return_bytes=True,
    )
    assert "error" not in res_upper
    assert res_upper["view"] == "scene"
    assert res_upper["scene"] == "01 Upper floor, roof off"
    assert res_upper["filter"]["scene_hidden_tags"] == ["Roof"]
    arr_upper = _png_array(res_upper)
    # Red bed pixels present; green roof completely absent
    red_pixels = np.sum(
        (arr_upper[:, :, 0].astype(int) > arr_upper[:, :, 1].astype(int) + 60)
        & (arr_upper[:, :, 0].astype(int) > arr_upper[:, :, 2].astype(int) + 60)
    )
    green_pixels = np.sum(
        (arr_upper[:, :, 1].astype(int) > arr_upper[:, :, 0].astype(int) + 50)
        & (arr_upper[:, :, 1].astype(int) > arr_upper[:, :, 2].astype(int) + 50)
    )
    assert red_pixels > 500, f"expected red bed visible, got {red_pixels}"
    assert green_pixels == 0, f"expected green roof hidden, got {green_pixels}"

    # Saved parallel scene "02 Ground plan" hides Roof & Upper Floor (including nested Furniture)
    # and uses its ortho_height=4500 mm framing to show the blue kitchen island
    res_ground = file_view(
        str(skp),
        scene="02 Ground plan",
        width=320,
        height=240,
        show_edges=False,
        show_dimensions=False,
        return_bytes=True,
    )
    assert "error" not in res_ground
    assert res_ground["view"] == "scene"
    assert res_ground["scene"] == "02 Ground plan"
    vp = res_ground["camera"]["viewport_px"]
    expected_scale = (vp[3] - vp[1]) / 4500.0
    assert abs(res_ground["camera"]["scale_px_per_mm"] - expected_scale) < 1e-5
    rgb_ground = _center_rgb(res_ground)
    assert rgb_ground[2] > rgb_ground[0] + 60 and rgb_ground[2] > rgb_ground[1] + 40, rgb_ground

    # Explicit view + scene combines view's camera with scene's hidden_layers
    res_combo = file_view(
        str(skp),
        view="top",
        scene="01 Upper floor, roof off",
        width=320,
        height=240,
        show_edges=False,
        show_dimensions=False,
        return_bytes=True,
    )
    assert "error" not in res_combo
    assert res_combo["view"] == "top"
    assert res_combo["scene"] == "01 Upper floor, roof off"
    rgb_combo = _center_rgb(res_combo)
    assert rgb_combo[0] > rgb_combo[1] + 60 and rgb_combo[0] > rgb_combo[2] + 60, rgb_combo

    # Missing scene returns a clear error listing available_scenes
    res_missing = file_view(str(skp), scene="No Such Scene", width=200, height=150)
    assert "error" in res_missing
    assert "01 Upper floor, roof off" in res_missing["available_scenes"]
    assert "02 Ground plan" in res_missing["available_scenes"]

    # Explicit hide_tags (case-insensitive, even with include_hidden=True) hides subtrees
    res_hide = file_view(
        str(skp),
        view="top",
        hide_tags=["roof", "upper floor"],
        include_hidden=True,
        width=320,
        height=240,
        show_edges=False,
        show_dimensions=False,
        return_bytes=True,
    )
    assert "error" not in res_hide
    assert res_hide["filter"]["hide_tags"] == ["roof", "upper floor"]
    rgb_hide = _center_rgb(res_hide)
    assert rgb_hide[2] > rgb_hide[0] + 60 and rgb_hide[2] > rgb_hide[1] + 40, rgb_hide

    # CLI --scene and --hide-tag end-to-end
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    out_scene = tmp_path / "cli_ground_plan.png"
    proc_scene = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "view",
            str(skp),
            "--scene",
            "02 Ground plan",
            "--width",
            "320",
            "--height",
            "240",
            "--no-edges",
            "--no-dimensions",
            "--out",
            str(out_scene),
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc_scene.returncode == 0, proc_scene.stderr
    cli_scene = json.loads(proc_scene.stdout)
    assert cli_scene["scene"] == "02 Ground plan"
    assert out_scene.is_file()

    out_hide = tmp_path / "cli_hide_tags.png"
    proc_hide = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "file",
            "view",
            str(skp),
            "--view",
            "top",
            "--hide-tag",
            "Roof",
            "--hide-tag",
            "Upper Floor",
            "--width",
            "320",
            "--height",
            "240",
            "--no-edges",
            "--no-dimensions",
            "--out",
            str(out_hide),
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc_hide.returncode == 0, proc_hide.stderr
    cli_hide = json.loads(proc_hide.stdout)
    assert cli_hide["filter"]["hide_tags"] == ["Roof", "Upper Floor"]
    with Image.open(out_hide) as im_h:
        arr_h = np.asarray(im_h.convert("RGB"), dtype=int)
        c_h = arr_h[arr_h.shape[0] // 2, arr_h.shape[1] // 2]
        assert c_h[2] > c_h[0] + 60 and c_h[2] > c_h[1] + 40, c_h
