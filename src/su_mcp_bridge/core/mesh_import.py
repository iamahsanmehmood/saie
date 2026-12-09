"""core/mesh_import.py — Offline GLB / OBJ mesh importer writing .skp components via OpenSKP.

Reads glTF 2.0 binary (``.glb``) or Wavefront OBJ (``.obj`` + optional ``.mtl``)
meshes directly in Python/NumPy with zero extra third-party dependencies, converts
coordinates to millimeters (with explicit assumed-unit reporting and override),
places the component origin at the bottom centre, merges coplanar same-material
triangles into clean polygonal faces, softens/smooths shared edges whose dihedral
angle is within a configurable threshold, preserves material names and colours,
and writes a single SketchUp component ``.skp`` via OpenSKP's public writer.

Never overwrites an existing output file unless ``overwrite=True``.
"""

from __future__ import annotations

import base64
import contextlib
import json
import math
import os
import pathlib
import struct
import tempfile
import urllib.parse
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np
import openskp

from su_mcp_bridge.core.file_mode import INCHES_TO_MM

SUPPORTED_MESH_EXTENSIONS: tuple[str, ...] = (".glb", ".gltf", ".obj")

_UNIT_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": INCHES_TO_MM,
    "ft": INCHES_TO_MM * 12.0,
}

# Assumed default input units when `input_units="auto"`.
# glTF 2.0 mandates 1 unit = 1 meter; OBJ has no unit header so meters is assumed.
_DEFAULT_ASSUMED_UNITS: dict[str, str] = {
    ".glb": "m",
    ".gltf": "m",
    ".obj": "m",
}

# Default up-axis when `up_axis="auto"`: glTF 2.0 mandates Y-up; OBJ defaults to Z-up.
_DEFAULT_UP_AXIS: dict[str, str] = {
    ".glb": "y",
    ".gltf": "y",
    ".obj": "z",
}

_GLB_MAGIC = b"glTF"
_GLB_CHUNK_JSON = 0x4E4F534A
_GLB_CHUNK_BIN = 0x004E4942

_GLTF_COMP_DTYPE: dict[int, np.dtype[Any]] = {
    5120: np.dtype("<i1"),  # BYTE
    5121: np.dtype("<u1"),  # UNSIGNED_BYTE
    5122: np.dtype("<i2"),  # SHORT
    5123: np.dtype("<u2"),  # UNSIGNED_SHORT
    5125: np.dtype("<u4"),  # UNSIGNED_INT
    5126: np.dtype("<f4"),  # FLOAT
}

_GLTF_TYPE_COUNT: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


@dataclass(frozen=True)
class _MeshMaterial:
    name: str
    rgba: tuple[int, int, int, int]
    opacity: float | None = None


@dataclass
class _RawMesh:
    """Intermediate triangle soup before unit scaling / merging."""

    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    tri_materials: list[str | None]
    materials: dict[str, _MeshMaterial]
    warnings: list[str]


# ---------------------------------------------------------------------------
# Transform helpers for glTF 2.0 scene graph
# ---------------------------------------------------------------------------


def _quat_to_mat4(q: list[float]) -> np.ndarray:
    x, y, z, w = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    n = math.sqrt(x * x + y * y + z * z + w * w)
    if n > 1e-12:
        x, y, z, w = x / n, y / n, z / n, w / n
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return np.array(
        [
            [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy), 0.0],
            [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx), 0.0],
            [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy), 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def _node_local_matrix(node: dict[str, Any]) -> np.ndarray:
    if "matrix" in node and isinstance(node["matrix"], list) and len(node["matrix"]) == 16:
        # glTF matrices are column-major
        return np.array(node["matrix"], dtype=np.float64).reshape((4, 4), order="F")
    mat = np.eye(4, dtype=np.float64)
    if "translation" in node and len(node["translation"]) == 3:
        t = node["translation"]
        t_mat = np.eye(4, dtype=np.float64)
        t_mat[0, 3], t_mat[1, 3], t_mat[2, 3] = float(t[0]), float(t[1]), float(t[2])
        mat = mat @ t_mat
    if "rotation" in node and len(node["rotation"]) == 4:
        mat = mat @ _quat_to_mat4(node["rotation"])
    if "scale" in node and len(node["scale"]) == 3:
        s = node["scale"]
        s_mat = np.diag([float(s[0]), float(s[1]), float(s[2]), 1.0])
        mat = mat @ s_mat
    return mat


_UNSUPPORTED_GLTF_EXTENSIONS: dict[str, str] = {
    "KHR_draco_mesh_compression": "Draco mesh compression",
    "EXT_meshopt_compression": "meshopt buffer compression",
}


def _validate_gltf_features(gltf: dict[str, Any]) -> None:
    """Refuse unsupported glTF features (Draco, meshopt, skins, morph targets) with clear errors."""
    for ext_name in gltf.get("extensionsRequired") or []:
        if ext_name in _UNSUPPORTED_GLTF_EXTENSIONS:
            label = _UNSUPPORTED_GLTF_EXTENSIONS[ext_name]
            raise ValueError(
                f"Unsupported glTF extension {ext_name!r} ({label}). "
                "Decompress to standard uncompressed glTF/GLB before importing."
            )

    for bv in gltf.get("bufferViews") or []:
        if isinstance(bv, dict):
            bv_exts = bv.get("extensions") or {}
            for ext_name, label in _UNSUPPORTED_GLTF_EXTENSIONS.items():
                if ext_name in bv_exts:
                    raise ValueError(
                        f"Unsupported glTF extension {ext_name!r} ({label}) on bufferView. "
                        "Decompress to standard uncompressed glTF/GLB before importing."
                    )

    if gltf.get("skins"):
        raise ValueError(
            "Unsupported glTF feature: skinned/rigged meshes ('skins'). "
            "Bake geometry to a static mesh before importing."
        )
    for node in gltf.get("nodes") or []:
        if isinstance(node, dict) and node.get("skin") is not None:
            raise ValueError(
                "Unsupported glTF feature: skinned/rigged node ('skin'). "
                "Bake geometry to a static mesh before importing."
            )

    for mesh in gltf.get("meshes") or []:
        if not isinstance(mesh, dict):
            continue
        for prim in mesh.get("primitives") or []:
            if not isinstance(prim, dict):
                continue
            p_exts = prim.get("extensions") or {}
            for ext_name, label in _UNSUPPORTED_GLTF_EXTENSIONS.items():
                if ext_name in p_exts:
                    raise ValueError(
                        f"Unsupported glTF extension {ext_name!r} ({label}) on primitive. "
                        "Decompress to standard uncompressed glTF/GLB before importing."
                    )
            if prim.get("targets"):
                raise ValueError(
                    "Unsupported glTF feature: morph targets ('targets'). "
                    "Apply/bake morph targets to a static mesh before importing."
                )


