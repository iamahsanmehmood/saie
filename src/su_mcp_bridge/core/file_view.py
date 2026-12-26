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

import difflib
import io
import math
import os
import pathlib
import time
from collections.abc import Callable
from typing import Any

import numpy as np
from openskp import model as openskp_model
from PIL import Image, ImageDraw, ImageFont

from su_mcp_bridge.core.face_textures import (
    PIXELS_PER_BATCH,
    ModelTextures,
    texture_colours,
    uv_map,
    world_to_local,
)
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
DEFAULT_MAX_TRIANGLES = 1_000_000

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


def _entity_tag_str(entity: Any) -> str:
    """Return an entity's resolved tag name (``layer_name`` str, else ``layer`` str, else ``""``)."""
    ln = getattr(entity, "layer_name", None)
    if isinstance(ln, str) and ln:
        return ln
    ly = getattr(entity, "layer", None)
    if isinstance(ly, str) and ly:
        return ly
    return ""


def _parse_vec3_mm(raw: Any, name: str) -> tuple[np.ndarray | None, str | None]:
    """Validate a 3-element finite numeric vector in mm."""
    if raw is None:
        return None, None
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if len(parts) != 3:
            return None, f"{name} must be 3 comma-separated numbers 'x,y,z', got {raw!r}."
        raw_seq: list[Any] = parts
    elif isinstance(raw, (list, tuple)) and len(raw) == 3:
        raw_seq = list(raw)
    else:
        return None, f"{name} must be a 3-element [x, y, z] list in mm."
    vals: list[float] = []
    for item in raw_seq:
        if isinstance(item, bool):
            return None, f"{name} elements must be finite numbers."
        try:
            v = float(item)
        except (TypeError, ValueError):
            return None, f"{name} elements must be finite numbers."
        if not math.isfinite(v):
            return None, f"{name} elements must be finite numbers."
        vals.append(v)
    return np.array(vals, dtype=np.float64), None


def _parse_focus_spec(
    focus: str | list[float] | tuple[float, ...] | dict[str, Any] | None,
) -> tuple[tuple[str, Any] | None, str | None]:
    """Parse ``focus`` into ``('box', (min_mm, max_mm))`` or ``('name', query_str)``."""
    if focus is None:
        return None, None
    if isinstance(focus, str):
        text = focus.strip()
        if not text:
            return None, None
        # Allow comma-separated 6-number box in CLI: "x0,y0,z0,x1,y1,z1"
        parts = [p.strip() for p in text.split(",")]
        if len(parts) == 6:
            try:
                nums = [float(p) for p in parts]
                if all(math.isfinite(n) for n in nums):
                    p0 = np.array(nums[:3], dtype=np.float64)
                    p1 = np.array(nums[3:], dtype=np.float64)
                    return ("box", (np.minimum(p0, p1), np.maximum(p0, p1))), None
            except ValueError:
                pass
        return ("name", text), None
    if isinstance(focus, (list, tuple)) and len(focus) == 6:
        nums = []
        for item in focus:
            if isinstance(item, bool):
                return None, "focus box coordinates must be finite numbers."
            try:
                v = float(item)
            except (TypeError, ValueError):
                return None, "focus box coordinates must be finite numbers."
            if not math.isfinite(v):
                return None, "focus box coordinates must be finite numbers."
            nums.append(v)
        p0 = np.array(nums[:3], dtype=np.float64)
        p1 = np.array(nums[3:], dtype=np.float64)
        return ("box", (np.minimum(p0, p1), np.maximum(p0, p1))), None
    if isinstance(focus, dict):
        lo_raw = focus.get("min_mm", focus.get("min"))
        hi_raw = focus.get("max_mm", focus.get("max"))
        lo, err1 = _parse_vec3_mm(lo_raw, "focus.min_mm")
        hi, err2 = _parse_vec3_mm(hi_raw, "focus.max_mm")
        if err1 or err2 or lo is None or hi is None:
            return None, err1 or err2 or "focus dict requires 'min_mm' and 'max_mm' [x,y,z]."
        return ("box", (np.minimum(lo, hi), np.maximum(lo, hi))), None
    return (
        None,
        "focus must be a part/definition name, a 6-number [x0,y0,z0,x1,y1,z1] box, or {min_mm, max_mm}.",
    )


def _closest_names(query: str, candidates: list[str], limit: int = 6) -> list[str]:
    """Return closest matching names (substring matches first, then difflib fuzzy matches)."""
    q_low = query.strip().lower()
    seen_low: dict[str, str] = {}
    for c in candidates:
        if not c:
            continue
        low = c.lower()
        if low not in seen_low:
            seen_low[low] = c
    if not seen_low:
        return []
    sub_hits = [orig for low, orig in seen_low.items() if q_low in low or low in q_low]
    sub_hits.sort(key=lambda s: (abs(len(s) - len(query)), s.lower()))
    out: list[str] = []
    out_low: set[str] = set()
    for hit in sub_hits:
        if len(out) >= limit:
            return out
        out.append(hit)
        out_low.add(hit.lower())
    fuzzy = difflib.get_close_matches(q_low, list(seen_low.keys()), n=limit, cutoff=0.35)
    for f_low in fuzzy:
        if f_low not in out_low and len(out) < limit:
            out.append(seen_low[f_low])
            out_low.add(f_low)
    return out


