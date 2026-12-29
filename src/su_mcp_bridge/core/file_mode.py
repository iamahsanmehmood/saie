"""core/file_mode.py — Offline SketchUp (.skp) inspection, building, diffing, scrubbing, and export via OpenSKP.

Reads, inspects, quantifies, builds, compares, scrubs, verifies, reports provenance
for, and exports `.skp` files directly from disk using OpenSKP's public API, without
requiring SketchUp to be running and without touching the WebSocket bridge.

All SketchUp geometry is stored internally in inches. Returned geometric values
are reported in millimeters / square meters / cubic meters (matching SAIE's mm
convention and standard construction takeoff units), alongside exact inch values
where useful for cross-checking against SketchUp's native C API.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import math
import os
import pathlib
import struct
import tempfile
import zipfile
from collections import deque
from collections.abc import Sequence
from typing import Any

import mapbox_earcut
import numpy as np
import openskp
from openskp import model as openskp_model
from openskp.export import dae as openskp_dae
from openskp.export import glb as openskp_glb
from openskp.export import ifc as openskp_ifc
from openskp.export import instanced_glb as openskp_instanced_glb
from openskp.export import json_export as openskp_json
from openskp.export import kmz as openskp_kmz
from openskp.export import obj as openskp_obj

from su_mcp_bridge.core import dxf_blocks, upright_export
from su_mcp_bridge.core.model_weight import (
    Part,
    face_triangles,
    large_export,
    weigh,
    weight_warning,
)
from su_mcp_bridge.core.plan_parts import DEFAULT_TAGS, expand_plan_parts
from su_mcp_bridge.core.plan_shapes import (
    BUILD_UNIT_TO_INCHES as _BUILD_UNIT_TO_INCHES,
)
from su_mcp_bridge.core.plan_shapes import (
    MEMBER_ATTRIBUTE_DICT,
    add_flat_texture_pins,
    create_builder_with_units,
    expand_instance_array,
    expand_shape_spec,
    member_attributes,
    validate_face_geometry,
    validate_texture_spec,
)

INCHES_TO_MM = 25.4
INCHES_TO_M = 0.0254
INCHES2_TO_MM2 = INCHES_TO_MM * INCHES_TO_MM  # 645.16
INCHES2_TO_M2 = INCHES_TO_M * INCHES_TO_M  # 0.00064516
INCHES3_TO_MM3 = INCHES_TO_MM**3  # 16387.064
INCHES3_TO_M3 = INCHES_TO_M**3  # 1.6387064e-5

DEFAULT_TAG = "Layer0"
DEFAULT_MATERIAL = "<default>"

SUPPORTED_EXPORT_FORMATS: tuple[str, ...] = (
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

_PARSE_ERRORS = (
    openskp.SkpParseError,
    ValueError,
    OSError,
    EOFError,
    zipfile.BadZipFile,
    struct.error,
    KeyError,
    RuntimeError,
)


# ---------------------------------------------------------------------------
# Validation, loading & JSON helpers
# ---------------------------------------------------------------------------


def _json_safe(value: Any) -> Any:
    """Recursively convert OpenSKP attribute values into JSON-safe primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (bytes, bytearray)):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.hex()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _json_safe(dataclasses.asdict(value))
    return str(value)


def _validate_skp_path(path: str) -> tuple[pathlib.Path | None, dict[str, Any] | None]:
    """Validate that *path* points to a non-empty existing ``.skp`` file."""
    if not path or not str(path).strip():
        return None, {"error": "File path is required."}

    p = pathlib.Path(path).expanduser()
    try:
        resolved = p.resolve()
    except OSError as exc:
        return None, {"error": f"Invalid file path {path!r}: {exc}", "path": str(path)}

    if not resolved.exists():
        return None, {"error": f"File not found: {resolved}", "path": str(resolved)}
    if resolved.is_dir():
        return None, {
            "error": f"Path is a directory, not a .skp file: {resolved}",
            "path": str(resolved),
        }
    if resolved.suffix.lower() != ".skp":
        ext = resolved.suffix or "<none>"
        return None, {
            "error": f"Not a SketchUp (.skp) file: {resolved} (got extension '{ext}')",
            "path": str(resolved),
        }
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        return None, {"error": f"Cannot stat file {resolved}: {exc}", "path": str(resolved)}
    if size == 0:
        return None, {
            "error": f"Damaged or empty .skp file (0 bytes): {resolved}",
            "path": str(resolved),
        }

    return resolved, None


def _open_and_parse(
    path: str,
) -> tuple[
    pathlib.Path | None,
    openskp.SkpFile | None,
    openskp.SkpModel | None,
    dict[str, Any] | None,
]:
    """Validate, open, and parse a ``.skp`` file using OpenSKP's public API."""
    resolved, err = _validate_skp_path(path)
    if err is not None or resolved is None:
        return None, None, None, err

    try:
        skp = openskp.SkpFile.open(resolved)
        model = skp.parse()
    except _PARSE_ERRORS as exc:
        return (
            resolved,
            None,
            None,
            {
                "error": f"Failed to parse .skp file (damaged, truncated, or unsupported): {exc}",
                "path": str(resolved),
            },
        )
    return resolved, skp, model, None


# ---------------------------------------------------------------------------
# Transform & 3D geometry math (SketchUp internal inches)
# ---------------------------------------------------------------------------


def _normalize_matrix(mat: Any) -> tuple[float, ...]:
    """Normalize an OpenSKP instance matrix to a folded 13-element affine tuple.

    OpenSKP stores SketchUp placement transforms as 13 floats:
    ``[m00, m01, m02, m10, m11, m12, m20, m21, m22, tx, ty, tz, s]``
    where ``s`` is a uniform scale factor applied to all 12 leading entries.
    A 16-element column-major 4x4 matrix (OpenSKP's dataclass default) is also
    accepted.
    """
    if not mat:
        return _IDENTITY_MAT
    n = len(mat)
    if n == 13:
        s = float(mat[12])
        if s == 1.0:
            return tuple(float(v) for v in mat[:12]) + (1.0,)
        return tuple(float(v) * s for v in mat[:12]) + (1.0,)
    if n == 12:
        return tuple(float(v) for v in mat[:12]) + (1.0,)
    if n == 16:
        # Column-major 4x4: col0=[0..3], col1=[4..7], col2=[8..11], col3=[12..15]
        w = float(mat[15])
        inv_w = (1.0 / w) if abs(w) > 1e-15 else 1.0
        return (
            float(mat[0]) * inv_w,
            float(mat[4]) * inv_w,
            float(mat[8]) * inv_w,
            float(mat[1]) * inv_w,
            float(mat[5]) * inv_w,
            float(mat[9]) * inv_w,
            float(mat[2]) * inv_w,
            float(mat[6]) * inv_w,
            float(mat[10]) * inv_w,
            float(mat[12]) * inv_w,
            float(mat[13]) * inv_w,
            float(mat[14]) * inv_w,
            1.0,
        )
    return _IDENTITY_MAT


def _multiply_matrices(
    parent: tuple[float, ...],
    child: tuple[float, ...],
) -> tuple[float, ...]:
    """Compose two folded 13-element affine transforms: ``parent * child``."""
    p0, p1, p2, p3, p4, p5, p6, p7, p8, p9, p10, p11, _ = parent
    c0, c1, c2, c3, c4, c5, c6, c7, c8, c9, c10, c11, _ = child
    return (
        p0 * c0 + p1 * c3 + p2 * c6,
        p0 * c1 + p1 * c4 + p2 * c7,
        p0 * c2 + p1 * c5 + p2 * c8,
        p3 * c0 + p4 * c3 + p5 * c6,
        p3 * c1 + p4 * c4 + p5 * c7,
        p3 * c2 + p4 * c5 + p5 * c8,
        p6 * c0 + p7 * c3 + p8 * c6,
        p6 * c1 + p7 * c4 + p8 * c7,
        p6 * c2 + p7 * c5 + p8 * c8,
        p0 * c9 + p1 * c10 + p2 * c11 + p9,
        p3 * c9 + p4 * c10 + p5 * c11 + p10,
        p6 * c9 + p7 * c10 + p8 * c11 + p11,
        1.0,
    )


def _transform_point(
    pt: tuple[float, float, float],
    mat: tuple[float, ...],
) -> tuple[float, float, float]:
    """Apply a folded 13-element affine transform to a 3D point (inches)."""
    x, y, z = pt
    return (
        mat[0] * x + mat[1] * y + mat[2] * z + mat[9],
        mat[3] * x + mat[4] * y + mat[5] * z + mat[10],
        mat[6] * x + mat[7] * y + mat[8] * z + mat[11],
    )


def _matrix_det3(mat: tuple[float, ...]) -> float:
    """Determinant of the upper-left 3x3 linear block."""
    return (
        mat[0] * (mat[4] * mat[8] - mat[5] * mat[7])
        - mat[1] * (mat[3] * mat[8] - mat[5] * mat[6])
        + mat[2] * (mat[3] * mat[7] - mat[4] * mat[6])
    )


def _transform_normal(
    normal: tuple[float, float, float],
    mat: tuple[float, ...],
) -> tuple[float, float, float]:
    """Transform a surface normal by the inverse-transpose of the 3x3 block."""
    a00, a01, a02 = mat[0], mat[1], mat[2]
    a10, a11, a12 = mat[3], mat[4], mat[5]
    a20, a21, a22 = mat[6], mat[7], mat[8]
    # Cofactor matrix (= det(A) * A^{-T}); sign flips if det < 0
    c00 = a11 * a22 - a12 * a21
    c01 = -(a10 * a22 - a12 * a20)
    c02 = a10 * a21 - a11 * a20
    c10 = -(a01 * a22 - a02 * a21)
    c11 = a00 * a22 - a02 * a20
    c12 = -(a00 * a21 - a01 * a20)
    c20 = a01 * a12 - a02 * a11
    c21 = -(a00 * a12 - a02 * a10)
    c22 = a00 * a11 - a01 * a10

    det = a00 * c00 + a01 * c01 + a02 * c02
    sign = -1.0 if det < 0.0 else 1.0
    nx, ny, nz = normal
    tx = sign * (c00 * nx + c01 * ny + c02 * nz)
    ty = sign * (c10 * nx + c11 * ny + c12 * nz)
    tz = sign * (c20 * nx + c21 * ny + c22 * nz)
    length = math.sqrt(tx * tx + ty * ty + tz * tz)
    if length <= 1e-15:
        return (0.0, 0.0, 0.0)
    return (tx / length, ty / length, tz / length)


def _matrix_to_4x4_mm(mat: tuple[float, ...]) -> list[list[float]]:
    """Format a folded 13-element matrix as a row-major 4x4 matrix with mm translation."""
    return [
        [round(mat[0], 6), round(mat[1], 6), round(mat[2], 6), round(mat[9] * INCHES_TO_MM, 4)],
        [round(mat[3], 6), round(mat[4], 6), round(mat[5], 6), round(mat[10] * INCHES_TO_MM, 4)],
        [round(mat[6], 6), round(mat[7], 6), round(mat[8], 6), round(mat[11] * INCHES_TO_MM, 4)],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _loop_vertex_ids(
    loop: list[tuple[int, int]],
    edges: dict[int, openskp_model.Edge],
) -> list[int]:
    """Extract ordered vertex IDs around a closed face loop."""
    if not loop:
        return []

    directed: list[tuple[int, int]] = []
    for edge_id, orientation in loop:
        edge = edges.get(edge_id)
        if edge is None:
            continue
        if orientation > 0:
            directed.append((edge.v1_id, edge.v2_id))
        else:
            directed.append((edge.v2_id, edge.v1_id))

    if len(directed) < 3:
        return []

    # Fast path: consecutive edges chain cleanly by declared orientation.
    chained_ok = all(
        directed[i][1] == directed[(i + 1) % len(directed)][0] for i in range(len(directed))
    )
    if chained_ok:
        return [u for u, _ in directed]

    # Fallback: chain edges by shared endpoint connectivity.
    raw_pairs = [(edges[eid].v1_id, edges[eid].v2_id) for eid, _ in loop if eid in edges]
    if len(raw_pairs) < 3:
        return []
    first_a, first_b = raw_pairs[0]
    second_a, second_b = raw_pairs[1]
    ordered = [first_a, first_b] if first_b in (second_a, second_b) else [first_b, first_a]
    for a, b in raw_pairs[1:-1]:
        prev = ordered[-1]
        if a == prev:
            ordered.append(b)
        elif b == prev:
            ordered.append(a)
        else:
            ordered.append(a)
    return ordered


def _polygon_vector_area(points: list[tuple[float, float, float]]) -> tuple[float, float, float]:
    """Compute the oriented 3D vector area ``0.5 * sum((p_i - p_0) x (p_{i+1} - p_0))``."""
    n = len(points)
    if n < 3:
        return (0.0, 0.0, 0.0)
    x0, y0, z0 = points[0]
    ax = ay = az = 0.0
    for i in range(1, n - 1):
        u_x = points[i][0] - x0
        u_y = points[i][1] - y0
        u_z = points[i][2] - z0
        v_x = points[i + 1][0] - x0
        v_y = points[i + 1][1] - y0
        v_z = points[i + 1][2] - z0
        ax += u_y * v_z - u_z * v_y
        ay += u_z * v_x - u_x * v_z
        az += u_x * v_y - u_y * v_x
    return (0.5 * ax, 0.5 * ay, 0.5 * az)


def _vec_len(v: tuple[float, float, float]) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _face_loop_points(
    face: openskp_model.Face,
    defn: openskp_model.Definition,
    mat: tuple[float, ...],
) -> list[list[tuple[float, float, float]]]:
    """Return world-transformed 3D point rings for every loop of *face*."""
    rings: list[list[tuple[float, float, float]]] = []
    for loop in face.loops:
        vids = _loop_vertex_ids(loop, defn.edges)
        if len(vids) < 3:
            continue
        pts: list[tuple[float, float, float]] = []
        valid = True
        for vid in vids:
            v = defn.vertices.get(vid)
            if v is None:
                valid = False
                break
            pts.append(_transform_point((v.x, v.y, v.z), mat))
        if valid and len(pts) >= 3:
            rings.append(pts)
    return rings


def _face_area_and_normal(
    face: openskp_model.Face,
    defn: openskp_model.Definition,
    mat: tuple[float, ...],
) -> tuple[float, tuple[float, float, float], int]:
    """Return ``(area_in2, world_unit_normal, outer_vertex_count)`` for *face*."""
    rings = _face_loop_points(face, defn, mat)
    if not rings:
        return 0.0, (0.0, 0.0, 0.0), 0

    vec_areas = [_polygon_vector_area(ring) for ring in rings]
    mags = [_vec_len(va) for va in vec_areas]

    outer_idx = max(range(len(mags)), key=lambda i: mags[i])
    outer_area = mags[outer_idx]
    hole_area = sum(mags[i] for i in range(len(mags)) if i != outer_idx)
    net_area = max(0.0, outer_area - hole_area)

    if face.normal is not None:
        normal = _transform_normal(face.normal, mat)
    elif outer_area > 1e-15:
        va = vec_areas[outer_idx]
        normal = (va[0] / outer_area, va[1] / outer_area, va[2] / outer_area)
    else:
        normal = (0.0, 0.0, 0.0)

    return net_area, normal, len(rings[outer_idx])


def _edge_endpoints_and_length(
    edge: openskp_model.Edge,
    defn: openskp_model.Definition,
    mat: tuple[float, ...],
) -> tuple[tuple[float, float, float], tuple[float, float, float], float] | None:
    """Return ``(p1_in, p2_in, length_in)`` in world space for *edge*."""
    v1 = defn.vertices.get(edge.v1_id)
    v2 = defn.vertices.get(edge.v2_id)
    if v1 is None or v2 is None:
        return None
    p1 = _transform_point((v1.x, v1.y, v1.z), mat)
    p2 = _transform_point((v2.x, v2.y, v2.z), mat)
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    dz = p2[2] - p1[2]
    return p1, p2, math.sqrt(dx * dx + dy * dy + dz * dz)


# ---------------------------------------------------------------------------
# Bounding box accumulator
# ---------------------------------------------------------------------------


class _BBox:
    """Axis-aligned 3D bounding box accumulator (inches)."""

    __slots__ = ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z", "empty")

    def __init__(self) -> None:
        self.min_x = math.inf
        self.min_y = math.inf
        self.min_z = math.inf
        self.max_x = -math.inf
        self.max_y = -math.inf
        self.max_z = -math.inf
        self.empty = True

    def add_point(self, pt: tuple[float, float, float]) -> None:
        x, y, z = pt
        if x < self.min_x:
            self.min_x = x
        if y < self.min_y:
            self.min_y = y
        if z < self.min_z:
            self.min_z = z
        if x > self.max_x:
            self.max_x = x
        if y > self.max_y:
            self.max_y = y
        if z > self.max_z:
            self.max_z = z
        self.empty = False

    def merge(self, other: _BBox) -> None:
        if other.empty:
            return
        self.add_point((other.min_x, other.min_y, other.min_z))
        self.add_point((other.max_x, other.max_y, other.max_z))

    def to_mm_dict(self) -> dict[str, list[float]] | None:
        if self.empty:
            return None
        mn = [
            round(self.min_x * INCHES_TO_MM, 4),
            round(self.min_y * INCHES_TO_MM, 4),
            round(self.min_z * INCHES_TO_MM, 4),
        ]
        mx = [
            round(self.max_x * INCHES_TO_MM, 4),
            round(self.max_y * INCHES_TO_MM, 4),
            round(self.max_z * INCHES_TO_MM, 4),
        ]
        sz = [
            round((self.max_x - self.min_x) * INCHES_TO_MM, 4),
            round((self.max_y - self.min_y) * INCHES_TO_MM, 4),
            round((self.max_z - self.min_z) * INCHES_TO_MM, 4),
        ]
        return {"min": mn, "max": mx, "size": sz}

    def to_in_dict(self) -> dict[str, list[float]] | None:
        if self.empty:
            return None
        mn = [round(self.min_x, 6), round(self.min_y, 6), round(self.min_z, 6)]
        mx = [round(self.max_x, 6), round(self.max_y, 6), round(self.max_z, 6)]
        sz = [
            round(self.max_x - self.min_x, 6),
            round(self.max_y - self.min_y, 6),
            round(self.max_z - self.min_z, 6),
        ]
        return {"min": mn, "max": mx, "size": sz}


def _collect_definition_bounds(
    defn: openskp_model.Definition,
    model: openskp_model.SkpModel,
    mat: tuple[float, ...],
    bbox: _BBox,
    active_defs: set[int],
) -> None:
    """Expand *bbox* with all vertices of *defn* and its placed descendants."""
    for v in defn.vertices.values():
        bbox.add_point(_transform_point((v.x, v.y, v.z), mat))
    for cp in defn.construction_points:
        bbox.add_point(_transform_point(cp.position, mat))

    for inst in defn.instances:
        if inst.ref_idx is None or inst.ref_idx not in model.definitions:
            continue
        if inst.ref_idx in active_defs:
            continue
        child_defn = model.definitions[inst.ref_idx]
        child_mat = _multiply_matrices(mat, _normalize_matrix(inst.matrix))
        active_defs.add(inst.ref_idx)
        _collect_definition_bounds(child_defn, model, child_mat, bbox, active_defs)
        active_defs.discard(inst.ref_idx)


# ---------------------------------------------------------------------------
# Manifold solid check & exact volume computation
# ---------------------------------------------------------------------------


def _is_manifold_solid(defn: openskp_model.Definition) -> bool:
    """Return True if *defn* is a closed manifold solid per SketchUp rules.

    A SketchUp solid contains only faces and edges (no nested groups or
    component instances), has at least 4 faces and 6 edges, and every edge
    is shared by exactly 2 distinct faces.
    """
    if defn.instances:
        return False
    if len(defn.faces) < 4 or len(defn.edges) < 6:
        return False

    edge_faces: dict[int, set[int]] = {eid: set() for eid in defn.edges}
    total_uses = 0
    for fid, face in defn.faces.items():
        for loop in face.loops:
            for eid, _orient in loop:
                if eid not in edge_faces:
                    return False
                edge_faces[eid].add(fid)
                total_uses += 1

    if total_uses != 2 * len(defn.edges):
        return False
    return all(len(fids) == 2 for fids in edge_faces.values())


def _triangulate_face_local(
    face: openskp_model.Face,
    defn: openskp_model.Definition,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[tuple[int, int]]]:
    """Triangulate *face* in local coordinates.

    Returns ``(vertices_3d, triangles, directed_boundary_edges)`` where
    ``directed_boundary_edges`` are ``(v_start_id, v_end_id)`` pairs matching
    the triangle winding so adjacent faces can be consistently oriented.
    """
    ring_vids: list[list[int]] = []
    ring_pts: list[list[tuple[float, float, float]]] = []
    for loop in face.loops:
        vids = _loop_vertex_ids(loop, defn.edges)
        if len(vids) < 3:
            continue
        pts: list[tuple[float, float, float]] = []
        valid = True
        for vid in vids:
            v = defn.vertices.get(vid)
            if v is None:
                valid = False
                break
            pts.append((v.x, v.y, v.z))
        if valid and len(pts) >= 3:
            ring_vids.append(vids)
            ring_pts.append(pts)

    if not ring_pts:
        return [], [], []

    vec_areas = [_polygon_vector_area(pts) for pts in ring_pts]
    mags = [_vec_len(va) for va in vec_areas]
    outer_idx = max(range(len(mags)), key=lambda i: mags[i])
    outer_mag = mags[outer_idx]
    if outer_mag <= 1e-15:
        return [], [], []

    # Reorder so outer loop is index 0
    if outer_idx != 0:
        ring_vids = [ring_vids[outer_idx]] + [r for i, r in enumerate(ring_vids) if i != outer_idx]
        ring_pts = [ring_pts[outer_idx]] + [r for i, r in enumerate(ring_pts) if i != outer_idx]
        vec_areas = [vec_areas[outer_idx]] + [
            va for i, va in enumerate(vec_areas) if i != outer_idx
        ]

    va = vec_areas[0]
    n_vec = (va[0] / outer_mag, va[1] / outer_mag, va[2] / outer_mag)

    # Ensure every inner hole ring is wound opposite to the outer ring (dot(va, n_vec) < 0)
    # so the face interior always lies to the left of every directed boundary edge.
    for idx in range(1, len(ring_vids)):
        hva = vec_areas[idx]
        if hva[0] * n_vec[0] + hva[1] * n_vec[1] + hva[2] * n_vec[2] > 0.0:
            ring_vids[idx] = list(reversed(ring_vids[idx]))
            ring_pts[idx] = list(reversed(ring_pts[idx]))

    # Directed edges matching outer_ring's winding (n_vec points along right-hand normal)
    dir_edges: list[tuple[int, int]] = []
    for vids in ring_vids:
        k = len(vids)
        for i in range(k):
            dir_edges.append((vids[i], vids[(i + 1) % k]))

    # Fast path for simple triangle with no holes
    if len(ring_pts) == 1 and len(ring_pts[0]) == 3:
        return list(ring_pts[0]), [(0, 1, 2)], dir_edges

    # Build orthonormal 2D basis (u_axis, v_axis) on face plane with u x v = n_vec
    seed = (1.0, 0.0, 0.0) if abs(n_vec[0]) < 0.9 else (0.0, 1.0, 0.0)
    ux = seed[1] * n_vec[2] - seed[2] * n_vec[1]
    uy = seed[2] * n_vec[0] - seed[0] * n_vec[2]
    uz = seed[0] * n_vec[1] - seed[1] * n_vec[0]
    u_len = math.sqrt(ux * ux + uy * uy + uz * uz)
    ux, uy, uz = ux / u_len, uy / u_len, uz / u_len
    vx = n_vec[1] * uz - n_vec[2] * uy
    vy = n_vec[2] * ux - n_vec[0] * uz
    vz = n_vec[0] * uy - n_vec[1] * ux

    origin = ring_pts[0][0]
    flat_3d: list[tuple[float, float, float]] = []
    flat_2d: list[tuple[float, float]] = []
    ring_ends: list[int] = []
    for pts in ring_pts:
        for p in pts:
            dx, dy, dz = p[0] - origin[0], p[1] - origin[1], p[2] - origin[2]
            flat_3d.append(p)
            flat_2d.append((dx * ux + dy * uy + dz * uz, dx * vx + dy * vy + dz * vz))
        ring_ends.append(len(flat_3d))

    verts_np = np.asarray(flat_2d, dtype=np.float64)
    ends_np = np.asarray(ring_ends, dtype=np.uint32)
    tri_idx = mapbox_earcut.triangulate_float64(verts_np, ends_np)

    triangles: list[tuple[int, int, int]] = []
    for i in range(0, len(tri_idx), 3):
        a, b, c = int(tri_idx[i]), int(tri_idx[i + 1]), int(tri_idx[i + 2])
        p0, p1, p2 = flat_3d[a], flat_3d[b], flat_3d[c]
        e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
        cx = e1[1] * e2[2] - e1[2] * e2[1]
        cy = e1[2] * e2[0] - e1[0] * e2[2]
        cz = e1[0] * e2[1] - e1[1] * e2[0]
        # Ensure triangle winding aligns with n_vec (outer ring orientation)
        if cx * n_vec[0] + cy * n_vec[1] + cz * n_vec[2] < 0.0:
            triangles.append((a, c, b))
        else:
            triangles.append((a, b, c))

    return flat_3d, triangles, dir_edges


def _compute_local_solid_volume_in3(defn: openskp_model.Definition) -> float:
    """Compute exact closed-manifold volume in cubic inches in local space.

    Handles arbitrary planar polygons (including non-convex faces and faces
    with holes), multiple disjoint shells, and inconsistently oriented faces
    by propagating consistent face orientation across shared edges per shell.
    """
    face_tris: dict[int, tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]] = {}
    edge_map: dict[tuple[int, int], list[tuple[int, int]]] = {}

    for fid, face in defn.faces.items():
        verts, tris, dir_edges = _triangulate_face_local(face, defn)
        if not tris:
            continue
        face_tris[fid] = (verts, tris)
        for u, v in dir_edges:
            if u < v:
                key = (u, v)
                direction = 1
            else:
                key = (v, u)
                direction = -1
            edge_map.setdefault(key, []).append((fid, direction))

    # Build adjacency between faces across shared edges:
    # same_dir=True means both faces traverse the edge in the same direction,
    # so one must be flipped relative to the other for consistent orientation.
    adj: dict[int, list[tuple[int, int]]] = {fid: [] for fid in face_tris}
    for uses in edge_map.values():
        if len(uses) == 2:
            (f1, d1), (f2, d2) = uses
            if f1 != f2:
                rel = -1 if d1 == d2 else 1
                adj[f1].append((f2, rel))
                adj[f2].append((f1, rel))

    total_vol = 0.0
    visited: dict[int, int] = {}

    for start_fid in face_tris:
        if start_fid in visited:
            continue
        visited[start_fid] = 1
        shell_fids = [start_fid]
        q: deque[int] = deque([start_fid])
        while q:
            cur = q.popleft()
            cur_sign = visited[cur]
            for nxt, rel in adj[cur]:
                if nxt not in visited:
                    visited[nxt] = cur_sign * rel
                    shell_fids.append(nxt)
                    q.append(nxt)

        # Anchor tetrahedra at the shell's first vertex for precision
        ox, oy, oz = face_tris[start_fid][0][0]
        signed_vol6 = 0.0
        for fid in shell_fids:
            sign = visited[fid]
            verts, tris = face_tris[fid]
            for a, b, c in tris:
                if sign < 0:
                    b, c = c, b
                p0 = verts[a]
                p1 = verts[b]
                p2 = verts[c]
                x0, y0, z0 = p0[0] - ox, p0[1] - oy, p0[2] - oz
                x1, y1, z1 = p1[0] - ox, p1[1] - oy, p1[2] - oz
                x2, y2, z2 = p2[0] - ox, p2[1] - oy, p2[2] - oz
                cx = y1 * z2 - z1 * y2
                cy = z1 * x2 - x1 * z2
                cz = x1 * y2 - y1 * x2
                signed_vol6 += x0 * cx + y0 * cy + z0 * cz

        total_vol += abs(signed_vol6) / 6.0

    return total_vol