def _read_gltf_accessor(
    gltf: dict[str, Any],
    buffers: list[bytes],
    accessor_idx: int,
) -> np.ndarray:
    accessors = gltf.get("accessors", [])
    buffer_views = gltf.get("bufferViews", [])
    if not (0 <= accessor_idx < len(accessors)):
        raise ValueError(f"glTF accessor index out of range: {accessor_idx}")
    acc = accessors[accessor_idx]
    bv_idx = acc.get("bufferView")
    if bv_idx is None or not (0 <= bv_idx < len(buffer_views)):
        raise ValueError(f"glTF accessor {accessor_idx} has missing or invalid bufferView")
    bv = buffer_views[bv_idx]
    buf_idx = int(bv.get("buffer", 0))
    if not (0 <= buf_idx < len(buffers)):
        raise ValueError(f"glTF bufferView {bv_idx} references out-of-range buffer {buf_idx}")
    bin_chunk = buffers[buf_idx]

    comp_type = int(acc["componentType"])
    if comp_type not in _GLTF_COMP_DTYPE:
        raise ValueError(f"Unsupported glTF accessor componentType: {comp_type}")
    dtype = _GLTF_COMP_DTYPE[comp_type]

    acc_type = str(acc["type"])
    if acc_type not in _GLTF_TYPE_COUNT:
        raise ValueError(f"Unsupported glTF accessor type: {acc_type}")
    num_comp = _GLTF_TYPE_COUNT[acc_type]
    count = int(acc["count"])

    base_offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    elem_bytes = dtype.itemsize * num_comp
    stride = int(bv.get("byteStride") or elem_bytes)
    if stride < elem_bytes:
        raise ValueError(f"Invalid glTF byteStride {stride} < element size {elem_bytes}")
    end_offset = base_offset + (count - 1) * stride + elem_bytes if count > 0 else base_offset
    if end_offset > len(bin_chunk):
        raise ValueError("glTF accessor extends past buffer length")

    if count == 0:
        return np.zeros((0, num_comp), dtype=dtype) if num_comp > 1 else np.zeros((0,), dtype=dtype)

    if stride == elem_bytes:
        arr = np.frombuffer(bin_chunk, dtype=dtype, count=count * num_comp, offset=base_offset)
        return arr.reshape((count, num_comp)) if num_comp > 1 else arr.copy()

    # Strided interleaved buffer view
    out = np.empty((count, num_comp), dtype=dtype)
    for i in range(count):
        off = base_offset + i * stride
        out[i] = np.frombuffer(bin_chunk, dtype=dtype, count=num_comp, offset=off)
    return out[:, 0] if num_comp == 1 else out