def _camera_basis_from_eye_target(
    eye_mm: np.ndarray,
    target_mm: np.ndarray,
    up_hint_raw: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Return ``(right, up, view_dir, dist_mm)`` with ``view_dir = normalize(eye - target)``."""
    raw_dir = eye_mm - target_mm
    dist_mm = float(np.linalg.norm(raw_dir))
    if dist_mm <= 1e-9:
        view_dir = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        view_dir = raw_dir / dist_mm

    up_norm = float(np.linalg.norm(up_hint_raw)) if up_hint_raw is not None else 0.0

    if up_norm <= 1e-9:
        up_hint = (
            np.array([0.0, 0.0, 1.0], dtype=np.float64)
            if abs(float(view_dir[2])) < 0.99
            else np.array([0.0, 1.0, 0.0], dtype=np.float64)
        )
    else:
        up_hint = up_hint_raw / up_norm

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
    return right, up, view_dir, dist_mm


def _camera_from_scene(
    page: openskp_model.Page,
) -> (
    tuple[
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        float | None,
        float,
        bool,
        np.ndarray,
        str,
    ]
    | None
):
    """Extract camera basis and framing in mm from a SketchUp saved scene (``Page``).

    Returns ``None`` when the scene was saved without a camera (``eye`` or ``target`` is ``None``).
    """
    raw_eye = getattr(page, "eye", None)
    raw_target = getattr(page, "target", None)
    if raw_eye is None or raw_target is None or len(raw_eye) < 3 or len(raw_target) < 3:
        return None
    eye_mm = np.array(raw_eye[:3], dtype=np.float64) * INCHES_TO_MM
    target_mm = np.array(raw_target[:3], dtype=np.float64) * INCHES_TO_MM
    if not (np.all(np.isfinite(eye_mm)) and np.all(np.isfinite(target_mm))):
        return None
    raw_up = getattr(page, "up", None)
    up_raw = (
        np.array(raw_up[:3], dtype=np.float64) if raw_up is not None and len(raw_up) >= 3 else None
    )
    if up_raw is not None and not np.all(np.isfinite(up_raw)):
        up_raw = None
    right, up, view_dir, _dist_mm = _camera_basis_from_eye_target(eye_mm, target_mm, up_raw)

    is_parallel = bool(getattr(page, "parallel", False))
    frame_height_mm: float | None = None
    fov_deg = float(getattr(page, "fov", 35.0) or 35.0)
    if not math.isfinite(fov_deg) or not (1.0 <= fov_deg <= 175.0):
        fov_deg = 35.0
    if is_parallel:
        oh = float(getattr(page, "ortho_height", 0.0) or 0.0)
        if math.isfinite(oh) and oh > 1e-6:
            frame_height_mm = oh * INCHES_TO_MM

    label = f"Scene: {page.name}"
    return right, up, view_dir, target_mm, frame_height_mm, fov_deg, is_parallel, eye_mm, label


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


def _scene_cut(
    model: openskp_model.SkpModel, page: openskp_model.Page
) -> tuple[np.ndarray, float, str] | None:
    """The section plane that cuts the model in a saved scene, as from :func:`_parse_cut_plane`."""
    active = getattr(page, "active_section_plane_id", None)
    if active is None or not page.use_section_planes:
        return None
    for plane in model.root.section_planes:
        if getattr(plane, "id", None) == active:
            # SketchUp keeps the side the plane's normal points to
            a, b, c, d = plane.plane
            offset = d * INCHES_TO_MM
            return np.array([-a, -b, -c], dtype=np.float64), offset, f"Cut {plane.name!r}"
    return None


# ---------------------------------------------------------------------------
# Material lookup & cached local Definition triangulation
# ---------------------------------------------------------------------------


def _build_material_table(
    model: openskp_model.SkpModel,
) -> dict[int, tuple[np.ndarray, float]]:
    """Map material entity ID -> ``(rgb_float32_0_255, opacity_0_1)``."""
    table: dict[int, tuple[np.ndarray, float]] = {}
    for mat in model.materials:
        mat_id = getattr(mat, "id", None)
        if mat_id is None:
            continue
        color = getattr(mat, "color", None)
        if not color or len(color) < 3:
            color = (200, 200, 200, 255)
        rgb = np.array([float(color[0]), float(color[1]), float(color[2])], dtype=np.float32)
        opacity = float(getattr(mat, "transparency", 1.0))
        if not math.isfinite(opacity):
            opacity = 1.0
        if len(color) >= 4 and opacity >= 0.999 and int(color[3]) < 255:
            opacity = float(color[3]) / 255.0
        opacity = max(0.0, min(1.0, opacity))
        table[int(mat_id)] = (rgb, opacity)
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
        "face_ref",
        "edge_p0",
        "edge_p1",
        "edge_tag",
        "edge_hidden",
        "edge_id",
        "edge_feature_in",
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
        face_refs: list[openskp_model.Face] = []

        # Map edge.id -> max adjacent face hydraulic width (2*area/perim in inches)
        edge_max_width: dict[int, float] = {}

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

            # Compute face area & outer-loop perimeter for thin-part edge shading
            f_area = 0.0
            for a, b, c in tris:
                pa, pb, pc = verts[a], verts[b], verts[c]
                ex1, ey1, ez1 = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
                ex2, ey2, ez2 = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
                cx = ey1 * ez2 - ez1 * ey2
                cy = ez1 * ex2 - ex1 * ez2
                cz = ex1 * ey2 - ey1 * ex2
                f_area += 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)

            loops = getattr(face, "loops", None) or []
            if loops and f_area > 0.0:
                f_perim = 0.0
                face_eids: list[int] = []
                for loop in loops:
                    for item in loop:
                        e_ref = item[0] if isinstance(item, tuple) else item
                        edge_obj = defn.edges.get(e_ref)
                        if edge_obj is None:
                            continue
                        vu = defn.vertices.get(edge_obj.v1_id)
                        vv = defn.vertices.get(edge_obj.v2_id)
                        if vu is not None and vv is not None:
                            f_perim += math.sqrt(
                                (vv.x - vu.x) ** 2 + (vv.y - vu.y) ** 2 + (vv.z - vu.z) ** 2
                            )
                        face_eids.append(e_ref)
                if f_perim > 1e-9:
                    # 2 * area / perim approximates narrow width of long strips (e.g. 40mm leg)
                    f_width = (2.0 * f_area) / f_perim
                    for e_ref in face_eids:
                        prev_w = edge_max_width.get(e_ref, 0.0)
                        if f_width > prev_w:
                            edge_max_width[e_ref] = f_width

            f_tag = _entity_tag_str(face)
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
                face_refs.append(face)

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
        self.face_ref = face_refs

        # Hard (non-soft, non-smooth) edges
        ep0: list[tuple[float, float, float]] = []
        ep1: list[tuple[float, float, float]] = []
        etags: list[str] = []
        ehid: list[bool] = []
        eids: list[int | None] = []
        efeats: list[float] = []
        for edge in defn.edges.values():
            if getattr(edge, "soft", False) or getattr(edge, "smooth", False):
                continue
            v1 = defn.vertices.get(edge.v1_id)
            v2 = defn.vertices.get(edge.v2_id)
            if v1 is None or v2 is None:
                continue
            ep0.append((v1.x, v1.y, v1.z))
            ep1.append((v2.x, v2.y, v2.z))
            etags.append(_entity_tag_str(edge))
            ehid.append(bool(getattr(edge, "hidden", False)))
            e_id = getattr(edge, "id", None)
            eids.append(int(e_id) if e_id is not None else None)
            # Standalone edges (no incident face) get full-strength feature width (1e6 in)
            efeats.append(edge_max_width.get(e_id, 1e6) if e_id is not None else 1e6)

        if ep0:
            self.edge_p0 = np.asarray(ep0, dtype=np.float64)
            self.edge_p1 = np.asarray(ep1, dtype=np.float64)
            self.edge_feature_in = np.asarray(efeats, dtype=np.float32)
        else:
            empty_e = np.empty((0, 3), dtype=np.float64)
            self.edge_p0 = empty_e
            self.edge_p1 = empty_e
            self.edge_feature_in = np.empty((0,), dtype=np.float32)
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
    source: np.ndarray,
    unit_n: np.ndarray,
    offset_mm: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Clip triangles to half-space ``dot(unit_n, p) <= offset_mm`` and return cut edges.

    *source* holds one number per triangle; the pieces of a cut triangle keep it.
    """
    if v0.shape[0] == 0:
        empty_e = np.empty((0, 3), dtype=np.float64)
        return v0, v1, v2, source, empty_e, empty_e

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
    out_source = [source[all_in]]

    cut_p0: list[np.ndarray] = []
    cut_p1: list[np.ndarray] = []

    straddle_indices = np.nonzero(straddle)[0]
    if straddle_indices.size > 0:
        sv0: list[np.ndarray] = []
        sv1: list[np.ndarray] = []
        sv2: list[np.ndarray] = []
        s_source: list[int] = []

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
                for k in range(1, len(poly) - 1):
                    sv0.append(poly[0])
                    sv1.append(poly[k])
                    sv2.append(poly[k + 1])
                    s_source.append(source[idx])

        if sv0:
            out_v0.append(np.asarray(sv0, dtype=np.float64))
            out_v1.append(np.asarray(sv1, dtype=np.float64))
            out_v2.append(np.asarray(sv2, dtype=np.float64))
            out_source.append(np.asarray(s_source, dtype=source.dtype))

    cp0 = np.asarray(cut_p0, dtype=np.float64) if cut_p0 else np.empty((0, 3), dtype=np.float64)
    cp1 = np.asarray(cut_p1, dtype=np.float64) if cut_p1 else np.empty((0, 3), dtype=np.float64)

    return (
        np.concatenate(out_v0, axis=0),
        np.concatenate(out_v1, axis=0),
        np.concatenate(out_v2, axis=0),
        np.concatenate(out_source, axis=0),
        cp0,
        cp1,
    )


def _clip_edges_against_plane(
    p0: np.ndarray,
    p1: np.ndarray,
    unit_n: np.ndarray,
    offset_mm: float,
    feat: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """Clip 3D line segments to ``dot(unit_n, p) <= offset_mm``."""
    if p0.shape[0] == 0:
        return p0, p1, feat
    eps = 1e-4
    d0 = p0 @ unit_n - offset_mm
    d1 = p1 @ unit_n - offset_mm
    in0 = d0 <= eps
    in1 = d1 <= eps

    both_in = in0 & in1
    one_in = in0 ^ in1

    out0 = [p0[both_in]]
    out1 = [p1[both_in]]
    out_f = [feat[both_in]] if feat is not None else None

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
        if out_f is not None and feat is not None:
            out_f.append(feat[one_in])

    cat_f = np.concatenate(out_f, axis=0) if out_f is not None else None
    return np.concatenate(out0, axis=0), np.concatenate(out1, axis=0), cat_f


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
    tri_ids: np.ndarray,
    pixel_colours: Callable[..., tuple[np.ndarray, np.ndarray]],
    zbuf: np.ndarray,
    color_buf: np.ndarray,
    *,
    is_perspective: bool = False,
) -> None:
    """Exact per-pixel depth-sorted (A-buffer) transparency against the opaque depth buffer.

    Eliminates centroid-sorting artifacts and diagonal seams across split transparent faces.
    ``pixel_colours(tri_ids, x, y)`` gives the colour and opacity of every covered pixel.
    Solid parts of a see-through texture also enter *zbuf*, so they hide edges behind them.
    """
    n = sx0.shape[0]
    if n == 0:
        return
    h, w = zbuf.shape

    area2 = (sx1 - sx0) * (sy2 - sy0) - (sx2 - sx0) * (sy1 - sy0)
    min_x = np.maximum(0, np.floor(np.minimum(np.minimum(sx0, sx1), sx2)).astype(np.int32))
    max_x = np.minimum(w, np.ceil(np.maximum(np.maximum(sx0, sx1), sx2)).astype(np.int32))
    min_y = np.maximum(0, np.floor(np.minimum(np.minimum(sy0, sy1), sy2)).astype(np.int32))
    max_y = np.minimum(h, np.ceil(np.maximum(np.maximum(sy0, sy1), sy2)).astype(np.int32))

    valid = (np.abs(area2) > 1e-4) & (max_x > min_x) & (max_y > min_y)
    indices = np.nonzero(valid)[0]
    if indices.size == 0:
        return

    xs = np.arange(w, dtype=np.float32) + 0.5
    ys = np.arange(h, dtype=np.float32) + 0.5

    frag_px_chunks: list[np.ndarray] = []
    frag_z_chunks: list[np.ndarray] = []
    frag_tri_chunks: list[np.ndarray] = []

    for i in indices:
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

        z_interp = ((e0 * z0_f + e1 * z1_f + e2 * z2_f) / a2).astype(np.float32)
        z_sub = zbuf[by0:by1, bx0:bx1]
        if is_perspective:
            vis = inside & (z_interp >= z_sub * np.float32(1.0 - 1e-4))
        else:
            vis = inside & (z_interp >= z_sub - np.float32(1e-3))
        if not np.any(vis):
            continue

        ly, lx = np.nonzero(vis)
        flat_p = (ly + by0).astype(np.int32) * w + (lx + bx0).astype(np.int32)
        fz = z_interp[ly, lx]
        count = flat_p.size
        frag_px_chunks.append(flat_p)
        frag_z_chunks.append(fz)
        frag_tri_chunks.append(np.full(count, tri_ids[i], dtype=np.int64))

    if not frag_px_chunks:
        return

    all_px = np.concatenate(frag_px_chunks, axis=0)
    all_z = np.concatenate(frag_z_chunks, axis=0)
    all_rgb, all_a = pixel_colours(np.concatenate(frag_tri_chunks), all_px % w, all_px // w)
    solid = all_a >= 0.995
    np.maximum.at(zbuf.reshape(-1), all_px[solid], all_z[solid])
    seen = all_a > 1e-3
    all_px, all_z, all_rgb, all_a = all_px[seen], all_z[seen], all_rgb[seen], all_a[seen]

    # Sort exact back-to-front per pixel: primary key all_px, secondary key all_z ascending
    order = np.lexsort((all_z, all_px))
    all_px = all_px[order]
    all_z = all_z[order]
    all_rgb = all_rgb[order]
    all_a = all_a[order]

    # Deduplicate coplanar shared-edge pixel fragments from two triangles of the same face
    n_frags = all_px.size
    if n_frags > 1:
        same_px = all_px[1:] == all_px[:-1]
        if is_perspective:
            z_eps = np.maximum(np.abs(all_z[1:]) * np.float32(1e-4), np.float32(1e-9))
        else:
            z_eps = np.float32(1e-2)
        same_z = np.abs(all_z[1:] - all_z[:-1]) <= z_eps
        same_col = np.all(np.abs(all_rgb[1:] - all_rgb[:-1]) <= np.float32(1.0), axis=1)
        keep_frag = np.ones(n_frags, dtype=bool)
        keep_frag[1:] = ~(same_px & same_z & same_col)
        if not np.all(keep_frag):
            all_px = all_px[keep_frag]
            all_rgb = all_rgb[keep_frag]
            all_a = all_a[keep_frag]
            n_frags = all_px.size

    if n_frags == 0:
        return

    # Compute per-pixel layer rank and composite back-to-front in vectorized layer passes
    is_new = np.empty(n_frags, dtype=bool)
    is_new[0] = True
    is_new[1:] = all_px[1:] != all_px[:-1]
    starts = np.nonzero(is_new)[0]
    lens = np.diff(np.append(starts, n_frags))
    ranks = np.arange(n_frags, dtype=np.int32) - np.repeat(starts, lens)
    max_layers = int(lens.max())

    color_flat = color_buf.reshape(-1, 3)
    for layer in range(max_layers):
        m_l = ranks == layer
        px_l = all_px[m_l]
        a_l = all_a[m_l][:, None]
        c_l = all_rgb[m_l]
        dst = color_flat[px_l].astype(np.float32)
        blended = a_l * c_l + (1.0 - a_l) * dst
        color_flat[px_l] = np.clip(blended, 0.0, 255.0).astype(np.uint8)


def _clip_2d_segments_viewport(
    x0: np.ndarray,
    y0: np.ndarray,
    z0: np.ndarray,
    x1: np.ndarray,
    y1: np.ndarray,
    z1: np.ndarray,
    w: int,
    h: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized Liang-Barsky clip of 2D screen segments to ``[-1, w] x [-1, h]``."""
    xmin, xmax = -1.0, float(w)
    ymin, ymax = -1.0, float(h)
    dx = x1 - x0
    dy = y1 - y0
    t0 = np.zeros_like(x0, dtype=np.float32)
    t1 = np.ones_like(x0, dtype=np.float32)
    ok = np.ones(x0.shape[0], dtype=bool)

    for p, q in (
        (-dx, x0 - xmin),
        (dx, xmax - x0),
        (-dy, y0 - ymin),
        (dy, ymax - y0),
    ):
        par = np.abs(p) <= 1e-9
        ok &= ~(par & (q < 0.0))
        safe_p = np.where(par, 1.0, p)
        r = q / safe_p
        neg = (~par) & (p < 0.0)
        pos = (~par) & (p > 0.0)
        t0 = np.where(neg, np.maximum(t0, r), t0)
        t1 = np.where(pos, np.minimum(t1, r), t1)

    ok &= t0 <= t1
    idx = np.nonzero(ok)[0]
    if idx.size == 0:
        empty = np.empty((0,), dtype=np.float32)
        return empty, empty, empty, empty, empty, empty, idx

    t0_k = t0[idx]
    t1_k = t1[idx]
    nx0 = x0[idx] + t0_k * dx[idx]
    ny0 = y0[idx] + t0_k * dy[idx]
    nz0 = z0[idx] + t0_k * (z1[idx] - z0[idx])
    nx1 = x0[idx] + t1_k * dx[idx]
    ny1 = y0[idx] + t1_k * dy[idx]
    nz1 = z0[idx] + t1_k * (z1[idx] - z0[idx])
    return nx0, ny0, nz0, nx1, ny1, nz1, idx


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
    *,
    is_perspective: bool = False,
    scale_px_per_mm: float = 1.0,
    focal_px: float = 500.0,
    edge_feature_mm: np.ndarray | None = None,
    bias_scale: float = 1.0,
    fixed_alpha: float | None = None,
    thickness: int = 1,
) -> None:
    """Draw depth-tested 3D line segments with scale-aware bias and thin-part edge shading."""
    m = ex0.shape[0]
    if m == 0:
        return
    h, w = zbuf.shape

    # Exact 2D viewport clip so wide-FOV perspective edges never lose resolution
    ex0, ey0, ez0, ex1, ey1, ez1, kept_idx = _clip_2d_segments_viewport(
        ex0, ey0, ez0, ex1, ey1, ez1, w, h
    )
    if ex0.shape[0] == 0:
        return
    feat_k = edge_feature_mm[kept_idx] if edge_feature_mm is not None else None

    seg_dx = ex1 - ex0
    seg_dy = ey1 - ey0
    seg_len_px = np.hypot(seg_dx, seg_dy).astype(np.float32)
    steps = np.maximum(np.abs(seg_dx), np.abs(seg_dy)).astype(np.int32) + 1
    steps = np.minimum(steps, max(w, h) * 2)

    # Per-edge depth bias: avoids bleed-through on thin parts while keeping sloped edges whole
    if is_perspective:
        # In inv_z = 1/zc space, moving closer by k pixels multiplies inv_z by (1 + k / focal_px).
        # Compute edge slope in world depth per screen pixel so sloped edges get up to k=3.0 px
        # while flat/coplanar edges stay at a tight k=1.5 px.
        zc0 = 1.0 / np.maximum(ez0, 1e-9)
        zc1 = 1.0 / np.maximum(ez1, 1e-9)
        mid_zc = 0.5 * (zc0 + zc1)
        px_mm = mid_zc / max(focal_px, 1.0)
        slope_px = np.abs(zc1 - zc0) / np.maximum(seg_len_px * px_mm, 1e-6)
        k_px = np.clip(1.5 + 0.65 * slope_px, 1.5, 3.0) * float(bias_scale)
        edge_bias = (k_px / max(focal_px, 1.0)).astype(np.float32)
    else:
        pixel_mm = 1.0 / max(scale_px_per_mm, 1e-9)
        edge_slope_z = np.abs(ez1 - ez0) / np.maximum(seg_len_px, 1.0)
        base_bias = max(1.5 * pixel_mm, 0.5)
        slope_extra = np.minimum(0.75 * edge_slope_z, 1.8 * pixel_mm)
        edge_bias = ((base_bias + slope_extra) * float(bias_scale)).astype(np.float32)

    # Per-edge opacity: full crisp dark edges on normal faces, lighter on narrow/small parts
    # (e.g. 2-4 px chair legs) so edges don't obscure the part's material colour.
    if fixed_alpha is not None:
        edge_alpha = np.full(ex0.shape[0], float(fixed_alpha), dtype=np.float32)
    elif feat_k is not None:
        if is_perspective:
            zc_mid = 0.5 * (1.0 / np.maximum(ez0, 1e-9) + 1.0 / np.maximum(ez1, 1e-9))
            feat_px = feat_k * (np.float32(focal_px) / np.maximum(zc_mid, 1e-3))
        else:
            feat_px = feat_k * np.float32(scale_px_per_mm)
        edge_alpha = np.clip(
            0.22 + 0.62 * (feat_px - 1.0) / 5.0,
            0.22,
            0.84,
        ).astype(np.float32)
    else:
        edge_alpha = np.full(ex0.shape[0], 0.84, dtype=np.float32)

    edge_rgb_f = edge_rgb.astype(np.float32)

    # Process in chunks to bound peak memory even on large models
    chunk_edges = 4096
    total = ex0.shape[0]
    for start in range(0, total, chunk_edges):
        end = min(total, start + chunk_edges)
        s = steps[start:end]
        total_pts = int(np.sum(s))
        if total_pts == 0:
            continue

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
        bias_r = edge_bias[start:end][seg_ids]
        alpha_r = edge_alpha[start:end][seg_ids]

        px = np.floor(x0_r + t * (x1_r - x0_r)).astype(np.int32)
        py = np.floor(y0_r + t * (y1_r - y0_r)).astype(np.int32)
        pz = z0_r + t * (z1_r - z0_r)

        in_bounds = (px >= 0) & (px < w) & (py >= 0) & (py < h)
        if not np.any(in_bounds):
            continue
        px = px[in_bounds]
        py = py[in_bounds]
        pz = pz[in_bounds]
        bias_r = bias_r[in_bounds]
        alpha_r = alpha_r[in_bounds]

        if is_perspective:
            vis = (pz * (np.float32(1.0) + bias_r)) >= zbuf[py, px]
        else:
            vis = (pz + bias_r) >= zbuf[py, px]
        if not np.any(vis):
            continue
        vx, vy, va = px[vis], py[vis], alpha_r[vis]

        # Deduplicate per pixel within chunk keeping strongest edge alpha so overlapping
        # edges don't double-darken thin parts.
        flat_v = vy * w + vx
        order_v = np.argsort(va, kind="mergesort")
        flat_v = flat_v[order_v]
        vx = vx[order_v]
        vy = vy[order_v]
        va = va[order_v]
        _, rev_first = np.unique(flat_v[::-1], return_index=True)
        keep_v = (flat_v.size - 1) - rev_first
        vx, vy, va = vx[keep_v], vy[keep_v], va[keep_v]

        def _blend_pixels(bx: np.ndarray, by: np.ndarray, ba: np.ndarray) -> None:
            if np.all(ba >= 0.995):
                color_buf[by, bx] = edge_rgb
            else:
                dst = color_buf[by, bx].astype(np.float32)
                a_col = ba[:, None]
                blended = a_col * edge_rgb_f + (1.0 - a_col) * dst
                color_buf[by, bx] = np.clip(blended, 0.0, 255.0).astype(np.uint8)

        _blend_pixels(vx, vy, va)
        if thickness > 1:
            for dy_off, dx_off in ((0, 1), (1, 0), (1, 1)):
                nx = np.minimum(w - 1, vx + dx_off)
                ny = np.minimum(h - 1, vy + dy_off)
                _blend_pixels(nx, ny, va)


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
    projection_label: str = "Parallel",
    size_label: str = "Model size",
    is_perspective: bool = False,
) -> None:
    """Draw top dimension header, bottom scale bar (parallel), and XYZ axis triad."""
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font_main = _load_hud_font(max(12, min(16, w // 64)))
    font_small = _load_hud_font(max(10, min(13, w // 80)))

    # Top bar
    top_h = 34
    draw.rectangle([0, 0, w, top_h], fill=(28, 34, 43))
    left_parts = [f"{view_label} · {projection_label}"]
    if filter_label:
        left_parts.append(filter_label)
    if cut_label:
        left_parts.append(cut_label)
    left_text = " | ".join(left_parts)
    dim_text = f"{size_label}: {width_mm:.1f} x {depth_mm:.1f} x {height_mm:.1f} mm"
    try:
        dim_bbox = draw.textbbox((0, 0), dim_text, font=font_main)
        dim_w = dim_bbox[2] - dim_bbox[0]
    except AttributeError:
        dim_w = len(dim_text) * 8

    # Prevent left HUD text from ever overlapping the right-aligned size text
    max_left_w = max(40, w - dim_w - 36)
    try:
        left_bbox = draw.textbbox((0, 0), left_text, font=font_main)
        left_w = left_bbox[2] - left_bbox[0]
    except AttributeError:
        left_w = len(left_text) * 8
    if left_w > max_left_w and len(left_text) > 4:
        trimmed = left_text
        while len(trimmed) > 4:
            trimmed = trimmed[:-1]
            cand = trimmed.rstrip(" |·,") + "..."
            try:
                cw = draw.textbbox((0, 0), cand, font=font_main)[2]
            except AttributeError:
                cw = len(cand) * 8
            if cw <= max_left_w:
                left_text = cand
                break
        else:
            left_text = left_text[:4] + "..."

    draw.text((12, 8), left_text, fill=(235, 240, 246), font=font_main)
    draw.text((max(12, w - dim_w - 12), 8), dim_text, fill=(255, 214, 102), font=font_main)

    # Bottom bar with scale bar (parallel only) and XYZ axis triad (right, outside viewport)
    bot_h = 38
    draw.rectangle([0, h - bot_h, w, h], fill=(240, 243, 247))
    draw.line([(0, h - bot_h), (w, h - bot_h)], fill=(205, 212, 220), width=1)

    if not is_perspective and scale_px_per_mm > 0.0:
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
    elif is_perspective:
        draw.text(
            (14, h - 25),
            f"{projection_label} · scale varies with depth",
            fill=(88, 98, 112),
            font=font_small,
        )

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
    eye_mm: list[float] | tuple[float, ...] | str | None = None,
    target_mm: list[float] | tuple[float, ...] | str | None = None,
    up: list[float] | tuple[float, ...] | str | None = None,
    fov: float | None = None,
    ortho_height_mm: float | None = None,
    focus: str | list[float] | tuple[float, ...] | dict[str, Any] | None = None,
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
    textures: bool = True,
    show_dimensions: bool = True,
    background: str = "#f4f6f8",
    max_triangles: int = DEFAULT_MAX_TRIANGLES,
    return_bytes: bool = False,
) -> dict[str, Any]:
    """Render an offline PNG of a ``.skp`` file via NumPy & Pillow (no SketchUp, no GPU).

    Traverses ``openskp.SkpFile.parse()`` directly in float64 (immune to openskp #903 in
    ``build_scene()``). Supports standard parallel views, saved SketchUp scenes (real
    perspective with near-plane clipping for perspective scenes, parallel for parallel
    scenes), custom camera placement (``eye_mm``, ``target_mm``, ``up``, ``fov``,
    ``ortho_height_mm``), context-preserving zoom (``focus``), ``target``/``tag``
    isolation, explicit ``hide_tags`` exclusion, and section cuts. Materials are drawn with
    their texture at its real size and position, or in one colour with ``textures=False``.
    """
    t_start = time.perf_counter()

    # Validate output path BEFORE parsing or rendering (never destroy input or non-.png files)
    out_resolved: pathlib.Path | None = None
    if out_path and str(out_path).strip():
        out_resolved = pathlib.Path(out_path).expanduser().resolve()
        if out_resolved.is_dir():
            return {"error": f"out_path must be a .png file path, not a directory: {out_path!r}."}
        if out_resolved.suffix.lower() != ".png":
            return {
                "error": (f"out_path must end in '.png' (refusing to write PNG to {out_path!r}).")
            }

    # Validate dimensions & limits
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

    # Validate custom camera parameters
    custom_eye, err_eye = _parse_vec3_mm(eye_mm, "eye_mm")
    if err_eye is not None:
        return {"error": err_eye}
    custom_target, err_tgt = _parse_vec3_mm(target_mm, "target_mm")
    if err_tgt is not None:
        return {"error": err_tgt}
    custom_up, err_up = _parse_vec3_mm(up, "up")
    if err_up is not None:
        return {"error": err_up}
    if fov is not None:
        if (
            isinstance(fov, bool)
            or not isinstance(fov, (int, float))
            or not math.isfinite(float(fov))
        ):
            return {"error": f"fov must be a finite number in degrees (1..175), got {fov!r}."}
        fov_f = float(fov)
        if not (1.0 <= fov_f <= 175.0):
            return {"error": f"fov must be between 1 and 175 degrees, got {fov!r}."}
    else:
        fov_f = None
    if ortho_height_mm is not None:
        if (
            isinstance(ortho_height_mm, bool)
            or not isinstance(ortho_height_mm, (int, float))
            or not math.isfinite(float(ortho_height_mm))
            or float(ortho_height_mm) <= 0.0
        ):
            return {
                "error": f"ortho_height_mm must be a positive finite number, got {ortho_height_mm!r}."
            }
        ortho_h_f = float(ortho_height_mm)
    else:
        ortho_h_f = None
    if fov_f is not None and ortho_h_f is not None:
        return {
            "error": "Specify either fov (perspective) or ortho_height_mm (parallel), not both."
        }

    focus_spec, focus_err = _parse_focus_spec(focus)
    if focus_err is not None:
        return {"error": focus_err}

    explicit_view_str = view.strip() if isinstance(view, str) else ""
    scene_query = scene.strip() if isinstance(scene, str) and scene.strip() else None

    if custom_eye is not None and explicit_view_str:
        return {"error": "Specify either view or eye_mm, not both."}
    if custom_target is not None and custom_eye is None and scene_query is None:
        return {"error": "target_mm requires either eye_mm or scene."}

    if explicit_view_str or (scene_query is None and custom_eye is None):
        view_spec = _resolve_view(explicit_view_str or "iso_se")
        if view_spec is None:
            return {
                "error": (
                    f"Unknown view {view!r}. Supported views: {', '.join(SUPPORTED_VIEWS)} "
                    f"(aliases: {', '.join(sorted(_VIEW_ALIASES.keys()))})."
                )
            }
        canon_view, right, up_vec, view_dir, view_label = view_spec
    else:
        canon_view = "custom" if custom_eye is not None else "scene"
        right = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        up_vec = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        view_dir = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        view_label = "Custom" if custom_eye is not None else f"Scene: {scene_query}"

    hide_tag_names, hide_tag_lower, hide_err = _normalize_hide_tags(hide_tags)
    if hide_err is not None:
        return {"error": hide_err}

    cut_spec, cut_err = _parse_cut_plane(cut_z_mm, cut_plane)
    if cut_err is not None:
        return {"error": cut_err}

    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    if out_resolved is not None and os.path.normcase(str(out_resolved)) == os.path.normcase(
        str(resolved)
    ):
        return {
            "error": f"out_path cannot be the same file as the input .skp ({resolved}).",
            "path": str(resolved),
        }

    # Collect real tag names in the model and validate tag / hide_tags against them
    available_tags: list[str] = []
    available_tags_lower: set[str] = set()
    for layer in getattr(model, "layers", []) or []:
        lname = getattr(layer, "name", None)
        if isinstance(lname, str) and lname.strip():
            low = lname.strip().lower()
            if low not in available_tags_lower:
                available_tags_lower.add(low)
                available_tags.append(lname.strip())
    if DEFAULT_TAG.lower() not in available_tags_lower:
        available_tags.insert(0, DEFAULT_TAG)
        available_tags_lower.add(DEFAULT_TAG.lower())

    tag_query = tag.strip().lower() if isinstance(tag, str) and tag.strip() else None
    if tag_query is not None and tag_query not in available_tags_lower:
        closest_t = _closest_names(tag.strip(), available_tags)
        avail_txt = ", ".join(repr(t) for t in available_tags)
        return {
            "error": f"Tag {tag!r} not found in {resolved.name}. Available tags: {avail_txt}.",
            "path": str(resolved),
            "available_tags": available_tags,
            "closest_tags": closest_t,
        }

    if hide_tag_names:
        unknown_hide = [t for t in hide_tag_names if t.lower() not in available_tags_lower]
        if unknown_hide:
            avail_txt = ", ".join(repr(t) for t in available_tags)
            return {
                "error": (
                    f"Unknown tag(s) in hide_tags: {', '.join(repr(t) for t in unknown_hide)}. "
                    f"Available tags: {avail_txt}."
                ),
                "path": str(resolved),
                "unknown_tags": unknown_hide,
                "available_tags": available_tags,
            }

    # Resolve saved scene if requested
    matched_page: openskp_model.Page | None = None
    scene_hidden_tags: list[str] = []
    scene_hidden_eids: set[int] = set()
    use_scene_camera = False
    scene_target_mm: np.ndarray | None = None
    scene_frame_height_mm: float | None = None
    scene_fov_deg: float = 35.0
    scene_is_parallel = True
    scene_eye_mm: np.ndarray | None = None

    if scene_query is not None:
        pages = list(getattr(model, "pages", []) or [])
        s_low = scene_query.lower()
        for page in pages:
            if (page.name or "").strip().lower() == s_low:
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
        if cut_spec is None:
            cut_spec = _scene_cut(model, matched_page)
        if not explicit_view_str and custom_eye is None:
            cam_from_scene = _camera_from_scene(matched_page)
            if cam_from_scene is not None:
                use_scene_camera = True
                (
                    right,
                    up_vec,
                    view_dir,
                    scene_target_mm,
                    scene_frame_height_mm,
                    scene_fov_deg,
                    scene_is_parallel,
                    scene_eye_mm,
                    view_label,
                ) = cam_from_scene
                canon_view = "scene"
            else:
                # Scene has no saved camera (only visibility/layer state): fall back to iso_se
                fallback = _resolve_view("iso_se")
                assert fallback is not None
                canon_view, right, up_vec, view_dir, fb_label = fallback
                view_label = f"{fb_label} (Scene: {matched_page.name})"
        else:
            view_label = f"{view_label} (Scene: {matched_page.name})"

    model_hidden_tags_lower = {
        layer.name.lower()
        for layer in (getattr(model, "layers", []) or [])
        if getattr(layer, "hidden", False)
        and isinstance(getattr(layer, "name", None), str)
        and layer.name
    }
    explicit_hidden_tags_lower = set(hide_tag_lower)
    for st in scene_hidden_tags:
        explicit_hidden_tags_lower.add(st.lower())

    mat_table = _build_material_table(model)
    model_textures = ModelTextures(model) if textures else None
    def_cache: dict[int, _LocalDefMesh] = {}

    def _get_def_mesh(defn: openskp_model.Definition) -> _LocalDefMesh:
        key = id(defn)
        cached = def_cache.get(key)
        if cached is None:
            cached = _LocalDefMesh(defn)
            def_cache[key] = cached
        return cached

    target_query = target.strip().lower() if isinstance(target, str) and target.strip() else None
    focus_name_query = (
        focus_spec[1].strip().lower()
        if focus_spec is not None and focus_spec[0] == "name"
        else None
    )

    v0_chunks: list[np.ndarray] = []
    v1_chunks: list[np.ndarray] = []
    v2_chunks: list[np.ndarray] = []
    frgb_chunks: list[np.ndarray] = []
    fa_chunks: list[np.ndarray] = []
    brgb_chunks: list[np.ndarray] = []
    ba_chunks: list[np.ndarray] = []
    # Material whose texture a side shows (-1: none), and where each chunk came from
    ftex_chunks: list[np.ndarray] = []
    btex_chunks: list[np.ndarray] = []
    chunk_origin: list[tuple[_LocalDefMesh, np.ndarray, tuple[float, ...]]] = []
    ep0_chunks: list[np.ndarray] = []
    ep1_chunks: list[np.ndarray] = []
    efeat_chunks: list[np.ndarray] = []
    focus_pts_chunks: list[np.ndarray] = []
    seen_target_names: list[str] = []

    total_tris = 0
    instances_drawn = 0
    skipped_hidden = 0
    target_matched = target_query is None
    focus_matched = focus_name_query is None
    limit_exceeded: list[int] = []
    hard_count_cap = max(max_triangles * 20, 20_000_000)
    hard_cap_hit = False

    def _resolve_mat(
        face_mid: int | None,
        inherited_mid: int | None,
        default_rgb: np.ndarray,
    ) -> tuple[np.ndarray, float]:
        mid = face_mid if face_mid is not None else inherited_mid
        if mid is not None and mid in mat_table:
            return mat_table[mid]
        return default_rgb, 1.0

    def _texture_id(face_mid: int | None, inherited_mid: int | None) -> int:
        mid = face_mid if face_mid is not None else inherited_mid
        if model_textures is None or mid is None or mid not in model_textures:
            return -1
        return mid if model_textures.get(mid) is not None else -1

    def _collect_defn(
        defn: openskp_model.Definition,
        world_mat: tuple[float, ...],
        eff_tag: str,
        eff_mat_id: int | None,
        parent_hidden: bool,
        in_focus_subtree: bool,
    ) -> None:
        nonlocal total_tris, skipped_hidden
        mesh = _get_def_mesh(defn)
        det = _matrix_det3(world_mat)
        mirrored = det < 0.0
        lin_scale = abs(det) ** (1.0 / 3.0) if abs(det) > 1e-18 else 1.0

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
                    if not limit_exceeded:
                        limit_exceeded.append(total_tris)
                        # Release partial geometry chunks; continue lightweight count so the
                        # error reports the exact total and a sufficient max_triangles value.
                        v0_chunks.clear()
                        v1_chunks.clear()
                        v2_chunks.clear()
                        frgb_chunks.clear()
                        fa_chunks.clear()
                        brgb_chunks.clear()
                        ba_chunks.clear()
                        ftex_chunks.clear()
                        btex_chunks.clear()
                        chunk_origin.clear()
                        ep0_chunks.clear()
                        ep1_chunks.clear()
                        efeat_chunks.clear()
                    if total_tris > hard_count_cap:
                        nonlocal hard_cap_hit
                        hard_cap_hit = True
                    return
                if limit_exceeded:
                    return

                idx_arr = np.asarray(keep_idx, dtype=np.int32)
                w0 = _transform_points_mm(mesh.face_tri_v0[idx_arr], world_mat)
                w1 = _transform_points_mm(mesh.face_tri_v1[idx_arr], world_mat)
                w2 = _transform_points_mm(mesh.face_tri_v2[idx_arr], world_mat)
                if mirrored:
                    w1, w2 = w2, w1

                frgb = np.empty((len(keep_idx), 3), dtype=np.float32)
                fa = np.empty(len(keep_idx), dtype=np.float32)
                brgb = np.empty((len(keep_idx), 3), dtype=np.float32)
                ba = np.empty(len(keep_idx), dtype=np.float32)
                ftex = np.empty(len(keep_idx), dtype=np.int64)
                btex = np.empty(len(keep_idx), dtype=np.int64)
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
                    ftex[k] = _texture_id(mesh.face_front_mat[orig_i], eff_mat_id)
                    btex[k] = _texture_id(mesh.face_back_mat[orig_i], eff_mat_id)

                v0_chunks.append(w0)
                v1_chunks.append(w1)
                v2_chunks.append(w2)
                frgb_chunks.append(frgb)
                fa_chunks.append(fa)
                brgb_chunks.append(brgb)
                ba_chunks.append(ba)
                ftex_chunks.append(ftex)
                btex_chunks.append(btex)
                chunk_origin.append((mesh, idx_arr, world_mat))
                if in_focus_subtree:
                    focus_pts_chunks.extend([w0, w1, w2])

        # Edges
        if show_edges and not limit_exceeded and mesh.edge_p0.shape[0] > 0:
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
                we0 = _transform_points_mm(mesh.edge_p0[e_arr], world_mat)
                we1 = _transform_points_mm(mesh.edge_p1[e_arr], world_mat)
                ep0_chunks.append(we0)
                ep1_chunks.append(we1)
                efeat_chunks.append(
                    (mesh.edge_feature_in[e_arr] * float(lin_scale * INCHES_TO_MM)).astype(
                        np.float32
                    )
                )
                if in_focus_subtree:
                    focus_pts_chunks.extend([we0, we1])

    def _matches_query(
        query: str | None,
        full_path: str,
        disp_name: str,
        inst_guid: str,
        def_name: str,
        def_guid: str,
    ) -> bool:
        if query is None:
            return False
        return (
            full_path.lower() == query
            or disp_name.lower() == query
            or (bool(inst_guid) and inst_guid == query)
            or def_name == query
            or (bool(def_guid) and def_guid == query)
        )

    def _walk(
        parent_defn: openskp_model.Definition,
        parent_mat: tuple[float, ...],
        parent_path: str,
        parent_tag: str,
        parent_mat_id: int | None,
        parent_hidden: bool,
        in_target_subtree: bool,
        in_focus_subtree: bool,
        active: set[int],
    ) -> None:
        nonlocal instances_drawn, skipped_hidden, target_matched, focus_matched
        if hard_cap_hit:
            return

        if in_target_subtree:
            _collect_defn(
                parent_defn,
                parent_mat,
                parent_tag,
                parent_mat_id,
                parent_hidden,
                in_focus_subtree,
            )
            if hard_cap_hit:
                return

        for inst, child_defn, full_path in _build_unique_child_paths(
            parent_defn.instances, model, parent_path
        ):
            if hard_cap_hit:
                return
            if inst.ref_idx is None or inst.ref_idx in active:
                continue

            local_mat = _normalize_matrix(inst.matrix)
            world_mat = _multiply_matrices(parent_mat, local_mat)
            eff_tag = _effective_tag(_entity_tag_str(inst), parent_tag)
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

            if disp_name:
                seen_target_names.append(disp_name)
            if child_defn.name and child_defn.name != disp_name:
                seen_target_names.append(child_defn.name)
            if full_path and full_path != disp_name:
                seen_target_names.append(full_path)

            matches_target = (
                target_query is not None
                and not in_target_subtree
                and _matches_query(
                    target_query, full_path, disp_name, inst_guid, def_name, def_guid
                )
            )
            if matches_target:
                target_matched = True

            matches_focus = (
                focus_name_query is not None
                and not in_focus_subtree
                and _matches_query(
                    focus_name_query, full_path, disp_name, inst_guid, def_name, def_guid
                )
            )
            if matches_focus:
                focus_matched = True

            next_in_target = in_target_subtree or matches_target
            next_in_focus = in_focus_subtree or matches_focus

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
                next_in_focus,
                active,
            )
            active.discard(inst.ref_idx)

    root_in_target = target_query is None or target_query == "root"
    root_in_focus = focus_name_query == "root"
    if focus_name_query == "root":
        focus_matched = True
    if target_query == "root":
        target_matched = True
        _collect_defn(model.root, _IDENTITY_MAT, DEFAULT_TAG, None, False, root_in_focus)
    else:
        _walk(
            model.root,
            _IDENTITY_MAT,
            "",
            DEFAULT_TAG,
            None,
            False,
            root_in_target,
            root_in_focus,
            set(),
        )

    if limit_exceeded:
        if hard_cap_hit:
            return {
                "error": (
                    f"Model exceeds max_triangles={max_triangles:,} "
                    f"(over {hard_count_cap:,} visible triangles). "
                    "Filter with target=..., tag=..., or hide_tags=[...]."
                ),
                "path": str(resolved),
                "max_triangles": max_triangles,
                "triangle_count_at_abort": limit_exceeded[0],
                "total_triangles": None,
                "suggested_max_triangles": None,
            }
        step = 50_000 if total_tris >= 100_000 else (5_000 if total_tris >= 10_000 else 1_000)
        suggested_max = max(
            total_tris,
            int(math.ceil((total_tris * 1.1) / step) * step),
        )
        return {
            "error": (
                f"Model has {total_tris:,} visible triangles, exceeding max_triangles={max_triangles:,}. "
                f"Pass max_triangles={suggested_max} (or higher) to render this view, "
                "or filter with target=..., tag=..., or hide_tags=[...]."
            ),
            "path": str(resolved),
            "max_triangles": max_triangles,
            "triangle_count_at_abort": limit_exceeded[0],
            "total_triangles": total_tris,
            "suggested_max_triangles": suggested_max,
        }

    if target_query is not None and not target_matched:
        closest = _closest_names(str(target), seen_target_names)
        hint = (
            f" Closest matches: {', '.join(repr(c) for c in closest)}."
            if closest
            else (
                f" Available names: {', '.join(repr(c) for c in list(dict.fromkeys(seen_target_names))[:8])}."
                if seen_target_names
                else ""
            )
        )
        return {
            "error": f"Target {target!r} not found in {resolved.name}.{hint}",
            "path": str(resolved),
            "closest_targets": closest,
        }

    if focus_name_query is not None and not focus_matched:
        closest = _closest_names(str(focus_spec[1]), seen_target_names)  # type: ignore[index]
        hint = f" Closest matches: {', '.join(repr(c) for c in closest)}." if closest else ""
        return {
            "error": f"Focus target {focus!r} not found in {resolved.name}.{hint}",
            "path": str(resolved),
            "closest_targets": closest,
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
        ftex = np.concatenate(ftex_chunks, axis=0)
        btex = np.concatenate(btex_chunks, axis=0)
    else:
        empty3 = np.empty((0, 3), dtype=np.float64)
        empty3f = np.empty((0, 3), dtype=np.float32)
        empty1f = np.empty((0,), dtype=np.float32)
        v0 = v1 = v2 = empty3
        frgb = brgb = empty3f
        fa = ba = empty1f
        ftex = btex = np.empty((0,), dtype=np.int64)
    # Number of the triangle each (possibly clipped) triangle came from
    source = np.arange(v0.shape[0], dtype=np.int64)

    if ep0_chunks:
        ep0 = np.concatenate(ep0_chunks, axis=0)
        ep1 = np.concatenate(ep1_chunks, axis=0)
        efeat = np.concatenate(efeat_chunks, axis=0)
    else:
        ep0 = np.empty((0, 3), dtype=np.float64)
        ep1 = np.empty((0, 3), dtype=np.float64)
        efeat = np.empty((0,), dtype=np.float32)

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
        v0, v1, v2, source, cut_p0, cut_p1 = _clip_triangles_against_plane(
            v0, v1, v2, source, unit_n, offset_mm
        )
        ep0, ep1, efeat_clipped = _clip_edges_against_plane(ep0, ep1, unit_n, offset_mm, efeat)
        efeat = efeat_clipped if efeat_clipped is not None else np.empty((0,), dtype=np.float32)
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

    # Resolve focus box (if requested) — keeps all surrounding geometry visible
    focus_min: np.ndarray | None = None
    focus_max: np.ndarray | None = None
    focus_label: str | None = None
    if focus_spec is not None:
        if focus_spec[0] == "box":
            focus_min, focus_max = focus_spec[1]
            f_sz = focus_max - focus_min
            focus_label = f"Focus: {f_sz[0]:.0f}x{f_sz[1]:.0f}x{f_sz[2]:.0f} mm"
        else:
            if not focus_pts_chunks:
                return {
                    "error": f"Focus target {focus!r} has no visible geometry in {resolved.name}.",
                    "path": str(resolved),
                }
            f_stacked = np.concatenate(focus_pts_chunks, axis=0)
            focus_min = f_stacked.min(axis=0)
            focus_max = f_stacked.max(axis=0)
            focus_label = f"Focus: {focus_spec[1]}"

    # Finalize camera mode (parallel vs real perspective) and camera basis
    is_perspective = False
    cam_eye_mm: np.ndarray | None = None
    cam_target_mm: np.ndarray | None = None
    active_fov_deg: float = 45.0
    active_ortho_h_mm: float | None = ortho_h_f
    near_mm: float = 20.0

    if custom_eye is not None:
        cam_eye_mm = custom_eye
        if custom_target is not None:
            cam_target_mm = custom_target
        elif focus_min is not None and focus_max is not None:
            cam_target_mm = 0.5 * (focus_min + focus_max)
        else:
            cam_target_mm = 0.5 * (b_min + b_max)
        right, up_vec, view_dir, dist_mm = _camera_basis_from_eye_target(
            cam_eye_mm, cam_target_mm, custom_up
        )
        if dist_mm <= 1e-6:
            return {"error": "eye_mm and target_mm must be distinct points."}
        if ortho_h_f is not None:
            is_perspective = False
            active_ortho_h_mm = ortho_h_f
        else:
            is_perspective = True
            active_fov_deg = fov_f if fov_f is not None else 45.0
            near_mm = max(10.0, min(50.0, dist_mm * 0.01))
    elif use_scene_camera and scene_eye_mm is not None and scene_target_mm is not None:
        cam_eye_mm = scene_eye_mm
        cam_target_mm = custom_target if custom_target is not None else scene_target_mm
        if focus_min is not None and focus_max is not None and custom_target is None:
            cam_target_mm = 0.5 * (focus_min + focus_max)
        if custom_target is not None or custom_up is not None or focus_min is not None:
            up_in = custom_up if custom_up is not None else up_vec
            right, up_vec, view_dir, dist_mm = _camera_basis_from_eye_target(
                cam_eye_mm, cam_target_mm, up_in
            )
        else:
            dist_mm = float(np.linalg.norm(cam_eye_mm - cam_target_mm))
        if target_query is not None or tag_query is not None:
            # Isolated target/tag zoom always fits tightly in parallel along the scene direction
            is_perspective = False
        elif ortho_h_f is not None:
            is_perspective = False
            active_ortho_h_mm = ortho_h_f
        elif fov_f is not None:
            is_perspective = True
            active_fov_deg = fov_f
            near_mm = max(10.0, min(50.0, max(dist_mm, 100.0) * 0.01))
        elif not scene_is_parallel and dist_mm > 1e-6:
            is_perspective = True
            active_fov_deg = scene_fov_deg
            near_mm = max(10.0, min(50.0, dist_mm * 0.01))
        else:
            is_perspective = False
            active_ortho_h_mm = scene_frame_height_mm
    else:
        is_perspective = False
        if custom_up is not None:
            right, up_vec, view_dir, _ = _camera_basis_from_eye_target(
                view_dir, np.zeros(3, dtype=np.float64), custom_up
            )

    # Viewport & HUD margins
    hud_top = 34 if show_dimensions else 0
    hud_bottom = 38 if show_dimensions else 0
    pad = 0 if is_perspective else max(16, int(round(min(width, height) * 0.04)))
    vp_x0 = pad
    vp_y0 = hud_top + pad
    vp_x1 = max(vp_x0 + 16, width - pad)
    vp_y1 = max(vp_y0 + 16, height - hud_bottom - pad)
    vp_w = float(vp_x1 - vp_x0)
    vp_h = float(vp_y1 - vp_y0)
    cx = 0.5 * (vp_x0 + vp_x1)
    cy = 0.5 * (vp_y0 + vp_y1)

    scale = 0.0
    focal_px = 0.0
    mid_u = 0.0
    mid_v = 0.0
    depth_span = 1.0

    if is_perspective and cam_eye_mm is not None:
        forward = -view_dir
        focal_px = (vp_h * 0.5) / math.tan(math.radians(active_fov_deg) * 0.5)

        # Clip geometry against near plane zc >= near_mm (i.e. dot(view_dir, p) <= eye·view_dir - near_mm)
        near_offset = float(cam_eye_mm @ view_dir) - near_mm
        if v0.shape[0] > 0:
            v0, v1, v2, source, _, _ = _clip_triangles_against_plane(
                v0, v1, v2, source, view_dir, near_offset
            )
        if ep0.shape[0] > 0:
            ep0, ep1, efeat_c = _clip_edges_against_plane(ep0, ep1, view_dir, near_offset, efeat)
            efeat = efeat_c if efeat_c is not None else np.empty((0,), dtype=np.float32)
        if cut_p0.shape[0] > 0:
            cut_p0, cut_p1, _ = _clip_edges_against_plane(cut_p0, cut_p1, view_dir, near_offset)

        def _project_pts(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
            rel = pts - cam_eye_mm
            xc = rel @ right
            yc = rel @ up_vec
            zc = np.maximum(rel @ forward, near_mm * 0.5)
            inv_z = 1.0 / zc
            sx = (cx + xc * focal_px * inv_z).astype(np.float32)
            sy = (cy - yc * focal_px * inv_z).astype(np.float32)
            return sx, sy, inv_z.astype(np.float32)

    else:
        # Parallel projection camera fitting
        u_all = stacked_post @ right
        v_all = stacked_post @ up_vec
        z_all = stacked_post @ view_dir
        u_min, u_max = float(u_all.min()), float(u_all.max())
        v_min, v_max = float(v_all.min()), float(v_all.max())
        z_min, z_max = float(z_all.min()), float(z_all.max())

        span_u = max(u_max - u_min, 1.0)
        span_v = max(v_max - v_min, 1.0)
        depth_span = max(z_max - z_min, 1.0)
        mid_u = 0.5 * (u_min + u_max)
        mid_v = 0.5 * (v_min + v_max)

        if focus_min is not None and focus_max is not None:
            corners = np.array(
                [
                    [x, y, z]
                    for x in (float(focus_min[0]), float(focus_max[0]))
                    for y in (float(focus_min[1]), float(focus_max[1]))
                    for z in (float(focus_min[2]), float(focus_max[2]))
                ],
                dtype=np.float64,
            )
            fu = corners @ right
            fv = corners @ up_vec
            f_span_u = max(float(fu.max() - fu.min()), 1.0) * 1.15
            f_span_v = max(float(fv.max() - fv.min()), 1.0) * 1.15
            mid_u = 0.5 * float(fu.min() + fu.max())
            mid_v = 0.5 * float(fv.min() + fv.max())
            if active_ortho_h_mm is not None:
                scale = vp_h / active_ortho_h_mm
            else:
                scale = min(vp_w / f_span_u, vp_h / f_span_v)
        elif active_ortho_h_mm is not None and target_query is None and tag_query is None:
            if cam_target_mm is not None:
                mid_u = float(cam_target_mm @ right)
                mid_v = float(cam_target_mm @ up_vec)
            scale = vp_h / active_ortho_h_mm
        else:
            scale = min(vp_w / span_u, vp_h / span_v)

        def _project_pts(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
            u = pts @ right
            v = pts @ up_vec
            z = pts @ view_dir
            sx = (cx + (u - mid_u) * scale).astype(np.float32)
            sy = (cy - (v - mid_v) * scale).astype(np.float32)
            return sx, sy, z.astype(np.float32)

    # Framebuffer & depth buffer
    bg_rgb = _parse_hex_rgb(background)
    color_buf = np.broadcast_to(bg_rgb, (height, width, 3)).copy()
    zbuf = np.full((height, width), 0.0 if is_perspective else -np.inf, dtype=np.float32)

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
            source = source[non_degen]
            normals = normals[non_degen] / n_lens[non_degen][:, None]

            # Front vs back side selection relative to camera ray
            if is_perspective and cam_eye_mm is not None:
                cent = (v0 + v1 + v2) / 3.0
                to_cam = cam_eye_mm[None, :] - cent
                is_front = np.einsum("ij,ij->i", normals, to_cam) >= 0.0
            else:
                ndotv = normals @ view_dir
                is_front = ndotv >= 0.0
            shade_normals = np.where(is_front[:, None], normals, -normals)
            base_rgb = np.where(is_front[:, None], frgb[source], brgb[source])
            base_alpha = np.where(is_front, fa[source], ba[source])
            tri_texture = np.where(is_front, ftex[source], btex[source])

            # Simple two-light architectural shading in camera space
            l_key = _normalize_vec3(
                tuple((0.35 * right + 0.55 * up_vec + 0.76 * view_dir).tolist())  # type: ignore[arg-type]
            )
            l_fill = _normalize_vec3(
                tuple((-0.45 * right - 0.20 * up_vec + 0.87 * view_dir).tolist())  # type: ignore[arg-type]
            )
            diff_key = np.maximum(0.0, shade_normals @ l_key)
            diff_fill = np.maximum(0.0, shade_normals @ l_fill)
            intensity = (0.42 + 0.46 * diff_key + 0.12 * diff_fill).astype(np.float32)
            shaded_rgb = np.clip(base_rgb * intensity[:, None], 0.0, 255.0)

            sx0, sy0, sz0 = _project_pts(v0)
            sx1, sy1, sz1 = _project_pts(v1)
            sx2, sy2, sz2 = _project_pts(v2)

            # Deterministic tie-breaker for coplanar front/back faces
            back_mask = ~is_front
            if np.any(back_mask):
                if is_perspective:
                    nudge_mul = np.float32(1.0 - 1e-4)
                    sz0 = np.where(back_mask, sz0 * nudge_mul, sz0)
                    sz1 = np.where(back_mask, sz1 * nudge_mul, sz1)
                    sz2 = np.where(back_mask, sz2 * nudge_mul, sz2)
                else:
                    back_nudge = np.float32(max(depth_span * 1e-5, 0.02))
                    sz0 = np.where(back_mask, sz0 - back_nudge, sz0)
                    sz1 = np.where(back_mask, sz1 - back_nudge, sz1)
                    sz2 = np.where(back_mask, sz2 - back_nudge, sz2)

            see_through = [
                mid
                for mid in np.unique(tri_texture[tri_texture >= 0])
                if model_textures is not None and model_textures.get(int(mid)).has_alpha  # type: ignore[union-attr]
            ]
            is_opaque = (base_alpha >= 0.995) & ~np.isin(tri_texture, see_through)
            opaque_count = int(np.sum(is_opaque))
            transparent_count = int(v0.shape[0] - opaque_count)

            def _pixel_colours(
                tri: np.ndarray, px: np.ndarray, py: np.ndarray
            ) -> tuple[np.ndarray, np.ndarray]:
                """Shaded colour and opacity of triangle *tri* at each pixel."""
                rgb = shaded_rgb[tri].astype(np.float32)
                alpha = base_alpha[tri].astype(np.float32)
                for mid in np.unique(tri_texture[tri]):
                    if mid < 0:
                        continue
                    texture = model_textures.get(int(mid))  # type: ignore[union-attr]
                    at = np.nonzero(tri_texture[tri] == mid)[0]
                    for k in range(0, at.size, PIXELS_PER_BATCH):
                        sel = at[k : k + PIXELS_PER_BATCH]
                        used, which = np.unique(tri[sel], return_inverse=True)
                        points = tuple(
                            _points_on_faces(tri[sel], px[sel] + dx, py[sel] + dy)
                            for dx, dy in ((0.5, 0.5), (1.5, 0.5), (0.5, 1.5))
                        )
                        colour, opacity = texture_colours(
                            texture,  # type: ignore[arg-type]
                            np.stack([_world_uv_map(int(t)) for t in used]),
                            which.reshape(-1),
                            points,  # type: ignore[arg-type]
                        )
                        rgb[sel] = colour * intensity[tri[sel]][:, None]
                        if opacity is not None:
                            alpha[sel] *= opacity
                return rgb, alpha

            def _points_on_faces(tri: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
                """World points where the sight lines of the pixels meet their triangles."""
                if is_perspective and cam_eye_mm is not None:
                    start = np.broadcast_to(cam_eye_mm, (tri.size, 3))
                    ray = (
                        -view_dir * focal_px + np.outer(sx - cx, right) - np.outer(sy - cy, up_vec)
                    )
                else:
                    start = np.outer((sx - cx) / scale + mid_u, right) + np.outer(
                        mid_v - (sy - cy) / scale, up_vec
                    )
                    ray = np.broadcast_to(view_dir, (tri.size, 3))
                n = normals[tri]
                slope = np.einsum("ij,ij->i", ray, n)
                slope = np.where(np.abs(slope) < 1e-12, 1e-12, slope)
                along = np.einsum("ij,ij->i", v0[tri] - start, n) / slope
                return start + ray * along[:, None]

            chunk_start = np.cumsum([0] + [len(o[1]) for o in chunk_origin])
            local_maps: dict[tuple[int, bool], np.ndarray] = {}
            chunk_inverse: dict[int, np.ndarray] = {}

            def _world_uv_map(tri: int) -> np.ndarray:
                """3x4 matrix from world mm to the texture position on the side seen."""
                chunk = int(np.searchsorted(chunk_start, source[tri], side="right")) - 1
                mesh, idx_arr, world_mat = chunk_origin[chunk]
                local = int(idx_arr[source[tri] - chunk_start[chunk]])
                front = bool(is_front[tri])
                face = mesh.face_ref[local]
                key = (id(face), front)
                if key not in local_maps:
                    side = "" if front else "_back"
                    own_paint = (mesh.face_front_mat if front else mesh.face_back_mat)[local]
                    normal = face.normal
                    if normal is None:
                        corner = mesh.face_tri_v0[local]
                        normal = np.cross(
                            mesh.face_tri_v1[local] - corner, mesh.face_tri_v2[local] - corner
                        )
                    # A texture position belongs to the face's own paint, not to an inherited one
                    placed = own_paint is not None
                    local_maps[key] = uv_map(
                        normal,
                        getattr(face, "uv_transform" + side, None) if placed else None,
                        getattr(face, "uv_projection" + side, None) if placed else None,
                    )
                if chunk not in chunk_inverse:
                    chunk_inverse[chunk] = world_to_local(world_mat)
                return local_maps[key] @ chunk_inverse[chunk]

            if opaque_count > 0:
                # Find the nearest triangle of every pixel first, then colour the pixels
                tri_buf = np.full((height, width), -1, dtype=np.int64)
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
                    np.nonzero(is_opaque)[0],
                    zbuf,
                    tri_buf,
                )
                hit_y, hit_x = np.nonzero(tri_buf >= 0)
                hit_rgb, _ = _pixel_colours(tri_buf[hit_y, hit_x], hit_x, hit_y)
                color_buf[hit_y, hit_x] = hit_rgb.astype(np.uint8)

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
                    np.nonzero(is_trans)[0],
                    _pixel_colours,
                    zbuf,
                    color_buf,
                    is_perspective=is_perspective,
                )

    # Depth-tested model edges on top (scale-aware bias & thin-part edge lightening)
    if show_edges and ep0.shape[0] > 0:
        ex0, ey0, ez0 = _project_pts(ep0)
        ex1, ey1, ez1 = _project_pts(ep1)
        _rasterize_edges_depth_tested(
            ex0,
            ey0,
            ez0,
            ex1,
            ey1,
            ez1,
            zbuf,
            color_buf,
            _EDGE_RGB,
            is_perspective=is_perspective,
            scale_px_per_mm=scale,
            focal_px=focal_px,
            edge_feature_mm=efeat,
            bias_scale=1.0,
            thickness=1,
        )

    # Section cut edges drawn cleanly with full opacity and thickness 2
    if cut_p0.shape[0] > 0:
        cx0, cy0, cz0 = _project_pts(cut_p0)
        cx1, cy1, cz1 = _project_pts(cut_p1)
        _rasterize_edges_depth_tested(
            cx0,
            cy0,
            cz0,
            cx1,
            cy1,
            cz1,
            zbuf,
            color_buf,
            _CUT_EDGE_RGB,
            is_perspective=is_perspective,
            scale_px_per_mm=scale,
            focal_px=focal_px,
            bias_scale=1.6,
            fixed_alpha=1.0,
            thickness=2,
        )

    img = Image.fromarray(color_buf, mode="RGB")

    width_mm = round(float(b_size[0]), 2)
    depth_mm = round(float(b_size[1]), 2)
    height_mm = round(float(b_size[2]), 2)

    proj_name = "perspective" if is_perspective else "parallel"
    proj_hud = f"Perspective (FOV {active_fov_deg:g}°)" if is_perspective else "Parallel"
    size_lbl = (
        "Target size"
        if target_query is not None
        else ("Tag size" if tag_query is not None else "Model size")
    )

    if show_dimensions:
        filter_parts: list[str] = []
        if target_query is not None:
            filter_parts.append(f"Target: {target}")
        if tag_query is not None:
            filter_parts.append(f"Tag: {tag}")
        if focus_label is not None:
            filter_parts.append(focus_label)
        all_hidden_display: list[str] = []
        seen_hd: set[str] = set()
        for nm in [*scene_hidden_tags, *hide_tag_names]:
            low = nm.lower()
            if low not in seen_hd:
                seen_hd.add(low)
                all_hidden_display.append(nm)
        if all_hidden_display:
            if len(all_hidden_display) > 2:
                filter_parts.append(f"Hidden: {len(all_hidden_display)} tags")
            else:
                filter_parts.append(f"Hidden: {', '.join(all_hidden_display)}")
        _draw_hud(
            img,
            view_label=view_label,
            width_mm=width_mm,
            depth_mm=depth_mm,
            height_mm=height_mm,
            scale_px_per_mm=scale,
            right=right,
            up=up_vec,
            cut_label=cut_label,
            filter_label=", ".join(filter_parts) if filter_parts else None,
            projection_label=proj_hud,
            size_label=size_lbl,
            is_perspective=is_perspective,
        )

    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG", optimize=False)
    png_bytes = png_buf.getvalue()

    written_path: str | None = None
    if out_resolved is not None:
        out_resolved.parent.mkdir(parents=True, exist_ok=True)
        out_resolved.write_bytes(png_bytes)
        written_path = str(out_resolved)

    render_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

    cam_dict: dict[str, Any] = {
        "view": canon_view,
        "scene": matched_page.name if matched_page is not None else None,
        "projection": proj_name,
        "right": [round(float(x), 6) for x in right],
        "up": [round(float(x), 6) for x in up_vec],
        "view_dir": [round(float(x), 6) for x in view_dir],
        "center_px": [round(cx, 4), round(cy, 4)],
        "viewport_px": [vp_x0, vp_y0, vp_x1, vp_y1],
    }
    if is_perspective and cam_eye_mm is not None and cam_target_mm is not None:
        cam_dict["eye_mm"] = [round(float(x), 2) for x in cam_eye_mm]
        cam_dict["target_mm"] = [round(float(x), 2) for x in cam_target_mm]
        cam_dict["fov_deg"] = round(active_fov_deg, 4)
        cam_dict["focal_px"] = round(focal_px, 4)
        cam_dict["near_mm"] = round(near_mm, 4)
    else:
        cam_dict["center_uv_mm"] = [round(mid_u, 4), round(mid_v, 4)]
        cam_dict["scale_px_per_mm"] = round(scale, 8)
        if active_ortho_h_mm is not None:
            cam_dict["ortho_height_mm"] = round(active_ortho_h_mm, 4)

    focus_info: dict[str, Any] | None = None
    if focus_min is not None and focus_max is not None:
        focus_info = {
            "query": focus_spec[1] if focus_spec is not None and focus_spec[0] == "name" else None,
            "min_mm": [round(float(x), 2) for x in focus_min],
            "max_mm": [round(float(x), 2) for x in focus_max],
        }

    result: dict[str, Any] = {
        "path": str(resolved),
        "view": canon_view,
        "scene": matched_page.name if matched_page is not None else None,
        "projection": proj_name,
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
        "camera": cam_dict,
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
            "focus": focus_info,
            "scene": matched_page.name if matched_page is not None else None,
            "scene_hidden_tags": scene_hidden_tags,
            "hide_tags": hide_tag_names,
            "include_hidden": include_hidden,
        },
        "textures": None
        if model_textures is None
        else {"shown": model_textures.shown(), "not_shown": model_textures.not_shown},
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