# ---------------------------------------------------------------------------
# Material & tag inheritance helpers
# ---------------------------------------------------------------------------


def _resolve_material_name(
    model: openskp_model.SkpModel,
    material_id: int | None,
) -> str | None:
    if material_id is None:
        return None
    mat = model.materials_by_id.get(material_id)
    if mat is None:
        return None
    return mat.name or f"Material_{material_id}"


def _entity_own_tag(entity: Any) -> str:
    """Return an entity's resolved tag name when exposed by OpenSKP."""
    layer_name = getattr(entity, "layer_name", "")
    if isinstance(layer_name, str) and layer_name:
        return layer_name
    return ""


def _effective_tag(own_tag: str, inherited_tag: str) -> str:
    if own_tag and own_tag != DEFAULT_TAG:
        return own_tag
    return inherited_tag or DEFAULT_TAG


def _instance_kind(inst: openskp_model.Instance, defn: openskp_model.Definition) -> str:
    return "group" if (inst.is_group or defn.is_group) else "component"


def _instance_display_name(inst: openskp_model.Instance, defn: openskp_model.Definition) -> str:
    if inst.name:
        return inst.name
    if defn.name:
        return defn.name
    return f"Instance_{inst.ref_idx}"


def _build_unique_child_paths(
    instances: list[openskp_model.Instance],
    model: openskp_model.SkpModel,
    parent_path: str,
) -> list[tuple[openskp_model.Instance, openskp_model.Definition, str]]:
    """Build deterministic unique paths for child instances under *parent_path*."""
    # Count name occurrences among siblings first so duplicates get #1, #2...
    resolved: list[tuple[openskp.Instance, openskp.Definition, str]] = []
    name_totals: dict[str, int] = {}
    for inst in instances:
        if inst.ref_idx is None or inst.ref_idx not in model.definitions:
            continue
        defn = model.definitions[inst.ref_idx]
        base = _instance_display_name(inst, defn)
        name_totals[base] = name_totals.get(base, 0) + 1
        resolved.append((inst, defn, base))

    seen_counts: dict[str, int] = {}
    out: list[tuple[openskp.Instance, openskp.Definition, str]] = []
    for inst, defn, base in resolved:
        if name_totals[base] > 1:
            idx = seen_counts.get(base, 0) + 1
            seen_counts[base] = idx
            seg = f"{base}[{idx}]"
        else:
            seg = base
        full_path = f"{parent_path} / {seg}" if parent_path else seg
        out.append((inst, defn, full_path))
    return out


# ---------------------------------------------------------------------------
# Tool 1: file_info
# ---------------------------------------------------------------------------


def _model_parts(model: openskp_model.SkpModel) -> dict[Any, Part]:
    """The definitions of a parsed model for :mod:`model_weight`, with ``"root"`` on top."""

    def part(defn: openskp_model.Definition) -> Part:
        triangles = sum(face_triangles(map(len, face.loops)) for face in defn.faces.values())
        children = [i.ref_idx for i in defn.instances if i.ref_idx is not None]
        return Part(defn.name or f"Definition_{defn.id}", triangles, children)

    parts: dict[Any, Part] = {key: part(defn) for key, defn in model.definitions.items()}
    parts["root"] = part(model.root)._replace(name="(not in a group)")
    return parts


def _model_weight(model: openskp_model.SkpModel) -> dict[str, Any]:
    """Triangles of a parsed model with every copy, see :mod:`model_weight`."""
    return weigh(_model_parts(model), "root")


def _plan_weight(normalized: dict[str, Any]) -> dict[str, Any]:
    """The same for a build plan, before anything is written."""

    def part(name: str, spec: dict[str, Any]) -> Part:
        triangles = sum(
            face_triangles(map(len, [f["points"], *(f["holes"] or [])])) for f in spec["faces"]
        )
        return Part(name, triangles, [i["definition"] for i in spec["instances"]])

    parts: dict[Any, Part] = {
        name: part(name, spec) for name, spec in normalized["definitions_by_name"].items()
    }
    parts[None] = part("(not in a group)", normalized)
    return weigh(parts, None)


def _compute_info_from_model(
    resolved: pathlib.Path,
    model: openskp_model.SkpModel,
    *,
    include_provenance: bool = True,
) -> dict[str, Any]:
    """Build the ``file_info`` payload from an already-parsed OpenSKP model."""
    file_format = "unknown"
    file_guid = ""
    if include_provenance:
        try:
            prov = openskp.provenance_report(str(resolved))
            file_format = prov.format
            file_guid = prov.file_guid
        except _PARSE_ERRORS:
            pass

    raw_version = model.version or "unknown"
    clean_version = raw_version.strip("{}")

    component_defs = sum(1 for d in model.definitions.values() if not d.is_group and not d.is_image)
    group_defs = sum(1 for d in model.definitions.values() if d.is_group)
    image_defs = sum(1 for d in model.definitions.values() if d.is_image)

    # Recursive counts matching SketchUp's SUModelGetStatistics semantics
    total_faces = len(model.root.faces)
    total_edges = len(model.root.edges)
    total_comp_instances = 0
    total_groups = 0

    def _walk_counts(defn: openskp_model.Definition, active: set[int]) -> None:
        nonlocal total_faces, total_edges, total_comp_instances, total_groups
        for inst in defn.instances:
            if inst.ref_idx is None or inst.ref_idx not in model.definitions:
                continue
            if inst.ref_idx in active:
                continue
            child = model.definitions[inst.ref_idx]
            if _instance_kind(inst, child) == "group":
                total_groups += 1
            else:
                total_comp_instances += 1
            total_faces += len(child.faces)
            total_edges += len(child.edges)
            active.add(inst.ref_idx)
            _walk_counts(child, active)
            active.discard(inst.ref_idx)

    _walk_counts(model.root, set())
    weight = _model_weight(model)

    bbox = _BBox()
    _collect_definition_bounds(model.root, model, _IDENTITY_MAT, bbox, set())

    return {
        "path": str(resolved),
        "file_size_bytes": resolved.stat().st_size,
        "format": file_format,
        "sketchup_version": clean_version,
        "raw_version": raw_version,
        "file_guid": file_guid,
        "units": model.units or "unknown",
        "internal_units": "inches",
        "model_name": model.name,
        "model_description": model.description,
        "counts": {
            "definitions": len(model.definitions),
            "component_definitions": component_defs,
            "group_definitions": group_defs,
            "image_definitions": image_defs,
            "instances": total_comp_instances + total_groups,
            "component_instances": total_comp_instances,
            "groups": total_groups,
            "root_instances": len(model.root.instances),
            "faces": total_faces,
            "edges": total_edges,
            "root_faces": len(model.root.faces),
            "root_edges": len(model.root.edges),
            "materials": len(model.materials),
            "tags": len(model.layers),
            "scenes": len(model.pages),
        },
        "weight": weight,
        "warnings": weight_warning(weight),
        "bounds_mm": bbox.to_mm_dict(),
        "bounds_in": bbox.to_in_dict(),
        "tags": [layer.name for layer in model.layers],
        "materials": [mat.name for mat in model.materials],
        "scenes": [page.name for page in model.pages],
        "attribute_dictionaries": _json_safe(model.attribute_dictionaries),
    }


def file_info(path: str) -> dict[str, Any]:
    """Read high-level metadata, entity counts, bounds, and dictionaries from a ``.skp`` file."""
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}
    return _compute_info_from_model(resolved, model, include_provenance=True)


# ---------------------------------------------------------------------------
# Tool 2: file_tree
# ---------------------------------------------------------------------------


def file_tree(
    path: str,
    limit: int | None = None,
    offset: int = 0,
    type_filter: str | None = None,
    max_depth: int | None = None,
    include_attrs: bool = False,
    include_matrices: bool = True,
) -> dict[str, Any]:
    """Return the paged hierarchy of groups and component instances in a ``.skp`` file."""
    if offset < 0:
        return {"error": f"offset must be >= 0, got {offset}"}
    if limit is not None and limit < 0:
        return {"error": f"limit must be >= 0, got {limit}"}
    if max_depth is not None and max_depth < 0:
        return {"error": f"max_depth must be >= 0, got {max_depth}"}

    effective_limit = None if (limit is None or limit == 0) else limit

    norm_filter: str | None = None
    if type_filter:
        norm_filter = type_filter.strip().lower()
        if norm_filter not in ("group", "component"):
            return {
                "error": f"Invalid type_filter {type_filter!r}; expected 'group' or 'component'."
            }

    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    solid_cache: dict[int, bool] = {}

    def _is_solid(defn: openskp_model.Definition) -> bool:
        if defn.id not in solid_cache:
            solid_cache[defn.id] = _is_manifold_solid(defn)
        return solid_cache[defn.id]

    def _subtree_counts(defn: openskp_model.Definition, active: set[int]) -> tuple[int, int, int]:
        faces = len(defn.faces)
        edges = len(defn.edges)
        descendants = 0
        for inst in defn.instances:
            if inst.ref_idx is None or inst.ref_idx not in model.definitions:
                continue
            if inst.ref_idx in active:
                continue
            child = model.definitions[inst.ref_idx]
            active.add(inst.ref_idx)
            cf, ce, cd = _subtree_counts(child, active)
            active.discard(inst.ref_idx)
            faces += cf
            edges += ce
            descendants += 1 + cd
        return faces, edges, descendants

    all_nodes: list[dict[str, Any]] = []
    total_groups = 0
    total_components = 0
    max_depth_seen = -1

    def _walk(
        parent_defn: openskp_model.Definition,
        parent_mat: tuple[float, ...],
        parent_path: str,
        parent_tag: str,
        parent_mat_name: str | None,
        depth: int,
        active: set[int],
    ) -> None:
        nonlocal total_groups, total_components, max_depth_seen
        if max_depth is not None and depth > max_depth:
            return

        for inst, child_defn, full_path in _build_unique_child_paths(
            parent_defn.instances, model, parent_path
        ):
            if inst.ref_idx is None or inst.ref_idx in active:
                continue
            local_mat = _normalize_matrix(inst.matrix)
            world_mat = _multiply_matrices(parent_mat, local_mat)
            kind = _instance_kind(inst, child_defn)
            eff_tag = _effective_tag(inst.layer, parent_tag)
            own_mat = _resolve_material_name(model, inst.material_id)
            eff_mat = own_mat if own_mat is not None else parent_mat_name

            if depth > max_depth_seen:
                max_depth_seen = depth
            if kind == "group":
                total_groups += 1
            else:
                total_components += 1

            if norm_filter is None or kind == norm_filter:
                sub_active = set(active)
                sub_active.add(inst.ref_idx)
                tf, te, td = _subtree_counts(child_defn, sub_active)
                bbox = _BBox()
                _collect_definition_bounds(child_defn, model, world_mat, bbox, set(sub_active))
                transform_dict: dict[str, Any] = {
                    "position_mm": [
                        round(world_mat[9] * INCHES_TO_MM, 4),
                        round(world_mat[10] * INCHES_TO_MM, 4),
                        round(world_mat[11] * INCHES_TO_MM, 4),
                    ],
                }
                if include_matrices:
                    transform_dict["world_matrix_mm"] = _matrix_to_4x4_mm(world_mat)
                    transform_dict["local_matrix_mm"] = _matrix_to_4x4_mm(local_mat)
                node: dict[str, Any] = {
                    "path": full_path,
                    "parent_path": parent_path,
                    "depth": depth,
                    "name": _instance_display_name(inst, child_defn),
                    "instance_name": inst.name,
                    "definition_name": child_defn.name,
                    "definition_id": child_defn.id,
                    "kind": kind,
                    "guid": inst.guid or child_defn.guid,
                    "tag": eff_tag,
                    "own_tag": inst.layer or DEFAULT_TAG,
                    "material": eff_mat,
                    "hidden": bool(inst.hidden),
                    "transform": transform_dict,
                    "counts": {
                        "faces": len(child_defn.faces),
                        "edges": len(child_defn.edges),
                        "children": len(child_defn.instances),
                        "total_faces": tf,
                        "total_edges": te,
                        "total_descendants": td,
                    },
                    "bounds_mm": bbox.to_mm_dict(),
                    "is_solid": _is_solid(child_defn),
                }
                if include_attrs:
                    node["attrs"] = {
                        "instance": _json_safe(inst.attribute_dictionaries),
                        "definition": _json_safe(child_defn.attribute_dictionaries),
                    }
                    if inst.properties:
                        node["properties"] = _json_safe(inst.properties)
                all_nodes.append(node)

            active.add(inst.ref_idx)
            _walk(child_defn, world_mat, full_path, eff_tag, eff_mat, depth + 1, active)
            active.discard(inst.ref_idx)

    _walk(model.root, _IDENTITY_MAT, "", DEFAULT_TAG, None, 0, set())

    total_count = len(all_nodes)
    page_nodes = (
        all_nodes[offset:]
        if effective_limit is None
        else all_nodes[offset : offset + effective_limit]
    )
    has_more = (offset + len(page_nodes) < total_count) if effective_limit is not None else False
    next_offset = (offset + len(page_nodes)) if has_more else None
    page_info: dict[str, Any] = {
        "offset": offset,
        "limit": effective_limit,
        "returned": len(page_nodes),
        "total": total_count,
        "has_more": has_more,
    }
    if has_more:
        page_info["next_offset"] = next_offset
        page_info["hint"] = (
            f"Showing {len(page_nodes)} of {total_count} nodes (offset={offset}). "
            f"Pass offset={next_offset}, limit={effective_limit} for the next page, "
            "or filter with max_depth=... / type_filter='component'."
        )

    return {
        "path": str(resolved),
        "summary": {
            "total_nodes": total_count,
            "returned_nodes": len(page_nodes),
            "groups": total_groups,
            "components": total_components,
            "root_faces": len(model.root.faces),
            "root_edges": len(model.root.edges),
            "max_depth_seen": max(0, max_depth_seen) if total_groups + total_components > 0 else 0,
        },
        "page": page_info,
        "nodes": page_nodes,
    }


# ---------------------------------------------------------------------------
# Tool 3: file_inspect
# ---------------------------------------------------------------------------


def _material_record(mat: openskp_model.Material) -> dict[str, Any]:
    color = getattr(mat, "color", (200, 200, 200, 255))
    rgb = [int(color[0]), int(color[1]), int(color[2])]
    opacity = float(getattr(mat, "transparency", 1.0))
    return {
        "name": mat.name,
        "rgb": rgb,
        "opacity": round(opacity, 4),
        "has_texture": mat.texture is not None,
        "texture_filename": mat.texture.filename if mat.texture is not None else None,
        "attribute_dictionaries": _json_safe(mat.attribute_dictionaries),
    }


