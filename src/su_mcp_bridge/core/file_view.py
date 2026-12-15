"""core/file_view.py — Offline software renderer for .skp files (no SketchUp, no GPU).

Renders parallel-projection PNG images of any VFF or classic ``.skp`` file using only
SAIE's existing dependencies (``openskp``, ``numpy``, ``Pillow``, ``mapbox_earcut``):

- Views: ``top``, ``bottom``, ``front``, ``back``, ``left``, ``right``, and isometric
  views from all 8 bounding-box corners (``iso`` / ``iso_se``, ``iso_sw``, ``iso_ne``,
  ``iso_nw``, plus ``iso_*_bottom``).
- Direct float64 traversal of ``openskp.SkpFile.parse()`` (does not call
  ``build_scene()``, avoiding openskp #903 where nested parts under far-away
  components shift in ``build_scene()``).
- Exact per-pixel float32 depth buffer for opaque occlusion, depth-tested back-to-front
  alpha blending for transparent materials, correct front/back material selection
  (including reflected/mirrored components with ``det(M) < 0``), simple two-light
  architectural shading, and depth-tested model edges drawn on top.
- Optional component/instance/definition (``target``) or ``tag`` zoom filter,
  saved scene (``scene``) camera & visibility support, explicit ``hide_tags``
  exclusion, ``include_hidden`` toggle, and exact Sutherland-Hodgman section-plane
  clipping (``cut_z_mm`` or ``cut_plane``) with cut-section edges drawn cleanly.
- Clear HUD annotation displaying view name, active cut, and overall width × depth ×
  height in mm (matching the numbers returned in the text metadata).
- Explicit ``max_triangles`` guard (default 250,000) that refuses oversized files fast.
"""

from __future__ import annotations

import io
import math
import pathlib
import time
from typing import Any

import numpy as np
from openskp import model as openskp_model
from PIL import Image, ImageDraw, ImageFont

from su_mcp_bridge.core.file_mode import (
    DEFAULT_TAG,
    INCHES_TO_MM,
    _build_unique_child_paths,
    _effective_tag,
    _instance_display_name,
    _matrix_det3,
    _multiply_matrices,
    _normalize_matrix,
    _open_and_parse,
    _triangulate_face_local,
)

# ---------------------------------------------------------------------------
# Constants & view presets
# ---------------------------------------------------------------------------

DEFAULT_WIDTH = 1024
DEFAULT_HEIGHT = 768
MIN_IMAGE_DIM = 64
MAX_IMAGE_DIM = 4096
DEFAULT_MAX_TRIANGLES = 250_000

# Classic SketchUp-like default front (off-white) and back (cool blue-grey) RGB
_DEFAULT_FRONT_RGB = np.array([236.0, 236.0, 232.0], dtype=np.float32)
_DEFAULT_BACK_RGB = np.array([156.0, 174.0, 198.0], dtype=np.float32)
_EDGE_RGB = np.array([32, 36, 44], dtype=np.uint8)
_CUT_EDGE_RGB = np.array([15, 20, 28], dtype=np.uint8)

_IDENTITY_MAT: tuple[float, ...] = (
    1.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    1.0,
)


def _normalize_vec3(v: tuple[float, float, float]) -> np.ndarray:
    arr = np.array(v, dtype=np.float64)
    n = float(np.linalg.norm(arr))
    if n <= 1e-15:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return arr / n


