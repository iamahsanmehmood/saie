"""core/file_mode.py — Offline SketchUp (.skp) inspection and export via OpenSKP.

Reads, inspects, quantifies, reports provenance for, and exports `.skp` files
directly from disk using OpenSKP's public API, without requiring SketchUp to be
running and without touching the WebSocket bridge.

All SketchUp geometry is stored internally in inches. Returned geometric values
are reported in millimeters / square meters / cubic meters (matching SAIE's mm
convention and standard construction takeoff units), alongside exact inch values
where useful for cross-checking against SketchUp's native C API.
"""

from __future__ import annotations

import dataclasses
import math
import pathlib
import struct
import zipfile
from collections import deque
from typing import Any

import mapbox_earcut
import numpy as np
import openskp
from openskp import model as openskp_model
from openskp.export import dae as openskp_dae
from openskp.export import dxf as openskp_dxf
from openskp.export import glb as openskp_glb
from openskp.export import ifc as openskp_ifc
from openskp.export import instanced_glb as openskp_instanced_glb
from openskp.export import kmz as openskp_kmz
from openskp.export import obj as openskp_obj
from openskp.export import stl as openskp_stl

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
    "ifc",
    "dae",
    "kmz",
    "dxf",
    "obj",
    "stl",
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


def file_info(path: str) -> dict[str, Any]:
    """Read high-level metadata, entity counts, bounds, and dictionaries from a ``.skp`` file."""
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

    # Lightweight format/GUID detection from provenance_report (skips geometry pools)
    file_format = "unknown"
    file_guid = ""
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
        "bounds_mm": bbox.to_mm_dict(),
        "bounds_in": bbox.to_in_dict(),
        "tags": [layer.name for layer in model.layers],
        "materials": [mat.name for mat in model.materials],
        "scenes": [page.name for page in model.pages],
        "attribute_dictionaries": _json_safe(model.attribute_dictionaries),
    }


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
) -> dict[str, Any]:
    """Return the paged hierarchy of groups and component instances in a ``.skp`` file."""
    if offset < 0:
        return {"error": f"offset must be >= 0, got {offset}"}
    if limit is not None and limit < 0:
        return {"error": f"limit must be >= 0, got {limit}"}
    if max_depth is not None and max_depth < 0:
        return {"error": f"max_depth must be >= 0, got {max_depth}"}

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
                    "transform": {
                        "position_mm": [
                            round(world_mat[9] * INCHES_TO_MM, 4),
                            round(world_mat[10] * INCHES_TO_MM, 4),
                            round(world_mat[11] * INCHES_TO_MM, 4),
                        ],
                        "world_matrix_mm": _matrix_to_4x4_mm(world_mat),
                        "local_matrix_mm": _matrix_to_4x4_mm(local_mat),
                    },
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
    page_nodes = all_nodes[offset:] if limit is None else all_nodes[offset : offset + limit]
    has_more = (offset + len(page_nodes) < total_count) if limit is not None else False

    return {
        "path": str(resolved),
        "nodes": page_nodes,
        "summary": {
            "total_nodes": total_count,
            "returned_nodes": len(page_nodes),
            "groups": total_groups,
            "components": total_components,
            "root_faces": len(model.root.faces),
            "root_edges": len(model.root.edges),
            "max_depth_seen": max(0, max_depth_seen) if total_groups + total_components > 0 else 0,
        },
        "page": {
            "offset": offset,
            "limit": limit,
            "returned": len(page_nodes),
            "total": total_count,
            "has_more": has_more,
        },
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


def file_quantities(
    path: str,
    include_hidden: bool = True,
) -> dict[str, Any]:
    """Compute builder takeoff totals across all placed geometry in a ``.skp`` file."""
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to parse .skp file."}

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


# ---------------------------------------------------------------------------
# Tool 5: file_export
# ---------------------------------------------------------------------------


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
    output_path: str = "",
    output_dir: str = "",
    units: str = "mm",
    textures: bool = False,
    instanced: bool = False,
    binary_stl: bool = True,
    latitude: float | None = None,
    longitude: float | None = None,
    heading: float = 0.0,
) -> dict[str, Any]:
    """Export a ``.skp`` file to GLB, IFC, DAE, KMZ, DXF, OBJ, or STL via OpenSKP."""
    fmt = (format or "").strip().lower().lstrip(".")
    if fmt not in SUPPORTED_EXPORT_FORMATS:
        return {
            "error": (
                f"Unsupported export format {format!r}. "
                f"Supported formats: {', '.join(SUPPORTED_EXPORT_FORMATS)}"
            )
        }

    if (latitude is None) != (longitude is None):
        return {"error": "Both latitude and longitude must be provided together for KMZ placement."}

    resolved, skp, _model, err = _open_and_parse(path)
    if err is not None or resolved is None or skp is None:
        return err or {"error": "Unable to parse .skp file."}

    dest = _resolve_export_destination(
        resolved, fmt, output_path=output_path, output_dir=output_dir
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    sidecars: list[str] = []

    try:
        if fmt == "glb":
            if units not in ("m", "mm"):
                return {"error": f"Invalid units {units!r} for GLB export; expected 'm' or 'mm'."}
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
            elif fmt == "dxf":
                openskp_dxf.export(scene, dest)
            elif fmt == "obj":
                openskp_obj.export(scene, dest, export_mtl=True)
                mtl_path = dest.parent / f"{dest.stem}.mtl"
                if mtl_path.exists():
                    sidecars.append(str(mtl_path.resolve()))
            elif fmt == "stl":
                scale = 1000.0 if units == "mm" else 1.0
                openskp_stl.export(scene, dest, binary=binary_stl, scale=scale)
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