def _collect_instance_records(
    model: openskp_model.SkpModel,
) -> list[dict[str, Any]]:
    """Collect all placed instances with composed world transforms and paths."""
    records: list[dict[str, Any]] = []

    def _walk(
        parent_defn: openskp_model.Definition,
        parent_mat: tuple[float, ...],
        parent_path: str,
        parent_tag: str,
        parent_mat_id: int | None,
        active: set[int],
    ) -> None:
        for inst, child_defn, full_path in _build_unique_child_paths(
            parent_defn.instances, model, parent_path
        ):
            if inst.ref_idx is None or inst.ref_idx in active:
                continue
            local_mat = _normalize_matrix(inst.matrix)
            world_mat = _multiply_matrices(parent_mat, local_mat)
            eff_tag = _effective_tag(inst.layer, parent_tag)
            eff_mat_id = inst.material_id if inst.material_id is not None else parent_mat_id
            records.append(
                {
                    "inst": inst,
                    "defn": child_defn,
                    "path": full_path,
                    "name": _instance_display_name(inst, child_defn),
                    "world_mat": world_mat,
                    "local_mat": local_mat,
                    "eff_tag": eff_tag,
                    "eff_mat_id": eff_mat_id,
                }
            )
            active.add(inst.ref_idx)
            _walk(child_defn, world_mat, full_path, eff_tag, eff_mat_id, active)
            active.discard(inst.ref_idx)

    _walk(model.root, _IDENTITY_MAT, "", DEFAULT_TAG, None, set())
    return records


def file_inspect(
    path: str,
    target: str,
    kind: str = "auto",
) -> dict[str, Any]:
    """Inspect a single definition, placed instance, or model root in full detail."""
    if not target or not str(target).strip():
        return {
            "error": "target is required (instance path/name/GUID, definition name/GUID, or 'root')."
        }

    norm_kind = (kind or "auto").strip().lower()
    if norm_kind not in ("auto", "instance", "definition"):
        return {"error": f"Invalid kind {kind!r}; expected 'auto', 'instance', or 'definition'."}

    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    query = target.strip()
    query_lower = query.lower()

    match_type: str | None = None
    matched_defn: openskp_model.Definition | None = None
    matched_inst_rec: dict[str, Any] | None = None
    other_matching_paths: list[str] = []

    instances = _collect_instance_records(model)

    # Special target: root model geometry
    if norm_kind == "auto" and query_lower in ("root", "model", "/"):
        match_type = "root"
        matched_defn = model.root

    # 1. Try instance matching
    if matched_defn is None and norm_kind in ("auto", "instance"):
        exact_path = [r for r in instances if r["path"] == query]
        exact_guid = [r for r in instances if r["inst"].guid and r["inst"].guid == query]
        exact_name = [r for r in instances if r["name"] == query or r["inst"].name == query]
        ci_match = [
            r
            for r in instances
            if r["path"].lower() == query_lower
            or r["name"].lower() == query_lower
            or r["inst"].name.lower() == query_lower
        ]
        candidates = exact_path or exact_guid or exact_name or ci_match
        if candidates:
            match_type = "instance"
            matched_inst_rec = candidates[0]
            matched_defn = matched_inst_rec["defn"]
            if len(candidates) > 1:
                other_matching_paths = [r["path"] for r in candidates[1:]]

    # 2. Try definition matching
    if matched_defn is None and norm_kind in ("auto", "definition"):
        defs_list = list(model.definitions.values())
        exact_def_name = [d for d in defs_list if d.name == query]
        exact_def_guid = [d for d in defs_list if d.guid and d.guid == query]
        exact_def_id = [d for d in defs_list if str(d.id) == query]
        ci_def_name = [d for d in defs_list if d.name.lower() == query_lower]
        def_candidates = exact_def_name or exact_def_guid or exact_def_id or ci_def_name
        if def_candidates:
            match_type = "definition"
            matched_defn = def_candidates[0]

    if matched_defn is None or match_type is None:
        return {
            "error": f"Target {target!r} not found in {resolved}",
            "path": str(resolved),
            "available_definitions": [d.name for d in model.definitions.values()][:50],
            "available_instances": [r["path"] for r in instances][:50],
        }

    # Resolve coordinate space, inherited tag & material
    if match_type == "instance" and matched_inst_rec is not None:
        mat = matched_inst_rec["world_mat"]
        coord_space = "world"
        eff_tag = matched_inst_rec["eff_tag"]
        eff_mat_id = matched_inst_rec["eff_mat_id"]
        parent_path = matched_inst_rec["path"]
    else:
        mat = _IDENTITY_MAT
        coord_space = "local" if match_type == "definition" else "world"
        eff_tag = DEFAULT_TAG
        eff_mat_id = None
        parent_path = ""

    used_materials: dict[str, openskp_model.Material] = {}
    if eff_mat_id is not None and eff_mat_id in model.materials_by_id:
        m = model.materials_by_id[eff_mat_id]
        used_materials[m.name] = m

    # Faces
    faces_out: list[dict[str, Any]] = []
    total_face_area_in2 = 0.0
    for fid, face in matched_defn.faces.items():
        area_in2, normal, vert_count = _face_area_and_normal(face, matched_defn, mat)
        total_face_area_in2 += area_in2

        front_mat_name = _resolve_material_name(model, face.material_id)
        back_mat_name = _resolve_material_name(model, face.back_material_id)
        inherited_mat_name = _resolve_material_name(model, eff_mat_id)
        eff_front_mat = front_mat_name or inherited_mat_name or DEFAULT_MATERIAL

        for mid in (face.material_id, face.back_material_id):
            if mid is not None and mid in model.materials_by_id:
                m_obj = model.materials_by_id[mid]
                used_materials[m_obj.name] = m_obj

        face_own_tag = _entity_own_tag(face)
        face_eff_tag = _effective_tag(face_own_tag, eff_tag)
        faces_out.append(
            {
                "id": fid,
                "area_m2": round(area_in2 * INCHES2_TO_M2, 6),
                "area_mm2": round(area_in2 * INCHES2_TO_MM2, 4),
                "area_in2": round(area_in2, 6),
                "front_material": front_mat_name,
                "effective_front_material": eff_front_mat,
                "back_material": back_mat_name,
                "tag": face_own_tag or DEFAULT_TAG,
                "effective_tag": face_eff_tag,
                "normal": [round(normal[0], 6), round(normal[1], 6), round(normal[2], 6)],
                "vertex_count": vert_count,
                "hole_count": max(0, len(face.loops) - 1),
                "hidden": bool(face.hidden),
                "attribute_dictionaries": _json_safe(face.attribute_dictionaries),
            }
        )

    # Edges
    edges_out: list[dict[str, Any]] = []
    total_edge_len_in = 0.0
    for eid, edge in matched_defn.edges.items():
        info = _edge_endpoints_and_length(edge, matched_defn, mat)
        if info is None:
            continue
        p1, p2, length_in = info
        total_edge_len_in += length_in
        edge_own_tag = _entity_own_tag(edge)
        edge_eff_tag = _effective_tag(edge_own_tag, eff_tag)
        edges_out.append(
            {
                "id": eid,
                "length_m": round(length_in * INCHES_TO_M, 6),
                "length_mm": round(length_in * INCHES_TO_MM, 4),
                "length_in": round(length_in, 6),
                "start_mm": [
                    round(p1[0] * INCHES_TO_MM, 4),
                    round(p1[1] * INCHES_TO_MM, 4),
                    round(p1[2] * INCHES_TO_MM, 4),
                ],
                "end_mm": [
                    round(p2[0] * INCHES_TO_MM, 4),
                    round(p2[1] * INCHES_TO_MM, 4),
                    round(p2[2] * INCHES_TO_MM, 4),
                ],
                "tag": edge_own_tag or DEFAULT_TAG,
                "effective_tag": edge_eff_tag,
                "soft": bool(edge.soft),
                "smooth": bool(edge.smooth),
                "hidden": bool(edge.hidden),
            }
        )

    # Bounds
    bbox = _BBox()
    active_seed = {matched_defn.id} if match_type != "root" else set()
    _collect_definition_bounds(matched_defn, model, mat, bbox, active_seed)

    # Solid & volume
    is_solid = match_type != "root" and _is_manifold_solid(matched_defn)
    vol_in3: float | None = None
    if is_solid:
        vol_in3 = _compute_local_solid_volume_in3(matched_defn) * abs(_matrix_det3(mat))

    # Direct children summary
    children_out: list[dict[str, Any]] = []
    for child_inst, child_defn, child_path in _build_unique_child_paths(
        matched_defn.instances, model, parent_path
    ):
        children_out.append(
            {
                "path": child_path,
                "name": _instance_display_name(child_inst, child_defn),
                "definition_name": child_defn.name,
                "kind": _instance_kind(child_inst, child_defn),
                "tag": _effective_tag(child_inst.layer, eff_tag),
                "hidden": bool(child_inst.hidden),
            }
        )

    result: dict[str, Any] = {
        "file_path": str(resolved),
        "match_type": match_type,
        "coordinate_space": coord_space,
        "name": (
            matched_inst_rec["name"]
            if matched_inst_rec is not None
            else (matched_defn.name or "ROOT")
        ),
        "definition_name": matched_defn.name if match_type != "root" else "ROOT",
        "definition_id": matched_defn.id if match_type != "root" else None,
        "kind": (
            "root"
            if match_type == "root"
            else (
                _instance_kind(matched_inst_rec["inst"], matched_defn)
                if matched_inst_rec is not None
                else ("group" if matched_defn.is_group else "component")
            )
        ),
        "guid": (
            (matched_inst_rec["inst"].guid or matched_defn.guid)
            if matched_inst_rec is not None
            else matched_defn.guid
        ),
        "counts": {
            "faces": len(faces_out),
            "edges": len(edges_out),
            "vertices": len(matched_defn.vertices),
            "children": len(children_out),
        },
        "totals": {
            "face_area_m2": round(total_face_area_in2 * INCHES2_TO_M2, 6),
            "face_area_mm2": round(total_face_area_in2 * INCHES2_TO_MM2, 4),
            "face_area_in2": round(total_face_area_in2, 6),
            "edge_length_m": round(total_edge_len_in * INCHES_TO_M, 6),
            "edge_length_mm": round(total_edge_len_in * INCHES_TO_MM, 4),
            "edge_length_in": round(total_edge_len_in, 6),
        },
        "bounds_mm": bbox.to_mm_dict(),
        "bounds_in": bbox.to_in_dict(),
        "is_solid": is_solid,
        "volume_m3": round(vol_in3 * INCHES3_TO_M3, 6) if vol_in3 is not None else None,
        "volume_mm3": round(vol_in3 * INCHES3_TO_MM3, 4) if vol_in3 is not None else None,
        "volume_in3": round(vol_in3, 6) if vol_in3 is not None else None,
        "faces": faces_out,
        "edges": edges_out,
        "materials": [_material_record(used_materials[k]) for k in sorted(used_materials)],
        "children": children_out,
    }

    if matched_inst_rec is not None:
        inst = matched_inst_rec["inst"]
        world_mat = matched_inst_rec["world_mat"]
        local_mat = matched_inst_rec["local_mat"]
        result["instance_path"] = matched_inst_rec["path"]
        result["tag"] = eff_tag
        result["own_tag"] = inst.layer or DEFAULT_TAG
        result["material"] = _resolve_material_name(model, eff_mat_id)
        result["hidden"] = bool(inst.hidden)
        result["transform"] = {
            "position_mm": [
                round(world_mat[9] * INCHES_TO_MM, 4),
                round(world_mat[10] * INCHES_TO_MM, 4),
                round(world_mat[11] * INCHES_TO_MM, 4),
            ],
            "world_matrix_mm": _matrix_to_4x4_mm(world_mat),
            "local_matrix_mm": _matrix_to_4x4_mm(local_mat),
        }
        result["attribute_dictionaries"] = {
            "instance": _json_safe(inst.attribute_dictionaries),
            "definition": _json_safe(matched_defn.attribute_dictionaries),
        }
        if inst.properties:
            result["properties"] = _json_safe(inst.properties)
        if other_matching_paths:
            result["other_matching_paths"] = other_matching_paths
    elif match_type == "root":
        result["attribute_dictionaries"] = _json_safe(model.attribute_dictionaries)
    else:
        result["description"] = matched_defn.description
        result["attribute_dictionaries"] = _json_safe(matched_defn.attribute_dictionaries)

    return result


# ---------------------------------------------------------------------------
# Tool 4: file_quantities
# ---------------------------------------------------------------------------


def _compute_quantities_from_model(
    resolved: pathlib.Path,
    model: openskp_model.SkpModel,
    *,
    include_hidden: bool = True,
) -> dict[str, Any]:
    """Compute builder takeoff totals from an already-parsed OpenSKP model."""
    hidden_layers = {layer.name for layer in model.layers if layer.hidden}

    face_by_mat: dict[str, list[float]] = {}  # name -> [count, area_in2]
    face_by_tag: dict[str, list[float]] = {}  # tag -> [count, area_in2]
    edge_by_tag: dict[str, list[float]] = {}  # tag -> [count, length_in]
    inst_by_def: dict[str, dict[str, Any]] = {}
    solid_volumes: list[dict[str, Any]] = []

    total_faces = 0
    total_edges = 0
    total_face_area_in2 = 0.0
    total_edge_len_in = 0.0
    total_instances = 0
    total_solid_vol_in3 = 0.0
    skipped_instances = 0
    skipped_faces = 0
    skipped_edges = 0

    local_solid_cache: dict[int, float | None] = {}

    def _local_solid_vol(defn: openskp_model.Definition) -> float | None:
        if defn.id not in local_solid_cache:
            if _is_manifold_solid(defn):
                local_solid_cache[defn.id] = _compute_local_solid_volume_in3(defn)
            else:
                local_solid_cache[defn.id] = None
        return local_solid_cache[defn.id]

    def _accumulate_geometry(
        defn: openskp_model.Definition,
        mat: tuple[float, ...],
        inherited_tag: str,
        inherited_mat_id: int | None,
    ) -> None:
        nonlocal total_faces, total_edges, total_face_area_in2, total_edge_len_in
        nonlocal skipped_faces, skipped_edges

        inherited_mat_name = _resolve_material_name(model, inherited_mat_id)

        for face in defn.faces.values():
            tag = _effective_tag(_entity_own_tag(face), inherited_tag)
            if not include_hidden and (face.hidden or tag in hidden_layers):
                skipped_faces += 1
                continue
            area_in2, _, _ = _face_area_and_normal(face, defn, mat)
            total_faces += 1
            total_face_area_in2 += area_in2

            own_mat = _resolve_material_name(model, face.material_id)
            mat_name = own_mat or inherited_mat_name or DEFAULT_MATERIAL
            entry = face_by_mat.setdefault(mat_name, [0.0, 0.0])
            entry[0] += 1
            entry[1] += area_in2

            tag_entry = face_by_tag.setdefault(tag, [0.0, 0.0])
            tag_entry[0] += 1
            tag_entry[1] += area_in2

        for edge in defn.edges.values():
            tag = _effective_tag(_entity_own_tag(edge), inherited_tag)
            if not include_hidden and (edge.hidden or tag in hidden_layers):
                skipped_edges += 1
                continue
            info = _edge_endpoints_and_length(edge, defn, mat)
            if info is None:
                continue
            _, _, length_in = info
            total_edges += 1
            total_edge_len_in += length_in

            e_entry = edge_by_tag.setdefault(tag, [0.0, 0.0])
            e_entry[0] += 1
            e_entry[1] += length_in

    def _walk(
        defn: openskp_model.Definition,
        world_mat: tuple[float, ...],
        parent_path: str,
        inherited_tag: str,
        inherited_mat_id: int | None,
        active: set[int],
    ) -> None:
        nonlocal total_instances, total_solid_vol_in3, skipped_instances

        _accumulate_geometry(defn, world_mat, inherited_tag, inherited_mat_id)

        for inst, child_defn, full_path in _build_unique_child_paths(
            defn.instances, model, parent_path
        ):
            if inst.ref_idx is None or inst.ref_idx in active:
                continue
            eff_tag = _effective_tag(inst.layer, inherited_tag)
            if not include_hidden and (inst.hidden or eff_tag in hidden_layers):
                skipped_instances += 1
                continue

            child_mat = _multiply_matrices(world_mat, _normalize_matrix(inst.matrix))
            eff_mat_id = inst.material_id if inst.material_id is not None else inherited_mat_id
            kind = _instance_kind(inst, child_defn)

            total_instances += 1
            def_key = child_defn.name or f"Definition_{child_defn.id}"
            if def_key not in inst_by_def:
                inst_by_def[def_key] = {
                    "count": 0,
                    "kind": kind,
                    "definition_id": child_defn.id,
                }
            inst_by_def[def_key]["count"] += 1

            local_vol = _local_solid_vol(child_defn)
            if local_vol is not None:
                world_vol_in3 = local_vol * abs(_matrix_det3(child_mat))
                total_solid_vol_in3 += world_vol_in3
                solid_volumes.append(
                    {
                        "path": full_path,
                        "name": _instance_display_name(inst, child_defn),
                        "definition_name": child_defn.name,
                        "kind": kind,
                        "tag": eff_tag,
                        "volume_m3": round(world_vol_in3 * INCHES3_TO_M3, 6),
                        "volume_mm3": round(world_vol_in3 * INCHES3_TO_MM3, 4),
                        "volume_in3": round(world_vol_in3, 6),
                    }
                )

            active.add(inst.ref_idx)
            _walk(child_defn, child_mat, full_path, eff_tag, eff_mat_id, active)
            active.discard(inst.ref_idx)

    _walk(model.root, _IDENTITY_MAT, "", DEFAULT_TAG, None, set())

    result: dict[str, Any] = {
        "path": str(resolved),
        "include_hidden": include_hidden,
        "totals": {
            "face_count": total_faces,
            "edge_count": total_edges,
            "total_face_area_m2": round(total_face_area_in2 * INCHES2_TO_M2, 6),
            "total_face_area_mm2": round(total_face_area_in2 * INCHES2_TO_MM2, 4),
            "total_face_area_in2": round(total_face_area_in2, 6),
            "total_edge_length_m": round(total_edge_len_in * INCHES_TO_M, 6),
            "total_edge_length_mm": round(total_edge_len_in * INCHES_TO_MM, 4),
            "total_edge_length_in": round(total_edge_len_in, 6),
            "total_instances": total_instances,
            "solid_count": len(solid_volumes),
            "total_solid_volume_m3": round(total_solid_vol_in3 * INCHES3_TO_M3, 6),
            "total_solid_volume_mm3": round(total_solid_vol_in3 * INCHES3_TO_MM3, 4),
            "total_solid_volume_in3": round(total_solid_vol_in3, 6),
        },
        "face_area_by_material": {
            name: {
                "face_count": int(vals[0]),
                "area_m2": round(vals[1] * INCHES2_TO_M2, 6),
                "area_mm2": round(vals[1] * INCHES2_TO_MM2, 4),
                "area_in2": round(vals[1], 6),
            }
            for name, vals in sorted(face_by_mat.items())
        },
        "face_area_by_tag": {
            tag: {
                "face_count": int(vals[0]),
                "area_m2": round(vals[1] * INCHES2_TO_M2, 6),
                "area_mm2": round(vals[1] * INCHES2_TO_MM2, 4),
                "area_in2": round(vals[1], 6),
            }
            for tag, vals in sorted(face_by_tag.items())
        },
        "edge_length_by_tag": {
            tag: {
                "edge_count": int(vals[0]),
                "length_m": round(vals[1] * INCHES_TO_M, 6),
                "length_mm": round(vals[1] * INCHES_TO_MM, 4),
                "length_in": round(vals[1], 6),
            }
            for tag, vals in sorted(edge_by_tag.items())
        },
        "instance_counts_by_definition": dict(sorted(inst_by_def.items())),
        "solid_volumes": solid_volumes,
    }
    if not include_hidden:
        result["hidden_skipped"] = {
            "instances": skipped_instances,
            "faces": skipped_faces,
            "edges": skipped_edges,
        }
    return result