def _iso_basis(sx: float, sy: float, sz: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return orthonormal ``(right, up, view_dir)`` for an isometric corner ``(sx, sy, sz)``.

    ``view_dir`` points from the model toward the camera; ``right x up = view_dir``
    and ``up[2] > 0`` so world +Z always points upward on screen.
    """
    view_dir = _normalize_vec3((sx, sy, sz))
    z_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    right = np.cross(z_axis, view_dir)
    right = right / float(np.linalg.norm(right))
    up = np.cross(view_dir, right)
    up = up / float(np.linalg.norm(up))
    return right, up, view_dir


# Canonical views: (right, up, view_dir, display_label)
_CANONICAL_VIEWS: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, str]] = {
    "top": (
        np.array([1.0, 0.0, 0.0]),
        np.array([0.0, 1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        "TOP (Plan)",
    ),
    "bottom": (
        np.array([1.0, 0.0, 0.0]),
        np.array([0.0, -1.0, 0.0]),
        np.array([0.0, 0.0, -1.0]),
        "BOTTOM",
    ),
    "front": (
        np.array([1.0, 0.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        np.array([0.0, -1.0, 0.0]),
        "FRONT (South)",
    ),
    "back": (
        np.array([-1.0, 0.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        np.array([0.0, 1.0, 0.0]),
        "BACK (North)",
    ),
    "right": (
        np.array([0.0, 1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        np.array([1.0, 0.0, 0.0]),
        "RIGHT (East)",
    ),
    "left": (
        np.array([0.0, -1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        np.array([-1.0, 0.0, 0.0]),
        "LEFT (West)",
    ),
    "iso_se": (*_iso_basis(1.0, -1.0, 1.0), "ISO SE"),
    "iso_sw": (*_iso_basis(-1.0, -1.0, 1.0), "ISO SW"),
    "iso_ne": (*_iso_basis(1.0, 1.0, 1.0), "ISO NE"),
    "iso_nw": (*_iso_basis(-1.0, 1.0, 1.0), "ISO NW"),
    "iso_se_bottom": (*_iso_basis(1.0, -1.0, -1.0), "ISO SE (Bottom)"),
    "iso_sw_bottom": (*_iso_basis(-1.0, -1.0, -1.0), "ISO SW (Bottom)"),
    "iso_ne_bottom": (*_iso_basis(1.0, 1.0, -1.0), "ISO NE (Bottom)"),
    "iso_nw_bottom": (*_iso_basis(-1.0, 1.0, -1.0), "ISO NW (Bottom)"),
}

_VIEW_ALIASES: dict[str, str] = {
    "plan": "top",
    "south": "front",
    "north": "back",
    "east": "right",
    "west": "left",
    "iso": "iso_se",
    "iso_front_right": "iso_se",
    "iso_front_left": "iso_sw",
    "iso_back_right": "iso_ne",
    "iso_back_left": "iso_nw",
    "iso_bottom_front_right": "iso_se_bottom",
    "iso_bottom_front_left": "iso_sw_bottom",
    "iso_bottom_back_right": "iso_ne_bottom",
    "iso_bottom_back_left": "iso_nw_bottom",
}

SUPPORTED_VIEWS: tuple[str, ...] = tuple(_CANONICAL_VIEWS.keys())


def _resolve_view(view: str) -> tuple[str, np.ndarray, np.ndarray, np.ndarray, str] | None:
    key = (view or "iso_se").strip().lower().replace("-", "_").replace(" ", "_")
    key = _VIEW_ALIASES.get(key, key)
    spec = _CANONICAL_VIEWS.get(key)
    if spec is None:
        return None
    right, up, view_dir, label = spec
    return key, right, up, view_dir, label


def _normalize_hide_tags(
    hide_tags: list[str] | tuple[str, ...] | set[str] | str | None,
) -> tuple[list[str], set[str], str | None]:
    """Normalize ``hide_tags`` into ``(display_names, lower_set, error_msg)``."""
    if hide_tags is None:
        return [], set(), None
    raw_items: list[str] = []
    if isinstance(hide_tags, str):
        raw_items.extend(hide_tags.split(","))
    elif isinstance(hide_tags, (list, tuple, set)):
        for item in hide_tags:
            if not isinstance(item, str):
                return [], set(), f"hide_tags entries must be strings, got {type(item).__name__}."
            raw_items.extend(item.split(","))
    else:
        return (
            [],
            set(),
            f"hide_tags must be a list of tag names or comma-separated string, got {type(hide_tags).__name__}.",
        )

    names: list[str] = []
    lower_set: set[str] = set()
    for part in raw_items:
        cleaned = part.strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if low not in lower_set:
            lower_set.add(low)
            names.append(cleaned)
    return names, lower_set, None


def _camera_from_scene(
    page: openskp_model.Page,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float | None, bool, np.ndarray, str]:
    """Extract camera basis and framing in mm from a SketchUp saved scene (``Page``)."""
    eye_mm = np.array(page.eye, dtype=np.float64) * INCHES_TO_MM
    target_mm = np.array(page.target, dtype=np.float64) * INCHES_TO_MM
    raw_dir = eye_mm - target_mm
    dist_mm = float(np.linalg.norm(raw_dir))
    if dist_mm <= 1e-9:
        view_dir = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        view_dir = raw_dir / dist_mm

    up_raw = np.array(page.up, dtype=np.float64)
    up_norm = float(np.linalg.norm(up_raw))
    if up_norm <= 1e-9:
        up_hint = (
            np.array([0.0, 0.0, 1.0], dtype=np.float64)
            if abs(float(view_dir[2])) < 0.99
            else np.array([0.0, 1.0, 0.0], dtype=np.float64)
        )
    else:
        up_hint = up_raw / up_norm

    right = np.cross(up_hint, view_dir)
    r_norm = float(np.linalg.norm(right))
    if r_norm <= 1e-9:
        fallback_up = (
            np.array([0.0, 1.0, 0.0], dtype=np.float64)
            if abs(float(view_dir[1])) < 0.99
            else np.array([1.0, 0.0, 0.0], dtype=np.float64)
        )
        right = np.cross(fallback_up, view_dir)
        r_norm = float(np.linalg.norm(right))
    right = right / r_norm

    up = np.cross(view_dir, right)
    up = up / float(np.linalg.norm(up))

    is_parallel = bool(getattr(page, "parallel", False))
    frame_height_mm: float | None = None
    if is_parallel:
        oh = float(getattr(page, "ortho_height", 0.0) or 0.0)
        if math.isfinite(oh) and oh > 1e-6:
            frame_height_mm = oh * INCHES_TO_MM
    else:
        fov_deg = float(getattr(page, "fov", 35.0) or 35.0)
        if dist_mm > 1e-6 and math.isfinite(fov_deg) and 1.0 <= fov_deg <= 175.0:
            frame_height_mm = 2.0 * dist_mm * math.tan(math.radians(fov_deg) * 0.5)

    label = f"Scene: {page.name}"
    return right, up, view_dir, target_mm, frame_height_mm, is_parallel, eye_mm, label


def _parse_hex_rgb(value: str, default: tuple[int, int, int] = (244, 246, 248)) -> np.ndarray:
    text = (value or "").strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) == 6:
        try:
            return np.array(
                [int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)],
                dtype=np.uint8,
            )
        except ValueError:
            pass
    return np.array(default, dtype=np.uint8)


def _parse_cut_plane(
    cut_z_mm: float | None,
    cut_plane: dict[str, Any] | None,
) -> tuple[tuple[np.ndarray, float, str] | None, str | None]:
    """Parse ``cut_z_mm`` or ``cut_plane`` into ``(unit_normal, offset_mm, label)``.

    Geometry on the kept side satisfies ``dot(unit_normal, p_mm) <= offset_mm``.
    """
    if cut_z_mm is not None and cut_plane is not None:
        return None, "Specify either cut_z_mm or cut_plane, not both."

    if cut_z_mm is not None:
        if isinstance(cut_z_mm, bool) or not isinstance(cut_z_mm, (int, float)):
            return None, "cut_z_mm must be a finite number."
        val = float(cut_z_mm)
        if not math.isfinite(val):
            return None, "cut_z_mm must be a finite number."
        label = f"Cut Z <= {val:g} mm"
        return (np.array([0.0, 0.0, 1.0], dtype=np.float64), val, label), None

    if cut_plane is None:
        return None, None

    if not isinstance(cut_plane, dict):
        return (
            None,
            "cut_plane must be an object with 'normal' and 'offset_mm' (or 'point_mm'), or 'axis' and 'value_mm'.",
        )

    if "axis" in cut_plane:
        axis = str(cut_plane["axis"]).strip().lower()
        if axis not in ("x", "y", "z"):
            return None, f"cut_plane.axis must be 'x', 'y', or 'z', got {cut_plane['axis']!r}."
        if "value_mm" not in cut_plane:
            return None, "cut_plane with 'axis' requires 'value_mm'."
        val_raw = cut_plane["value_mm"]
        if isinstance(val_raw, bool) or not isinstance(val_raw, (int, float)):
            return None, "cut_plane.value_mm must be a finite number."
        val = float(val_raw)
        if not math.isfinite(val):
            return None, "cut_plane.value_mm must be a finite number."
        keep = str(cut_plane.get("keep", "below")).strip().lower()
        if keep not in ("below", "above"):
            return None, f"cut_plane.keep must be 'below' or 'above', got {keep!r}."
        idx = {"x": 0, "y": 1, "z": 2}[axis]
        normal = np.zeros(3, dtype=np.float64)
        if keep == "below":
            normal[idx] = 1.0
            offset = val
            label = f"Cut {axis.upper()} <= {val:g} mm"
        else:
            normal[idx] = -1.0
            offset = -val
            label = f"Cut {axis.upper()} >= {val:g} mm"
        return (normal, offset, label), None

    raw_normal = cut_plane.get("normal")
    if not isinstance(raw_normal, (list, tuple)) or len(raw_normal) != 3:
        return None, "cut_plane.normal must be a 3-element [nx, ny, nz] list."
    try:
        n_arr = np.array([float(raw_normal[0]), float(raw_normal[1]), float(raw_normal[2])])
    except (TypeError, ValueError):
        return None, "cut_plane.normal elements must be numeric."
    n_len = float(np.linalg.norm(n_arr))
    if not math.isfinite(n_len) or n_len <= 1e-12:
        return None, "cut_plane.normal must be a non-zero finite vector."
    unit_n = n_arr / n_len

    if "point_mm" in cut_plane:
        raw_pt = cut_plane["point_mm"]
        if not isinstance(raw_pt, (list, tuple)) or len(raw_pt) != 3:
            return None, "cut_plane.point_mm must be a 3-element [x, y, z] list."
        try:
            pt = np.array([float(raw_pt[0]), float(raw_pt[1]), float(raw_pt[2])])
        except (TypeError, ValueError):
            return None, "cut_plane.point_mm elements must be numeric."
        if not np.all(np.isfinite(pt)):
            return None, "cut_plane.point_mm elements must be finite."
        offset = float(np.dot(unit_n, pt))
    elif "offset_mm" in cut_plane:
        off_raw = cut_plane["offset_mm"]
        if isinstance(off_raw, bool) or not isinstance(off_raw, (int, float)):
            return None, "cut_plane.offset_mm must be a finite number."
        offset = float(off_raw)
        if not math.isfinite(offset):
            return None, "cut_plane.offset_mm must be a finite number."
    else:
        return None, "cut_plane requires either 'offset_mm' or 'point_mm'."

    label = f"Cut ({unit_n[0]:.2g},{unit_n[1]:.2g},{unit_n[2]:.2g})·p <= {offset:g} mm"
    return (unit_n, offset, label), None


# ---------------------------------------------------------------------------
# Material lookup & cached local Definition triangulation
# ---------------------------------------------------------------------------


def _build_material_table(
    model: openskp_model.SkpModel,
) -> dict[int, tuple[np.ndarray, float]]:
    """Map material entity ID -> ``(rgb_float32_0_255, opacity_0_1)``."""
    table: dict[int, tuple[np.ndarray, float]] = {}
    for mat in model.materials:
        color = getattr(mat, "color", (200, 200, 200, 255))
        rgb = np.array([float(color[0]), float(color[1]), float(color[2])], dtype=np.float32)
        opacity = float(getattr(mat, "transparency", 1.0))
        if not math.isfinite(opacity):
            opacity = 1.0
        if len(color) >= 4 and opacity >= 0.999 and int(color[3]) < 255:
            opacity = float(color[3]) / 255.0
        opacity = max(0.0, min(1.0, opacity))
        table[int(mat.id)] = (rgb, opacity)
    return table


class _LocalDefMesh:
    """Pre-triangulated local-space faces and hard edges for one Definition."""

    __slots__ = (
        "face_tri_v0",
        "face_tri_v1",
        "face_tri_v2",
        "face_front_mat",
        "face_back_mat",
        "face_tag",
        "face_hidden",
        "face_id",
        "edge_p0",
        "edge_p1",
        "edge_tag",
        "edge_hidden",
        "edge_id",
    )

    def __init__(self, defn: openskp_model.Definition) -> None:
        v0_list: list[tuple[float, float, float]] = []
        v1_list: list[tuple[float, float, float]] = []
        v2_list: list[tuple[float, float, float]] = []
        front_mats: list[int | None] = []
        back_mats: list[int | None] = []
        face_tags: list[str] = []
        face_hidden: list[bool] = []
        face_ids: list[int | None] = []

        for face in defn.faces.values():
            verts, tris, _ = _triangulate_face_local(face, defn)
            if not tris:
                continue

            # Align local triangle winding with SketchUp's authoritative face.normal
            # so (v1 - v0) x (v2 - v0) points along the front side of the face.
            flip_for_normal = False
            if face.normal is not None:
                a0, b0, c0 = tris[0]
                p0, p1, p2 = verts[a0], verts[b0], verts[c0]
                e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
                e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
                cx = e1[1] * e2[2] - e1[2] * e2[1]
                cy = e1[2] * e2[0] - e1[0] * e2[2]
                cz = e1[0] * e2[1] - e1[1] * e2[0]
                dot_n = cx * face.normal[0] + cy * face.normal[1] + cz * face.normal[2]
                if dot_n < 0.0:
                    flip_for_normal = True

            f_tag = face.layer or DEFAULT_TAG
            f_hid = bool(getattr(face, "hidden", False))
            f_id = getattr(face, "id", None)
            f_front = getattr(face, "material_id", None)
            f_back = getattr(face, "back_material_id", None)

            for a, b, c in tris:
                if flip_for_normal:
                    b, c = c, b
                v0_list.append(verts[a])
                v1_list.append(verts[b])
                v2_list.append(verts[c])
                front_mats.append(int(f_front) if f_front is not None else None)
                back_mats.append(int(f_back) if f_back is not None else None)
                face_tags.append(f_tag)
                face_hidden.append(f_hid)
                face_ids.append(int(f_id) if f_id is not None else None)

        if v0_list:
            self.face_tri_v0 = np.asarray(v0_list, dtype=np.float64)
            self.face_tri_v1 = np.asarray(v1_list, dtype=np.float64)
            self.face_tri_v2 = np.asarray(v2_list, dtype=np.float64)
        else:
            empty = np.empty((0, 3), dtype=np.float64)
            self.face_tri_v0 = empty
            self.face_tri_v1 = empty
            self.face_tri_v2 = empty
        self.face_front_mat = front_mats
        self.face_back_mat = back_mats
        self.face_tag = face_tags
        self.face_hidden = face_hidden
        self.face_id = face_ids

        # Hard (non-soft, non-smooth) edges
        ep0: list[tuple[float, float, float]] = []
        ep1: list[tuple[float, float, float]] = []
        etags: list[str] = []
        ehid: list[bool] = []
        eids: list[int | None] = []
        for edge in defn.edges.values():
            if getattr(edge, "soft", False) or getattr(edge, "smooth", False):
                continue
            v1 = defn.vertices.get(edge.v1_id)
            v2 = defn.vertices.get(edge.v2_id)
            if v1 is None or v2 is None:
                continue
            ep0.append((v1.x, v1.y, v1.z))
            ep1.append((v2.x, v2.y, v2.z))
            etags.append(edge.layer or DEFAULT_TAG)
            ehid.append(bool(getattr(edge, "hidden", False)))
            e_id = getattr(edge, "id", None)
            eids.append(int(e_id) if e_id is not None else None)

        if ep0:
            self.edge_p0 = np.asarray(ep0, dtype=np.float64)
            self.edge_p1 = np.asarray(ep1, dtype=np.float64)
        else:
            empty_e = np.empty((0, 3), dtype=np.float64)
            self.edge_p0 = empty_e
            self.edge_p1 = empty_e
        self.edge_tag = etags
        self.edge_hidden = ehid
        self.edge_id = eids


def _transform_points_mm(pts_in: np.ndarray, mat: tuple[float, ...]) -> np.ndarray:
    """Apply folded 13-element transform (inches) and convert to mm in float64."""
    if pts_in.shape[0] == 0:
        return pts_in
    m3 = np.array(
        [
            [mat[0], mat[1], mat[2]],
            [mat[3], mat[4], mat[5]],
            [mat[6], mat[7], mat[8]],
        ],
        dtype=np.float64,
    )
    t = np.array([mat[9], mat[10], mat[11]], dtype=np.float64)
    return (pts_in @ m3.T + t) * INCHES_TO_MM


# ---------------------------------------------------------------------------
# Exact Sutherland-Hodgman section plane clipping
# ---------------------------------------------------------------------------


def _clip_triangles_against_plane(
    v0: np.ndarray,
    v1: np.ndarray,
    v2: np.ndarray,
    front_rgb: np.ndarray,
    front_alpha: np.ndarray,
    back_rgb: np.ndarray,
    back_alpha: np.ndarray,
    unit_n: np.ndarray,
    offset_mm: float,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
]:
    """Clip triangles to half-space ``dot(unit_n, p) <= offset_mm`` and return cut edges."""
    if v0.shape[0] == 0:
        empty_e = np.empty((0, 3), dtype=np.float64)
        return v0, v1, v2, front_rgb, front_alpha, back_rgb, back_alpha, empty_e, empty_e

    eps = 1e-4
    d0 = v0 @ unit_n - offset_mm
    d1 = v1 @ unit_n - offset_mm
    d2 = v2 @ unit_n - offset_mm

    in0 = d0 <= eps
    in1 = d1 <= eps
    in2 = d2 <= eps

    all_in = in0 & in1 & in2
    all_out = (~in0) & (~in1) & (~in2)
    straddle = (~all_in) & (~all_out)

    out_v0 = [v0[all_in]]
    out_v1 = [v1[all_in]]
    out_v2 = [v2[all_in]]
    out_frgb = [front_rgb[all_in]]
    out_fa = [front_alpha[all_in]]
    out_brgb = [back_rgb[all_in]]
    out_ba = [back_alpha[all_in]]

    cut_p0: list[np.ndarray] = []
    cut_p1: list[np.ndarray] = []

    straddle_indices = np.nonzero(straddle)[0]
    if straddle_indices.size > 0:
        sv0: list[np.ndarray] = []
        sv1: list[np.ndarray] = []
        sv2: list[np.ndarray] = []
        sfrgb: list[np.ndarray] = []
        sfa: list[float] = []
        sbrgb: list[np.ndarray] = []
        sba: list[float] = []

        for idx in straddle_indices:
            pts = (v0[idx], v1[idx], v2[idx])
            ds = (float(d0[idx]), float(d1[idx]), float(d2[idx]))
            ins = (bool(in0[idx]), bool(in1[idx]), bool(in2[idx]))
            # Sutherland-Hodgman polygon clip against d <= eps
            poly: list[np.ndarray] = []
            intersections: list[np.ndarray] = []
            for i in range(3):
                j = (i + 1) % 3
                pi, pj = pts[i], pts[j]
                di, dj = ds[i], ds[j]
                ii, ij = ins[i], ins[j]
                if ii:
                    poly.append(pi)
                if ii != ij:
                    denom = di - dj
                    t = di / denom if abs(denom) > 1e-12 else 0.5
                    t = max(0.0, min(1.0, t))
                    ip = pi + t * (pj - pi)
                    poly.append(ip)
                    intersections.append(ip)

            if len(intersections) == 2:
                cut_p0.append(intersections[0])
                cut_p1.append(intersections[1])

            if len(poly) >= 3:
                fr = front_rgb[idx]
                fa_val = float(front_alpha[idx])
                br = back_rgb[idx]
                ba_val = float(back_alpha[idx])
                for k in range(1, len(poly) - 1):
                    sv0.append(poly[0])
                    sv1.append(poly[k])
                    sv2.append(poly[k + 1])
                    sfrgb.append(fr)
                    sfa.append(fa_val)
                    sbrgb.append(br)
                    sba.append(ba_val)

        if sv0:
            out_v0.append(np.asarray(sv0, dtype=np.float64))
            out_v1.append(np.asarray(sv1, dtype=np.float64))
            out_v2.append(np.asarray(sv2, dtype=np.float64))
            out_frgb.append(np.asarray(sfrgb, dtype=np.float32))
            out_fa.append(np.asarray(sfa, dtype=np.float32))
            out_brgb.append(np.asarray(sbrgb, dtype=np.float32))
            out_ba.append(np.asarray(sba, dtype=np.float32))

    cp0 = np.asarray(cut_p0, dtype=np.float64) if cut_p0 else np.empty((0, 3), dtype=np.float64)
    cp1 = np.asarray(cut_p1, dtype=np.float64) if cut_p1 else np.empty((0, 3), dtype=np.float64)

    return (
        np.concatenate(out_v0, axis=0),
        np.concatenate(out_v1, axis=0),
        np.concatenate(out_v2, axis=0),
        np.concatenate(out_frgb, axis=0),
        np.concatenate(out_fa, axis=0),
        np.concatenate(out_brgb, axis=0),
        np.concatenate(out_ba, axis=0),
        cp0,
        cp1,
    )


def _clip_edges_against_plane(
    p0: np.ndarray,
    p1: np.ndarray,
    unit_n: np.ndarray,
    offset_mm: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Clip 3D line segments to ``dot(unit_n, p) <= offset_mm``."""
    if p0.shape[0] == 0:
        return p0, p1
    eps = 1e-4
    d0 = p0 @ unit_n - offset_mm
    d1 = p1 @ unit_n - offset_mm
    in0 = d0 <= eps
    in1 = d1 <= eps

    both_in = in0 & in1
    one_in = in0 ^ in1

    out0 = [p0[both_in]]
    out1 = [p1[both_in]]

    if np.any(one_in):
        q0 = p0[one_in].copy()
        q1 = p1[one_in].copy()
        qd0 = d0[one_in]
        qd1 = d1[one_in]
        qin0 = in0[one_in]
        denom = qd0 - qd1
        safe = np.where(np.abs(denom) > 1e-12, denom, 1.0)
        t = np.clip(qd0 / safe, 0.0, 1.0)[:, None]
        ip = q0 + t * (q1 - q0)
        q1 = np.where(qin0[:, None], ip, q1)
        q0 = np.where(qin0[:, None], q0, ip)
        out0.append(q0)
        out1.append(q1)

    return np.concatenate(out0, axis=0), np.concatenate(out1, axis=0)


# ---------------------------------------------------------------------------
# Vectorized NumPy depth-buffered software rasterizer
# ---------------------------------------------------------------------------


def _rasterize_opaque(
    sx0: np.ndarray,
    sy0: np.ndarray,
    sz0: np.ndarray,
    sx1: np.ndarray,
    sy1: np.ndarray,
    sz1: np.ndarray,
    sx2: np.ndarray,
    sy2: np.ndarray,
    sz2: np.ndarray,
    rgb_u8: np.ndarray,
    zbuf: np.ndarray,
    color_buf: np.ndarray,
) -> None:
    """Rasterize opaque triangles into float32 *zbuf* and uint8 *color_buf*."""
    n = sx0.shape[0]
    if n == 0:
        return
    h, w = zbuf.shape

    # Signed 2x screen area
    area2 = (sx1 - sx0) * (sy2 - sy0) - (sx2 - sx0) * (sy1 - sy0)
    valid = np.abs(area2) > 1e-4
    if not np.any(valid):
        return

    # Bounding boxes clipped to viewport
    min_x = np.maximum(0, np.floor(np.minimum(np.minimum(sx0, sx1), sx2)).astype(np.int32))
    max_x = np.minimum(w, np.ceil(np.maximum(np.maximum(sx0, sx1), sx2)).astype(np.int32))
    min_y = np.maximum(0, np.floor(np.minimum(np.minimum(sy0, sy1), sy2)).astype(np.int32))
    max_y = np.minimum(h, np.ceil(np.maximum(np.maximum(sy0, sy1), sy2)).astype(np.int32))

    valid &= (max_x > min_x) & (max_y > min_y)
    if not np.any(valid):
        return

    # Fast vectorized path for micro- and small-bbox triangles (<= 64 bbox pixels)
    bw = max_x - min_x
    bh = max_y - min_y
    bbox_area = bw * bh
    small_mask = valid & (bbox_area <= 64)
    small_idx = np.nonzero(small_mask)[0]
    if small_idx.size > 0:
        # Process small triangles in pixel-bounded chunks to keep memory modest
        chunk_start = 0
        n_small = small_idx.size
        while chunk_start < n_small:
            # Accumulate up to ~200,000 candidate pixels per batch
            cand_px = 0
            chunk_end = chunk_start
            while chunk_end < n_small and cand_px < 200_000:
                cand_px += int(bbox_area[small_idx[chunk_end]])
                chunk_end += 1
            batch = small_idx[chunk_start:chunk_end]
            chunk_start = chunk_end

            b_min_x = min_x[batch]
            b_min_y = min_y[batch]
            b_bw = bw[batch]
            b_area = bbox_area[batch]
            total_c = int(np.sum(b_area))
            if total_c == 0:
                continue

            tri_rep = np.repeat(np.arange(batch.size, dtype=np.int32), b_area)
            offsets = np.cumsum(b_area) - b_area
            local = np.arange(total_c, dtype=np.int32) - np.repeat(offsets, b_area)
            bw_rep = b_bw[tri_rep]
            px_i = b_min_x[tri_rep] + (local % bw_rep)
            py_i = b_min_y[tri_rep] + (local // bw_rep)
            px_f = px_i.astype(np.float32) + np.float32(0.5)
            py_f = py_i.astype(np.float32) + np.float32(0.5)

            b_a2 = area2[batch]
            neg = b_a2 < 0.0
            bx0 = sx0[batch]
            by0 = sy0[batch]
            bz0 = sz0[batch]
            bx1 = np.where(neg, sx2[batch], sx1[batch])
            by1 = np.where(neg, sy2[batch], sy1[batch])
            bz1 = np.where(neg, sz2[batch], sz1[batch])
            bx2 = np.where(neg, sx1[batch], sx2[batch])
            by2 = np.where(neg, sy1[batch], sy2[batch])
            bz2 = np.where(neg, sz1[batch], sz2[batch])
            b_pos_a2 = np.abs(b_a2)

            x0_r, y0_r, z0_r = bx0[tri_rep], by0[tri_rep], bz0[tri_rep]
            x1_r, y1_r, z1_r = bx1[tri_rep], by1[tri_rep], bz1[tri_rep]
            x2_r, y2_r, z2_r = bx2[tri_rep], by2[tri_rep], bz2[tri_rep]

            e0 = (x2_r - x1_r) * (py_f - y1_r) - (y2_r - y1_r) * (px_f - x1_r)
            e1 = (x0_r - x2_r) * (py_f - y2_r) - (y0_r - y2_r) * (px_f - x2_r)
            e2 = (x1_r - x0_r) * (py_f - y0_r) - (y1_r - y0_r) * (px_f - x0_r)

            inside = (e0 >= -1e-4) & (e1 >= -1e-4) & (e2 >= -1e-4)
            if not np.any(inside):
                continue

            ix = px_i[inside]
            iy = py_i[inside]
            tr_in = tri_rep[inside]
            iz = (
                (e0[inside] * z0_r[inside] + e1[inside] * z1_r[inside] + e2[inside] * z2_r[inside])
                / b_pos_a2[tr_in]
            ).astype(np.float32)
            ic = rgb_u8[batch[tr_in]]

            # Quick reject against current zbuf before resolving intra-batch overlaps
            ahead = iz > zbuf[iy, ix]
            if not np.any(ahead):
                continue
            ix, iy, iz, ic = ix[ahead], iy[ahead], iz[ahead], ic[ahead]

            # Sort ascending by z and keep max-z winner per pixel
            order = np.argsort(iz, kind="mergesort")
            ix, iy, iz, ic = ix[order], iy[order], iz[order], ic[order]
            flat_idx = iy * w + ix
            _, rev_first = np.unique(flat_idx[::-1], return_index=True)
            keep = (flat_idx.size - 1) - rev_first
            kx, ky, kz, kc = ix[keep], iy[keep], iz[keep], ic[keep]
            zbuf[ky, kx] = kz
            color_buf[ky, kx] = kc

    # Exact edge-function rasterizer for larger triangles (> 64 bbox pixels)
    multi_idx = np.nonzero(valid & (~small_mask))[0]
    if multi_idx.size == 0:
        return

    xs = np.arange(w, dtype=np.float32) + 0.5
    ys = np.arange(h, dtype=np.float32) + 0.5

    # Pre-normalize winding to positive area2 so inside test is always >= 0
    for i in multi_idx:
        a2 = float(area2[i])
        x0_f, y0_f, z0_f = float(sx0[i]), float(sy0[i]), float(sz0[i])
        x1_f, y1_f, z1_f = float(sx1[i]), float(sy1[i]), float(sz1[i])
        x2_f, y2_f, z2_f = float(sx2[i]), float(sy2[i]), float(sz2[i])
        if a2 < 0.0:
            x1_f, x2_f = x2_f, x1_f
            y1_f, y2_f = y2_f, y1_f
            z1_f, z2_f = z2_f, z1_f
            a2 = -a2

        bx0, bx1 = int(min_x[i]), int(max_x[i])
        by0, by1 = int(min_y[i]), int(max_y[i])
        px = xs[bx0:bx1][None, :]
        py = ys[by0:by1][:, None]

        # Edge functions: w_k * area2 >= 0
        e0 = (x2_f - x1_f) * (py - y1_f) - (y2_f - y1_f) * (px - x1_f)
        e1 = (x0_f - x2_f) * (py - y2_f) - (y0_f - y2_f) * (px - x2_f)
        e2 = (x1_f - x0_f) * (py - y0_f) - (y1_f - y0_f) * (px - x0_f)

        inside = (e0 >= -1e-4) & (e1 >= -1e-4) & (e2 >= -1e-4)
        if not np.any(inside):
            continue

        inv_a2 = 1.0 / a2
        z_sub = zbuf[by0:by1, bx0:bx1]
        z_interp = (e0 * z0_f + e1 * z1_f + e2 * z2_f) * inv_a2
        vis = inside & (z_interp > z_sub)
        if np.any(vis):
            z_sub[vis] = z_interp[vis]
            color_buf[by0:by1, bx0:bx1][vis] = rgb_u8[i]


def _rasterize_transparent(
    sx0: np.ndarray,
    sy0: np.ndarray,
    sz0: np.ndarray,
    sx1: np.ndarray,
    sy1: np.ndarray,
    sz1: np.ndarray,
    sx2: np.ndarray,
    sy2: np.ndarray,
    sz2: np.ndarray,
    rgb_f32: np.ndarray,
    alpha_f32: np.ndarray,
    zbuf: np.ndarray,
    color_buf: np.ndarray,
) -> None:
    """Alpha-blend transparent triangles back-to-front against the opaque depth buffer."""
    n = sx0.shape[0]
    if n == 0:
        return
    h, w = zbuf.shape

    area2 = (sx1 - sx0) * (sy2 - sy0) - (sx2 - sx0) * (sy1 - sy0)
    min_x = np.maximum(0, np.floor(np.minimum(np.minimum(sx0, sx1), sx2)).astype(np.int32))
    max_x = np.minimum(w, np.ceil(np.maximum(np.maximum(sx0, sx1), sx2)).astype(np.int32))
    min_y = np.maximum(0, np.floor(np.minimum(np.minimum(sy0, sy1), sy2)).astype(np.int32))
    max_y = np.minimum(h, np.ceil(np.maximum(np.maximum(sy0, sy1), sy2)).astype(np.int32))

    valid = (np.abs(area2) > 1e-4) & (max_x > min_x) & (max_y > min_y) & (alpha_f32 > 1e-3)
    indices = np.nonzero(valid)[0]
    if indices.size == 0:
        return

    # Sort back-to-front (smaller centroid depth first)
    z_cent = (sz0[indices] + sz1[indices] + sz2[indices]) / 3.0
    order = indices[np.argsort(z_cent, kind="mergesort")]

    xs = np.arange(w, dtype=np.float32) + 0.5
    ys = np.arange(h, dtype=np.float32) + 0.5

    for i in order:
        a2 = float(area2[i])
        x0_f, y0_f, z0_f = float(sx0[i]), float(sy0[i]), float(sz0[i])
        x1_f, y1_f, z1_f = float(sx1[i]), float(sy1[i]), float(sz1[i])
        x2_f, y2_f, z2_f = float(sx2[i]), float(sy2[i]), float(sz2[i])
        if a2 < 0.0:
            x1_f, x2_f = x2_f, x1_f
            y1_f, y2_f = y2_f, y1_f
            z1_f, z2_f = z2_f, z1_f
            a2 = -a2

        bx0, bx1 = int(min_x[i]), int(max_x[i])
        by0, by1 = int(min_y[i]), int(max_y[i])
        px = xs[bx0:bx1][None, :]
        py = ys[by0:by1][:, None]

        e0 = (x2_f - x1_f) * (py - y1_f) - (y2_f - y1_f) * (px - x1_f)
        e1 = (x0_f - x2_f) * (py - y2_f) - (y0_f - y2_f) * (px - x2_f)
        e2 = (x1_f - x0_f) * (py - y0_f) - (y1_f - y0_f) * (px - x0_f)

        inside = (e0 >= -1e-4) & (e1 >= -1e-4) & (e2 >= -1e-4)
        if not np.any(inside):
            continue

        z_interp = (e0 * z0_f + e1 * z1_f + e2 * z2_f) / a2
        z_sub = zbuf[by0:by1, bx0:bx1]
        vis = inside & (z_interp >= z_sub - 1e-3)
        if np.any(vis):
            a = float(alpha_f32[i])
            dst = color_buf[by0:by1, bx0:bx1][vis].astype(np.float32)
            blended = a * rgb_f32[i] + (1.0 - a) * dst
            color_buf[by0:by1, bx0:bx1][vis] = np.clip(blended, 0.0, 255.0).astype(np.uint8)


def _rasterize_edges_depth_tested(
    ex0: np.ndarray,
    ey0: np.ndarray,
    ez0: np.ndarray,
    ex1: np.ndarray,
    ey1: np.ndarray,
    ez1: np.ndarray,
    zbuf: np.ndarray,
    color_buf: np.ndarray,
    edge_rgb: np.ndarray,
    z_bias: float,
    thickness: int = 1,
) -> None:
    """Draw depth-tested 3D line segments in vectorized chunks on top of *color_buf*."""
    m = ex0.shape[0]
    if m == 0:
        return
    h, w = zbuf.shape

    # Quick viewport reject
    on_screen = (
        (np.maximum(ex0, ex1) >= -1.0)
        & (np.minimum(ex0, ex1) <= w + 1.0)
        & (np.maximum(ey0, ey1) >= -1.0)
        & (np.minimum(ey0, ey1) <= h + 1.0)
    )
    if not np.any(on_screen):
        return
    ex0, ey0, ez0 = ex0[on_screen], ey0[on_screen], ez0[on_screen]
    ex1, ey1, ez1 = ex1[on_screen], ey1[on_screen], ez1[on_screen]

    steps = np.maximum(np.abs(ex1 - ex0), np.abs(ey1 - ey0)).astype(np.int32) + 1
    steps = np.minimum(steps, max(w, h) * 2)

    # Process in chunks to bound peak memory even on large models
    chunk_edges = 4096
    total = ex0.shape[0]
    for start in range(0, total, chunk_edges):
        end = min(total, start + chunk_edges)
        s = steps[start:end]
        total_pts = int(np.sum(s))
        if total_pts == 0:
            continue

        # Build per-segment parameter t in [0, 1] without Python loops
        seg_ids = np.repeat(np.arange(end - start, dtype=np.int32), s)
        offsets = np.cumsum(s) - s
        local_idx = np.arange(total_pts, dtype=np.float32) - np.repeat(offsets, s)
        denom = np.repeat(np.maximum(s - 1, 1).astype(np.float32), s)
        t = local_idx / denom

        x0_r = ex0[start:end][seg_ids]
        y0_r = ey0[start:end][seg_ids]
        z0_r = ez0[start:end][seg_ids]
        x1_r = ex1[start:end][seg_ids]
        y1_r = ey1[start:end][seg_ids]
        z1_r = ez1[start:end][seg_ids]

        px = np.floor(x0_r + t * (x1_r - x0_r)).astype(np.int32)
        py = np.floor(y0_r + t * (y1_r - y0_r)).astype(np.int32)
        pz = z0_r + t * (z1_r - z0_r)

        in_bounds = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        if not np.any(in_bounds):
            continue
        px, py, pz = px[in_bounds], py[in_bounds], pz[in_bounds]

        vis = (pz + z_bias) >= zbuf[py, px]
        if not np.any(vis):
            continue
        vx, vy = px[vis], py[vis]
        color_buf[vy, vx] = edge_rgb
        if thickness > 1:
            for dy_off, dx_off in ((0, 1), (1, 0), (1, 1)):
                nx = np.minimum(w - 1, vx + dx_off)
                ny = np.minimum(h - 1, vy + dy_off)
                color_buf[ny, nx] = edge_rgb


# ---------------------------------------------------------------------------
# HUD / dimension bar overlay (Pillow)
# ---------------------------------------------------------------------------


def _load_hud_font(size: int) -> Any:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _nice_scale_bar_mm(target_mm: float) -> float:
    if target_mm <= 0.0 or not math.isfinite(target_mm):
        return 1000.0
    exp = math.floor(math.log10(target_mm))
    base = 10.0**exp
    for mult in (1.0, 2.0, 5.0, 10.0):
        cand = mult * base
        if cand >= target_mm * 0.6:
            return cand
    return base * 10.0


def _draw_hud(
    img: Image.Image,
    *,
    view_label: str,
    width_mm: float,
    depth_mm: float,
    height_mm: float,
    scale_px_per_mm: float,
    right: np.ndarray,
    up: np.ndarray,
    cut_label: str | None,
    filter_label: str | None,
) -> None:
    """Draw top dimension header, bottom scale bar, and XYZ axis triad."""
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font_main = _load_hud_font(max(12, min(16, w // 64)))
    font_small = _load_hud_font(max(10, min(13, w // 80)))

    # Top bar
    top_h = 34
    draw.rectangle([0, 0, w, top_h], fill=(28, 34, 43))
    left_parts = [f"{view_label} · Parallel"]
    if filter_label:
        left_parts.append(filter_label)
    if cut_label:
        left_parts.append(cut_label)
    left_text = " | ".join(left_parts)
    dim_text = f"W {width_mm:.1f} x D {depth_mm:.1f} x H {height_mm:.1f} mm"
    draw.text((12, 8), left_text, fill=(235, 240, 246), font=font_main)
    try:
        dim_bbox = draw.textbbox((0, 0), dim_text, font=font_main)
        dim_w = dim_bbox[2] - dim_bbox[0]
    except AttributeError:
        dim_w = len(dim_text) * 8
    draw.text((max(12, w - dim_w - 12), 8), dim_text, fill=(255, 214, 102), font=font_main)

    # Bottom bar with scale bar (left) and XYZ axis triad (right, outside model viewport)
    bot_h = 38
    draw.rectangle([0, h - bot_h, w, h], fill=(240, 243, 247))
    draw.line([(0, h - bot_h), (w, h - bot_h)], fill=(205, 212, 220), width=1)

    if scale_px_per_mm > 0.0:
        target_px = max(60.0, min(160.0, w * 0.16))
        bar_mm = _nice_scale_bar_mm(target_px / scale_px_per_mm)
        bar_px = int(round(bar_mm * scale_px_per_mm))
        if bar_px > w - 220:
            bar_mm /= 2.0
            bar_px = int(round(bar_mm * scale_px_per_mm))
        if bar_px >= 12:
            bx0 = 14
            by = h - 15
            draw.line([(bx0, by), (bx0 + bar_px, by)], fill=(30, 36, 44), width=2)
            draw.line([(bx0, by - 4), (bx0, by + 3)], fill=(30, 36, 44), width=2)
            draw.line([(bx0 + bar_px, by - 4), (bx0 + bar_px, by + 3)], fill=(30, 36, 44), width=2)
            bar_lbl = f"{bar_mm / 1000.0:g} m" if bar_mm >= 1000.0 else f"{bar_mm:g} mm"
            draw.text((bx0 + bar_px + 8, h - 25), bar_lbl, fill=(45, 52, 62), font=font_small)

    # Small XYZ axis triad cleanly inside bottom-right footer bar (never overlaps model)
    cx = w - 34
    cy = h - 19
    axis_len = 13.0
    axes = (
        ("X", np.array([1.0, 0.0, 0.0]), (210, 48, 48)),
        ("Y", np.array([0.0, 1.0, 0.0]), (36, 150, 68)),
        ("Z", np.array([0.0, 0.0, 1.0]), (42, 108, 210)),
    )
    for ax_name, ax_vec, ax_col in axes:
        dx = float(np.dot(ax_vec, right)) * axis_len
        dy = -float(np.dot(ax_vec, up)) * axis_len
        if math.hypot(dx, dy) < 2.0:
            continue
        x2 = int(round(cx + dx))
        y2 = int(round(cy + dy))
        draw.line([(cx, cy), (x2, y2)], fill=ax_col, width=2)
        draw.text((x2 + 2, y2 - 6), ax_name, fill=ax_col, font=font_small)


# ---------------------------------------------------------------------------
# Main public function: file_view
# ---------------------------------------------------------------------------


def file_view(
    path: str,
    view: str | None = None,
    *,
    scene: str | None = None,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    out_path: str = "",
    target: str | None = None,
    tag: str | None = None,
    hide_tags: list[str] | tuple[str, ...] | set[str] | str | None = None,
    include_hidden: bool = False,
    cut_z_mm: float | None = None,
    cut_plane: dict[str, Any] | None = None,
    show_edges: bool = True,
    show_dimensions: bool = True,
    background: str = "#f4f6f8",
    max_triangles: int = DEFAULT_MAX_TRIANGLES,
    return_bytes: bool = False,
) -> dict[str, Any]:
    """Render an offline parallel-projection PNG of a ``.skp`` file via NumPy & Pillow.

    Never starts SketchUp, uses no GPU, and traverses ``openskp.SkpFile.parse()``
    directly in float64 (immune to openskp #903 in ``build_scene()``).
    Supports standard views, saved SketchUp scenes (``scene``), and explicit tag
    exclusion (``hide_tags``).
    """
    t_start = time.perf_counter()

    # Validate inputs
    explicit_view_str = view.strip() if isinstance(view, str) else ""
    scene_query = scene.strip() if isinstance(scene, str) and scene.strip() else None

    if explicit_view_str or scene_query is None:
        view_spec = _resolve_view(explicit_view_str or "iso_se")
        if view_spec is None:
            return {
                "error": (
                    f"Unknown view {view!r}. Supported views: {', '.join(SUPPORTED_VIEWS)} "
                    f"(aliases: {', '.join(sorted(_VIEW_ALIASES.keys()))})."
                )
            }
        canon_view, right, up, view_dir, view_label = view_spec
    else:
        canon_view = "scene"
        right = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        up = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        view_dir = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        view_label = f"Scene: {scene_query}"

    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or not (MIN_IMAGE_DIM <= width <= MAX_IMAGE_DIM)
    ):
        return {
            "error": f"width must be an integer between {MIN_IMAGE_DIM} and {MAX_IMAGE_DIM}, got {width!r}."
        }
    if (
        isinstance(height, bool)
        or not isinstance(height, int)
        or not (MIN_IMAGE_DIM <= height <= MAX_IMAGE_DIM)
    ):
        return {
            "error": f"height must be an integer between {MIN_IMAGE_DIM} and {MAX_IMAGE_DIM}, got {height!r}."
        }
    if isinstance(max_triangles, bool) or not isinstance(max_triangles, int) or max_triangles < 1:
        return {"error": f"max_triangles must be a positive integer, got {max_triangles!r}."}

    hide_tag_names, hide_tag_lower, hide_err = _normalize_hide_tags(hide_tags)
    if hide_err is not None:
        return {"error": hide_err}

    cut_spec, cut_err = _parse_cut_plane(cut_z_mm, cut_plane)
    if cut_err is not None:
        return {"error": cut_err}

    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    # Resolve saved scene if requested
    matched_page: openskp_model.Page | None = None
    scene_hidden_tags: list[str] = []
    scene_hidden_eids: set[int] = set()
    use_scene_camera = False
    scene_target_mm: np.ndarray | None = None
    scene_frame_height_mm: float | None = None
    scene_is_parallel = True
    scene_eye_mm: np.ndarray | None = None

    if scene_query is not None:
        pages = list(getattr(model, "pages", []) or [])
        target_low = scene_query.lower()
        for page in pages:
            if (page.name or "").strip().lower() == target_low:
                matched_page = page
                break
        if matched_page is None:
            avail = [p.name for p in pages if getattr(p, "name", None)]
            avail_text = ", ".join(repr(n) for n in avail) if avail else "(none)"
            return {
                "error": (
                    f"Scene {scene!r} not found in {resolved.name}. Available scenes: {avail_text}."
                ),
                "path": str(resolved),
                "available_scenes": avail,
            }
        scene_hidden_tags = [
            str(t).strip()
            for t in (getattr(matched_page, "hidden_layers", None) or [])
            if str(t).strip()
        ]
        scene_hidden_eids = {
            int(eid) for eid in (getattr(matched_page, "hidden_entity_ids", None) or [])
        }
        if not explicit_view_str:
            use_scene_camera = True
            (
                right,
                up,
                view_dir,
                scene_target_mm,
                scene_frame_height_mm,
                scene_is_parallel,
                scene_eye_mm,
                view_label,
            ) = _camera_from_scene(matched_page)
            canon_view = "scene"
        else:
            view_label = f"{view_label} (Scene: {matched_page.name})"

    model_hidden_tags_lower = {
        layer.name.lower() for layer in model.layers if layer.hidden and layer.name
    }
    explicit_hidden_tags_lower = set(hide_tag_lower)
    for st in scene_hidden_tags:
        explicit_hidden_tags_lower.add(st.lower())

    mat_table = _build_material_table(model)
    def_cache: dict[int, _LocalDefMesh] = {}

    def _get_def_mesh(defn: openskp_model.Definition) -> _LocalDefMesh:
        key = id(defn)
        cached = def_cache.get(key)
        if cached is None:
            cached = _LocalDefMesh(defn)
            def_cache[key] = cached
        return cached

    target_query = target.strip().lower() if isinstance(target, str) and target.strip() else None
    tag_query = tag.strip().lower() if isinstance(tag, str) and tag.strip() else None

    v0_chunks: list[np.ndarray] = []
    v1_chunks: list[np.ndarray] = []
    v2_chunks: list[np.ndarray] = []
    frgb_chunks: list[np.ndarray] = []
    fa_chunks: list[np.ndarray] = []
    brgb_chunks: list[np.ndarray] = []
    ba_chunks: list[np.ndarray] = []
    ep0_chunks: list[np.ndarray] = []
    ep1_chunks: list[np.ndarray] = []

    total_tris = 0
    instances_drawn = 0
    skipped_hidden = 0
    target_matched = target_query is None
    limit_exceeded: list[int] = []

    def _resolve_mat(
        face_mid: int | None,
        inherited_mid: int | None,
        default_rgb: np.ndarray,
    ) -> tuple[np.ndarray, float]:
        mid = face_mid if face_mid is not None else inherited_mid
        if mid is not None and mid in mat_table:
            return mat_table[mid]
        return default_rgb, 1.0

    def _collect_defn(
        defn: openskp_model.Definition,
        world_mat: tuple[float, ...],
        eff_tag: str,
        eff_mat_id: int | None,
        parent_hidden: bool,
    ) -> None:
        nonlocal total_tris, skipped_hidden
        mesh = _get_def_mesh(defn)
        det = _matrix_det3(world_mat)
        mirrored = det < 0.0

        # Faces
        n_faces = mesh.face_tri_v0.shape[0]
        if n_faces > 0:
            keep_idx: list[int] = []
            for i in range(n_faces):
                f_tag = _effective_tag(mesh.face_tag[i], eff_tag)
                f_tag_low = f_tag.lower()
                f_id = mesh.face_id[i]
                if f_tag_low in explicit_hidden_tags_lower or (
                    f_id is not None and f_id in scene_hidden_eids
                ):
                    skipped_hidden += 1
                    continue
                f_hidden = (
                    parent_hidden or mesh.face_hidden[i] or (f_tag_low in model_hidden_tags_lower)
                )
                if f_hidden and not include_hidden:
                    skipped_hidden += 1
                    continue
                if tag_query is not None and f_tag_low != tag_query:
                    continue
                keep_idx.append(i)

            if keep_idx:
                total_tris += len(keep_idx)
                if total_tris > max_triangles:
                    limit_exceeded.append(total_tris)
                    return

                idx_arr = np.asarray(keep_idx, dtype=np.int32)
                w0 = _transform_points_mm(mesh.face_tri_v0[idx_arr], world_mat)
                w1 = _transform_points_mm(mesh.face_tri_v1[idx_arr], world_mat)
                w2 = _transform_points_mm(mesh.face_tri_v2[idx_arr], world_mat)
                if mirrored:
                    # Restore outward front-normal CCW winding when det(M) < 0
                    w1, w2 = w2, w1

                frgb = np.empty((len(keep_idx), 3), dtype=np.float32)
                fa = np.empty(len(keep_idx), dtype=np.float32)
                brgb = np.empty((len(keep_idx), 3), dtype=np.float32)
                ba = np.empty(len(keep_idx), dtype=np.float32)
                for k, orig_i in enumerate(keep_idx):
                    fc, fop = _resolve_mat(
                        mesh.face_front_mat[orig_i], eff_mat_id, _DEFAULT_FRONT_RGB
                    )
                    bc, bop = _resolve_mat(
                        mesh.face_back_mat[orig_i], eff_mat_id, _DEFAULT_BACK_RGB
                    )
                    frgb[k] = fc
                    fa[k] = fop
                    brgb[k] = bc
                    ba[k] = bop

                v0_chunks.append(w0)
                v1_chunks.append(w1)
                v2_chunks.append(w2)
                frgb_chunks.append(frgb)
                fa_chunks.append(fa)
                brgb_chunks.append(brgb)
                ba_chunks.append(ba)

        # Edges
        if show_edges and mesh.edge_p0.shape[0] > 0:
            ek_idx: list[int] = []
            for i in range(mesh.edge_p0.shape[0]):
                e_tag = _effective_tag(mesh.edge_tag[i], eff_tag)
                e_tag_low = e_tag.lower()
                e_id = mesh.edge_id[i]
                if e_tag_low in explicit_hidden_tags_lower or (
                    e_id is not None and e_id in scene_hidden_eids
                ):
                    continue
                e_hidden = (
                    parent_hidden or mesh.edge_hidden[i] or (e_tag_low in model_hidden_tags_lower)
                )
                if e_hidden and not include_hidden:
                    continue
                if tag_query is not None and e_tag_low != tag_query:
                    continue
                ek_idx.append(i)
            if ek_idx:
                e_arr = np.asarray(ek_idx, dtype=np.int32)
                ep0_chunks.append(_transform_points_mm(mesh.edge_p0[e_arr], world_mat))
                ep1_chunks.append(_transform_points_mm(mesh.edge_p1[e_arr], world_mat))

    def _walk(
        parent_defn: openskp_model.Definition,
        parent_mat: tuple[float, ...],
        parent_path: str,
        parent_tag: str,
        parent_mat_id: int | None,
        parent_hidden: bool,
        in_target_subtree: bool,
        active: set[int],
    ) -> None:
        nonlocal instances_drawn, skipped_hidden, target_matched
        if limit_exceeded:
            return

        if in_target_subtree:
            _collect_defn(parent_defn, parent_mat, parent_tag, parent_mat_id, parent_hidden)
            if limit_exceeded:
                return

        for inst, child_defn, full_path in _build_unique_child_paths(
            parent_defn.instances, model, parent_path
        ):
            if limit_exceeded:
                return
            if inst.ref_idx is None or inst.ref_idx in active:
                continue

            local_mat = _normalize_matrix(inst.matrix)
            world_mat = _multiply_matrices(parent_mat, local_mat)
            eff_tag = _effective_tag(inst.layer, parent_tag)
            eff_tag_low = eff_tag.lower()
            eff_mat_id = inst.material_id if inst.material_id is not None else parent_mat_id
            inst_id = getattr(inst, "id", None)
            inst_explicit_hidden = (eff_tag_low in explicit_hidden_tags_lower) or (
                inst_id is not None and int(inst_id) in scene_hidden_eids
            )
            inst_hidden = (
                parent_hidden
                or bool(getattr(inst, "hidden", False))
                or (eff_tag_low in model_hidden_tags_lower)
            )

            disp_name = _instance_display_name(inst, child_defn)
            inst_guid = (getattr(inst, "guid", None) or "").lower()
            def_name = (child_defn.name or "").lower()
            def_guid = (getattr(child_defn, "guid", None) or "").lower()

            matches_here = False
            if (
                target_query is not None
                and not in_target_subtree
                and (
                    full_path.lower() == target_query
                    or disp_name.lower() == target_query
                    or (inst_guid and inst_guid == target_query)
                    or def_name == target_query
                    or (def_guid and def_guid == target_query)
                )
            ):
                matches_here = True
                target_matched = True

            next_in_target = in_target_subtree or matches_here

            if inst_explicit_hidden:
                if next_in_target:
                    skipped_hidden += 1
                continue

            if inst_hidden and not include_hidden:
                if next_in_target:
                    skipped_hidden += 1
                continue

            if next_in_target:
                instances_drawn += 1

            active.add(inst.ref_idx)
            _walk(
                child_defn,
                world_mat,
                full_path,
                eff_tag,
                eff_mat_id,
                inst_hidden,
                next_in_target,
                active,
            )
            active.discard(inst.ref_idx)

    root_in_target = target_query is None or target_query == "root"
    if target_query == "root":
        target_matched = True
        # Render only loose root geometry
        _collect_defn(model.root, _IDENTITY_MAT, DEFAULT_TAG, None, False)
    else:
        _walk(model.root, _IDENTITY_MAT, "", DEFAULT_TAG, None, False, root_in_target, set())

    if limit_exceeded:
        return {
            "error": (
                f"Model exceeds max_triangles={max_triangles:,} (stopped at {limit_exceeded[0]:,} triangles). "
                "Filter with target=... or tag=..., or increase max_triangles."
            ),
            "path": str(resolved),
            "max_triangles": max_triangles,
            "triangle_count_at_abort": limit_exceeded[0],
        }

    if target_query is not None and not target_matched:
        return {
            "error": f"Target {target!r} not found in {resolved.name}.",
            "path": str(resolved),
        }

    if not v0_chunks and not ep0_chunks:
        hint = " Try include_hidden=True." if skipped_hidden > 0 and not include_hidden else ""
        return {
            "error": f"No visible geometry matched the requested view/filter in {resolved.name}.{hint}",
            "path": str(resolved),
            "skipped_hidden": skipped_hidden,
        }

    if v0_chunks:
        v0 = np.concatenate(v0_chunks, axis=0)
        v1 = np.concatenate(v1_chunks, axis=0)
        v2 = np.concatenate(v2_chunks, axis=0)
        frgb = np.concatenate(frgb_chunks, axis=0)
        fa = np.concatenate(fa_chunks, axis=0)
        brgb = np.concatenate(brgb_chunks, axis=0)
        ba = np.concatenate(ba_chunks, axis=0)
    else:
        empty3 = np.empty((0, 3), dtype=np.float64)
        empty3f = np.empty((0, 3), dtype=np.float32)
        empty1f = np.empty((0,), dtype=np.float32)
        v0 = v1 = v2 = empty3
        frgb = brgb = empty3f
        fa = ba = empty1f

    if ep0_chunks:
        ep0 = np.concatenate(ep0_chunks, axis=0)
        ep1 = np.concatenate(ep1_chunks, axis=0)
    else:
        ep0 = np.empty((0, 3), dtype=np.float64)
        ep1 = np.empty((0, 3), dtype=np.float64)

    # Record uncut bounds before section clipping
    all_pts_pre: list[np.ndarray] = []
    if v0.shape[0] > 0:
        all_pts_pre.extend([v0, v1, v2])
    if ep0.shape[0] > 0:
        all_pts_pre.extend([ep0, ep1])
    stacked_pre = np.concatenate(all_pts_pre, axis=0)
    pre_min = stacked_pre.min(axis=0)
    pre_max = stacked_pre.max(axis=0)
    pre_size = pre_max - pre_min

    # Apply section cut plane if requested
    cut_p0 = np.empty((0, 3), dtype=np.float64)
    cut_p1 = np.empty((0, 3), dtype=np.float64)
    cut_label: str | None = None
    cut_info: dict[str, Any] | None = None
    if cut_spec is not None:
        unit_n, offset_mm, cut_label = cut_spec
        v0, v1, v2, frgb, fa, brgb, ba, cut_p0, cut_p1 = _clip_triangles_against_plane(
            v0, v1, v2, frgb, fa, brgb, ba, unit_n, offset_mm
        )
        ep0, ep1 = _clip_edges_against_plane(ep0, ep1, unit_n, offset_mm)
        cut_info = {
            "normal": [
                round(float(unit_n[0]), 6),
                round(float(unit_n[1]), 6),
                round(float(unit_n[2]), 6),
            ],
            "offset_mm": round(float(offset_mm), 4),
            "description": cut_label,
            "cut_edge_count": int(cut_p0.shape[0]),
        }

    # Final visible bounds after cut
    all_pts_post: list[np.ndarray] = []
    if v0.shape[0] > 0:
        all_pts_post.extend([v0, v1, v2])
    if ep0.shape[0] > 0:
        all_pts_post.extend([ep0, ep1])
    if cut_p0.shape[0] > 0:
        all_pts_post.extend([cut_p0, cut_p1])
    if not all_pts_post:
        return {
            "error": f"Section cut ({cut_label}) removed all visible geometry in {resolved.name}.",
            "path": str(resolved),
            "cut": cut_info,
        }

    stacked_post = np.concatenate(all_pts_post, axis=0)
    b_min = stacked_post.min(axis=0)
    b_max = stacked_post.max(axis=0)
    b_size = b_max - b_min

    # For perspective saved scenes, clip geometry strictly behind the camera eye
    # so walls behind an interior camera do not occlude the scene view.
    if use_scene_camera and not scene_is_parallel and scene_eye_mm is not None:
        eye_z = float(scene_eye_mm @ view_dir) - 1.0
        if v0.shape[0] > 0:
            v0, v1, v2, frgb, fa, brgb, ba, _, _ = _clip_triangles_against_plane(
                v0, v1, v2, frgb, fa, brgb, ba, view_dir, eye_z
            )
        if ep0.shape[0] > 0:
            ep0, ep1 = _clip_edges_against_plane(ep0, ep1, view_dir, eye_z)
        if cut_p0.shape[0] > 0:
            cut_p0, cut_p1 = _clip_edges_against_plane(cut_p0, cut_p1, view_dir, eye_z)

    # Parallel projection camera fitting
    u_all = stacked_post @ right
    v_all = stacked_post @ up
    z_all = stacked_post @ view_dir
    u_min, u_max = float(u_all.min()), float(u_all.max())
    v_min, v_max = float(v_all.min()), float(v_all.max())
    z_min, z_max = float(z_all.min()), float(z_all.max())

    span_u = max(u_max - u_min, 1.0)
    span_v = max(v_max - v_min, 1.0)
    depth_span = max(z_max - z_min, 1.0)
    mid_u = 0.5 * (u_min + u_max)
    mid_v = 0.5 * (v_min + v_max)

    hud_top = 34 if show_dimensions else 0
    hud_bottom = 38 if show_dimensions else 0
    pad = max(16, int(round(min(width, height) * 0.04)))
    vp_x0 = pad
    vp_y0 = hud_top + pad
    vp_x1 = max(vp_x0 + 16, width - pad)
    vp_y1 = max(vp_y0 + 16, height - hud_bottom - pad)
    vp_w = float(vp_x1 - vp_x0)
    vp_h = float(vp_y1 - vp_y0)

    if (
        use_scene_camera
        and scene_target_mm is not None
        and scene_frame_height_mm is not None
        and target_query is None
        and tag_query is None
    ):
        mid_u = float(scene_target_mm @ right)
        mid_v = float(scene_target_mm @ up)
        scale = vp_h / scene_frame_height_mm
    else:
        scale = min(vp_w / span_u, vp_h / span_v)
    cx = 0.5 * (vp_x0 + vp_x1)
    cy = 0.5 * (vp_y0 + vp_y1)

    def _project_pts(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        u = pts @ right
        v = pts @ up
        z = pts @ view_dir
        sx = (cx + (u - mid_u) * scale).astype(np.float32)
        sy = (cy - (v - mid_v) * scale).astype(np.float32)
        return sx, sy, z.astype(np.float32)

    # Framebuffer & depth buffer
    bg_rgb = _parse_hex_rgb(background)
    color_buf = np.broadcast_to(bg_rgb, (height, width, 3)).copy()
    zbuf = np.full((height, width), -np.inf, dtype=np.float32)

    opaque_count = 0
    transparent_count = 0

    if v0.shape[0] > 0:
        # Compute world triangle normals (front side = CCW cross product)
        e1 = v1 - v0
        e2 = v2 - v0
        normals = np.cross(e1, e2)
        n_lens = np.linalg.norm(normals, axis=1)
        non_degen = n_lens > 1e-12
        if np.any(non_degen):
            v0 = v0[non_degen]
            v1 = v1[non_degen]
            v2 = v2[non_degen]
            frgb = frgb[non_degen]
            fa = fa[non_degen]
            brgb = brgb[non_degen]
            ba = ba[non_degen]
            normals = normals[non_degen] / n_lens[non_degen][:, None]

            # Front vs back side selection relative to camera view_dir
            ndotv = normals @ view_dir
            is_front = ndotv >= 0.0
            shade_normals = np.where(is_front[:, None], normals, -normals)
            base_rgb = np.where(is_front[:, None], frgb, brgb)
            base_alpha = np.where(is_front, fa, ba)

            # Simple two-light architectural shading in camera space
            l_key = _normalize_vec3(
                tuple((0.35 * right + 0.55 * up + 0.76 * view_dir).tolist())  # type: ignore[arg-type]
            )
            l_fill = _normalize_vec3(
                tuple((-0.45 * right - 0.20 * up + 0.87 * view_dir).tolist())  # type: ignore[arg-type]
            )
            diff_key = np.maximum(0.0, shade_normals @ l_key)
            diff_fill = np.maximum(0.0, shade_normals @ l_fill)
            intensity = (0.42 + 0.46 * diff_key + 0.12 * diff_fill).astype(np.float32)
            shaded_rgb = np.clip(base_rgb * intensity[:, None], 0.0, 255.0)

            sx0, sy0, sz0 = _project_pts(v0)
            sx1, sy1, sz1 = _project_pts(v1)
            sx2, sy2, sz2 = _project_pts(v2)

            # Deterministic tie-breaker for coplanar front/back faces (e.g. wall base
            # sitting flush on a slab top): front-facing faces win cleanly over
            # coplanar back faces without z-fighting stipple.
            back_nudge = np.float32(max(depth_span * 1e-5, 0.02))
            back_mask = ~is_front
            if np.any(back_mask):
                sz0 = np.where(back_mask, sz0 - back_nudge, sz0)
                sz1 = np.where(back_mask, sz1 - back_nudge, sz1)
                sz2 = np.where(back_mask, sz2 - back_nudge, sz2)

            is_opaque = base_alpha >= 0.995
            opaque_count = int(np.sum(is_opaque))
            transparent_count = int(v0.shape[0] - opaque_count)

            if opaque_count > 0:
                _rasterize_opaque(
                    sx0[is_opaque],
                    sy0[is_opaque],
                    sz0[is_opaque],
                    sx1[is_opaque],
                    sy1[is_opaque],
                    sz1[is_opaque],
                    sx2[is_opaque],
                    sy2[is_opaque],
                    sz2[is_opaque],
                    shaded_rgb[is_opaque].astype(np.uint8),
                    zbuf,
                    color_buf,
                )

            if transparent_count > 0:
                is_trans = ~is_opaque
                _rasterize_transparent(
                    sx0[is_trans],
                    sy0[is_trans],
                    sz0[is_trans],
                    sx1[is_trans],
                    sy1[is_trans],
                    sz1[is_trans],
                    sx2[is_trans],
                    sy2[is_trans],
                    sz2[is_trans],
                    shaded_rgb[is_trans],
                    base_alpha[is_trans],
                    zbuf,
                    color_buf,
                )

    # Depth-tested model edges on top (bias keeps coplanar edges crisp without bleed-through)
    z_bias = float(max(depth_span * 1.5e-3, 0.5))
    if show_edges and ep0.shape[0] > 0:
        ex0, ey0, ez0 = _project_pts(ep0)
        ex1, ey1, ez1 = _project_pts(ep1)
        _rasterize_edges_depth_tested(
            ex0, ey0, ez0, ex1, ey1, ez1, zbuf, color_buf, _EDGE_RGB, z_bias, thickness=1
        )

    # Section cut edges drawn cleanly with slightly higher prominence
    if cut_p0.shape[0] > 0:
        cx0, cy0, cz0 = _project_pts(cut_p0)
        cx1, cy1, cz1 = _project_pts(cut_p1)
        _rasterize_edges_depth_tested(
            cx0, cy0, cz0, cx1, cy1, cz1, zbuf, color_buf, _CUT_EDGE_RGB, z_bias * 2.0, thickness=2
        )

    img = Image.fromarray(color_buf, mode="RGB")

    width_mm = round(float(b_size[0]), 2)
    depth_mm = round(float(b_size[1]), 2)
    height_mm = round(float(b_size[2]), 2)

    if show_dimensions:
        filter_parts: list[str] = []
        if target_query is not None:
            filter_parts.append(f"Target: {target}")
        if tag_query is not None:
            filter_parts.append(f"Tag: {tag}")
        all_hidden_display: list[str] = []
        seen_hd: set[str] = set()
        for nm in [*scene_hidden_tags, *hide_tag_names]:
            low = nm.lower()
            if low not in seen_hd:
                seen_hd.add(low)
                all_hidden_display.append(nm)
        if all_hidden_display:
            filter_parts.append(f"Hidden: {', '.join(all_hidden_display)}")
        _draw_hud(
            img,
            view_label=view_label,
            width_mm=width_mm,
            depth_mm=depth_mm,
            height_mm=height_mm,
            scale_px_per_mm=scale,
            right=right,
            up=up,
            cut_label=cut_label,
            filter_label=", ".join(filter_parts) if filter_parts else None,
        )

    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG", optimize=False)
    png_bytes = png_buf.getvalue()

    written_path: str | None = None
    if out_path and str(out_path).strip():
        out_p = pathlib.Path(out_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        written_path = str(out_p)

    render_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

    result: dict[str, Any] = {
        "path": str(resolved),
        "view": canon_view,
        "scene": matched_page.name if matched_page is not None else None,
        "projection": "parallel",
        "width": width,
        "height": height,
        "size_bytes": len(png_bytes),
        "out_path": written_path,
        "overall_dimensions_mm": {
            "width_mm": width_mm,
            "depth_mm": depth_mm,
            "height_mm": height_mm,
        },
        "bounds_mm": {
            "min": [
                round(float(b_min[0]), 2),
                round(float(b_min[1]), 2),
                round(float(b_min[2]), 2),
            ],
            "max": [
                round(float(b_max[0]), 2),
                round(float(b_max[1]), 2),
                round(float(b_max[2]), 2),
            ],
            "size": [width_mm, depth_mm, height_mm],
        },
        "camera": {
            "view": canon_view,
            "scene": matched_page.name if matched_page is not None else None,
            "projection": "parallel",
            "right": [round(float(x), 6) for x in right],
            "up": [round(float(x), 6) for x in up],
            "view_dir": [round(float(x), 6) for x in view_dir],
            "center_uv_mm": [round(mid_u, 4), round(mid_v, 4)],
            "center_px": [round(cx, 4), round(cy, 4)],
            "scale_px_per_mm": round(scale, 8),
            "viewport_px": [vp_x0, vp_y0, vp_x1, vp_y1],
        },
        "counts": {
            "triangles": opaque_count + transparent_count,
            "opaque_triangles": opaque_count,
            "transparent_triangles": transparent_count,
            "edges": int(ep0.shape[0]),
            "cut_edges": int(cut_p0.shape[0]),
            "instances_drawn": instances_drawn,
            "skipped_hidden": skipped_hidden,
            "max_triangles": max_triangles,
        },
        "filter": {
            "target": target,
            "tag": tag,
            "scene": matched_page.name if matched_page is not None else None,
            "scene_hidden_tags": scene_hidden_tags,
            "hide_tags": hide_tag_names,
            "include_hidden": include_hidden,
        },
        "cut": cut_info,
        "render_ms": render_ms,
    }
    if cut_info is not None:
        result["uncut_bounds_mm"] = {
            "min": [
                round(float(pre_min[0]), 2),
                round(float(pre_min[1]), 2),
                round(float(pre_min[2]), 2),
            ],
            "max": [
                round(float(pre_max[0]), 2),
                round(float(pre_max[1]), 2),
                round(float(pre_max[2]), 2),
            ],
            "size": [
                round(float(pre_size[0]), 2),
                round(float(pre_size[1]), 2),
                round(float(pre_size[2]), 2),
            ],
        }
    if return_bytes:
        result["png_bytes"] = png_bytes
    return result