def _parse_gltf_document(gltf: dict[str, Any], buffers: list[bytes]) -> _RawMesh:
    """Parse a decoded glTF 2.0 JSON dict + binary buffer list into a world-space triangle soup."""
    _validate_gltf_features(gltf)

    warnings: list[str] = []

    # Parse materials
    materials: dict[str, _MeshMaterial] = {}
    mat_names_by_idx: dict[int, str] = {}
    for idx, m in enumerate(gltf.get("materials", [])):
        if not isinstance(m, dict):
            continue
        raw_name = str(m.get("name") or f"Material_{idx}").strip() or f"Material_{idx}"
        name = raw_name
        suffix = 1
        while name in materials:
            suffix += 1
            name = f"{raw_name}_{suffix}"
        pbr = m.get("pbrMetallicRoughness") or {}
        if isinstance(pbr, dict) and pbr.get("baseColorTexture") is not None:
            warnings.append(
                f"Material {name!r} uses a baseColorTexture; image textures are not "
                "embedded by file_import_mesh (only material name and baseColorFactor colour are kept)."
            )
        bcf = pbr.get("baseColorFactor", [1.0, 1.0, 1.0, 1.0])
        if not isinstance(bcf, list) or len(bcf) < 3:
            bcf = [1.0, 1.0, 1.0, 1.0]
        r = max(0, min(255, int(round(float(bcf[0]) * 255.0))))
        g = max(0, min(255, int(round(float(bcf[1]) * 255.0))))
        b = max(0, min(255, int(round(float(bcf[2]) * 255.0))))
        alpha_f = max(0.0, min(1.0, float(bcf[3]) if len(bcf) >= 4 else 1.0))
        a = int(round(alpha_f * 255.0))
        opacity = round(alpha_f, 4) if alpha_f < 0.999 else None
        materials[name] = _MeshMaterial(name=name, rgba=(r, g, b, a), opacity=opacity)
        mat_names_by_idx[idx] = name

    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    tri_materials: list[str | None] = []

    meshes = gltf.get("meshes", [])
    nodes = gltf.get("nodes", [])

    def _emit_mesh(mesh_idx: int, world_mat: np.ndarray) -> None:
        if not (0 <= mesh_idx < len(meshes)):
            return
        mesh = meshes[mesh_idx]
        det3 = float(np.linalg.det(world_mat[:3, :3]))
        flip_winding = det3 < 0.0

        for prim in mesh.get("primitives", []):
            mode = int(prim.get("mode", 4))
            if mode != 4:
                warnings.append(f"Skipped non-triangle glTF primitive (mode={mode})")
                continue
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos = _read_gltf_accessor(gltf, buffers, int(attrs["POSITION"])).astype(np.float64)
            if pos.ndim != 2 or pos.shape[1] != 3 or len(pos) == 0:
                continue

            # Apply world 4x4 transform: p' = R @ p + t
            rot_scale = world_mat[:3, :3]
            trans = world_mat[:3, 3]
            world_pos = pos @ rot_scale.T + trans

            base_v = len(vertices)
            for row in world_pos:
                vertices.append((float(row[0]), float(row[1]), float(row[2])))

            if "indices" in prim and prim["indices"] is not None:
                idx_arr = _read_gltf_accessor(gltf, buffers, int(prim["indices"])).astype(np.int64)
            else:
                idx_arr = np.arange(len(pos), dtype=np.int64)

            mat_idx = prim.get("material")
            mat_name = mat_names_by_idx.get(int(mat_idx)) if mat_idx is not None else None

            n_tris = len(idx_arr) // 3
            for t in range(n_tris):
                i0 = int(idx_arr[3 * t])
                i1 = int(idx_arr[3 * t + 1])
                i2 = int(idx_arr[3 * t + 2])
                if not (0 <= i0 < len(pos) and 0 <= i1 < len(pos) and 0 <= i2 < len(pos)):
                    continue
                if flip_winding:
                    triangles.append((base_v + i0, base_v + i2, base_v + i1))
                else:
                    triangles.append((base_v + i0, base_v + i1, base_v + i2))
                tri_materials.append(mat_name)

    def _walk_node(node_idx: int, parent_mat: np.ndarray, visited: set[int]) -> None:
        if node_idx in visited or not (0 <= node_idx < len(nodes)):
            return
        visited.add(node_idx)
        node = nodes[node_idx]
        world = parent_mat @ _node_local_matrix(node)
        if "mesh" in node and node["mesh"] is not None:
            _emit_mesh(int(node["mesh"]), world)
        for child_idx in node.get("children", []):
            _walk_node(int(child_idx), world, visited)
        visited.discard(node_idx)

    scenes = gltf.get("scenes", [])
    if scenes:
        scene_idx = int(gltf.get("scene", 0))
        if not (0 <= scene_idx < len(scenes)):
            scene_idx = 0
        root_nodes = scenes[scene_idx].get("nodes", [])
        for r_idx in root_nodes:
            _walk_node(int(r_idx), np.eye(4, dtype=np.float64), set())
    elif nodes:
        child_set = {int(c) for n in nodes for c in n.get("children", [])}
        for i in range(len(nodes)):
            if i not in child_set:
                _walk_node(i, np.eye(4, dtype=np.float64), set())
    else:
        for m_idx in range(len(meshes)):
            _emit_mesh(m_idx, np.eye(4, dtype=np.float64))

    return _RawMesh(
        vertices=vertices,
        triangles=triangles,
        tri_materials=tri_materials,
        materials=materials,
        warnings=warnings,
    )