def file_quantities(
    path: str,
    include_hidden: bool = True,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """Compute builder takeoff totals across all placed geometry in a ``.skp`` file.

    When *limit* is a positive integer, ``solid_volumes`` and
    ``instance_counts_by_definition`` (and any material/tag table exceeding *limit*)
    are paged from *offset* while ``totals`` always reflects the entire model.
    Pass ``limit=0`` or ``limit=None`` for all rows.
    """
    if offset < 0:
        return {"error": f"offset must be >= 0, got {offset}"}
    if limit is not None and limit < 0:
        return {"error": f"limit must be >= 0, got {limit}"}

    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    result = _compute_quantities_from_model(resolved, model, include_hidden=include_hidden)
    effective_limit = None if (limit is None or limit == 0) else int(limit)
    if effective_limit is None and offset == 0:
        return result

    all_solids: list[dict[str, Any]] = result["solid_volumes"]
    all_defs_items = list(result["instance_counts_by_definition"].items())
    all_mat_items = list(result["face_area_by_material"].items())
    all_tag_face_items = list(result["face_area_by_tag"].items())
    all_tag_edge_items = list(result["edge_length_by_tag"].items())

    end = None if effective_limit is None else offset + effective_limit
    paged_solids = all_solids[offset:end]
    paged_defs = dict(all_defs_items[offset:end])
    paged_mats = (
        dict(all_mat_items[:effective_limit])
        if effective_limit is not None
        else dict(all_mat_items)
    )
    paged_tag_faces = (
        dict(all_tag_face_items[:effective_limit])
        if effective_limit is not None
        else dict(all_tag_face_items)
    )
    paged_tag_edges = (
        dict(all_tag_edge_items[:effective_limit])
        if effective_limit is not None
        else dict(all_tag_edge_items)
    )

    solids_more = (offset + len(paged_solids)) < len(all_solids)
    defs_more = (offset + len(paged_defs)) < len(all_defs_items)
    has_more = solids_more or defs_more
    next_offset = (offset + effective_limit) if (has_more and effective_limit is not None) else None

    page_info: dict[str, Any] = {
        "offset": offset,
        "limit": effective_limit,
        "solid_volumes_returned": len(paged_solids),
        "solid_volumes_total": len(all_solids),
        "definitions_returned": len(paged_defs),
        "definitions_total": len(all_defs_items),
        "has_more": has_more,
        "next_offset": next_offset,
    }
    if has_more:
        page_info["hint"] = (
            f"Showing up to {effective_limit} rows from offset={offset} "
            f"({len(paged_solids)}/{len(all_solids)} solids, "
            f"{len(paged_defs)}/{len(all_defs_items)} definitions). "
            f"Totals above cover the full model. Pass offset={next_offset}, "
            f"limit={effective_limit} for the next page, or limit=0 for all rows."
        )

    paged_result: dict[str, Any] = {
        "path": result["path"],
        "include_hidden": result["include_hidden"],
        "totals": result["totals"],
        "page": page_info,
        "face_area_by_material": paged_mats,
        "face_area_by_tag": paged_tag_faces,
        "edge_length_by_tag": paged_tag_edges,
        "instance_counts_by_definition": paged_defs,
        "solid_volumes": paged_solids,
    }
    if "hidden_skipped" in result:
        paged_result["hidden_skipped"] = result["hidden_skipped"]
    return paged_result


# ---------------------------------------------------------------------------
# Tool 5: file_export
# ---------------------------------------------------------------------------


# The unit and the axis that points up, by format. An empty unit: the caller chooses.
_EXPORT_FRAMES = {
    "glb": ("", "Y"),
    "obj": ("m", "Y"),
    "stl": ("", "Z"),
    "ply": ("", "Z"),
    "dxf": ("", "Z"),
    "ifc": ("mm", "Z"),
    "dae": ("m", "Z"),
    "kmz": ("m", "Z"),
}
# The units that can be chosen, the default first
_EXPORT_UNITS = {
    "glb": ("m", "mm"),
    "stl": ("mm", "m", "in"),
    "ply": ("m", "mm", "in"),
    "dxf": ("mm", "m", "in"),
}


def _resolve_export_destination(
    src_path: pathlib.Path,
    fmt: str,
    output_path: str = "",
    output_dir: str = "",
) -> pathlib.Path:
    """Resolve destination file path, preferring the active SAIE project folder."""
    from su_mcp_bridge.core.project import get_active_project

    project = get_active_project()
    default_dir = (
        (project.root / "exports") if project is not None else (src_path.parent / "exports")
    )

    if output_path and output_path.strip():
        candidate = pathlib.Path(output_path).expanduser()
        if not candidate.is_absolute():
            candidate = default_dir / candidate
        if candidate.exists() and candidate.is_dir():
            return (candidate / f"{src_path.stem}.{fmt}").resolve()
        return candidate.resolve()

    if output_dir and output_dir.strip():
        target_dir = pathlib.Path(output_dir).expanduser().resolve()
        return (target_dir / f"{src_path.stem}.{fmt}").resolve()

    return (default_dir / f"{src_path.stem}.{fmt}").resolve()


def file_export(
    path: str,
    format: str,
    out_path: str = "",
    output_path: str = "",
    output_dir: str = "",
    units: str = "",
    textures: bool = False,
    instanced: bool = False,
    binary_stl: bool = True,
    binary_ply: bool = False,
    latitude: float | None = None,
    longitude: float | None = None,
    heading: float = 0.0,
    allow_large: bool = False,
) -> dict[str, Any]:
    """Export a ``.skp`` file to GLB, OBJ, STL, PLY, IFC, DAE, KMZ, JSON, or DXF via OpenSKP.

    Never overwrites the input ``.skp`` file. Refuses unknown formats with the
    exact list of supported formats available in OpenSKP. ``units`` applies to GLB
    (default: metres, as glTF defines it), STL and DXF (millimetres) and PLY (metres).
    STL, PLY, DXF, IFC, DAE and KMZ have Z up, GLB and OBJ have Y up. The reply names
    both as ``units`` and ``up_axis``.

    A DXF stores each component once, as a block; so does a GLB with *instanced*. When another
    format would become very large (100 MB, estimated), nothing is written and the error names
    smaller choices, unless *allow_large* is set.
    """
    fmt = (format or "").strip().lower().lstrip(".")
    if fmt not in SUPPORTED_EXPORT_FORMATS:
        return {
            "error": (
                f"Unsupported export format {format!r}. "
                f"Supported formats: {', '.join(SUPPORTED_EXPORT_FORMATS)}"
            ),
            "supported_formats": list(SUPPORTED_EXPORT_FORMATS),
        }

    fixed, up_axis = _EXPORT_FRAMES.get(fmt, ("", ""))
    choice = _EXPORT_UNITS.get(fmt, (fixed,))
    if units and units not in choice:
        if fmt in _EXPORT_UNITS:
            expected = "expected " + ", ".join(repr(u) for u in choice)
        else:
            expected = f"this format is always in {fixed}" if fixed else "this format has no units"
        return {"error": f"Invalid units {units!r} for {fmt.upper()} export; {expected}."}
    units = units or choice[0]
    out_a = (out_path or "").strip()
    out_b = (output_path or "").strip()
    if out_a and out_b and out_a != out_b:
        return {"error": "Provide either out_path or output_path, not two different paths."}
    effective_out = out_a or out_b

    if (latitude is None) != (longitude is None):
        return {"error": "Both latitude and longitude must be provided together for KMZ placement."}

    resolved, skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or skp is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    dest = _resolve_export_destination(
        resolved, fmt, output_path=effective_out, output_dir=output_dir
    )
    if _paths_point_to_same_file(resolved, dest):
        return {
            "error": (
                f"Refusing to overwrite input file: output path must differ from path ({resolved})."
            ),
            "path": str(resolved),
            "output_path": str(dest),
        }

    if not allow_large:
        kind = fmt
        if (fmt == "stl" and binary_stl) or (fmt == "ply" and binary_ply):
            kind += " binary"
        elif fmt == "glb" and instanced:
            kind += " instanced"
        refused = large_export(_model_parts(model), "root", kind)
        if refused is not None:
            return {**refused, "path": str(resolved), "format": fmt}

    dest.parent.mkdir(parents=True, exist_ok=True)
    sidecars: list[str] = []

    try:
        if fmt == "glb":
            if instanced:
                openskp_instanced_glb.export(skp, str(dest), units=units, textures=textures)
            else:
                openskp_glb.export(skp, str(dest), units=units, textures=textures)
            meta_json = dest.parent / f"{dest.stem}_metadata.json"
            if meta_json.exists():
                sidecars.append(str(meta_json.resolve()))
            thumb_png = dest.parent / f"{dest.stem}_thumbnail.png"
            if thumb_png.exists():
                sidecars.append(str(thumb_png.resolve()))
        elif fmt == "kmz":
            location = (
                openskp_kmz.GeoLocation(
                    latitude=float(latitude),
                    longitude=float(longitude),
                    heading=float(heading),
                )
                if latitude is not None and longitude is not None
                else None
            )
            openskp_kmz.export(skp, dest, location=location)
        elif fmt == "dxf":
            dxf_blocks.export(skp.build_instanced_scene(), dest, units, upright_export.UNITS[units])
        else:
            scene = skp.build_scene()
            if fmt == "ifc":
                openskp_ifc.export(scene, dest)
            elif fmt == "dae":
                doc = openskp_dae.export(scene, dest)
                for rel in sorted(doc.textures):
                    tex_path = (dest.parent / rel).resolve()
                    if tex_path.exists():
                        sidecars.append(str(tex_path))
            elif fmt == "obj":
                openskp_obj.export(scene, dest, export_mtl=True)
                mtl_path = dest.parent / f"{dest.stem}.mtl"
                if mtl_path.exists():
                    sidecars.append(str(mtl_path.resolve()))
            elif fmt in ("stl", "ply"):
                binary = binary_stl if fmt == "stl" else binary_ply
                upright_export.export(scene, dest, fmt, units, binary=binary)
            elif fmt == "json":
                openskp_json.export(model, dest, scene=scene)
    except Exception as exc:
        return {
            "error": f"Export to {fmt.upper()} failed: {exc}",
            "path": str(resolved),
            "format": fmt,
        }

    return {
        "status": "exported",
        "source_path": str(resolved),
        "format": fmt,
        "output_path": str(dest.resolve()),
        **({"units": units, "up_axis": up_axis} if up_axis else {}),
        "size_bytes": dest.stat().st_size if dest.exists() else 0,
        "sidecar_files": sidecars,
    }


# ---------------------------------------------------------------------------
# Tool 6: file_provenance
# ---------------------------------------------------------------------------


def file_provenance(path: str) -> dict[str, Any]:
    """Return OpenSKP's provenance report for a ``.skp`` file."""
    resolved, err = _validate_skp_path(path)
    if err is not None or resolved is None:
        return err or {"error": "Invalid .skp file path."}

    try:
        report = openskp.provenance_report(str(resolved))
        return _json_safe(report.to_dict())
    except _PARSE_ERRORS as exc:
        return {
            "error": f"Failed to read provenance from .skp file (damaged, truncated, or unsupported): {exc}",
            "path": str(resolved),
        }


# ---------------------------------------------------------------------------
# Tool 7: file_compare
# ---------------------------------------------------------------------------


def _bounds_differ_mm(
    bounds_a: dict[str, list[float]] | None,
    bounds_b: dict[str, list[float]] | None,
    tolerance_mm: float,
) -> bool:
    """Return True if two ``bounds_mm`` dicts differ by more than *tolerance_mm*."""
    if bounds_a is None and bounds_b is None:
        return False
    if bounds_a is None or bounds_b is None:
        return True
    for key in ("min", "max", "size"):
        va = bounds_a.get(key)
        vb = bounds_b.get(key)
        if va is None or vb is None or len(va) != 3 or len(vb) != 3:
            if va != vb:
                return True
            continue
        if any(abs(float(va[i]) - float(vb[i])) > tolerance_mm for i in range(3)):
            return True
    return False


def _definition_content_signature(
    defn: openskp_model.Definition,
    model: openskp_model.SkpModel,
) -> dict[str, Any]:
    """Build an ID-free content signature for a definition (local space)."""
    kind = "group" if defn.is_group else ("image" if defn.is_image else "component")

    local_face_area_in2 = 0.0
    for face in defn.faces.values():
        area_in2, _, _ = _face_area_and_normal(face, defn, _IDENTITY_MAT)
        local_face_area_in2 += area_in2

    local_edge_len_in = 0.0
    for edge in defn.edges.values():
        info = _edge_endpoints_and_length(edge, defn, _IDENTITY_MAT)
        if info is not None:
            local_edge_len_in += info[2]

    child_defs: dict[str, int] = {}
    for inst in defn.instances:
        if inst.ref_idx is None or inst.ref_idx not in model.definitions:
            continue
        c_name = model.definitions[inst.ref_idx].name or "<unnamed>"
        child_defs[c_name] = child_defs.get(c_name, 0) + 1

    bbox = _BBox()
    _collect_definition_bounds(defn, model, _IDENTITY_MAT, bbox, {defn.id})

    return {
        "kind": kind,
        "face_count": len(defn.faces),
        "edge_count": len(defn.edges),
        "child_count": len(defn.instances),
        "child_definitions": dict(sorted(child_defs.items())),
        "local_face_area_m2": round(local_face_area_in2 * INCHES2_TO_M2, 6),
        "local_edge_length_m": round(local_edge_len_in * INCHES_TO_M, 6),
        "is_solid": _is_manifold_solid(defn),
        "local_bounds_mm": bbox.to_mm_dict(),
    }


def _index_definitions_by_content(
    model: openskp_model.SkpModel,
) -> tuple[dict[str, dict[str, Any]], dict[int, str]]:
    """Index model definitions strictly by name and content (never internal ID)."""
    grouped: dict[str, list[tuple[openskp_model.Definition, dict[str, Any]]]] = {}
    for defn in model.definitions.values():
        base = defn.name or "<unnamed>"
        sig = _definition_content_signature(defn, model)
        grouped.setdefault(base, []).append((defn, sig))

    by_key: dict[str, dict[str, Any]] = {}
    id_to_key: dict[int, str] = {}
    for base in sorted(grouped):
        items = grouped[base]
        if len(items) == 1:
            defn, sig = items[0]
            by_key[base] = sig
            id_to_key[defn.id] = base
        else:
            items.sort(
                key=lambda pair: (
                    pair[1]["kind"],
                    pair[1]["face_count"],
                    pair[1]["edge_count"],
                    pair[1]["child_count"],
                    pair[1]["local_face_area_m2"],
                    pair[1]["local_edge_length_m"],
                    pair[1]["is_solid"],
                    str(pair[1]["local_bounds_mm"]),
                )
            )
            for idx, (defn, sig) in enumerate(items, start=1):
                key = f"{base}#{idx}"
                by_key[key] = sig
                id_to_key[defn.id] = key
    return by_key, id_to_key


def _placed_instance_counts_by_key(
    model: openskp_model.SkpModel,
    id_to_key: dict[int, str],
) -> dict[str, dict[str, Any]]:
    """Count placed instances recursively keyed by content-matched definition name."""
    counts: dict[str, dict[str, Any]] = {}

    def _walk(defn: openskp_model.Definition, active: set[int]) -> None:
        for inst in defn.instances:
            if inst.ref_idx is None or inst.ref_idx not in model.definitions:
                continue
            if inst.ref_idx in active:
                continue
            child = model.definitions[inst.ref_idx]
            key = id_to_key.get(child.id, child.name or "<unnamed>")
            kind = _instance_kind(inst, child)
            if key not in counts:
                counts[key] = {"count": 0, "kind": kind}
            counts[key]["count"] += 1
            active.add(inst.ref_idx)
            _walk(child, active)
            active.discard(inst.ref_idx)

    _walk(model.root, set())
    return dict(sorted(counts.items()))


def _material_compare_record(mat: openskp_model.Material) -> dict[str, Any]:
    texture = mat.texture
    color = getattr(mat, "color", (200, 200, 200, 255))
    rgb = [int(color[0]), int(color[1]), int(color[2])]
    opacity = round(float(getattr(mat, "transparency", 1.0)), 4)
    return {
        "rgb": rgb,
        "opacity": opacity,
        "has_texture": texture is not None,
        "texture_filename": texture.filename if texture is not None else None,
        "texture_size_mm": (
            [round(v * INCHES_TO_MM, 2) for v in (texture.width, texture.height)]
            if texture is not None
            else None
        ),
        "texture_image": (
            hashlib.sha256(texture.data).hexdigest()[:12] if texture and texture.data else None
        ),
        "attributes": _json_safe(mat.attribute_dictionaries),
    }


def _index_materials_by_name(model: openskp_model.SkpModel) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for mat in model.materials:
        base = mat.name or "<unnamed>"
        grouped.setdefault(base, []).append(_material_compare_record(mat))

    indexed: dict[str, dict[str, Any]] = {}
    for base in sorted(grouped):
        recs = grouped[base]
        if len(recs) == 1:
            indexed[base] = recs[0]
        else:
            recs.sort(
                key=lambda r: (
                    r["rgb"],
                    r["opacity"],
                    r["has_texture"],
                    r["texture_filename"] or "",
                )
            )
            for idx, rec in enumerate(recs, start=1):
                indexed[f"{base}#{idx}"] = rec
    return indexed


def _tag_compare_record(layer: openskp_model.Layer) -> dict[str, Any]:
    r = 120 if layer.color_r is None else int(layer.color_r)
    g = 120 if layer.color_g is None else int(layer.color_g)
    b = 120 if layer.color_b is None else int(layer.color_b)
    return {
        "rgb": [r, g, b],
        "hidden": bool(layer.hidden),
    }


def _index_tags_by_name(model: openskp_model.SkpModel) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for layer in model.layers:
        indexed[layer.name] = _tag_compare_record(layer)
    return dict(sorted(indexed.items()))


def _compare_area_tables(
    table_a: dict[str, dict[str, Any]],
    table_b: dict[str, dict[str, Any]],
    area_tolerance_m2: float,
) -> dict[str, Any]:
    """Compare two face-area breakdown dicts (by material or by tag)."""
    keys_a = set(table_a)
    keys_b = set(table_b)

    added: dict[str, dict[str, Any]] = {}
    for k in sorted(keys_b - keys_a):
        added[k] = {
            "face_count": table_b[k]["face_count"],
            "area_m2": table_b[k]["area_m2"],
        }

    removed: dict[str, dict[str, Any]] = {}
    for k in sorted(keys_a - keys_b):
        removed[k] = {
            "face_count": table_a[k]["face_count"],
            "area_m2": table_a[k]["area_m2"],
        }

    changed: dict[str, dict[str, Any]] = {}
    unchanged_count = 0
    for k in sorted(keys_a & keys_b):
        ra = table_a[k]
        rb = table_b[k]
        delta_area = rb["area_m2"] - ra["area_m2"]
        delta_faces = rb["face_count"] - ra["face_count"]
        if abs(delta_area) > area_tolerance_m2 or delta_faces != 0:
            changed[k] = {
                "before_m2": ra["area_m2"],
                "after_m2": rb["area_m2"],
                "delta_m2": round(delta_area, 6),
                "before_faces": ra["face_count"],
                "after_faces": rb["face_count"],
                "delta_faces": delta_faces,
            }
        else:
            unchanged_count += 1

    total_before = round(sum(v["area_m2"] for v in table_a.values()), 6)
    total_after = round(sum(v["area_m2"] for v in table_b.values()), 6)
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged_count": unchanged_count,
        "total_before_m2": total_before,
        "total_after_m2": total_after,
        "total_delta_m2": round(total_after - total_before, 6),
    }


def file_compare(
    path_a: str,
    path_b: str,
    tolerance_mm: float = 0.01,
    area_tolerance_m2: float = 1e-5,
    max_results: int = 100,
) -> dict[str, Any]:
    """Compare two ``.skp`` files by names and content (never internal IDs).

    Matches every placed part (name, place, tag, material, hidden, attributes),
    see :mod:`part_compare`. Diffs definitions (added/removed/changed, down to
    single faces, edges, texts, dimensions and guides), placed instance counts per
    definition, materials (added/removed/changed color, opacity, texture),
    tags (added/removed/changed visibility or color), scenes, total face area per
    material and per tag, and world bounding boxes. ``not_compared`` names the rest.
    """
    # part_compare is built on this module
    from su_mcp_bridge.core.part_compare import NOT_COMPARED, compare_parts, compare_scenes

    if max_results < 0:
        return {"error": f"max_results must be >= 0, got {max_results}"}
    if tolerance_mm < 0:
        return {"error": f"tolerance_mm must be >= 0, got {tolerance_mm}"}
    if area_tolerance_m2 < 0:
        return {"error": f"area_tolerance_m2 must be >= 0, got {area_tolerance_m2}"}

    resolved_a, _skp_a, model_a, err_a = _open_and_parse(path_a)
    if err_a is not None or resolved_a is None or model_a is None:
        out = dict(err_a or {"error": "Unable to parse path_a."})
        out["which"] = "path_a"
        return out

    resolved_b, _skp_b, model_b, err_b = _open_and_parse(path_b)
    if err_b is not None or resolved_b is None or model_b is None:
        out = dict(err_b or {"error": "Unable to parse path_b."})
        out["which"] = "path_b"
        return out

    info_a = _compute_info_from_model(resolved_a, model_a, include_provenance=False)
    info_b = _compute_info_from_model(resolved_b, model_b, include_provenance=False)
    qty_a = _compute_quantities_from_model(resolved_a, model_a, include_hidden=True)
    qty_b = _compute_quantities_from_model(resolved_b, model_b, include_hidden=True)

    # 1. Definitions matched by name & content
    defs_a, id_map_a = _index_definitions_by_content(model_a)
    defs_b, id_map_b = _index_definitions_by_content(model_b)
    inst_a = _placed_instance_counts_by_key(model_a, id_map_a)
    inst_b = _placed_instance_counts_by_key(model_b, id_map_b)

    def placed(key: str) -> int:
        return max(inst.get(key, {"count": 0})["count"] for inst in (inst_a, inst_b))

    found = compare_parts(model_a, id_map_a, model_b, id_map_b, placed, tolerance_mm, max_results)
    parts, contents = found["parts"], found["contents"]
    scenes = compare_scenes(model_a, model_b, tolerance_mm)
    def_keys_a = set(defs_a)
    def_keys_b = set(defs_b)

    defs_added = sorted(def_keys_b - def_keys_a)
    defs_removed = sorted(def_keys_a - def_keys_b)
    defs_changed: list[dict[str, Any]] = []
    defs_unchanged = 0
    edge_tol_m = tolerance_mm / 1000.0
    for name in sorted(def_keys_a & def_keys_b):
        sa = defs_a[name]
        sb = defs_b[name]
        changed_fields: list[str] = []
        for field in (
            "kind",
            "face_count",
            "edge_count",
            "child_count",
            "child_definitions",
            "is_solid",
        ):
            if sa[field] != sb[field]:
                changed_fields.append(field)
        if abs(sa["local_face_area_m2"] - sb["local_face_area_m2"]) > area_tolerance_m2:
            changed_fields.append("local_face_area_m2")
        if abs(sa["local_edge_length_m"] - sb["local_edge_length_m"]) > edge_tol_m:
            changed_fields.append("local_edge_length_m")
        if _bounds_differ_mm(sa["local_bounds_mm"], sb["local_bounds_mm"], tolerance_mm):
            changed_fields.append("local_bounds_mm")
        changed_fields += contents.get(name, {})

        if changed_fields:
            entry_def: dict[str, Any] = {
                "name": name,
                "changed_fields": changed_fields,
                "before": sa,
                "after": sb,
            }
            pieces = {kind: count for kind, count in contents.get(name, {}).items() if count}
            if pieces:
                entry_def["pieces"] = pieces
            defs_changed.append(entry_def)
        else:
            defs_unchanged += 1

    # 2. Placed instance counts per definition
    inst_keys_a = set(inst_a)
    inst_keys_b = set(inst_b)

    inst_added = {k: inst_b[k] for k in sorted(inst_keys_b - inst_keys_a)}
    inst_removed = {k: inst_a[k] for k in sorted(inst_keys_a - inst_keys_b)}
    inst_changed: dict[str, dict[str, Any]] = {}
    inst_unchanged = 0
    for k in sorted(inst_keys_a & inst_keys_b):
        ca = inst_a[k]["count"]
        cb = inst_b[k]["count"]
        ka = inst_a[k]["kind"]
        kb = inst_b[k]["kind"]
        if ca != cb or ka != kb:
            entry: dict[str, Any] = {
                "before": ca,
                "after": cb,
                "delta": cb - ca,
                "kind": kb,
            }
            if ka != kb:
                entry["before_kind"] = ka
            inst_changed[k] = entry
        else:
            inst_unchanged += 1

    total_inst_before = sum(v["count"] for v in inst_a.values())
    total_inst_after = sum(v["count"] for v in inst_b.values())

    # 3. Materials matched by name
    mats_a = _index_materials_by_name(model_a)
    mats_b = _index_materials_by_name(model_b)
    mat_keys_a = set(mats_a)
    mat_keys_b = set(mats_b)

    mats_added = sorted(mat_keys_b - mat_keys_a)
    mats_removed = sorted(mat_keys_a - mat_keys_b)
    mats_changed: list[dict[str, Any]] = []
    mats_unchanged = 0
    for name in sorted(mat_keys_a & mat_keys_b):
        ma = mats_a[name]
        mb = mats_b[name]
        c_fields: list[str] = []
        if ma["rgb"] != mb["rgb"]:
            c_fields.append("rgb")
        if abs(ma["opacity"] - mb["opacity"]) > 1e-3:
            c_fields.append("opacity")
        if ma["has_texture"] != mb["has_texture"]:
            c_fields.append("has_texture")
        if ma["texture_filename"] != mb["texture_filename"]:
            c_fields.append("texture_filename")
        for field in ("texture_size_mm", "texture_image", "attributes"):
            if ma[field] != mb[field]:
                c_fields.append(field)
        if c_fields:
            mats_changed.append(
                {
                    "name": name,
                    "changed_fields": c_fields,
                    "before": ma,
                    "after": mb,
                }
            )
        else:
            mats_unchanged += 1

    # 4. Tags (layers) matched by name
    tags_a = _index_tags_by_name(model_a)
    tags_b = _index_tags_by_name(model_b)
    tag_keys_a = set(tags_a)
    tag_keys_b = set(tags_b)

    tags_added = sorted(tag_keys_b - tag_keys_a)
    tags_removed = sorted(tag_keys_a - tag_keys_b)
    tags_changed: list[dict[str, Any]] = []
    tags_unchanged = 0
    for name in sorted(tag_keys_a & tag_keys_b):
        ta = tags_a[name]
        tb = tags_b[name]
        t_fields: list[str] = []
        if ta["rgb"] != tb["rgb"]:
            t_fields.append("rgb")
        if ta["hidden"] != tb["hidden"]:
            t_fields.append("hidden")
        if t_fields:
            tags_changed.append(
                {
                    "name": name,
                    "changed_fields": t_fields,
                    "before": ta,
                    "after": tb,
                }
            )
        else:
            tags_unchanged += 1

    # 5. Face area per material & per tag
    mat_area_diff = _compare_area_tables(
        qty_a["face_area_by_material"],
        qty_b["face_area_by_material"],
        area_tolerance_m2,
    )
    tag_area_diff = _compare_area_tables(
        qty_a["face_area_by_tag"],
        qty_b["face_area_by_tag"],
        area_tolerance_m2,
    )

    # 6. Bounds comparison
    bounds_a = info_a["bounds_mm"]
    bounds_b = info_b["bounds_mm"]
    bounds_changed = _bounds_differ_mm(bounds_a, bounds_b, tolerance_mm)
    bounds_diff: dict[str, Any] = {
        "changed": bounds_changed,
        "before": bounds_a,
        "after": bounds_b,
    }
    if bounds_a is not None and bounds_b is not None:
        bounds_diff["delta_min_mm"] = [
            round(bounds_b["min"][i] - bounds_a["min"][i], 4) for i in range(3)
        ]
        bounds_diff["delta_max_mm"] = [
            round(bounds_b["max"][i] - bounds_a["max"][i], 4) for i in range(3)
        ]
        bounds_diff["delta_size_mm"] = [
            round(bounds_b["size"][i] - bounds_a["size"][i], 4) for i in range(3)
        ]

    # 7. High-level counts comparison
    counts_diff: dict[str, dict[str, int]] = {}
    for key in ("definitions", "instances", "faces", "edges", "materials", "tags", "scenes"):
        va = int(info_a["counts"][key])
        vb = int(info_b["counts"][key])
        counts_diff[key] = {"before": va, "after": vb, "delta": vb - va}
    sa_solids = int(qty_a["totals"]["solid_count"])
    sb_solids = int(qty_b["totals"]["solid_count"])
    counts_diff["solids"] = {
        "before": sa_solids,
        "after": sb_solids,
        "delta": sb_solids - sa_solids,
    }

    # Loose geometry, texts and guides that are in no group or component
    top_level = contents.get(None, {})
    model_changes = found["model_changes"]
    scene_changes = len(scenes["added"]) + len(scenes["removed"]) + len(scenes["changed"])

    identical = (
        not (parts["added_count"] or parts["removed_count"] or parts["changed_count"])
        and not top_level
        and not model_changes
        and not scene_changes
        and not scenes["order_changed"]
        and not defs_added
        and not defs_removed
        and not defs_changed
        and not inst_added
        and not inst_removed
        and not inst_changed
        and not mats_added
        and not mats_removed
        and not mats_changed
        and not tags_added
        and not tags_removed
        and not tags_changed
        and not mat_area_diff["added"]
        and not mat_area_diff["removed"]
        and not mat_area_diff["changed"]
        and not tag_area_diff["added"]
        and not tag_area_diff["removed"]
        and not tag_area_diff["changed"]
        and not bounds_changed
    )

    return {
        "path_a": str(resolved_a),
        "path_b": str(resolved_b),
        "identical": identical,
        "tolerances": {
            "length_mm": tolerance_mm,
            "area_m2": area_tolerance_m2,
        },
        "summary": {
            "identical": identical,
            "parts_added": parts["added_count"],
            "parts_removed": parts["removed_count"],
            "parts_changed": parts["changed_count"],
            "definitions_added": len(defs_added),
            "definitions_removed": len(defs_removed),
            "definitions_changed": len(defs_changed),
            "instance_count_changes": len(inst_added) + len(inst_removed) + len(inst_changed),
            "materials_added": len(mats_added),
            "materials_removed": len(mats_removed),
            "materials_changed": len(mats_changed),
            "tags_added": len(tags_added),
            "tags_removed": len(tags_removed),
            "tags_changed": len(tags_changed),
            "face_area_by_material_changes": (
                len(mat_area_diff["added"])
                + len(mat_area_diff["removed"])
                + len(mat_area_diff["changed"])
            ),
            "face_area_by_tag_changes": (
                len(tag_area_diff["added"])
                + len(tag_area_diff["removed"])
                + len(tag_area_diff["changed"])
            ),
            "bounds_changed": bounds_changed,
            "scene_changes": scene_changes,
            "model_changes": model_changes,
        },
        "not_compared": NOT_COMPARED,
        # Only how lengths are shown, so another unit is not another model
        "units_shown": {"before": model_a.units, "after": model_b.units},
        "counts": counts_diff,
        "parts": parts,
        "outside_groups": top_level,
        "scenes": scenes,
        "definitions": {
            "added": defs_added,
            "removed": defs_removed,
            "changed": defs_changed,
            "unchanged_count": defs_unchanged,
        },
        "instance_counts_by_definition": {
            "added": inst_added,
            "removed": inst_removed,
            "changed": inst_changed,
            "unchanged_count": inst_unchanged,
            "total_before": total_inst_before,
            "total_after": total_inst_after,
            "total_delta": total_inst_after - total_inst_before,
        },
        "materials": {
            "added": mats_added,
            "removed": mats_removed,
            "changed": mats_changed,
            "unchanged_count": mats_unchanged,
        },
        "tags": {
            "added": tags_added,
            "removed": tags_removed,
            "changed": tags_changed,
            "unchanged_count": tags_unchanged,
        },
        "face_area_by_material": mat_area_diff,
        "face_area_by_tag": tag_area_diff,
        "bounds_mm": bounds_diff,
    }


# ---------------------------------------------------------------------------
# Tool 8: file_scrub
# ---------------------------------------------------------------------------


def _paths_point_to_same_file(src: pathlib.Path, dst: pathlib.Path) -> bool:
    """Return True if *src* and *dst* refer to the same file on disk."""
    if os.path.normcase(str(src)) == os.path.normcase(str(dst)):
        return True
    if dst.exists():
        try:
            return os.path.samefile(src, dst)
        except OSError:
            return False
    return False


def file_scrub(
    path: str,
    out_path: str = "",
    dry_run: bool = False,
    remove: Sequence[str] | str | None = None,
    keep: Sequence[str] | str | None = None,
) -> dict[str, Any]:
    """Scrub provenance metadata from a ``.skp`` file via ``openskp.scrub()``.

    Never overwrites the input file: ``out_path`` must point to a different
    path than ``path`` (checked even when ``dry_run=True``).
    """
    resolved, err = _validate_skp_path(path)
    if err is not None or resolved is None:
        return err or {"error": "Invalid .skp file path."}

    out_str = (out_path or "").strip()
    if not out_str:
        if dry_run:
            dst = resolved.with_name(f"{resolved.stem}_scrubbed.skp")
        else:
            return {
                "error": (
                    "out_path is required when dry_run is False "
                    "(file_scrub never overwrites the input file)."
                ),
                "path": str(resolved),
            }
    else:
        try:
            dst = pathlib.Path(out_str).expanduser().resolve()
        except OSError as exc:
            return {"error": f"Invalid out_path {out_path!r}: {exc}", "path": str(resolved)}
        if dst.exists() and dst.is_dir():
            dst = (dst / f"{resolved.stem}_scrubbed.skp").resolve()

    if _paths_point_to_same_file(resolved, dst):
        return {
            "error": (
                f"Refusing to overwrite input file: out_path must differ from path ({resolved})."
            ),
            "path": str(resolved),
            "out_path": str(dst),
        }

    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)

    try:
        scrub_result = openskp.scrub(
            resolved,
            dst,
            remove=remove,
            keep=keep,
            dry_run=bool(dry_run),
        )
    except ValueError as exc:
        return {
            "error": str(exc),
            "path": str(resolved),
            "valid_categories": list(openskp.ALL_SCRUB_CATEGORIES) + ["all"],
        }
    except _PARSE_ERRORS as exc:
        return {
            "error": (f"Failed to scrub .skp file (damaged, truncated, or unsupported): {exc}"),
            "path": str(resolved),
        }

    payload = _json_safe(scrub_result.to_dict())
    payload["status"] = "dry_run" if dry_run else "scrubbed"
    payload["source_path"] = str(resolved)
    payload["output_path"] = None if dry_run else str(dst)
    payload["output_written"] = False if dry_run else dst.exists()
    if not dry_run and dst.exists():
        payload["output_size_bytes"] = dst.stat().st_size
    return payload


# ---------------------------------------------------------------------------
# Offline comparison engine for verify_saved
# ---------------------------------------------------------------------------

_VERIFY_EXPECTED_KEYS = frozenset(
    {
        "definitions",
        "instance_counts_by_definition",
        "counts_per_definition",
        "strict_definitions",
        "materials",
        "strict_materials",
        "tags",
        "layers",
        "strict_tags",
        "bounds_mm",
        "counts",
        "face_area_by_material_m2",
        "face_area_by_tag_m2",
        "solid_count",
        "total_solid_volume_m3",
        "tolerance_mm",
        "area_tolerance_m2",
        "volume_tolerance_m3",
    }
)


def _as_vec3(value: Any, label: str) -> tuple[list[float] | None, str | None]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None, f"{label} must be a 3-number list [x, y, z], got {value!r}"
    try:
        return [float(value[0]), float(value[1]), float(value[2])], None
    except (TypeError, ValueError):
        return None, f"{label} must contain numeric values, got {value!r}"