def _read_glb(path: pathlib.Path) -> _RawMesh:
    """Parse a glTF 2.0 binary (``.glb``) file into a world-space triangle soup."""
    raw = path.read_bytes()
    if len(raw) < 12:
        raise ValueError("File is too short to be a valid GLB container")
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != _GLB_MAGIC:
        raise ValueError(f"Invalid GLB magic header: {magic!r}")
    if version != 2:
        raise ValueError(f"Unsupported GLB version: {version} (expected 2)")
    if total_len > len(raw):
        raise ValueError(f"Truncated GLB file: header declares {total_len} bytes, got {len(raw)}")

    offset = 12
    json_bytes: bytes | None = None
    bin_bytes = b""
    while offset + 8 <= total_len:
        chunk_len, chunk_type = struct.unpack_from("<II", raw, offset)
        offset += 8
        if offset + chunk_len > total_len:
            raise ValueError("Truncated GLB chunk")
        chunk_data = raw[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == _GLB_CHUNK_JSON and json_bytes is None:
            json_bytes = chunk_data
        elif chunk_type == _GLB_CHUNK_BIN and not bin_bytes:
            bin_bytes = chunk_data

    if json_bytes is None:
        raise ValueError("GLB file is missing its JSON chunk")
    gltf = json.loads(json_bytes.decode("utf-8"))
    if not isinstance(gltf, dict):
        raise ValueError("GLB JSON chunk must be an object")

    return _parse_gltf_document(gltf, [bin_bytes])


def _read_gltf(path: pathlib.Path) -> _RawMesh:
    """Parse a glTF 2.0 JSON (``.gltf``) file and its companion ``.bin`` / data-URI buffers."""
    gltf = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(gltf, dict):
        raise ValueError("glTF JSON root must be an object")

    base_dir = path.parent.resolve()
    buffers: list[bytes] = []
    for idx, buf in enumerate(gltf.get("buffers") or []):
        if not isinstance(buf, dict):
            raise ValueError(f"Invalid glTF buffer entry at index {idx}")
        uri = buf.get("uri")
        if not isinstance(uri, str) or not uri:
            raise ValueError(f"glTF buffer {idx} is missing a 'uri'")
        if uri.startswith("data:"):
            comma = uri.find(",")
            if comma < 0:
                raise ValueError(f"Malformed data URI in glTF buffer {idx}")
            meta = uri[:comma]
            payload = uri[comma + 1 :]
            if ";base64" in meta:
                buffers.append(base64.b64decode(payload))
            else:
                buffers.append(urllib.parse.unquote_to_bytes(payload))
        else:
            rel = urllib.parse.unquote(uri)
            cand = (base_dir / rel).resolve()
            if not cand.is_relative_to(base_dir):
                raise ValueError(f"Refusing glTF buffer URI outside source folder: {uri!r}")
            if not cand.is_file():
                raise ValueError(f"glTF buffer file not found: {cand}")
            buffers.append(cand.read_bytes())

    return _parse_gltf_document(gltf, buffers)


# ---------------------------------------------------------------------------
# Wavefront OBJ (+ MTL) reader
# ---------------------------------------------------------------------------


def _parse_mtl(mtl_path: pathlib.Path, materials: dict[str, _MeshMaterial]) -> None:
    if not mtl_path.is_file():
        return
    try:
        lines = mtl_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return

    cur_name: str | None = None
    cur_rgb: tuple[int, int, int] = (204, 204, 204)
    cur_alpha: float = 1.0

    def _flush() -> None:
        if cur_name is None:
            return
        a = max(0, min(255, int(round(cur_alpha * 255.0))))
        op = round(cur_alpha, 4) if cur_alpha < 0.999 else None
        materials[cur_name] = _MeshMaterial(
            name=cur_name,
            rgba=(cur_rgb[0], cur_rgb[1], cur_rgb[2], a),
            opacity=op,
        )

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        key = parts[0].lower()
        if key == "newmtl" and len(parts) >= 2:
            _flush()
            cur_name = line[len(parts[0]) :].strip()
            cur_rgb = (204, 204, 204)
            cur_alpha = 1.0
        elif key == "kd" and len(parts) >= 4 and cur_name is not None:
            with contextlib.suppress(ValueError):
                r = max(0, min(255, int(round(float(parts[1]) * 255.0))))
                g = max(0, min(255, int(round(float(parts[2]) * 255.0))))
                b = max(0, min(255, int(round(float(parts[3]) * 255.0))))
                cur_rgb = (r, g, b)
        elif key == "d" and len(parts) >= 2 and cur_name is not None:
            with contextlib.suppress(ValueError):
                cur_alpha = max(0.0, min(1.0, float(parts[1])))
        elif key == "tr" and len(parts) >= 2 and cur_name is not None:
            with contextlib.suppress(ValueError):
                cur_alpha = max(0.0, min(1.0, 1.0 - float(parts[1])))
    _flush()


def _read_obj(path: pathlib.Path) -> _RawMesh:
    """Parse a Wavefront OBJ file (plus referenced ``.mtl`` files) into a triangle soup."""
    text = path.read_text(encoding="utf-8", errors="replace")
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    tri_materials: list[str | None] = []
    materials: dict[str, _MeshMaterial] = {}
    warnings: list[str] = []
    current_mat: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        cmd = parts[0]
        if cmd == "v" and len(parts) >= 4:
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError:
                continue
            if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
                vertices.append((x, y, z))
        elif cmd == "mtllib" and len(parts) >= 2:
            mtl_rel = line[len("mtllib") :].strip()
            mtl_file = path.parent / mtl_rel
            if mtl_file.is_file():
                _parse_mtl(mtl_file, materials)
            else:
                for token in parts[1:]:
                    cand = path.parent / token
                    if cand.is_file():
                        _parse_mtl(cand, materials)
        elif cmd == "usemtl" and len(parts) >= 2:
            current_mat = line[len("usemtl") :].strip()
            if current_mat and current_mat not in materials:
                materials[current_mat] = _MeshMaterial(
                    name=current_mat, rgba=(180, 180, 180, 255), opacity=None
                )
        elif cmd == "f" and len(parts) >= 4:
            n_verts = len(vertices)
            face_indices: list[int] = []
            valid = True
            for tok in parts[1:]:
                idx_str = tok.split("/")[0]
                try:
                    raw_idx = int(idx_str)
                except ValueError:
                    valid = False
                    break
                idx = raw_idx - 1 if raw_idx > 0 else n_verts + raw_idx
                if not (0 <= idx < n_verts):
                    valid = False
                    break
                face_indices.append(idx)
            if not valid or len(face_indices) < 3:
                continue
            # Fan-triangulate N-gons so coplanar merging & softening operate uniformly
            v0 = face_indices[0]
            for i in range(1, len(face_indices) - 1):
                triangles.append((v0, face_indices[i], face_indices[i + 1]))
                tri_materials.append(current_mat)

    return _RawMesh(
        vertices=vertices,
        triangles=triangles,
        tri_materials=tri_materials,
        materials=materials,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Geometry normalization, welding, coplanar merging, and edge softening
# ---------------------------------------------------------------------------


def _tri_normal_and_area(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
) -> tuple[tuple[float, float, float], float]:
    e1x, e1y, e1z = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    e2x, e2y, e2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = e1y * e2z - e1z * e2y
    cy = e1z * e2x - e1x * e2z
    cz = e1x * e2y - e1y * e2x
    mag = math.sqrt(cx * cx + cy * cy + cz * cz)
    if mag <= 1e-12:
        return (0.0, 0.0, 0.0), 0.0
    return (cx / mag, cy / mag, cz / mag), 0.5 * mag


def _weld_vertices_mm(
    raw_verts_mm: list[tuple[float, float, float]],
    raw_tris: list[tuple[int, int, int]],
    raw_mats: list[str | None],
    weld_tol_mm: float = 1e-3,
) -> tuple[
    list[tuple[float, float, float]],
    list[tuple[int, int, int]],
    list[str | None],
]:
    """Quantize coincident vertices within *weld_tol_mm* and discard degenerate triangles."""
    inv = 1.0 / weld_tol_mm
    key_to_vid: dict[tuple[int, int, int], int] = {}
    welded_verts: list[tuple[float, float, float]] = []
    old_to_new: list[int] = []

    for x, y, z in raw_verts_mm:
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            old_to_new.append(-1)
            continue
        k = (round(x * inv), round(y * inv), round(z * inv))
        vid = key_to_vid.get(k)
        if vid is None:
            vid = len(welded_verts)
            key_to_vid[k] = vid
            welded_verts.append((x, y, z))
        old_to_new.append(vid)

    clean_tris: list[tuple[int, int, int]] = []
    clean_mats: list[str | None] = []
    seen_tris: set[tuple[int, int, int]] = set()
    for (a, b, c), m in zip(raw_tris, raw_mats, strict=True):
        na, nb, nc = old_to_new[a], old_to_new[b], old_to_new[c]
        if na < 0 or nb < 0 or nc < 0:
            continue
        if na == nb or nb == nc or nc == na:
            continue
        canon = min((na, nb, nc), (nb, nc, na), (nc, na, nb))
        if canon in seen_tris:
            continue
        _n, area = _tri_normal_and_area(welded_verts[na], welded_verts[nb], welded_verts[nc])
        if area <= 1e-6:
            continue
        seen_tris.add(canon)
        clean_tris.append((na, nb, nc))
        clean_mats.append(m)

    return welded_verts, clean_tris, clean_mats


def _loop_signed_area_along_normal(
    loop: list[int],
    verts: list[tuple[float, float, float]],
    normal: tuple[float, float, float],
) -> float:
    if len(loop) < 3:
        return 0.0
    p0 = verts[loop[0]]
    sx = sy = sz = 0.0
    for i in range(1, len(loop) - 1):
        p1 = verts[loop[i]]
        p2 = verts[loop[i + 1]]
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        sx += ay * bz - az * by
        sy += az * bx - ax * bz
        sz += ax * by - ay * bx
    return 0.5 * (sx * normal[0] + sy * normal[1] + sz * normal[2])


def _simplify_collinear_loop(
    loop: list[int],
    verts: list[tuple[float, float, float]],
    pinned_vertices: set[int],
) -> list[int]:
    """Drop redundant collinear vertices along straight edges unless pinned by another face."""
    pts = list(loop)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        n = len(pts)
        keep: list[int] = []
        for i in range(n):
            v_prev = pts[(i - 1) % n]
            v_cur = pts[i]
            v_next = pts[(i + 1) % n]
            if v_cur in pinned_vertices:
                keep.append(v_cur)
                continue
            p_prev, p_cur, p_next = verts[v_prev], verts[v_cur], verts[v_next]
            d1x, d1y, d1z = p_cur[0] - p_prev[0], p_cur[1] - p_prev[1], p_cur[2] - p_prev[2]
            d2x, d2y, d2z = p_next[0] - p_cur[0], p_next[1] - p_cur[1], p_next[2] - p_cur[2]
            l1 = math.sqrt(d1x * d1x + d1y * d1y + d1z * d1z)
            l2 = math.sqrt(d2x * d2x + d2y * d2y + d2z * d2z)
            if l1 <= 1e-9 or l2 <= 1e-9:
                changed = True
                continue
            cx = d1y * d2z - d1z * d2y
            cy = d1z * d2x - d1x * d2z
            cz = d1x * d2y - d1y * d2x
            sin_theta = math.sqrt(cx * cx + cy * cy + cz * cz) / (l1 * l2)
            dot_val = (d1x * d2x + d1y * d2y + d1z * d2z) / (l1 * l2)
            if sin_theta < 1e-3 and dot_val > 0.0:
                changed = True
                continue
            keep.append(v_cur)
        pts = keep
    return pts


@dataclass
class _MergedFace:
    outer: list[int]
    holes: list[list[int]]
    normal: tuple[float, float, float]
    material: str | None


def _merge_coplanar_triangles(
    verts: list[tuple[float, float, float]],
    tris: list[tuple[int, int, int]],
    tri_mats: list[str | None],
    *,
    merge_coplanar: bool,
    coplanar_angle_deg: float,
    plane_tol_mm: float = 0.05,
) -> list[_MergedFace]:
    """Merge edge-adjacent coplanar same-material triangles into polygonal faces."""
    tri_normals: list[tuple[float, float, float]] = []
    for a, b, c in tris:
        n, _ = _tri_normal_and_area(verts[a], verts[b], verts[c])
        tri_normals.append(n)

    if not merge_coplanar:
        return [
            _MergedFace(outer=[a, b, c], holes=[], normal=tri_normals[i], material=tri_mats[i])
            for i, (a, b, c) in enumerate(tris)
        ]

    cos_thresh = math.cos(math.radians(coplanar_angle_deg))

    # Build directed half-edge map: (u, v) -> list of triangle indices
    half_edge_to_tris: dict[tuple[int, int], list[int]] = {}
    for ti, (a, b, c) in enumerate(tris):
        for u, v in ((a, b), (b, c), (c, a)):
            half_edge_to_tris.setdefault((u, v), []).append(ti)

    # Region-grow planar patches from each unvisited seed triangle against the seed
    # plane (prevents curved high-segment surfaces from chain-merging across small angles).
    visited = [False] * len(tris)
    raw_faces: list[_MergedFace] = []

    for start in range(len(tris)):
        if visited[start]:
            continue
        n_seed = tri_normals[start]
        p_seed = verts[tris[start][0]]
        m_seed = tri_mats[start]
        comp: list[int] = []
        q: deque[int] = deque([start])
        visited[start] = True
        while q:
            cur = q.popleft()
            comp.append(cur)
            ca, cb, cc = tris[cur]
            for u, v in ((ca, cb), (cb, cc), (cc, ca)):
                for nxt in half_edge_to_tris.get((v, u), ()):
                    if visited[nxt] or tri_mats[nxt] != m_seed:
                        continue
                    nn = tri_normals[nxt]
                    dot = n_seed[0] * nn[0] + n_seed[1] * nn[1] + n_seed[2] * nn[2]
                    if dot < cos_thresh:
                        continue
                    on_plane = True
                    for vid in tris[nxt]:
                        pv = verts[vid]
                        dist = abs(
                            (pv[0] - p_seed[0]) * n_seed[0]
                            + (pv[1] - p_seed[1]) * n_seed[1]
                            + (pv[2] - p_seed[2]) * n_seed[2]
                        )
                        if dist > plane_tol_mm:
                            on_plane = False
                            break
                    if on_plane:
                        visited[nxt] = True
                        q.append(nxt)

        if len(comp) == 1:
            t0 = comp[0]
            a, b, c = tris[t0]
            raw_faces.append(
                _MergedFace(
                    outer=[a, b, c], holes=[], normal=tri_normals[t0], material=tri_mats[t0]
                )
            )
            continue

        # Average area-weighted normal for the patch
        nx = ny = nz = 0.0
        for ti in comp:
            a, b, c = tris[ti]
            n_t, area_t = _tri_normal_and_area(verts[a], verts[b], verts[c])
            nx += n_t[0] * area_t
            ny += n_t[1] * area_t
            nz += n_t[2] * area_t
        nmag = math.sqrt(nx * nx + ny * ny + nz * nz)
        patch_normal = (nx / nmag, ny / nmag, nz / nmag) if nmag > 1e-12 else tri_normals[start]

        # Cancel opposite interior half-edges
        edge_counts: dict[tuple[int, int], int] = {}
        for ti in comp:
            a, b, c = tris[ti]
            for u, v in ((a, b), (b, c), (c, a)):
                if edge_counts.get((v, u), 0) > 0:
                    edge_counts[(v, u)] -= 1
                    if edge_counts[(v, u)] == 0:
                        del edge_counts[(v, u)]
                else:
                    edge_counts[(u, v)] = edge_counts.get((u, v), 0) + 1

        # Build simple boundary loops (fallback to individual tris on non-manifold pinch vertices)
        out_map: dict[int, list[int]] = {}
        simple = True
        for (u, v), cnt in edge_counts.items():
            if cnt != 1:
                simple = False
                break
            out_map.setdefault(u, []).append(v)
        if simple and any(len(vs) != 1 for vs in out_map.values()):
            simple = False

        loops: list[list[int]] = []
        if simple:
            remaining = {u: vs[0] for u, vs in out_map.items()}
            while remaining:
                u0 = next(iter(remaining))
                loop = [u0]
                cur = remaining.pop(u0)
                while cur != u0:
                    if cur not in remaining:
                        simple = False
                        break
                    loop.append(cur)
                    cur = remaining.pop(cur)
                if not simple or len(loop) < 3:
                    simple = False
                    break
                loops.append(loop)

        if not simple or not loops:
            for ti in comp:
                a, b, c = tris[ti]
                raw_faces.append(
                    _MergedFace(
                        outer=[a, b, c], holes=[], normal=tri_normals[ti], material=tri_mats[ti]
                    )
                )
            continue

        # Identify outer loop (positive signed area) vs hole loops (negative signed area)
        signed = [(lp, _loop_signed_area_along_normal(lp, verts, patch_normal)) for lp in loops]
        pos_loops = [(lp, a) for lp, a in signed if a > 0.0]
        neg_loops = [lp for lp, a in signed if a < 0.0]
        if len(pos_loops) != 1:
            # Multiple disjoint outer loops or degenerate — fall back safely to triangles
            for ti in comp:
                a, b, c = tris[ti]
                raw_faces.append(
                    _MergedFace(
                        outer=[a, b, c], holes=[], normal=tri_normals[ti], material=tri_mats[ti]
                    )
                )
            continue

        # Verify strict planarity compatible with OpenSKP's writer (~1e-6 inch tolerance);
        # slightly warped artist/float32 quads fall back cleanly to triangles whose interior
        # diagonals are then softened+smoothed by _find_soft_edges.
        all_vids = list(pos_loops[0][0])
        for h in neg_loops:
            all_vids.extend(h)
        if len(all_vids) > 3:
            pts_m = [verts[vid] for vid in all_vids]
            inv_n = 1.0 / len(pts_m)
            cx = sum(p[0] for p in pts_m) * inv_n
            cy = sum(p[1] for p in pts_m) * inv_n
            cz = sum(p[2] for p in pts_m) * inv_n
            # Compute Newell normal of the outer loop (matches OpenSKP's fitted plane)
            ol = pos_loops[0][0]
            nnx = nny = nnz = 0.0
            k_ol = len(ol)
            for idx_i in range(k_ol):
                pa = verts[ol[idx_i]]
                pb = verts[ol[(idx_i + 1) % k_ol]]
                nnx += (pa[1] - pb[1]) * (pa[2] + pb[2])
                nny += (pa[2] - pb[2]) * (pa[0] + pb[0])
                nnz += (pa[0] - pb[0]) * (pa[1] + pb[1])
            nlen = math.sqrt(nnx * nnx + nny * nny + nnz * nnz)
            if nlen <= 1e-12:
                strict_planar = False
            else:
                ux, uy, uz = nnx / nlen, nny / nlen, nnz / nlen
                # 5e-7 inches = 1.27e-5 mm (strictly inside OpenSKP's ~1e-6 inch check)
                max_dev_mm = 5.0e-7 * INCHES_TO_MM
                strict_planar = all(
                    abs((p[0] - cx) * ux + (p[1] - cy) * uy + (p[2] - cz) * uz) <= max_dev_mm
                    for p in pts_m
                )
            if not strict_planar:
                for ti in comp:
                    a, b, c = tris[ti]
                    raw_faces.append(
                        _MergedFace(
                            outer=[a, b, c],
                            holes=[],
                            normal=tri_normals[ti],
                            material=tri_mats[ti],
                        )
                    )
                continue

        raw_faces.append(
            _MergedFace(
                outer=pos_loops[0][0],
                holes=neg_loops,
                normal=patch_normal,
                material=tri_mats[start],
            )
        )

    # Pin any vertex where >2 distinct undirected edges meet across all merged faces
    # so simplifying collinear points never introduces T-junctions on adjacent faces.
    vertex_neighbors: dict[int, set[int]] = {}
    for mf in raw_faces:
        for lp in [mf.outer, *mf.holes]:
            k = len(lp)
            for i in range(k):
                u, v = lp[i], lp[(i + 1) % k]
                vertex_neighbors.setdefault(u, set()).add(v)
                vertex_neighbors.setdefault(v, set()).add(u)
    pinned = {vid for vid, nbrs in vertex_neighbors.items() if len(nbrs) > 2}

    for mf in raw_faces:
        mf.outer = _simplify_collinear_loop(mf.outer, verts, pinned)
        mf.holes = [_simplify_collinear_loop(h, verts, pinned) for h in mf.holes]

    return raw_faces


def _find_soft_edges(
    faces: list[_MergedFace],
    soften_angle_deg: float,
) -> list[tuple[int, int]]:
    """Return undirected vertex-ID edge pairs whose adjacent face dihedral <= *soften_angle_deg*."""
    if soften_angle_deg <= 0.0:
        return []
    cos_thresh = math.cos(math.radians(soften_angle_deg))

    edge_to_faces: dict[tuple[int, int], list[int]] = {}
    for fi, mf in enumerate(faces):
        for lp in [mf.outer, *mf.holes]:
            k = len(lp)
            for i in range(k):
                u, v = lp[i], lp[(i + 1) % k]
                ekey = (u, v) if u < v else (v, u)
                edge_to_faces.setdefault(ekey, []).append(fi)

    soft_edges: list[tuple[int, int]] = []
    for ekey, fids in edge_to_faces.items():
        if len(fids) != 2:
            continue
        n0 = faces[fids[0]].normal
        n1 = faces[fids[1]].normal
        dot = max(-1.0, min(1.0, n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2]))
        if dot >= cos_thresh:
            soft_edges.append(ekey)
    return soft_edges


def _parse_optional_attributes(
    attributes: dict[str, dict[str, Any]] | None,
) -> tuple[tuple[tuple[str, dict[str, Any]], ...], str | None]:
    if attributes is None:
        return (), None
    if not isinstance(attributes, dict):
        return (), "attributes must be a dict mapping dict_name -> {key: value}"
    out: list[tuple[str, dict[str, Any]]] = []
    for dname, dvals in attributes.items():
        if not isinstance(dname, str) or not dname.strip():
            return (), "attribute dictionary names must be non-empty strings"
        if not isinstance(dvals, dict):
            return (), f"attributes[{dname!r}] must be a dict"
        out.append((dname, dict(dvals)))
    return tuple(out), None


# ---------------------------------------------------------------------------
# Public API: file_import_mesh
# ---------------------------------------------------------------------------


def file_import_mesh(
    mesh_path: str,
    out_skp: str,
    *,
    input_units: str = "auto",
    up_axis: str = "auto",
    component_name: str = "",
    merge_coplanar: bool = True,
    coplanar_angle_deg: float = 0.5,
    soften_angle_deg: float = 20.0,
    center_bottom: bool = True,
    format: str = "vff",
    overwrite: bool = False,
    attributes: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Import a ``.glb`` or ``.obj`` mesh into a single-component ``.skp`` via OpenSKP.

    Converts units to millimeters (reporting the assumed unit when ``input_units="auto"``),
    translates geometry so the component origin sits at the bottom centre, merges coplanar
    same-material triangles into clean faces, softens/smooths shared edges whose dihedral
    angle is ``<= soften_angle_deg``, preserves materials and colours, and writes atomically
    without overwriting an existing ``out_skp`` unless ``overwrite=True``.
    """
    src_str = (mesh_path or "").strip()
    out_str = (out_skp or "").strip()
    if not src_str:
        return {"error": "mesh_path is required."}
    if not out_str:
        return {"error": "out_skp is required and must end with '.skp'."}

    try:
        src = pathlib.Path(src_str).expanduser().resolve()
        dst = pathlib.Path(out_str).expanduser().resolve()
    except OSError as exc:
        return {"error": f"Invalid file path: {exc}"}

    if not src.exists():
        return {"error": f"Mesh file not found: {src}", "source_path": str(src)}
    if src.is_dir():
        return {"error": f"mesh_path is a directory, not a mesh file: {src}"}
    ext = src.suffix.lower()
    if ext not in SUPPORTED_MESH_EXTENSIONS:
        return {
            "error": (
                f"Unsupported mesh extension {ext or '<none>'!r}. "
                f"Supported formats: {', '.join(SUPPORTED_MESH_EXTENSIONS)}."
            ),
            "supported_extensions": list(SUPPORTED_MESH_EXTENSIONS),
        }

    if dst.exists() and dst.is_dir():
        return {"error": f"out_skp is a directory, not a .skp file: {dst}", "output_path": str(dst)}
    if dst.suffix.lower() != ".skp":
        return {
            "error": f"out_skp must have a '.skp' extension, got {dst.suffix or '<none>'!r}: {dst}",
            "output_path": str(dst),
        }
    if dst == src:
        return {"error": f"Refusing to overwrite input file: {dst}", "output_path": str(dst)}
    if dst.exists() and not overwrite:
        return {
            "error": (
                f"Refusing to overwrite existing file: {dst} (pass overwrite=True to replace it)."
            ),
            "output_path": str(dst),
        }

    if format not in ("vff", "classic"):
        return {"error": f"format must be 'vff' or 'classic', got {format!r}."}

    assumed_units = _DEFAULT_ASSUMED_UNITS[ext]
    if input_units == "auto":
        units_used = assumed_units
    elif input_units in _UNIT_TO_MM:
        units_used = input_units
    else:
        return {
            "error": (
                f"Invalid input_units {input_units!r}. "
                f"Expected 'auto' or one of: {', '.join(sorted(_UNIT_TO_MM))}."
            )
        }

    if up_axis == "auto":
        up_used = _DEFAULT_UP_AXIS[ext]
    elif up_axis in ("y", "z"):
        up_used = up_axis
    else:
        return {"error": f"Invalid up_axis {up_axis!r}. Expected 'auto', 'y', or 'z'."}

    for label, val, hi in (
        ("coplanar_angle_deg", coplanar_angle_deg, 45.0),
        ("soften_angle_deg", soften_angle_deg, 180.0),
    ):
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            return {"error": f"{label} must be a finite number."}
        if not (0.0 <= float(val) <= hi):
            return {"error": f"{label} must be between 0.0 and {hi}, got {val}."}

    attr_dicts, attr_err = _parse_optional_attributes(attributes)
    if attr_err is not None:
        return {"error": attr_err}

    # 1. Read mesh
    try:
        if ext == ".glb":
            raw_mesh = _read_glb(src)
        elif ext == ".gltf":
            raw_mesh = _read_gltf(src)
        else:
            raw_mesh = _read_obj(src)
    except Exception as exc:
        return {"error": f"Failed to read {ext} mesh {src}: {exc}", "source_path": str(src)}

    if not raw_mesh.triangles:
        return {
            "error": f"Mesh contains no valid triangles: {src}",
            "source_path": str(src),
        }

    # 2. Scale to mm + up-axis conversion (Y-up -> Z-up via (x, -z, y))
    scale_mm = _UNIT_TO_MM[units_used]
    if up_used == "y":
        verts_mm = [(x * scale_mm, -z * scale_mm, y * scale_mm) for x, y, z in raw_mesh.vertices]
    else:
        verts_mm = [(x * scale_mm, y * scale_mm, z * scale_mm) for x, y, z in raw_mesh.vertices]

    # 3. Weld coincident vertices & drop degenerate triangles
    welded_mm, clean_tris, clean_mats = _weld_vertices_mm(
        verts_mm, raw_mesh.triangles, raw_mesh.tri_materials
    )
    if not clean_tris:
        return {
            "error": f"Mesh contains only degenerate (zero-area) triangles: {src}",
            "source_path": str(src),
        }

    # 4. Shift origin to bottom centre (min_z = 0, center_x = 0, center_y = 0)
    used_vids = {vid for tri in clean_tris for vid in tri}
    xs = [welded_mm[v][0] for v in used_vids]
    ys = [welded_mm[v][1] for v in used_vids]
    zs = [welded_mm[v][2] for v in used_vids]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)

    if center_bottom:
        shift_x = -0.5 * (min_x + max_x)
        shift_y = -0.5 * (min_y + max_y)
        shift_z = -min_z
        welded_mm = [(x + shift_x, y + shift_y, z + shift_z) for x, y, z in welded_mm]
        b_min = [round(min_x + shift_x, 4), round(min_y + shift_y, 4), 0.0]
        b_max = [round(max_x + shift_x, 4), round(max_y + shift_y, 4), round(max_z - min_z, 4)]
    else:
        b_min = [round(min_x, 4), round(min_y, 4), round(min_z, 4)]
        b_max = [round(max_x, 4), round(max_y, 4), round(max_z, 4)]
    b_size = [round(max_x - min_x, 4), round(max_y - min_y, 4), round(max_z - min_z, 4)]

    # 5. Merge coplanar same-material triangles into faces
    merged_faces = _merge_coplanar_triangles(
        welded_mm,
        clean_tris,
        clean_mats,
        merge_coplanar=bool(merge_coplanar),
        coplanar_angle_deg=float(coplanar_angle_deg),
    )

    # 6. Identify shared edges between near-flat faces to soften + smooth
    soft_edges = _find_soft_edges(merged_faces, float(soften_angle_deg))

    # 7. Write a single component .skp via OpenSKP's public writer (inches internally)
    inv_in = 1.0 / INCHES_TO_MM
    verts_in = [(x * inv_in, y * inv_in, z * inv_in) for x, y, z in welded_mm]
    comp_name = (component_name or "").strip() or src.stem

    try:
        builder: Any = openskp.create() if format == "classic" else openskp.create_vff()

        # Register only materials actually referenced by emitted faces
        used_mat_names = sorted({mf.material for mf in merged_faces if mf.material is not None})
        mat_ids: dict[str, int] = {}
        for mname in used_mat_names:
            mspec = raw_mesh.materials.get(
                mname, _MeshMaterial(name=mname, rgba=(180, 180, 180, 255), opacity=None)
            )
            mat_ids[mname] = builder.add_material(
                mspec.name,
                mspec.rgba,
                opacity=mspec.opacity,
            )

        with builder.add_component_definition(comp_name, attribute_dicts=attr_dicts) as d_ctx:
            # First-write wins for shared edges in OpenSKP: pre-emit soft+smooth edges
            # BEFORE add_face(..., soft_edges=False) so ONLY dihedral <= threshold edges soften.
            for u, v in soft_edges:
                d_ctx.add_polyline(
                    [verts_in[u], verts_in[v]],
                    soft_edges=True,
                    smooth_edges=True,
                )

            for mf in merged_faces:
                outer_pts = [verts_in[vid] for vid in mf.outer]
                hole_pts = [[verts_in[vid] for vid in h] for h in mf.holes]
                mid = mat_ids[mf.material] if mf.material is not None else None
                d_ctx.add_face(
                    outer_pts,
                    material=mid,
                    holes=hole_pts,
                    soft_edges=False,
                    smooth_edges=False,
                )

        builder.add_instance(
            d_ctx,
            name=comp_name,
            translation=(0.0, 0.0, 0.0),
            attribute_dicts=attr_dicts,
        )

        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".saie_imp_", suffix=".skp", dir=str(dst.parent))
        os.close(fd)
        tmp_path = pathlib.Path(tmp_name)
        try:
            builder.save(str(tmp_path))
            os.replace(str(tmp_path), str(dst))
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        return {"error": f"Failed to write imported .skp file: {exc}", "output_path": str(dst)}

    return {
        "status": "imported",
        "source_path": str(src),
        "source_format": ext.lstrip("."),
        "output_path": str(dst),
        "size_bytes": dst.stat().st_size if dst.exists() else 0,
        "format": format,
        "component_name": comp_name,
        "assumed_input_units": assumed_units,
        "input_units_used": units_used,
        "up_axis_used": up_used,
        "origin_placement": "bottom_center" if center_bottom else "original",
        "soften_angle_deg": float(soften_angle_deg),
        "merge_coplanar": bool(merge_coplanar),
        "bounds_mm": {"min": b_min, "max": b_max, "size": b_size},
        "counts": {
            "input_triangles": len(clean_tris),
            "output_faces": len(merged_faces),
            "softened_edges": len(soft_edges),
            "materials": len(used_mat_names),
        },
        "materials": used_mat_names,
        "warnings": raw_mesh.warnings,
    }