def compare_saved_file(
    path: str,
    expected: dict[str, Any],
    tolerance_mm: float = 1.0,
    area_tolerance_m2: float = 1e-4,
) -> dict[str, Any]:
    """Compare a saved ``.skp`` file on disk against expected model properties.

    Used by the live-mode ``verify_saved`` MCP tool after saving a temporary
    copy through the SketchUp bridge, and callable directly on any ``.skp``
    file in offline tests.

    Supported keys inside *expected*:
      - ``definitions`` (or ``instance_counts_by_definition`` /
        ``counts_per_definition``): ``{def_name: expected_placed_count}`` or
        ``[def_name, ...]`` (existence check). Set ``strict_definitions=True``
        to also flag unexpected extra placed definitions.
      - ``materials``: ``[mat_name, ...]`` (existence check) or
        ``{mat_name: [r, g, b] | {"rgb": [...], "opacity": ...}}``. Set
        ``strict_materials=True`` to also flag unexpected extra materials.
      - ``tags`` (or ``layers``): ``[tag_name, ...]`` (existence check) or
        ``{tag_name: bool_hidden | {"hidden": bool, "rgb": [...]}}``. Set
        ``strict_tags=True`` to flag unexpected extra tags (excluding ``Layer0``
        unless explicitly checked).
      - ``bounds_mm``: ``{"min": [x,y,z], "max": [x,y,z], "size": [x,y,z]}``
        (any subset), verified within ``tolerance_mm``.
      - ``counts``: ``{count_key: int}`` checked against ``file_info.counts``
        (plus ``"solids"``).
      - ``face_area_by_material_m2`` / ``face_area_by_tag_m2``:
        ``{name: expected_area_m2}`` checked within ``area_tolerance_m2``.
      - ``solid_count``: ``int`` and ``total_solid_volume_m3``: ``float``.
      - ``tolerance_mm`` / ``area_tolerance_m2`` / ``volume_tolerance_m3``:
        optional per-call tolerance overrides.
    """
    if not isinstance(expected, dict):
        return {"error": f"expected must be a JSON object/dict, got {type(expected).__name__}."}

    tol_mm = float(expected.get("tolerance_mm", tolerance_mm))
    area_tol = float(expected.get("area_tolerance_m2", area_tolerance_m2))
    vol_tol = float(expected.get("volume_tolerance_m3", 1e-4))
    if tol_mm < 0 or area_tol < 0 or vol_tol < 0:
        return {
            "error": "Tolerances (tolerance_mm, area_tolerance_m2, volume_tolerance_m3) must be >= 0."
        }

    warnings = [
        f"Unrecognized expected key ignored: {k!r}"
        for k in sorted(expected)
        if k not in _VERIFY_EXPECTED_KEYS
    ]

    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    info = _compute_info_from_model(resolved, model, include_provenance=False)
    qty = _compute_quantities_from_model(resolved, model, include_hidden=True)
    _defs_sig, id_map = _index_definitions_by_content(model)
    actual_inst_counts = {
        k: v["count"] for k, v in _placed_instance_counts_by_key(model, id_map).items()
    }
    actual_def_names = set(_defs_sig)
    actual_materials = _index_materials_by_name(model)
    actual_tags = _index_tags_by_name(model)

    checks: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    def _record(
        category: str,
        target: str,
        passed: bool,
        exp_val: Any,
        act_val: Any,
        detail: str = "",
    ) -> None:
        item: dict[str, Any] = {
            "category": category,
            "target": target,
            "passed": passed,
            "expected": exp_val,
            "actual": act_val,
        }
        if detail:
            item["detail"] = detail
        checks.append(item)
        if not passed:
            mismatches.append(item)

    # 1. Definitions / instance counts per definition
    exp_defs = None
    for alias in ("definitions", "instance_counts_by_definition", "counts_per_definition"):
        if alias in expected:
            exp_defs = expected[alias]
            break

    if exp_defs is not None:
        if isinstance(exp_defs, dict):
            for def_name, exp_count in exp_defs.items():
                try:
                    want = int(exp_count)
                except (TypeError, ValueError):
                    return {
                        "error": f"Expected count for definition {def_name!r} must be an integer, got {exp_count!r}."
                    }
                got = actual_inst_counts.get(def_name, 0)
                _record(
                    "definitions",
                    def_name,
                    got == want,
                    want,
                    got,
                    "" if got == want else f"expected {want} placed instance(s), found {got}",
                )
            if expected.get("strict_definitions"):
                extras = sorted(set(actual_inst_counts) - set(exp_defs))
                for extra in extras:
                    _record(
                        "definitions",
                        extra,
                        False,
                        0,
                        actual_inst_counts[extra],
                        f"unexpected placed definition {extra!r} ({actual_inst_counts[extra]} instance(s))",
                    )
        elif isinstance(exp_defs, list):
            for def_name in exp_defs:
                present = def_name in actual_def_names or def_name in actual_inst_counts
                _record(
                    "definitions",
                    str(def_name),
                    present,
                    "present",
                    "present" if present else "missing",
                    "" if present else f"definition {def_name!r} not found in saved model",
                )
            if expected.get("strict_definitions"):
                extras = sorted(set(actual_inst_counts) - set(exp_defs))
                for extra in extras:
                    _record(
                        "definitions",
                        extra,
                        False,
                        "absent",
                        actual_inst_counts[extra],
                        f"unexpected placed definition {extra!r}",
                    )
        else:
            return {
                "error": "expected['definitions'] must be a dict {name: count} or list of names."
            }

    # 2. Materials
    if "materials" in expected:
        exp_mats = expected["materials"]
        if isinstance(exp_mats, list):
            for mat_name in exp_mats:
                present = mat_name in actual_materials
                _record(
                    "materials",
                    str(mat_name),
                    present,
                    "present",
                    "present" if present else "missing",
                    "" if present else f"material {mat_name!r} not found in saved model",
                )
            exp_mat_names = set(exp_mats)
        elif isinstance(exp_mats, dict):
            for mat_name, spec in exp_mats.items():
                if mat_name not in actual_materials:
                    _record(
                        "materials",
                        mat_name,
                        False,
                        spec,
                        None,
                        f"material {mat_name!r} not found in saved model",
                    )
                    continue
                act_mat = actual_materials[mat_name]
                if spec is None:
                    _record("materials", mat_name, True, "present", act_mat)
                elif isinstance(spec, (list, tuple)) and len(spec) == 3:
                    want_rgb = [int(spec[0]), int(spec[1]), int(spec[2])]
                    ok = act_mat["rgb"] == want_rgb
                    _record(
                        "materials",
                        mat_name,
                        ok,
                        {"rgb": want_rgb},
                        {"rgb": act_mat["rgb"]},
                        "" if ok else f"RGB mismatch: expected {want_rgb}, got {act_mat['rgb']}",
                    )
                elif isinstance(spec, dict):
                    ok = True
                    details: list[str] = []
                    if "rgb" in spec:
                        want_rgb = [int(c) for c in spec["rgb"]]
                        if act_mat["rgb"] != want_rgb:
                            ok = False
                            details.append(f"rgb expected {want_rgb}, got {act_mat['rgb']}")
                    if "opacity" in spec:
                        want_op = float(spec["opacity"])
                        if abs(act_mat["opacity"] - want_op) > 0.01:
                            ok = False
                            details.append(f"opacity expected {want_op}, got {act_mat['opacity']}")
                    _record("materials", mat_name, ok, spec, act_mat, "; ".join(details))
                else:
                    return {
                        "error": f"Invalid material spec for {mat_name!r}: expected [r, g, b], dict, or null."
                    }
            exp_mat_names = set(exp_mats)
        else:
            return {"error": "expected['materials'] must be a list of names or a dict."}

        if expected.get("strict_materials"):
            for extra in sorted(set(actual_materials) - exp_mat_names):
                _record(
                    "materials",
                    extra,
                    False,
                    "absent",
                    actual_materials[extra],
                    f"unexpected extra material {extra!r}",
                )

    # 3. Tags / layers
    exp_tags = expected["tags"] if "tags" in expected else expected.get("layers")
    if exp_tags is not None:
        if isinstance(exp_tags, list):
            for tag_name in exp_tags:
                present = tag_name in actual_tags
                _record(
                    "tags",
                    str(tag_name),
                    present,
                    "present",
                    "present" if present else "missing",
                    "" if present else f"tag {tag_name!r} not found in saved model",
                )
            exp_tag_names = set(exp_tags)
        elif isinstance(exp_tags, dict):
            for tag_name, spec in exp_tags.items():
                if tag_name not in actual_tags:
                    _record(
                        "tags",
                        tag_name,
                        False,
                        spec,
                        None,
                        f"tag {tag_name!r} not found in saved model",
                    )
                    continue
                act_tag = actual_tags[tag_name]
                if isinstance(spec, bool):
                    ok = act_tag["hidden"] == spec
                    _record(
                        "tags",
                        tag_name,
                        ok,
                        {"hidden": spec},
                        {"hidden": act_tag["hidden"]},
                        "" if ok else f"hidden expected {spec}, got {act_tag['hidden']}",
                    )
                elif isinstance(spec, dict):
                    ok = True
                    details = []
                    if "hidden" in spec and act_tag["hidden"] != bool(spec["hidden"]):
                        ok = False
                        details.append(
                            f"hidden expected {bool(spec['hidden'])}, got {act_tag['hidden']}"
                        )
                    if "rgb" in spec:
                        want_rgb = [int(c) for c in spec["rgb"]]
                        if act_tag["rgb"] != want_rgb:
                            ok = False
                            details.append(f"rgb expected {want_rgb}, got {act_tag['rgb']}")
                    _record("tags", tag_name, ok, spec, act_tag, "; ".join(details))
                elif spec is None:
                    _record("tags", tag_name, True, "present", act_tag)
                else:
                    return {
                        "error": f"Invalid tag spec for {tag_name!r}: expected bool, dict, or null."
                    }
            exp_tag_names = set(exp_tags)
        else:
            return {"error": "expected['tags'] must be a list of names or a dict."}

        if expected.get("strict_tags"):
            allowed = set(exp_tag_names) | {DEFAULT_TAG}
            for extra in sorted(set(actual_tags) - allowed):
                _record(
                    "tags",
                    extra,
                    False,
                    "absent",
                    actual_tags[extra],
                    f"unexpected extra tag {extra!r}",
                )

    # 4. World bounds (mm) within tolerance_mm
    if "bounds_mm" in expected:
        exp_bounds = expected["bounds_mm"]
        if not isinstance(exp_bounds, dict):
            return {
                "error": "expected['bounds_mm'] must be a dict with any of 'min', 'max', 'size'."
            }
        actual_bounds = info["bounds_mm"]
        for field in ("min", "max", "size"):
            if field not in exp_bounds:
                continue
            want_vec, vec_err = _as_vec3(exp_bounds[field], f"bounds_mm.{field}")
            if vec_err is not None or want_vec is None:
                return {"error": vec_err}
            if actual_bounds is None:
                _record(
                    "bounds_mm",
                    field,
                    False,
                    want_vec,
                    None,
                    "saved model has no geometry (bounds_mm is null)",
                )
                continue
            got_vec = actual_bounds[field]
            raw_deltas = [got_vec[i] - want_vec[i] for i in range(3)]
            deltas = [round(d, 4) for d in raw_deltas]
            max_err = max(abs(d) for d in raw_deltas)
            ok = max_err <= tol_mm
            _record(
                "bounds_mm",
                field,
                ok,
                want_vec,
                got_vec,
                (
                    ""
                    if ok
                    else f"max axis error {round(max_err, 4)} mm exceeds tolerance {tol_mm} mm (delta={deltas})"
                ),
            )

    # 5. Summary counts
    if "counts" in expected:
        exp_counts = expected["counts"]
        if not isinstance(exp_counts, dict):
            return {"error": "expected['counts'] must be a dict {count_key: int}."}
        actual_counts_map = dict(info["counts"])
        actual_counts_map["solids"] = int(qty["totals"]["solid_count"])
        for count_key, want_val in exp_counts.items():
            if count_key not in actual_counts_map:
                warnings.append(f"Unknown counts key ignored: {count_key!r}")
                continue
            want = int(want_val)
            got = int(actual_counts_map[count_key])
            _record(
                "counts",
                count_key,
                got == want,
                want,
                got,
                "" if got == want else f"expected {want}, got {got}",
            )

    # 6. Face area by material / by tag
    if "face_area_by_material_m2" in expected:
        exp_mat_areas = expected["face_area_by_material_m2"]
        if not isinstance(exp_mat_areas, dict):
            return {"error": "expected['face_area_by_material_m2'] must be a dict {material: m2}."}
        for mat_name, want_area in exp_mat_areas.items():
            want = float(want_area)
            got = float(qty["face_area_by_material"].get(mat_name, {}).get("area_m2", 0.0))
            diff = abs(got - want)
            ok = diff <= area_tol
            _record(
                "face_area_by_material_m2",
                mat_name,
                ok,
                want,
                got,
                "" if ok else f"area error {round(diff, 6)} m2 exceeds tolerance {area_tol} m2",
            )

    if "face_area_by_tag_m2" in expected:
        exp_tag_areas = expected["face_area_by_tag_m2"]
        if not isinstance(exp_tag_areas, dict):
            return {"error": "expected['face_area_by_tag_m2'] must be a dict {tag: m2}."}
        for tag_name, want_area in exp_tag_areas.items():
            want = float(want_area)
            got = float(qty["face_area_by_tag"].get(tag_name, {}).get("area_m2", 0.0))
            diff = abs(got - want)
            ok = diff <= area_tol
            _record(
                "face_area_by_tag_m2",
                tag_name,
                ok,
                want,
                got,
                "" if ok else f"area error {round(diff, 6)} m2 exceeds tolerance {area_tol} m2",
            )

    # 7. Solids & total solid volume
    if "solid_count" in expected:
        want = int(expected["solid_count"])
        got = int(qty["totals"]["solid_count"])
        _record(
            "solids",
            "solid_count",
            got == want,
            want,
            got,
            "" if got == want else f"expected {want} solid(s), got {got}",
        )

    if "total_solid_volume_m3" in expected:
        want = float(expected["total_solid_volume_m3"])
        got = float(qty["totals"]["total_solid_volume_m3"])
        diff = abs(got - want)
        ok = diff <= vol_tol
        _record(
            "solids",
            "total_solid_volume_m3",
            ok,
            want,
            got,
            "" if ok else f"volume error {round(diff, 6)} m3 exceeds tolerance {vol_tol} m3",
        )

    if not checks:
        return {
            "error": (
                "expected must specify at least one check (e.g. definitions, materials, "
                "tags, bounds_mm, counts, face_area_by_material_m2, face_area_by_tag_m2, "
                "solid_count, or total_solid_volume_m3)."
            ),
            "warnings": warnings,
        }

    passed = len(mismatches) == 0
    return {
        "status": "verified" if passed else "mismatch",
        "passed": passed,
        "file_path": str(resolved),
        "tolerance_mm": tol_mm,
        "checks_run": len(checks),
        "checks_passed": len(checks) - len(mismatches),
        "checks_failed": len(mismatches),
        "checks": checks,
        "mismatches": mismatches,
        "warnings": warnings,
        "actual_summary": {
            "sketchup_version": info["sketchup_version"],
            "counts": info["counts"],
            "instance_counts_by_definition": actual_inst_counts,
            "materials": sorted(actual_materials),
            "tags": sorted(actual_tags),
            "bounds_mm": info["bounds_mm"],
            "solid_count": qty["totals"]["solid_count"],
            "total_solid_volume_m3": qty["totals"]["total_solid_volume_m3"],
        },
    }


# ---------------------------------------------------------------------------
# Tool 9: file_build (declarative JSON geometry plan -> .skp via OpenSKP)
# ---------------------------------------------------------------------------

_BUILD_TOP_KEYS = frozenset(
    {
        "units",
        "format",
        "attributes",
        "materials",
        "tags",
        "definitions",
        "faces",
        "shapes",
        "parts",
        "instances",
        "scenes",
    }
)
_BUILD_MATERIAL_KEYS = frozenset({"name", "color", "opacity", "texture", "attributes"})
_BUILD_TAG_KEYS = frozenset({"name", "color", "hidden", "attributes"})
_BUILD_DEF_KEYS = frozenset(
    {
        "name",
        "is_group",
        "always_faces_camera",
        "shadows_face_sun",
        "faces",
        "shapes",
        "parts",
        "instances",
        "attributes",
    }
)
_BUILD_FACE_KEYS = frozenset(
    {
        "points",
        "holes",
        "material",
        "back_material",
        "tag",
        "hidden",
        "soft_edges",
        "smooth_edges",
        "hidden_edges",
        "auto_triangulate",
        "attributes",
    }
)
_BUILD_INST_KEYS = frozenset(
    {
        "definition",
        "name",
        "translation",
        "matrix3x3",
        "rotation",
        "scale",
        "array",
        "material",
        "tag",
        "hidden",
        "attributes",
    }
)
_BUILD_ROT_KEYS = frozenset({"axis", "angle_deg"})
_BUILD_SCENE_KEYS = frozenset(
    {"name", "eye", "target", "up", "perspective", "fov", "ortho_height", "hidden_tags", "cut"}
)


_BUILD_CUT_KEYS = frozenset({"axis", "value", "keep", "normal", "point", "offset"})


def _parse_scene_cut(
    raw: Any, ctx: str, fmt: str, unit_scale: float, errors: list[str]
) -> tuple[tuple[float, ...], float] | None:
    """The cut of a scene as (unit normal, offset in inches); the normal points to what goes away.

    A number is a floor plan cut at that height. An object has the keys of ``cut_plane`` in
    ``file_view``, in the units of the plan.
    """
    from su_mcp_bridge.core.file_view import _parse_cut_plane

    if raw is None:
        return None
    if fmt != "vff":
        errors.append(f"{ctx}: a cut needs a file for SketchUp 2021 or later ('format': 'vff')")
        return None
    if "section_plane" not in inspect.signature(openskp.VffBuilder.add_scene).parameters:
        errors.append(
            f"{ctx}: needs a newer openskp than the installed {openskp.__version__}; update it, or "
            "leave the cut out and hide the storeys above with 'hidden_tags'"
        )
        return None
    if not isinstance(raw, dict):
        raw = {"axis": "z", "value": raw}
    _check_unknown_keys(raw, _BUILD_CUT_KEYS, ctx, errors)
    to_mm = unit_scale * INCHES_TO_MM
    spec: dict[str, Any] = {k: v for k, v in raw.items() if k in ("axis", "keep", "normal")}
    for key in ("value", "offset"):
        if key in raw:
            size = _finite_number(raw[key], f"{ctx}.{key}", errors)
            if size is None:
                return None
            spec[f"{key}_mm"] = size * to_mm
    if "point" in raw:
        point = _parse_point3(raw["point"], f"{ctx}.point", to_mm, errors)
        if point is None:
            return None
        spec["point_mm"] = list(point)
    cut, problem = _parse_cut_plane(None, spec)
    if cut is None:
        errors.append((problem or "").replace("cut_plane", ctx).replace("_mm", ""))
        return None
    return tuple(float(v) for v in cut[0]), cut[1] / INCHES_TO_MM


def _check_unknown_keys(
    obj: dict[str, Any],
    allowed: frozenset[str],
    ctx: str,
    errors: list[str],
) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        joined = ", ".join(repr(k) for k in unknown)
        errors.append(f"{ctx}: unknown key(s): {joined}")


def _finite_number(val: Any, ctx: str, errors: list[str]) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        errors.append(f"{ctx}: expected a finite number, got {type(val).__name__} ({val!r})")
        return None
    fval = float(val)
    if not math.isfinite(fval):
        errors.append(f"{ctx}: number must be finite, got {val!r}")
        return None
    return fval


def _parse_point3(
    val: Any,
    ctx: str,
    unit_scale: float,
    errors: list[str],
) -> tuple[float, float, float] | None:
    if not isinstance(val, (list, tuple)) or len(val) != 3:
        errors.append(f"{ctx}: expected a 3-number list [x, y, z], got {val!r}")
        return None
    coords: list[float] = []
    for idx, elem in enumerate(val):
        fval = _finite_number(elem, f"{ctx}[{idx}]", errors)
        if fval is None:
            return None
        coords.append(fval * unit_scale)
    return (coords[0], coords[1], coords[2])


def _parse_raw_vec3(val: Any, ctx: str, errors: list[str]) -> tuple[float, float, float] | None:
    return _parse_point3(val, ctx, 1.0, errors)


def _parse_color_rgba(val: Any, ctx: str, errors: list[str]) -> tuple[int, int, int, int] | None:
    if isinstance(val, str):
        s = val.strip().lstrip("#")
        if len(s) not in (6, 8):
            errors.append(f"{ctx}: hex color must be 6 or 8 hex digits, got {val!r}")
            return None
        try:
            r = int(s[0:2], 16)
            g = int(s[2:4], 16)
            b = int(s[4:6], 16)
            a = int(s[6:8], 16) if len(s) == 8 else 255
            return (r, g, b, a)
        except ValueError:
            errors.append(f"{ctx}: invalid hex color {val!r}")
            return None
    if isinstance(val, (list, tuple)) and len(val) in (3, 4):
        channels: list[int] = []
        for idx, ch in enumerate(val):
            if isinstance(ch, bool) or not isinstance(ch, int):
                errors.append(f"{ctx}[{idx}]: color channel must be an integer 0..255, got {ch!r}")
                return None
            if not (0 <= ch <= 255):
                errors.append(f"{ctx}[{idx}]: color channel out of range 0..255, got {ch}")
                return None
            channels.append(ch)
        if len(channels) == 3:
            channels.append(255)
        return (channels[0], channels[1], channels[2], channels[3])
    errors.append(
        f"{ctx}: color must be [r, g, b], [r, g, b, a] (ints 0..255), or '#RRGGBB', got {val!r}"
    )
    return None


def _parse_attr_dicts(
    val: Any,
    ctx: str,
    errors: list[str],
) -> tuple[tuple[str, dict[str, Any]], ...]:
    if val is None:
        return ()
    if not isinstance(val, dict):
        errors.append(
            f"{ctx}: expected dict {{dict_name: {{key: value}}}}, got {type(val).__name__}"
        )
        return ()
    out: list[tuple[str, dict[str, Any]]] = []
    for dict_name, entries in val.items():
        if not isinstance(dict_name, str) or not dict_name.strip():
            errors.append(f"{ctx}: attribute dictionary name must be a non-empty string")
            continue
        if not isinstance(entries, dict):
            errors.append(f"{ctx}[{dict_name!r}]: expected dict of key/value pairs")
            continue
        clean_entries: dict[str, Any] = {}
        for k, v in entries.items():
            if not isinstance(k, str) or not k:
                errors.append(f"{ctx}[{dict_name!r}]: attribute key must be a non-empty string")
                continue
            if isinstance(v, float) and not math.isfinite(v):
                errors.append(f"{ctx}[{dict_name!r}][{k!r}]: float attribute must be finite")
                continue
            if not isinstance(v, (str, int, float, bool)) and v is not None:
                errors.append(
                    f"{ctx}[{dict_name!r}][{k!r}]: unsupported attribute value type {type(v).__name__}"
                )
                continue
            clean_entries[k] = v
        out.append((dict_name, clean_entries))
    return tuple(out)


def _rodrigues_matrix3x3(
    axis: tuple[float, float, float],
    angle_rad: float,
) -> tuple[float, float, float, float, float, float, float, float, float]:
    """Build a row-major 3x3 right-handed rotation matrix about *axis* by *angle_rad*."""
    ax, ay, az = axis
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    ux, uy, uz = ax / norm, ay / norm, az / norm
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    t = 1.0 - c
    return (
        t * ux * ux + c,
        t * ux * uy - s * uz,
        t * ux * uz + s * uy,
        t * ux * uy + s * uz,
        t * uy * uy + c,
        t * uy * uz - s * ux,
        t * ux * uz - s * uy,
        t * uy * uz + s * ux,
        t * uz * uz + c,
    )


def _parse_instance_linear_matrix(
    raw: dict[str, Any],
    ctx: str,
    errors: list[str],
) -> tuple[float, float, float, float, float, float, float, float, float] | None:
    """Validate and normalize optional matrix3x3 / rotation / scale into row-major 9-tuple."""
    has_mat = "matrix3x3" in raw and raw["matrix3x3"] is not None
    has_rot = "rotation" in raw and raw["rotation"] is not None
    has_scale = "scale" in raw and raw["scale"] is not None

    if has_mat and (has_rot or has_scale):
        errors.append(f"{ctx}: specify either 'matrix3x3' or 'rotation'/'scale', not both.")
        return None

    if has_mat:
        mval = raw["matrix3x3"]
        flat: list[float] = []
        if isinstance(mval, (list, tuple)) and len(mval) == 9:
            for idx, elem in enumerate(mval):
                f = _finite_number(elem, f"{ctx}.matrix3x3[{idx}]", errors)
                if f is None:
                    return None
                flat.append(f)
        elif isinstance(mval, (list, tuple)) and len(mval) == 3:
            for r_idx, row in enumerate(mval):
                if not isinstance(row, (list, tuple)) or len(row) != 3:
                    errors.append(f"{ctx}.matrix3x3[{r_idx}]: expected 3-number row, got {row!r}")
                    return None
                for c_idx, elem in enumerate(row):
                    f = _finite_number(elem, f"{ctx}.matrix3x3[{r_idx}][{c_idx}]", errors)
                    if f is None:
                        return None
                    flat.append(f)
        else:
            errors.append(f"{ctx}.matrix3x3: expected 9 numbers (row-major) or a 3x3 list of rows")
            return None
        det = (
            flat[0] * (flat[4] * flat[8] - flat[5] * flat[7])
            - flat[1] * (flat[3] * flat[8] - flat[5] * flat[6])
            + flat[2] * (flat[3] * flat[7] - flat[4] * flat[6])
        )
        if abs(det) <= 1e-12:
            errors.append(f"{ctx}.matrix3x3: matrix is singular (determinant={det})")
            return None
        return (
            flat[0],
            flat[1],
            flat[2],
            flat[3],
            flat[4],
            flat[5],
            flat[6],
            flat[7],
            flat[8],
        )

    if not has_rot and not has_scale:
        return None

    rot_mat: tuple[float, float, float, float, float, float, float, float, float] = (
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
    if has_rot:
        rot = raw["rotation"]
        if not isinstance(rot, dict):
            errors.append(f"{ctx}.rotation: expected dict {{'axis': [x,y,z], 'angle_deg': deg}}")
            return None
        _check_unknown_keys(rot, _BUILD_ROT_KEYS, f"{ctx}.rotation", errors)
        if "axis" not in rot or "angle_deg" not in rot:
            errors.append(f"{ctx}.rotation: both 'axis' and 'angle_deg' are required")
            return None
        axis = _parse_raw_vec3(rot["axis"], f"{ctx}.rotation.axis", errors)
        angle_deg = _finite_number(rot["angle_deg"], f"{ctx}.rotation.angle_deg", errors)
        if axis is None or angle_deg is None:
            return None
        norm = math.sqrt(axis[0] * axis[0] + axis[1] * axis[1] + axis[2] * axis[2])
        if norm <= 1e-12:
            errors.append(f"{ctx}.rotation.axis: rotation axis cannot be zero vector")
            return None
        rot_mat = _rodrigues_matrix3x3(axis, math.radians(angle_deg))

    sx = sy = sz = 1.0
    if has_scale:
        sc = raw["scale"]
        if isinstance(sc, (int, float)) and not isinstance(sc, bool):
            sf = _finite_number(sc, f"{ctx}.scale", errors)
            if sf is None:
                return None
            sx = sy = sz = sf
        elif isinstance(sc, (list, tuple)) and len(sc) == 3:
            svec = _parse_raw_vec3(sc, f"{ctx}.scale", errors)
            if svec is None:
                return None
            sx, sy, sz = svec
        else:
            errors.append(f"{ctx}.scale: expected a finite number or [sx, sy, sz], got {sc!r}")
            return None
        if abs(sx) <= 1e-12 or abs(sy) <= 1e-12 or abs(sz) <= 1e-12:
            errors.append(f"{ctx}.scale: scale factors must be non-zero, got {[sx, sy, sz]}")
            return None

    # Compose R @ diag(sx, sy, sz) in row-major order
    return (
        rot_mat[0] * sx,
        rot_mat[1] * sy,
        rot_mat[2] * sz,
        rot_mat[3] * sx,
        rot_mat[4] * sy,
        rot_mat[5] * sz,
        rot_mat[6] * sx,
        rot_mat[7] * sy,
        rot_mat[8] * sz,
    )


def _matmul3(
    a: tuple[float, float, float, float, float, float, float, float, float],
    b: tuple[float, float, float, float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float, float, float, float]:
    """Multiply two row-major 3x3 matrices."""
    return (
        a[0] * b[0] + a[1] * b[3] + a[2] * b[6],
        a[0] * b[1] + a[1] * b[4] + a[2] * b[7],
        a[0] * b[2] + a[1] * b[5] + a[2] * b[8],
        a[3] * b[0] + a[4] * b[3] + a[5] * b[6],
        a[3] * b[1] + a[4] * b[4] + a[5] * b[7],
        a[3] * b[2] + a[4] * b[5] + a[5] * b[8],
        a[6] * b[0] + a[7] * b[3] + a[8] * b[6],
        a[6] * b[1] + a[7] * b[4] + a[8] * b[7],
        a[6] * b[2] + a[7] * b[5] + a[8] * b[8],
    )


def _validate_face_spec(
    raw: Any,
    ctx: str,
    units: str,
    unit_scale: float,
    valid_materials: set[str],
    valid_tags: set[str],
    errors: list[str],
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        errors.append(f"{ctx}: expected a face object, got {type(raw).__name__}")
        return None
    _check_unknown_keys(raw, _BUILD_FACE_KEYS, ctx, errors)

    pts_raw = raw.get("points")
    if not isinstance(pts_raw, list) or len(pts_raw) < 3:
        got = len(pts_raw) if isinstance(pts_raw, list) else type(pts_raw).__name__
        errors.append(f"{ctx}.points: face must have at least 3 points, got {got}")
        return None
    pts: list[tuple[float, float, float]] = []
    for idx, p in enumerate(pts_raw):
        pt = _parse_point3(p, f"{ctx}.points[{idx}]", unit_scale, errors)
        if pt is not None:
            pts.append(pt)
    if len(pts) != len(pts_raw):
        return None

    holes_out: list[list[tuple[float, float, float]]] = []
    holes_valid_syntax = True
    holes_raw = raw.get("holes")
    if holes_raw is not None:
        if not isinstance(holes_raw, list):
            errors.append(f"{ctx}.holes: expected a list of point loops")
            return None
        for h_idx, h_ring in enumerate(holes_raw):
            if not isinstance(h_ring, list) or len(h_ring) < 3:
                got = len(h_ring) if isinstance(h_ring, list) else type(h_ring).__name__
                errors.append(f"{ctx}.holes[{h_idx}]: hole must have at least 3 points, got {got}")
                holes_valid_syntax = False
                continue
            ring_pts: list[tuple[float, float, float]] = []
            for p_idx, p in enumerate(h_ring):
                pt = _parse_point3(p, f"{ctx}.holes[{h_idx}][{p_idx}]", unit_scale, errors)
                if pt is not None:
                    ring_pts.append(pt)
            if len(ring_pts) == len(h_ring):
                holes_out.append(ring_pts)
            else:
                holes_valid_syntax = False

    mat_name = raw.get("material")
    if mat_name is not None and (not isinstance(mat_name, str) or mat_name not in valid_materials):
        errors.append(f"{ctx}.material: unknown material {mat_name!r}")

    back_mat_name = raw.get("back_material")
    if back_mat_name is not None and (
        not isinstance(back_mat_name, str) or back_mat_name not in valid_materials
    ):
        errors.append(f"{ctx}.back_material: unknown material {back_mat_name!r}")

    tag_name = raw.get("tag")
    if tag_name is not None and (not isinstance(tag_name, str) or tag_name not in valid_tags):
        errors.append(f"{ctx}.tag: unknown tag {tag_name!r}")

    for flag in ("hidden", "soft_edges", "smooth_edges", "hidden_edges", "auto_triangulate"):
        if flag in raw and not isinstance(raw[flag], bool):
            errors.append(f"{ctx}.{flag}: expected boolean, got {type(raw[flag]).__name__}")

    auto_tri = bool(raw.get("auto_triangulate", False))
    if auto_tri and holes_out:
        errors.append(f"{ctx}: auto_triangulate=true cannot be combined with holes")
    elif holes_valid_syntax:
        validate_face_geometry(pts, holes_out, ctx, units, unit_scale, auto_tri, errors)

    attrs = _parse_attr_dicts(raw.get("attributes"), f"{ctx}.attributes", errors)

    return {
        "points": pts,
        "holes": holes_out,
        "material": mat_name,
        "back_material": back_mat_name,
        "tag": tag_name,
        "hidden": bool(raw.get("hidden", False)),
        "soft_edges": bool(raw.get("soft_edges", False)),
        "smooth_edges": bool(raw.get("smooth_edges", False)),
        "hidden_edges": bool(raw.get("hidden_edges", False)),
        "auto_triangulate": auto_tri,
        "attribute_dicts": attrs,
    }


def _validate_instance_spec(
    raw: Any,
    ctx: str,
    unit_scale: float,
    valid_defs: set[str],
    valid_materials: set[str],
    valid_tags: set[str],
    errors: list[str],
) -> list[dict[str, Any]]:
    if not isinstance(raw, dict):
        errors.append(f"{ctx}: expected an instance object, got {type(raw).__name__}")
        return []
    _check_unknown_keys(raw, _BUILD_INST_KEYS, ctx, errors)

    def_name = raw.get("definition")
    if not isinstance(def_name, str) or not def_name:
        errors.append(f"{ctx}.definition: required non-empty definition name")
        return []
    if def_name not in valid_defs:
        errors.append(f"{ctx}.definition: unknown definition {def_name!r}")

    inst_name = raw.get("name")
    if inst_name is not None and not isinstance(inst_name, str):
        errors.append(f"{ctx}.name: expected string, got {type(inst_name).__name__}")

    translation = (0.0, 0.0, 0.0)
    if "translation" in raw and raw["translation"] is not None:
        t_pt = _parse_point3(raw["translation"], f"{ctx}.translation", unit_scale, errors)
        if t_pt is not None:
            translation = t_pt

    mat3 = _parse_instance_linear_matrix(raw, ctx, errors)

    mat_name = raw.get("material")
    if mat_name is not None and (not isinstance(mat_name, str) or mat_name not in valid_materials):
        errors.append(f"{ctx}.material: unknown material {mat_name!r}")

    tag_name = raw.get("tag")
    if tag_name is not None and (not isinstance(tag_name, str) or tag_name not in valid_tags):
        errors.append(f"{ctx}.tag: unknown tag {tag_name!r}")

    if "hidden" in raw and not isinstance(raw["hidden"], bool):
        errors.append(f"{ctx}.hidden: expected boolean, got {type(raw['hidden']).__name__}")

    attrs = _parse_attr_dicts(raw.get("attributes"), f"{ctx}.attributes", errors)

    base_inst = {
        "definition": def_name,
        "name": inst_name,
        "translation": translation,
        "matrix3x3": mat3,
        "material": mat_name,
        "tag": tag_name,
        "hidden": bool(raw.get("hidden", False)),
        "attribute_dicts": attrs,
    }
    if "array" in raw and raw["array"] is not None:
        return expand_instance_array(
            base_inst,
            raw["array"],
            ctx,
            unit_scale,
            _rodrigues_matrix3x3,
            _matmul3,
            errors,
        )
    return [base_inst]


def _toposort_definitions(
    defs_by_name: dict[str, dict[str, Any]],
    errors: list[str],
) -> list[str]:
    """Return definition names ordered child-before-parent, or record a cycle error."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    order: list[str] = []
    stack: list[str] = []

    def _visit(name: str) -> None:
        st = state.get(name, 0)
        if st == 2:
            return
        if st == 1:
            cyc_start = stack.index(name)
            cycle_str = " -> ".join(stack[cyc_start:] + [name])
            errors.append(f"definitions: cyclic definition reference detected: {cycle_str}")
            return
        state[name] = 1
        stack.append(name)
        for child_inst in defs_by_name[name]["instances"]:
            child_def = child_inst["definition"]
            if child_def in defs_by_name:
                _visit(child_def)
        stack.pop()
        state[name] = 2
        order.append(name)

    for def_name in defs_by_name:
        _visit(def_name)
    return order


def validate_build_plan(
    plan: Any,
    *,
    plan_dir: pathlib.Path | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate and normalize a declarative ``file_build`` JSON geometry plan.

    Returns ``(normalized_plan, [])`` on success or ``(None, errors)`` on any
    schema, numeric, geometry, texture, reference, or cycle violation.
    """
    errors: list[str] = []
    if not isinstance(plan, dict):
        return None, [f"plan must be a JSON object/dict, got {type(plan).__name__}"]

    _check_unknown_keys(plan, _BUILD_TOP_KEYS, "plan", errors)

    units = plan.get("units", "mm")
    if not isinstance(units, str) or units not in _BUILD_UNIT_TO_INCHES:
        errors.append(f"plan.units: expected one of 'mm', 'm', 'in', got {units!r}")
        units = "mm"
        unit_scale = 1.0 / INCHES_TO_MM
    else:
        unit_scale = _BUILD_UNIT_TO_INCHES[units]

    fmt = plan.get("format", "vff")
    if not isinstance(fmt, str) or fmt not in ("vff", "classic"):
        errors.append(f"plan.format: expected 'vff' or 'classic', got {fmt!r}")
        fmt_for_tex = "vff"
    else:
        fmt_for_tex = fmt

    model_attrs = _parse_attr_dicts(plan.get("attributes"), "plan.attributes", errors)

    # 1. Materials (solid RGB/RGBA or image texture with physical width_mm/height_mm)
    materials_out: list[dict[str, Any]] = []
    valid_materials: set[str] = set()
    material_uv_sizes: dict[str, tuple[float, float] | None] = {}
    plan_has_textures = False
    raw_materials = plan.get("materials", [])
    if not isinstance(raw_materials, list):
        errors.append("plan.materials: expected a list")
    else:
        for idx, m in enumerate(raw_materials):
            ctx = f"materials[{idx}]"
            if not isinstance(m, dict):
                errors.append(f"{ctx}: expected an object, got {type(m).__name__}")
                continue
            _check_unknown_keys(m, _BUILD_MATERIAL_KEYS, ctx, errors)
            name = m.get("name")
            if not isinstance(name, str) or not name.strip():
                errors.append(f"{ctx}.name: required non-empty string")
                continue
            if name in valid_materials:
                errors.append(f"{ctx}.name: duplicate material name {name!r}")
                continue
            has_color = "color" in m and m["color"] is not None
            has_texture = "texture" in m and m["texture"] is not None
            if not has_color and not has_texture:
                errors.append(f"{ctx}: required 'color' or 'texture'")
                continue
            rgba = _parse_color_rgba(m["color"], f"{ctx}.color", errors) if has_color else None
            tex_spec = (
                validate_texture_spec(m["texture"], f"{ctx}.texture", fmt_for_tex, plan_dir, errors)
                if has_texture
                else None
            )
            opacity: float | None = None
            if "opacity" in m and m["opacity"] is not None:
                op = _finite_number(m["opacity"], f"{ctx}.opacity", errors)
                if op is not None:
                    if not (0.0 <= op <= 1.0):
                        errors.append(f"{ctx}.opacity: must be between 0.0 and 1.0, got {op}")
                    else:
                        opacity = op
            attrs = _parse_attr_dicts(m.get("attributes"), f"{ctx}.attributes", errors)
            valid_materials.add(name)
            if tex_spec is not None:
                material_uv_sizes[name] = (
                    tex_spec["applied_width_in"],
                    tex_spec["applied_height_in"],
                )
                plan_has_textures = True
            else:
                material_uv_sizes[name] = None
            if rgba is not None or tex_spec is not None:
                materials_out.append(
                    {
                        "name": name,
                        "rgba": rgba,
                        "texture": tex_spec,
                        "opacity": opacity,
                        "attribute_dicts": attrs,
                    }
                )

    # 2. Tags (layers)
    tags_out: list[dict[str, Any]] = []
    valid_tags: set[str] = {DEFAULT_TAG}
    seen_custom_tags: set[str] = set()
    raw_tags = plan.get("tags", [])
    if not isinstance(raw_tags, list):
        errors.append("plan.tags: expected a list")
    else:
        for idx, t in enumerate(raw_tags):
            ctx = f"tags[{idx}]"
            if isinstance(t, str):
                if not t.strip():
                    errors.append(f"{ctx}: tag name must be a non-empty string")
                    continue
                if t in seen_custom_tags:
                    errors.append(f"{ctx}: duplicate tag name {t!r}")
                    continue
                seen_custom_tags.add(t)
                valid_tags.add(t)
                if t != DEFAULT_TAG:
                    tags_out.append(
                        {"name": t, "color": None, "hidden": False, "attribute_dicts": ()}
                    )
            elif isinstance(t, dict):
                _check_unknown_keys(t, _BUILD_TAG_KEYS, ctx, errors)
                name = t.get("name")
                if not isinstance(name, str) or not name.strip():
                    errors.append(f"{ctx}.name: required non-empty string")
                    continue
                if name in seen_custom_tags:
                    errors.append(f"{ctx}.name: duplicate tag name {name!r}")
                    continue
                color = None
                if "color" in t and t["color"] is not None:
                    rgba = _parse_color_rgba(t["color"], f"{ctx}.color", errors)
                    if rgba is not None:
                        color = rgba[:3]
                if "hidden" in t and not isinstance(t["hidden"], bool):
                    errors.append(
                        f"{ctx}.hidden: expected boolean, got {type(t['hidden']).__name__}"
                    )
                attrs = _parse_attr_dicts(t.get("attributes"), f"{ctx}.attributes", errors)
                seen_custom_tags.add(name)
                valid_tags.add(name)
                if name != DEFAULT_TAG:
                    tags_out.append(
                        {
                            "name": name,
                            "color": color,
                            "hidden": bool(t.get("hidden", False)),
                            "attribute_dicts": attrs,
                        }
                    )
            else:
                errors.append(
                    f"{ctx}: expected a tag name string or object, got {type(t).__name__}"
                )

    # 3. Collect declared definition names first (allows any order of nested refs)
    raw_defs = plan.get("definitions", [])
    valid_defs: set[str] = set()
    if not isinstance(raw_defs, list):
        errors.append("plan.definitions: expected a list")
        raw_defs = []
    else:
        for idx, d in enumerate(raw_defs):
            if not isinstance(d, dict):
                errors.append(f"definitions[{idx}]: expected an object, got {type(d).__name__}")
                continue
            name = d.get("name")
            if not isinstance(name, str) or not name.strip():
                errors.append(f"definitions[{idx}].name: required non-empty string")
                continue
            if name in valid_defs:
                errors.append(f"definitions[{idx}].name: duplicate definition name {name!r}")
                continue
            valid_defs.add(name)

    # 3b. Building parts become ordinary definitions, instances, tags and materials
    errors_before_parts = len(errors)
    parts, placed_parts = expand_plan_parts(
        plan, units, unit_scale, valid_materials, valid_tags, errors
    )
    parts_ok = len(errors) == errors_before_parts
    if parts_ok:
        for m in parts.materials:
            valid_materials.add(m["name"])
            material_uv_sizes[m["name"]] = None
            materials_out.append(
                {
                    "name": m["name"],
                    "rgba": _parse_color_rgba(m["color"], m["name"], errors),
                    "texture": None,
                    "opacity": m.get("opacity"),
                    "attribute_dicts": (),
                }
            )
        for tag in parts.tags:
            valid_tags.add(tag)
            tags_out.append({"name": tag, "color": None, "hidden": False, "attribute_dicts": ()})
        raw_defs = [*raw_defs, *parts.definitions]
        valid_defs.update(parts.contexts)
    else:  # no second error for a scene that hides them
        valid_tags.update(DEFAULT_TAGS.values())

    # 4. Validate definition bodies
    defs_by_name: dict[str, dict[str, Any]] = {}
    shape_count = 0
    for idx, d in enumerate(raw_defs):
        if not isinstance(d, dict):
            continue
        name = d.get("name")
        if not isinstance(name, str) or not name.strip() or name in defs_by_name:
            continue
        ctx = parts.contexts.get(name) or f'definitions[{idx}] "{name}"'
        _check_unknown_keys(d, _BUILD_DEF_KEYS, ctx, errors)
        for flag in ("is_group", "always_faces_camera", "shadows_face_sun"):
            if flag in d and not isinstance(d[flag], bool):
                errors.append(f"{ctx}.{flag}: expected boolean, got {type(d[flag]).__name__}")

        def_faces: list[dict[str, Any]] = []
        raw_def_faces = d.get("faces", [])
        if not isinstance(raw_def_faces, list):
            errors.append(f"{ctx}.faces: expected a list")
        else:
            for f_idx, f_raw in enumerate(raw_def_faces):
                f_spec = _validate_face_spec(
                    f_raw,
                    f"{ctx}.faces[{f_idx}]",
                    units,
                    unit_scale,
                    valid_materials,
                    valid_tags,
                    errors,
                )
                if f_spec is not None:
                    if name in parts.contexts:
                        add_flat_texture_pins(f_spec, material_uv_sizes, plan_has_textures)
                    def_faces.append(f_spec)

        raw_def_shapes = d.get("shapes", [])
        if not isinstance(raw_def_shapes, list):
            errors.append(f"{ctx}.shapes: expected a list")
        else:
            for s_idx, s_raw in enumerate(raw_def_shapes):
                shape_count += 1
                def_faces.extend(
                    expand_shape_spec(
                        s_raw,
                        f"{ctx}.shapes[{s_idx}]",
                        units,
                        unit_scale,
                        valid_materials,
                        valid_tags,
                        material_uv_sizes,
                        plan_has_textures,
                        _parse_attr_dicts,
                        errors,
                    )
                )

        def_insts: list[dict[str, Any]] = []
        raw_def_insts = d.get("instances", [])
        if not isinstance(raw_def_insts, list):
            errors.append(f"{ctx}.instances: expected a list")
        else:
            if parts_ok:
                raw_def_insts = [*raw_def_insts, *placed_parts.get(idx, [])]
            for i_idx, i_raw in enumerate(raw_def_insts):
                def_insts.extend(
                    _validate_instance_spec(
                        i_raw,
                        f"{ctx}.instances[{i_idx}]",
                        unit_scale,
                        valid_defs,
                        valid_materials,
                        valid_tags,
                        errors,
                    )
                )

        if not raw_def_faces and not raw_def_shapes and not raw_def_insts and not d.get("parts"):
            errors.append(
                f"{ctx}: definition must contain at least one face, shape, part, or child instance"
            )

        attrs = _parse_attr_dicts(d.get("attributes"), f"{ctx}.attributes", errors)
        if not raw_def_faces and not raw_def_insts:
            member = member_attributes(raw_def_shapes, unit_scale)
            if member and all(dict_name != MEMBER_ATTRIBUTE_DICT for dict_name, _ in attrs):
                attrs = (*attrs, (MEMBER_ATTRIBUTE_DICT, member))
        defs_by_name[name] = {
            "name": name,
            "is_group": bool(d.get("is_group", False)),
            "always_faces_camera": bool(d.get("always_faces_camera", False)),
            "shadows_face_sun": bool(d.get("shadows_face_sun", False)),
            "faces": def_faces,
            "instances": def_insts,
            "attribute_dicts": attrs,
        }

    def_order = _toposort_definitions(defs_by_name, errors)

    # 5. Root faces, shapes & instances
    root_faces: list[dict[str, Any]] = []
    raw_root_faces = plan.get("faces", [])
    if not isinstance(raw_root_faces, list):
        errors.append("plan.faces: expected a list")
    else:
        for f_idx, f_raw in enumerate(raw_root_faces):
            f_spec = _validate_face_spec(
                f_raw,
                f"faces[{f_idx}]",
                units,
                unit_scale,
                valid_materials,
                valid_tags,
                errors,
            )
            if f_spec is not None:
                root_faces.append(f_spec)

    raw_root_shapes = plan.get("shapes", [])
    if not isinstance(raw_root_shapes, list):
        errors.append("plan.shapes: expected a list")
    else:
        for s_idx, s_raw in enumerate(raw_root_shapes):
            shape_count += 1
            root_faces.extend(
                expand_shape_spec(
                    s_raw,
                    f"shapes[{s_idx}]",
                    units,
                    unit_scale,
                    valid_materials,
                    valid_tags,
                    material_uv_sizes,
                    plan_has_textures,
                    _parse_attr_dicts,
                    errors,
                )
            )

    root_insts: list[dict[str, Any]] = []
    raw_root_insts = plan.get("instances", [])
    if not isinstance(raw_root_insts, list):
        errors.append("plan.instances: expected a list")
    else:
        if parts_ok:
            raw_root_insts = [*raw_root_insts, *placed_parts.get(None, [])]
        for i_idx, i_raw in enumerate(raw_root_insts):
            root_insts.extend(
                _validate_instance_spec(
                    i_raw,
                    f"instances[{i_idx}]",
                    unit_scale,
                    valid_defs,
                    valid_materials,
                    valid_tags,
                    errors,
                )
            )

    if not raw_root_faces and not raw_root_shapes and not raw_root_insts and not plan.get("parts"):
        errors.append(
            "plan: model must contain at least one root face, shape, part, or root instance"
        )

    # 6. Scenes
    scenes_out: list[dict[str, Any]] = []
    raw_scenes = plan.get("scenes", [])
    if not isinstance(raw_scenes, list):
        errors.append("plan.scenes: expected a list")
    else:
        for s_idx, s_raw in enumerate(raw_scenes):
            ctx = f"scenes[{s_idx}]"
            if not isinstance(s_raw, dict):
                errors.append(f"{ctx}: expected an object, got {type(s_raw).__name__}")
                continue
            _check_unknown_keys(s_raw, _BUILD_SCENE_KEYS, ctx, errors)
            s_name = s_raw.get("name")
            if not isinstance(s_name, str) or not s_name.strip():
                errors.append(f"{ctx}.name: required non-empty string")
                continue
            eye = _parse_point3(s_raw.get("eye"), f"{ctx}.eye", unit_scale, errors)
            target = _parse_point3(s_raw.get("target"), f"{ctx}.target", unit_scale, errors)
            up = None
            if "up" in s_raw and s_raw["up"] is not None:
                up = _parse_raw_vec3(s_raw["up"], f"{ctx}.up", errors)
            if "perspective" in s_raw and not isinstance(s_raw["perspective"], bool):
                errors.append(f"{ctx}.perspective: expected boolean")
            fov = 35.0
            if "fov" in s_raw and s_raw["fov"] is not None:
                f_val = _finite_number(s_raw["fov"], f"{ctx}.fov", errors)
                if f_val is not None:
                    if not (0.0 < f_val < 180.0):
                        errors.append(f"{ctx}.fov: must be strictly between 0 and 180, got {f_val}")
                    else:
                        fov = f_val
            ortho_h = 200.0
            if "ortho_height" in s_raw and s_raw["ortho_height"] is not None:
                o_val = _finite_number(s_raw["ortho_height"], f"{ctx}.ortho_height", errors)
                if o_val is not None:
                    if o_val <= 0.0:
                        errors.append(f"{ctx}.ortho_height: must be > 0, got {o_val}")
                    else:
                        ortho_h = o_val * unit_scale
            hidden_tags: list[str] = []
            if "hidden_tags" in s_raw and s_raw["hidden_tags"] is not None:
                if not isinstance(s_raw["hidden_tags"], list):
                    errors.append(f"{ctx}.hidden_tags: expected a list of tag names")
                else:
                    for ht_idx, ht in enumerate(s_raw["hidden_tags"]):
                        if not isinstance(ht, str) or ht not in valid_tags:
                            errors.append(f"{ctx}.hidden_tags[{ht_idx}]: unknown tag {ht!r}")
                        else:
                            hidden_tags.append(ht)
            cut = _parse_scene_cut(s_raw.get("cut"), f"{ctx}.cut", fmt, unit_scale, errors)
            if eye is not None and target is not None:
                scenes_out.append(
                    {
                        "name": s_name,
                        "eye": eye,
                        "target": target,
                        "up": up,
                        "perspective": bool(s_raw.get("perspective", True)),
                        "fov": fov,
                        "ortho_height": ortho_h,
                        "hidden_tags": hidden_tags,
                        "cut": cut,
                    }
                )

    if errors:
        return None, errors

    return (
        {
            "units": units,
            "format": fmt,
            "attribute_dicts": model_attrs,
            "materials": materials_out,
            "tags": tags_out,
            "definitions_order": def_order,
            "definitions_by_name": defs_by_name,
            "faces": root_faces,
            "instances": root_insts,
            "scenes": scenes_out,
            "shape_count": shape_count,
            "part_counts": parts.counts,
            "notes": parts.notes,
            "part_warnings": parts.warnings,
        },
        [],
    )


def _check_built_plan_geometry(
    normalized: dict[str, Any],
    *,
    max_items: int = 50,
) -> tuple[dict[str, Any], list[str]]:
    """Inspect a normalized build plan for non-closed solids, doubled faces, and duplicate instances.

    Runs in-memory on the normalized plan (no disk re-parse) and returns
    ``(geometry_check_summary, warnings)`` — advisory only, never refuses a build.
    """

    def _qpt(pt: tuple[float, float, float]) -> tuple[int, int, int]:
        # 1e-4 in ~= 0.0025 mm
        return (
            int(round(pt[0] * 10_000.0)),
            int(round(pt[1] * 10_000.0)),
            int(round(pt[2] * 10_000.0)),
        )

    def _face_sig(f: dict[str, Any]) -> tuple[Any, ...]:
        outer = tuple(sorted(_qpt(p) for p in f["points"]))
        holes = tuple(sorted(tuple(sorted(_qpt(p) for p in h)) for h in (f.get("holes") or [])))
        return (outer, holes)

    def _check_face_set(
        owner_name: str,
        faces: list[dict[str, Any]],
        *,
        check_solid: bool,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        doubled: list[dict[str, Any]] = []
        seen_sigs: dict[tuple[Any, ...], list[int]] = {}
        undirected: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = {}
        directed: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = {}

        for idx, f in enumerate(faces):
            sig = _face_sig(f)
            seen_sigs.setdefault(sig, []).append(idx)

            if check_solid:
                loops = [f["points"], *(f.get("holes") or [])]
                for lp in loops:
                    n_lp = len(lp)
                    for i in range(n_lp):
                        u = _qpt(lp[i])
                        v = _qpt(lp[(i + 1) % n_lp])
                        if u == v:
                            continue
                        uk = (u, v) if u < v else (v, u)
                        undirected[uk] = undirected.get(uk, 0) + 1
                        directed[(u, v)] = directed.get((u, v), 0) + 1

        for idxs in seen_sigs.values():
            if len(idxs) > 1:
                doubled.append({"definition": owner_name, "face_indices": idxs})

        non_solid_entry: dict[str, Any] | None = None
        if check_solid and faces:
            open_edges = sum(1 for c in undirected.values() if c == 1)
            non_manifold_edges = sum(1 for c in undirected.values() if c > 2)
            bad_winding = 0
            if open_edges == 0 and non_manifold_edges == 0:
                for (u, v), cnt in directed.items():
                    if cnt != 1 or directed.get((v, u), 0) != 1:
                        bad_winding += 1
            if open_edges > 0 or non_manifold_edges > 0 or bad_winding > 0:
                reasons: list[str] = []
                if open_edges:
                    reasons.append(f"open edges: {open_edges}")
                if non_manifold_edges:
                    reasons.append(f"non-manifold edges: {non_manifold_edges}")
                if bad_winding:
                    reasons.append(f"inconsistent face winding: {bad_winding // 2 or bad_winding}")
                non_solid_entry = {
                    "name": owner_name,
                    "face_count": len(faces),
                    "reason": ", ".join(reasons),
                }
        return non_solid_entry, doubled

    def _volume(faces: list[dict[str, Any]]) -> float:
        # Six times the volume; the loops of a closed solid run counter-clockwise from outside.
        total = 0.0
        ox, oy, oz = faces[0]["points"][0]
        for f in faces:
            for loop in [f["points"], *(f.get("holes") or [])]:
                pts = [(x - ox, y - oy, z - oz) for x, y, z in loop]
                (ax, ay, az) = pts[0]
                for (bx, by, bz), (cx, cy, cz) in zip(pts[1:], pts[2:], strict=False):
                    total += ax * (by * cz - bz * cy)
                    total += ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
        return total

    def _check_dup_instances(owner_name: str, insts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen_inst: dict[tuple[Any, ...], list[tuple[int, str]]] = {}
        for idx, inst in enumerate(insts):
            t = inst["translation"]
            m = inst.get("matrix3x3")
            m_key = (
                tuple(int(round(v * 10_000.0)) for v in m)
                if m is not None
                else (10_000, 0, 0, 0, 10_000, 0, 0, 0, 10_000)
            )
            key = (inst["definition"], _qpt(t), m_key)
            seen_inst.setdefault(key, []).append((idx, inst.get("name") or f"#{idx}"))
        dups: list[dict[str, Any]] = []
        for (def_name, _t, _m), entries in seen_inst.items():
            if len(entries) > 1:
                dups.append(
                    {
                        "parent": owner_name,
                        "definition": def_name,
                        "instance_indices": [i for i, _ in entries],
                        "instance_names": [nm for _, nm in entries],
                    }
                )
        return dups

    checked_defs = 0
    solid_defs = 0
    non_solids: list[dict[str, Any]] = []
    inside_out: list[str] = []
    doubled_faces: list[dict[str, Any]] = []
    dup_instances: list[dict[str, Any]] = []

    defs_by_name = normalized["definitions_by_name"]
    for def_name in normalized["definitions_order"]:
        d_spec = defs_by_name[def_name]
        if d_spec["faces"]:
            checked_defs += 1
            ns, df = _check_face_set(def_name, d_spec["faces"], check_solid=True)
            if ns is None:
                solid_defs += 1
                if _volume(d_spec["faces"]) < 0:
                    inside_out.append(def_name)
            else:
                non_solids.append(ns)
            doubled_faces.extend(df)
        if d_spec["instances"]:
            dup_instances.extend(_check_dup_instances(def_name, d_spec["instances"]))

    if normalized["faces"]:
        _ns_root, df_root = _check_face_set("root", normalized["faces"], check_solid=False)
        doubled_faces.extend(df_root)
    if normalized["instances"]:
        dup_instances.extend(_check_dup_instances("root", normalized["instances"]))

    warnings: list[str] = []
    for item in non_solids[:max_items]:
        warnings.append(f"Definition {item['name']!r} is not a closed solid ({item['reason']}).")
    if len(non_solids) > max_items:
        warnings.append(f"... and {len(non_solids) - max_items} more non-solid definition(s).")

    for name in inside_out[:max_items]:
        warnings.append(
            f"Definition {name!r} is inside out: its faces point inwards and show their back side. "
            "Reverse the point order of every face."
        )
    if len(inside_out) > max_items:
        warnings.append(f"... and {len(inside_out) - max_items} more inside-out definition(s).")

    for item in doubled_faces[:max_items]:
        idxs = ", ".join(str(i) for i in item["face_indices"])
        warnings.append(
            f"Definition {item['definition']!r} has doubled face(s) at face indices [{idxs}]."
        )
    if len(doubled_faces) > max_items:
        warnings.append(f"... and {len(doubled_faces) - max_items} more doubled face group(s).")

    for item in dup_instances[:max_items]:
        names = ", ".join(repr(n) for n in item["instance_names"])
        warnings.append(
            f"Duplicate coincident instance of {item['definition']!r} in {item['parent']!r}: {names}."
        )
    if len(dup_instances) > max_items:
        warnings.append(
            f"... and {len(dup_instances) - max_items} more duplicate instance group(s)."
        )

    summary = {
        "checked_definitions": checked_defs,
        "solid_definitions": solid_defs,
        "non_solid_count": len(non_solids),
        "non_solid_definitions": non_solids[:max_items],
        "inside_out_count": len(inside_out),
        "inside_out_definitions": inside_out[:max_items],
        "doubled_face_count": len(doubled_faces),
        "doubled_faces": doubled_faces[:max_items],
        "duplicate_instance_count": len(dup_instances),
        "duplicate_instances": dup_instances[:max_items],
    }
    return summary, warnings


def file_build(
    plan: dict[str, Any] | None = None,
    out_path: str = "",
    overwrite: bool = False,
    *,
    plan_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Build and write a new ``.skp`` file from a declarative JSON geometry plan.

    Accepts either an in-memory ``plan`` dict or ``plan_path`` pointing to a JSON file
    on disk. Uses OpenSKP's public writer (``openskp.create_vff()`` or
    ``openskp.create()``). Validates the full plan before touching disk (and supports
    ``dry_run=True`` to validate without writing), sets the model's display units from
    ``plan["units"]``, never overwrites an existing file unless ``overwrite=True``,
    and reports any non-closed definitions, doubled faces, duplicate coincident
    instances, or a model that is heavy to draw as advisory ``warnings`` in the reply.
    """
    if plan is not None and plan_path is not None and str(plan_path).strip():
        return {"error": "Specify either plan or plan_path, not both."}

    plan_dir: pathlib.Path | None = None
    if plan is None:
        if plan_path is None or not str(plan_path).strip():
            return {"error": "Either plan (dict) or plan_path (JSON file path) is required."}
        try:
            src_plan = pathlib.Path(plan_path).expanduser().resolve()
            plan_dir = src_plan.parent
            raw_text = src_plan.read_text(encoding="utf-8")
        except OSError as exc:
            return {"error": f"Failed to read plan_path {plan_path!r}: {exc}"}
        try:
            loaded = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return {"error": f"Invalid JSON in plan_path {plan_path!r}: {exc}"}
        if not isinstance(loaded, dict):
            return {"error": f"plan_path {plan_path!r} must contain a JSON object at top level."}
        plan = loaded

    out_str = (out_path or "").strip()
    dst: pathlib.Path | None = None
    if not dry_run:
        if not out_str:
            return {"error": "out_path is required and must end with '.skp'."}
        try:
            dst = pathlib.Path(out_str).expanduser().resolve()
        except OSError as exc:
            return {"error": f"Invalid out_path {out_path!r}: {exc}"}

        if dst.exists() and dst.is_dir():
            return {
                "error": f"out_path is a directory, not a .skp file: {dst}",
                "output_path": str(dst),
            }
        if dst.suffix.lower() != ".skp":
            ext = dst.suffix or "<none>"
            return {
                "error": f"out_path must have a '.skp' extension, got {ext!r}: {dst}",
                "output_path": str(dst),
            }
        if dst.exists() and not overwrite:
            return {
                "error": (
                    f"Refusing to overwrite existing file: {dst} (pass overwrite=True to replace it)."
                ),
                "output_path": str(dst),
            }
    elif out_str:
        try:
            dst = pathlib.Path(out_str).expanduser().resolve()
        except OSError as exc:
            return {"error": f"Invalid out_path {out_path!r}: {exc}"}

    normalized, errors = validate_build_plan(plan, plan_dir=plan_dir)
    if errors or normalized is None:
        return {
            "error": f"Invalid build plan ({len(errors)} error(s)): {errors[0]}",
            "validation_errors": errors,
        }

    # Count recursive placed instances and faces (definitions_order is child-before-parent)
    defs_by_name = normalized["definitions_by_name"]
    memo: dict[str, tuple[int, int]] = {}
    for def_name in normalized["definitions_order"]:
        spec = defs_by_name[def_name]
        f_cnt = len(spec["faces"])
        i_cnt = 0
        for child in spec["instances"]:
            cf, ci = memo[child["definition"]]
            f_cnt += cf
            i_cnt += 1 + ci
        memo[def_name] = (f_cnt, i_cnt)

    total_faces = len(normalized["faces"])
    total_instances = 0
    for inst in normalized["instances"]:
        cf, ci = memo[inst["definition"]]
        total_faces += cf
        total_instances += 1 + ci

    counts_summary = {
        "materials": len(normalized["materials"]),
        "tags": len(normalized["tags"]) + 1,  # includes Layer0
        "definitions": len(normalized["definitions_order"]),
        "shapes": normalized.get("shape_count", 0),
        "root_instances": len(normalized["instances"]),
        "total_instances": total_instances,
        "root_faces": len(normalized["faces"]),
        "total_faces": total_faces,
        "scenes": len(normalized["scenes"]),
    }

    weight = _plan_weight(normalized)
    part_reply: dict[str, Any] = {}
    if normalized["part_counts"]:
        counts_summary["parts"] = normalized["part_counts"]
    if normalized["notes"]:
        part_reply["notes"] = normalized["notes"]

    if dry_run:
        geom_check, warnings = _check_built_plan_geometry(normalized)
        warnings = [*weight_warning(weight), *normalized["part_warnings"], *warnings]
        res_dry: dict[str, Any] = {
            "status": "valid",
            "dry_run": True,
            "format": normalized["format"],
            "units": normalized["units"],
            "counts": counts_summary,
            "weight": weight,
            "geometry_check": geom_check,
            "warnings": warnings,
            **part_reply,
        }
        if dst is not None:
            res_dry["output_path"] = str(dst)
        return res_dry

    assert dst is not None
    fmt = normalized["format"]
    try:
        builder = create_builder_with_units(fmt, normalized["units"], normalized["attribute_dicts"])

        mat_ids: dict[str, int] = {}
        for m in normalized["materials"]:
            if m["texture"] is not None:
                tex = m["texture"]
                tex_kwargs: dict[str, Any] = {
                    # openskp up to 1.11.0 stores the whole path when no name is given.
                    "filename": pathlib.Path(tex["path"]).name,
                    "applied_width": tex["applied_width_in"],
                    "applied_height": tex["applied_height_in"],
                    "opacity": m["opacity"],
                    "attribute_dicts": m["attribute_dicts"],
                }
                if fmt == "vff" and m["rgba"] is not None:
                    tex_kwargs["average_color"] = m["rgba"]
                mat_ids[m["name"]] = builder.add_texture_material(
                    m["name"],
                    tex["path"],
                    **tex_kwargs,
                )
            else:
                mat_ids[m["name"]] = builder.add_material(
                    m["name"],
                    m["rgba"],
                    opacity=m["opacity"],
                    attribute_dicts=m["attribute_dicts"],
                )

        tag_ids: dict[str, int] = {}
        for t in normalized["tags"]:
            tag_ids[t["name"]] = builder.add_layer(
                t["name"],
                color=t["color"] if t["color"] is not None else (120, 120, 120),
                hidden=t["hidden"],
                attribute_dicts=t["attribute_dicts"],
            )

        def _emit_face(target: Any, f: dict[str, Any]) -> None:
            face_kwargs: dict[str, Any] = {}
            if f.get("front_uv") is not None:
                face_kwargs["front_uv"] = f["front_uv"]
            target.add_face(
                f["points"],
                material=mat_ids[f["material"]] if f["material"] is not None else None,
                back_material=(
                    mat_ids[f["back_material"]] if f["back_material"] is not None else None
                ),
                layer=tag_ids.get(f["tag"]) if f["tag"] is not None else None,
                hidden=f["hidden"],
                soft_edges=f["soft_edges"],
                smooth_edges=f["smooth_edges"],
                hidden_edges=f["hidden_edges"],
                auto_triangulate=f["auto_triangulate"],
                holes=f["holes"],
                attribute_dicts=f["attribute_dicts"],
                **face_kwargs,
            )

        def _emit_instance(target: Any, inst: dict[str, Any], def_map: dict[str, Any]) -> None:
            target.add_instance(
                def_map[inst["definition"]],
                name=inst["name"],
                translation=inst["translation"],
                matrix3x3=inst["matrix3x3"],
                material=mat_ids[inst["material"]] if inst["material"] is not None else None,
                layer=tag_ids.get(inst["tag"]) if inst["tag"] is not None else None,
                hidden=inst["hidden"],
                attribute_dicts=inst["attribute_dicts"],
            )

        def_builders: dict[str, Any] = {}
        for def_name in normalized["definitions_order"]:
            d_spec = defs_by_name[def_name]
            with builder.add_component_definition(
                d_spec["name"],
                is_group=d_spec["is_group"],
                always_faces_camera=d_spec["always_faces_camera"],
                shadows_face_sun=d_spec["shadows_face_sun"],
                attribute_dicts=d_spec["attribute_dicts"],
            ) as d_ctx:
                for f in d_spec["faces"]:
                    _emit_face(d_ctx, f)
                for inst in d_spec["instances"]:
                    _emit_instance(d_ctx, inst, def_builders)
            def_builders[def_name] = d_ctx

        for f in normalized["faces"]:
            _emit_face(builder, f)
        for inst in normalized["instances"]:
            _emit_instance(builder, inst, def_builders)

        planes: dict[Any, int] = {}
        for sc in normalized["scenes"]:
            cut_args: dict[str, Any] = {}
            if sc["cut"] is not None:
                if sc["cut"] not in planes:
                    normal, offset = sc["cut"]
                    # SketchUp keeps the side the normal points to. The plane is hidden, so that
                    # its frame does not cover the picture; it cuts all the same.
                    planes[sc["cut"]] = builder.add_section_plane(
                        tuple(v * offset for v in normal),
                        tuple(-v for v in normal),
                        name=sc["name"],
                        symbol=str(len(planes) + 1),
                        hidden=True,
                    )
                cut_args["section_plane"] = planes[sc["cut"]]
            hidden_layer_ids = [tag_ids[ht] for ht in sc["hidden_tags"] if ht in tag_ids]
            builder.add_scene(
                sc["name"],
                eye=sc["eye"],
                target=sc["target"],
                up=sc["up"],
                perspective=sc["perspective"],
                fov=sc["fov"],
                ortho_height=sc["ortho_height"],
                hidden_layers=hidden_layer_ids,
                **cut_args,
            )

        dst.parent.mkdir(parents=True, exist_ok=True)
        # Write via sibling temp file and atomic replace so failed writes never clobber dst
        fd, tmp_name = tempfile.mkstemp(prefix=".saie_build_", suffix=".skp", dir=str(dst.parent))
        os.close(fd)
        tmp_path = pathlib.Path(tmp_name)
        try:
            builder.save(str(tmp_path))
            os.replace(str(tmp_path), str(dst))
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        return {
            "error": f"Failed to write .skp file: {exc}",
            "output_path": str(dst),
        }

    geom_check, warnings = _check_built_plan_geometry(normalized)
    warnings = [*weight_warning(weight), *normalized["part_warnings"], *warnings]

    return {
        "status": "built",
        "output_path": str(dst),
        "size_bytes": dst.stat().st_size if dst.exists() else 0,
        "format": fmt,
        "units": normalized["units"],
        "counts": counts_summary,
        "weight": weight,
        "geometry_check": geom_check,
        "warnings": warnings,
        **part_reply,
    }
