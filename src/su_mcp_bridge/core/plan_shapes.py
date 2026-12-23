"""Procedural solid shape primitives, instance arrays, geometry validation, and
texture/display-unit helpers for ``file_build`` plans.

All geometry returned by this module is represented in SketchUp's internal inches
(matching ``file_mode.file_build``), uses exact shared vertex tuples for watertight
closed solids with outward face winding, sets ``soft_edges`` / ``smooth_edges`` on
rounded surfaces (emitting sharp caps first so rim edges remain crisp), and attaches
metric ``front_uv`` pins when textured materials are active.
"""

from __future__ import annotations

import functools
import io
import math
import pathlib
import struct
import zipfile
from typing import Any

from PIL import Image
from shapely.geometry import LinearRing, Polygon
from shapely.validation import explain_validity

from su_mcp_bridge.core.sections import MM_PER_INCH, Section, resolve_section

# ---------------------------------------------------------------------------
# Unit & schema constants
# ---------------------------------------------------------------------------

INCHES_TO_MM = 25.4
INCHES_TO_M = 0.0254

BUILD_UNIT_TO_INCHES: dict[str, float] = {
    "mm": 1.0 / INCHES_TO_MM,
    "m": 1.0 / INCHES_TO_M,
    "in": 1.0,
}

INCHES_TO_BUILD_UNIT: dict[str, float] = {
    "mm": INCHES_TO_MM,
    "m": INCHES_TO_M,
    "in": 1.0,
}

# SketchUp UnitsOptions LengthUnit integers (classic + VFF)
SKETCHUP_LENGTH_UNIT_CODES: dict[str, int] = {
    "in": 0,
    "mm": 2,
    "m": 4,
}

VFF_META_UNIT_NAMES: dict[str, str] = {
    "in": "Inches",
    "mm": "Millimeter",
    "m": "Meter",
}

TEXTURE_KEYS = frozenset({"path", "width_mm", "height_mm"})

SHAPE_TYPES = frozenset(
    {"box", "extrude", "cylinder", "cone", "sphere", "revolve", "sweep", "member"}
)

COMMON_SHAPE_KEYS = frozenset({"type", "material", "back_material", "tag", "hidden", "attributes"})

SHAPE_TYPE_KEYS: dict[str, frozenset[str]] = {
    "box": COMMON_SHAPE_KEYS | {"origin", "size", "centered", "min", "max"},
    "extrude": COMMON_SHAPE_KEYS
    | {
        "points",
        "holes",
        "plane",
        "origin",
        "vector",
        "height",
        "direction",
        "smooth",
        "smooth_angle_deg",
    },
    "cylinder": COMMON_SHAPE_KEYS
    | {"radius", "origin", "axis", "height", "start", "end", "segments", "smooth"},
    "cone": COMMON_SHAPE_KEYS
    | {
        "radius",
        "bottom_radius",
        "top_radius",
        "origin",
        "axis",
        "height",
        "start",
        "end",
        "segments",
        "smooth",
    },
    "sphere": COMMON_SHAPE_KEYS | {"center", "radius", "segments", "rings", "smooth"},
    "revolve": COMMON_SHAPE_KEYS
    | {"profile", "origin", "axis", "angle_deg", "start_angle_deg", "segments", "smooth"},
    "sweep": COMMON_SHAPE_KEYS
    | {"path", "closed", "up", "radius", "segments", "profile", "holes", "smooth"},
    "member": COMMON_SHAPE_KEYS | {"section", "start", "end", "up", "roll_deg", "align"},
}

MEMBER_ALIGNMENTS = frozenset(
    {
        "center",
        "top",
        "bottom",
        "left",
        "right",
        "top-left",
        "top-right",
        "bottom-left",
        "bottom-right",
    }
)
# Attribute dictionary written on a definition that is exactly one ``member``
MEMBER_ATTRIBUTE_DICT = "saie_member"

ARRAY_TYPES = frozenset({"linear", "grid", "radial"})
ARRAY_TYPE_KEYS: dict[str, frozenset[str]] = {
    "linear": frozenset({"type", "count", "step"}),
    "grid": frozenset({"type", "counts", "steps"}),
    "radial": frozenset({"type", "count", "center", "axis", "angle_deg", "step_deg", "rotate"}),
}

_MAX_RADIAL_OR_SWEEP_SEGMENTS = 256
_MAX_ARRAY_COPIES = 10_000

Point3 = tuple[float, float, float]
Point2 = tuple[float, float]
UVPin = tuple[Point3, tuple[float, float]]


# ---------------------------------------------------------------------------
# Display-unit helpers (classic + 2021+ VFF)
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=4)
def build_vff_unit_template_bytes(unit_name: str) -> bytes | None:
    """Return a cached blank VFF buffer configured for *unit_name* ('mm', 'm', 'in').

    ``openskp.VffBuilder.set_document_options`` raises ``SkpWriteError`` on non-inch
    units today, so for VFF we patch the code-built blank VFF archive's
    ``meta/meta.dat`` unit label and ``model.dat`` ``UnitsOptions`` entries cleanly
    before passing ``template=...`` into ``openskp.create_vff``.
    """
    if unit_name == "in":
        return None
    import openskp

    unit_code = SKETCHUP_LENGTH_UNIT_CODES[unit_name]
    meta_label = VFF_META_UNIT_NAMES[unit_name].encode("utf-8")

    raw = openskp.create_vff().to_bytes()
    zip_start = raw.find(b"PK\x03\x04")
    if zip_start < 0:
        return None

    old_meta = b"\x6d\x00\x06\x00\x00\x00Inches"
    new_meta = b"\x6d\x00" + struct.pack("<I", len(meta_label)) + meta_label

    out_buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw[zip_start:]), "r") as zin,
        zipfile.ZipFile(out_buf, "w") as zout,
    ):
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "meta/meta.dat":
                if old_meta not in data or data[:2] != b"\x64\x00":
                    return None
                delta = len(new_meta) - len(old_meta)
                root_len = struct.unpack_from("<I", data, 2)[0] + delta
                data = (
                    b"\x64\x00"
                    + struct.pack("<I", root_len)
                    + data[6:].replace(old_meta, new_meta, 1)
                )
            elif info.filename == "model.dat":
                for key in (b"LengthUnit", b"AreaUnit", b"VolumeUnit"):
                    sig = key + b"\xa48\x0a\x00\x00\x00\xa78\x04\x00\x00\x00\x00\x00\x00\x00"
                    repl = (
                        key
                        + b"\xa48\x0a\x00\x00\x00\xa78\x04\x00\x00\x00"
                        + struct.pack("<I", unit_code)
                    )
                    if sig not in data:
                        return None
                    data = data.replace(sig, repl, 1)
            zout.writestr(info, data)
    return raw[:zip_start] + out_buf.getvalue()


def create_builder_with_units(
    fmt: str, units: str, attribute_dicts: tuple[tuple[str, dict[str, Any]], ...]
) -> Any:
    """Create an OpenSKP builder (``classic`` or ``vff``) with display units matching *units*."""
    import openskp

    unit_code = SKETCHUP_LENGTH_UNIT_CODES[units]
    if fmt == "classic":
        builder: Any = openskp.create(attribute_dicts=attribute_dicts)
        builder.set_document_options(length_unit=unit_code)
        return builder

    tmpl = None
    builder = openskp.create_vff()
    if unit_code != 0:
        try:
            builder.set_document_options(length_unit=unit_code)
        except openskp.SkpWriteError:
            tmpl = build_vff_unit_template_bytes(units)
            if tmpl is not None:
                builder = openskp.create_vff(template=tmpl)
    if attribute_dicts:
        builder.set_model_attributes(attribute_dicts=attribute_dicts)
    return builder


# ---------------------------------------------------------------------------
# Small vector / math helpers
# ---------------------------------------------------------------------------


def _vsub(a: Point3, b: Point3) -> Point3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vadd(a: Point3, b: Point3) -> Point3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _vscale(a: Point3, s: float) -> Point3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _vdot(a: Point3, b: Point3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vcross(a: Point3, b: Point3) -> Point3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _vnorm(a: Point3) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _vunit(a: Point3) -> Point3:
    n = _vnorm(a)
    if n <= 1e-12:
        raise ValueError("zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


def _dist3(a: Point3, b: Point3) -> float:
    return _vnorm(_vsub(a, b))


def _orthonormal_basis_from_normal(w: Point3) -> tuple[Point3, Point3, Point3]:
    """Return right-handed orthonormal basis ``(u, v, w_unit)`` with ``u x v = w_unit``."""
    wn = _vunit(w)
    ref: Point3 = (1.0, 0.0, 0.0) if abs(wn[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _vunit(_vcross(ref, wn))
    v = _vunit(_vcross(wn, u))
    return u, v, wn


def _newell_normal(pts: list[Point3]) -> Point3:
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1, z1 = pts[i]
        x2, y2, z2 = pts[(i + 1) % n]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    return (nx, ny, nz)


def _signed_area_2d(pts: list[Point2]) -> float:
    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _rotate_vec_around_axis(v: Point3, axis_unit: Point3, angle_rad: float) -> Point3:
    """Rodrigues rotation of vector *v* around unit *axis_unit* by *angle_rad*."""
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    dot = _vdot(axis_unit, v)
    cr = _vcross(axis_unit, v)
    return (
        v[0] * c + cr[0] * s + axis_unit[0] * dot * (1.0 - c),
        v[1] * c + cr[1] * s + axis_unit[1] * dot * (1.0 - c),
        v[2] * c + cr[2] * s + axis_unit[2] * dot * (1.0 - c),
    )


def _parallel_transport(
    u_prev: Point3, v_prev: Point3, t_prev: Point3, t_next: Point3
) -> tuple[Point3, Point3]:
    """Rotate frame ``(u_prev, v_prev)`` minimally from *t_prev* to *t_next*."""
    b = _vcross(t_prev, t_next)
    b_len = _vnorm(b)
    if b_len <= 1e-10:
        return u_prev, v_prev
    axis = (b[0] / b_len, b[1] / b_len, b[2] / b_len)
    cos_a = max(-1.0, min(1.0, _vdot(t_prev, t_next)))
    angle = math.atan2(b_len, cos_a)
    u_next = _vunit(_rotate_vec_around_axis(u_prev, axis, angle))
    v_next = _vunit(_rotate_vec_around_axis(v_prev, axis, angle))
    return u_next, v_next


# ---------------------------------------------------------------------------
# Scalar / point / matrix parsing helpers (shared with file_mode.py)
# ---------------------------------------------------------------------------


def _finite_number(val: Any, ctx: str, errors: list[str]) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        errors.append(f"{ctx}: expected a finite number, got {type(val).__name__} ({val!r})")
        return None
    fval = float(val)
    if not math.isfinite(fval):
        errors.append(f"{ctx}: number must be finite, got {val!r}")
        return None
    return fval


def _pos_number(val: Any, ctx: str, errors: list[str], *, allow_zero: bool = False) -> float | None:
    fval = _finite_number(val, ctx, errors)
    if fval is None:
        return None
    if allow_zero:
        if fval < 0.0:
            errors.append(f"{ctx}: expected a number >= 0, got {fval}")
            return None
    elif fval <= 0.0:
        errors.append(f"{ctx}: expected a positive number (> 0), got {fval}")
        return None
    return fval


def _pos_int(
    val: Any, ctx: str, errors: list[str], *, min_val: int = 1, max_val: int | None = None
) -> int | None:
    if isinstance(val, bool) or not isinstance(val, int):
        errors.append(f"{ctx}: expected an integer >= {min_val}, got {val!r}")
        return None
    if val < min_val:
        errors.append(f"{ctx}: expected an integer >= {min_val}, got {val}")
        return None
    if max_val is not None and val > max_val:
        errors.append(f"{ctx}: integer {val} exceeds maximum allowed {max_val}")
        return None
    return val


def _parse_point3(val: Any, ctx: str, unit_scale: float, errors: list[str]) -> Point3 | None:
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


def _parse_point2(val: Any, ctx: str, unit_scale: float, errors: list[str]) -> Point2 | None:
    if not isinstance(val, (list, tuple)) or len(val) != 2:
        errors.append(f"{ctx}: expected a 2-number list [u, v], got {val!r}")
        return None
    u = _finite_number(val[0], f"{ctx}[0]", errors)
    v = _finite_number(val[1], f"{ctx}[1]", errors)
    if u is None or v is None:
        return None
    return (u * unit_scale, v * unit_scale)


def _parse_dir_vec3(val: Any, ctx: str, errors: list[str]) -> Point3 | None:
    vec = _parse_point3(val, ctx, 1.0, errors)
    if vec is None:
        return None
    if _vnorm(vec) <= 1e-12:
        errors.append(f"{ctx}: direction/axis vector must be non-zero")
        return None
    return _vunit(vec)


# ---------------------------------------------------------------------------
# Face + hole geometry validation (coplanar, simple, non-overlapping holes)
# ---------------------------------------------------------------------------


def validate_face_geometry(
    pts: list[Point3],
    holes: list[list[Point3]],
    ctx: str,
    units: str,
    unit_scale: float,
    auto_triangulate: bool,
    errors: list[str],
) -> None:
    """Validate face vertices and inner holes BEFORE writing any bytes to disk.

    Reports every offending face in the plan's own units with exact JSON paths.
    """
    inv_scale = 1.0 / unit_scale
    n = len(pts)

    # Check repeated adjacent vertices in outer ring
    for i in range(n):
        if _dist3(pts[i], pts[(i + 1) % n]) <= 1e-9:
            errors.append(
                f"{ctx}.points[{i}]: repeated consecutive vertex at "
                f"({pts[i][0] * inv_scale:g}, {pts[i][1] * inv_scale:g}, {pts[i][2] * inv_scale:g}) {units}; "
                f"remove duplicate corner"
            )
            return

    newell = _newell_normal(pts)
    newell_len = _vnorm(newell)
    if newell_len <= 1e-12:
        errors.append(
            f"{ctx}.points: face vertices are collinear, self-canceling, or have zero area ({units}); "
            f"provide at least 3 non-collinear coplanar points forming a simple polygon"
        )
        return

    normal = (newell[0] / newell_len, newell[1] / newell_len, newell[2] / newell_len)
    cx = sum(p[0] for p in pts) / n
    cy = sum(p[1] for p in pts) / n
    cz = sum(p[2] for p in pts) / n
    centroid: Point3 = (cx, cy, cz)
    plane_d = _vdot(normal, centroid)

    span = max(max(p[k] for p in pts) - min(p[k] for p in pts) for k in range(3))
    tol_in = max(span, 1.0) * 1e-6

    planar_ok = True
    if holes or not auto_triangulate:
        for idx, p in enumerate(pts):
            dist_in = abs(_vdot(normal, p) - plane_d)
            if dist_in > tol_in:
                dist_u = dist_in * inv_scale
                px, py, pz = p[0] * inv_scale, p[1] * inv_scale, p[2] * inv_scale
                errors.append(
                    f"{ctx}.points[{idx}]: point ({px:g}, {py:g}, {pz:g}) {units} is "
                    f"{dist_u:.6g} {units} off the fitted plane (face points must be coplanar "
                    f"or set auto_triangulate=true)"
                )
                planar_ok = False
        if not planar_ok:
            return

    u_ax, v_ax, _ = _orthonormal_basis_from_normal(normal)

    def _proj(loop: list[Point3]) -> list[Point2]:
        return [
            (
                (p[0] - cx) * u_ax[0] + (p[1] - cy) * u_ax[1] + (p[2] - cz) * u_ax[2],
                (p[0] - cx) * v_ax[0] + (p[1] - cy) * v_ax[1] + (p[2] - cz) * v_ax[2],
            )
            for p in loop
        ]

    if not holes and auto_triangulate:
        return

    outer_2d = _proj(pts)
    outer_ring = LinearRing(outer_2d)
    outer_poly = Polygon(outer_2d)
    if not outer_ring.is_simple or not outer_poly.is_valid or outer_poly.area <= 1e-12:
        reason = explain_validity(outer_poly)
        errors.append(
            f"{ctx}.points: face outline is self-intersecting or degenerate ({reason}); "
            f"order vertices cleanly around a simple non-crossing polygon loop"
        )
        return

    if not holes:
        return

    hole_polys: list[tuple[int, Polygon]] = []
    for h_idx, h_pts in enumerate(holes):
        hn = len(h_pts)
        dup_hole = False
        for i in range(hn):
            if _dist3(h_pts[i], h_pts[(i + 1) % hn]) <= 1e-9:
                errors.append(
                    f"{ctx}.holes[{h_idx}][{i}]: repeated consecutive vertex in hole; "
                    f"remove duplicate corner"
                )
                dup_hole = True
                break
        if dup_hole:
            continue

        hole_off_plane = False
        for p_idx, p in enumerate(h_pts):
            dist_in = abs(_vdot(normal, p) - plane_d)
            if dist_in > tol_in:
                dist_u = dist_in * inv_scale
                px, py, pz = p[0] * inv_scale, p[1] * inv_scale, p[2] * inv_scale
                errors.append(
                    f"{ctx}.holes[{h_idx}][{p_idx}]: hole point ({px:g}, {py:g}, {pz:g}) {units} "
                    f"is {dist_u:.6g} {units} off the face plane (hole vertices must lie in the face plane)"
                )
                hole_off_plane = True
        if hole_off_plane:
            continue

        h_2d = _proj(h_pts)
        h_ring = LinearRing(h_2d)
        h_poly = Polygon(h_2d)
        if not h_ring.is_simple or not h_poly.is_valid or h_poly.area <= 1e-12:
            reason = explain_validity(h_poly)
            errors.append(
                f"{ctx}.holes[{h_idx}]: hole outline is self-intersecting or degenerate ({reason})"
            )
            continue

        if outer_poly.disjoint(h_poly) or h_poly.difference(outer_poly).area >= h_poly.area * (
            1.0 - 1e-9
        ):
            errors.append(
                f"{ctx}.holes[{h_idx}]: hole lies completely outside the face outline; "
                f"move all hole points strictly inside the outer polygon"
            )
            continue

        if not outer_poly.contains_properly(h_poly):
            errors.append(
                f"{ctx}.holes[{h_idx}]: hole crosses or touches the face outer boundary; "
                f"keep holes strictly inside the outer polygon"
            )
            continue

        overlaps = False
        for prev_idx, prev_poly in hole_polys:
            if prev_poly.intersects(h_poly):
                errors.append(
                    f"{ctx}.holes[{h_idx}]: hole crosses or overlaps holes[{prev_idx}]; "
                    f"holes in the same face must be disjoint"
                )
                overlaps = True
                break
        if not overlaps:
            hole_polys.append((h_idx, h_poly))


# ---------------------------------------------------------------------------
# Textured material parsing & validation
# ---------------------------------------------------------------------------


def validate_texture_spec(
    raw_tex: Any,
    ctx: str,
    fmt: str,
    plan_dir: pathlib.Path | None,
    errors: list[str],
) -> dict[str, Any] | None:
    """Validate ``material.texture`` before writing, reading real dimensions from the image."""
    if not isinstance(raw_tex, dict):
        errors.append(
            f"{ctx}: expected an object {{path, width_mm?, height_mm?}}, got {type(raw_tex).__name__}"
        )
        return None
    unknown = sorted(set(raw_tex) - TEXTURE_KEYS)
    if unknown:
        errors.append(f"{ctx}: unknown key(s): {', '.join(repr(k) for k in unknown)}")

    raw_path = raw_tex.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        errors.append(f"{ctx}.path: required non-empty path to a PNG, JPEG, or TIFF image")
        return None

    cand = pathlib.Path(raw_path.strip()).expanduser()
    if not cand.is_absolute() and plan_dir is not None:
        rel_cand = (plan_dir / cand).resolve()
        resolved = rel_cand if rel_cand.exists() else cand.resolve()
    else:
        resolved = cand.resolve()

    if not resolved.exists() or not resolved.is_file():
        errors.append(f"{ctx}.path: texture image file does not exist: {resolved}")
        return None

    try:
        header = resolved.read_bytes()[:12]
    except OSError as exc:
        errors.append(f"{ctx}.path: failed to read texture file {resolved}: {exc}")
        return None

    is_png = header.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpeg = header.startswith(b"\xff\xd8\xff")
    is_tiff = header.startswith((b"II*\x00", b"MM\x00*"))
    if not (is_png or is_jpeg or is_tiff):
        errors.append(
            f"{ctx}.path: unsupported image format in {resolved.name!r}; expected PNG, JPEG, or TIFF"
        )
        return None
    if is_tiff and fmt == "vff":
        errors.append(
            f"{ctx}.path: TIFF texture {resolved.name!r} is only supported with format='classic'; "
            f"use PNG or JPEG for format='vff'"
        )
        return None

    try:
        with Image.open(resolved) as im:
            px_w, px_h = im.size
    except Exception as exc:
        errors.append(
            f"{ctx}.path: unable to decode image dimensions from {resolved.name!r}: {exc}"
        )
        return None

    if px_w <= 0 or px_h <= 0:
        errors.append(f"{ctx}.path: image {resolved.name!r} has invalid size {px_w}x{px_h}")
        return None

    w_mm: float | None = None
    h_mm: float | None = None
    if "width_mm" in raw_tex and raw_tex["width_mm"] is not None:
        w_mm = _pos_number(raw_tex["width_mm"], f"{ctx}.width_mm", errors)
    if "height_mm" in raw_tex and raw_tex["height_mm"] is not None:
        h_mm = _pos_number(raw_tex["height_mm"], f"{ctx}.height_mm", errors)

    if w_mm is None and h_mm is None:
        if "width_mm" in raw_tex or "height_mm" in raw_tex:
            return None
        w_mm = 1000.0
        h_mm = 1000.0 * (px_h / px_w)
    elif w_mm is not None and h_mm is None:
        h_mm = w_mm * (px_h / px_w)
    elif h_mm is not None and w_mm is None:
        w_mm = h_mm * (px_w / px_h)

    if w_mm is None or h_mm is None:
        return None

    return {
        "path": str(resolved),
        "applied_width_in": w_mm / INCHES_TO_MM,
        "applied_height_in": h_mm / INCHES_TO_MM,
        "width_mm": w_mm,
        "height_mm": h_mm,
    }


# ---------------------------------------------------------------------------
# UV mapping helper for generated shape faces
# ---------------------------------------------------------------------------


def _planar_pins(
    pts: list[Point3],
    origin: Point3,
    u_axis: Point3,
    v_axis: Point3,
    uv_scale_in: tuple[float, float] | None,
) -> list[UVPin] | None:
    if uv_scale_in is None or len(pts) < 3:
        return None
    tw, th = uv_scale_in
    pins: list[UVPin] = []
    # Pick 3 non-collinear points on the face (fall back past collinear vertex if any)
    chosen = [pts[0], pts[1]]
    e1 = _vsub(pts[1], pts[0])
    e1_n = _vnorm(e1)
    for k in range(2, len(pts)):
        e2 = _vsub(pts[k], pts[0])
        if _vnorm(_vcross(e1, e2)) > 1e-10 * max(e1_n, 1e-6):
            chosen.append(pts[k])
            break
    if len(chosen) < 3:
        return None
    for p in chosen:
        rel = _vsub(p, origin)
        pins.append((p, (_vdot(rel, u_axis) / tw, _vdot(rel, v_axis) / th)))
    return pins


def _make_face_spec(
    pts: list[Point3],
    *,
    holes: list[list[Point3]] | None = None,
    material: str | None = None,
    back_material: str | None = None,
    tag: str | None = None,
    hidden: bool = False,
    soft_edges: bool = False,
    smooth_edges: bool = False,
    attribute_dicts: tuple[tuple[str, dict[str, Any]], ...] = (),
    front_uv: list[UVPin] | None = None,
) -> dict[str, Any]:
    return {
        "points": pts,
        "holes": holes or [],
        "material": material,
        "back_material": back_material,
        "tag": tag,
        "hidden": hidden,
        "soft_edges": soft_edges,
        "smooth_edges": smooth_edges,
        "hidden_edges": False,
        "auto_triangulate": False,
        "attribute_dicts": attribute_dicts,
        "front_uv": front_uv,
    }


def add_flat_texture_pins(
    face: dict[str, Any],
    material_uv_sizes: dict[str, tuple[float, float] | None],
    plan_has_textures: bool,
) -> None:
    """Real-size texture placement for a flat face: upright on walls, along X/Y when level."""
    uv_scale = _uv_scale_for_shape(face["material"], material_uv_sizes, plan_has_textures)
    normal = _vunit(_newell_normal(face["points"]))
    if abs(normal[2]) > 0.999:
        u_axis: Point3 = (1.0, 0.0, 0.0)
    else:
        u_axis = _vunit(_vcross((0.0, 0.0, 1.0), normal))
    face["front_uv"] = _planar_pins(
        face["points"], (0.0, 0.0, 0.0), u_axis, _vcross(normal, u_axis), uv_scale
    )


def _uv_scale_for_shape(
    mat_name: str | None,
    material_uv_sizes: dict[str, tuple[float, float] | None],
    plan_has_textures: bool,
) -> tuple[float, float] | None:
    if mat_name is not None:
        return material_uv_sizes.get(mat_name)
    if plan_has_textures:
        # Unpainted face on a definition may be painted via an instance's textured material:
        # OpenSKP scales pins by instance material applied size when face material is None.
        return (1.0, 1.0)
    return None


# ---------------------------------------------------------------------------
# Shape generators -> list of normalized outward-wound Face dicts
# ---------------------------------------------------------------------------


def _build_box_faces(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
) -> list[dict[str, Any]]:
    has_minmax = "min" in raw or "max" in raw
    has_orig_size = "origin" in raw or "size" in raw or "centered" in raw
    if has_minmax and has_orig_size:
        errors.append(
            f"{ctx}: specify either ('min' and 'max') or ('size' with optional 'origin'/'centered'), not both"
        )
        return []

    if has_minmax:
        p0 = _parse_point3(raw.get("min"), f"{ctx}.min", unit_scale, errors)
        p1 = _parse_point3(raw.get("max"), f"{ctx}.max", unit_scale, errors)
        if p0 is None or p1 is None:
            return []
        for idx, ax in enumerate(("x", "y", "z")):
            if p1[idx] <= p0[idx]:
                errors.append(
                    f"{ctx}.max[{idx}]: must be strictly greater than min[{idx}] ({ax} in {units})"
                )
                return []
        x0, y0, z0 = p0
        x1, y1, z1 = p1
    else:
        size = _parse_point3(raw.get("size"), f"{ctx}.size", unit_scale, errors)
        origin = (
            _parse_point3(raw["origin"], f"{ctx}.origin", unit_scale, errors)
            if "origin" in raw and raw["origin"] is not None
            else (0.0, 0.0, 0.0)
        )
        centered = raw.get("centered", False)
        if not isinstance(centered, bool):
            errors.append(f"{ctx}.centered: expected boolean")
            return []
        if size is None or origin is None:
            return []
        for idx, val in enumerate(size):
            if val <= 0.0:
                errors.append(f"{ctx}.size[{idx}]: box dimensions must be > 0 ({units})")
                return []
        dx, dy, dz = size
        if centered:
            x0, x1 = origin[0] - 0.5 * dx, origin[0] + 0.5 * dx
            y0, y1 = origin[1] - 0.5 * dy, origin[1] + 0.5 * dy
            z0, z1 = origin[2] - 0.5 * dz, origin[2] + 0.5 * dz
        else:
            x0, x1 = origin[0], origin[0] + dx
            y0, y1 = origin[1], origin[1] + dy
            z0, z1 = origin[2], origin[2] + dz

    c000: Point3 = (x0, y0, z0)
    c100: Point3 = (x1, y0, z0)
    c110: Point3 = (x1, y1, z0)
    c010: Point3 = (x0, y1, z0)
    c001: Point3 = (x0, y0, z1)
    c101: Point3 = (x1, y0, z1)
    c111: Point3 = (x1, y1, z1)
    c011: Point3 = (x0, y1, z1)

    quads: list[tuple[list[Point3], Point3, Point3, Point3]] = [
        ([c000, c010, c110, c100], c000, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),  # -Z
        ([c001, c101, c111, c011], c001, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),  # +Z
        ([c000, c100, c101, c001], c000, (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),  # -Y
        ([c110, c010, c011, c111], c110, (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),  # +Y
        ([c010, c000, c001, c011], c010, (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),  # -X
        ([c100, c110, c111, c101], c100, (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),  # +X
    ]
    return [
        _make_face_spec(
            q,
            **common,
            front_uv=_planar_pins(q, orig, ux, vx, uv_scale),
        )
        for q, orig, ux, vx in quads
    ]


def _build_extrude_faces(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
) -> list[dict[str, Any]]:
    pts_raw = raw.get("points")
    if not isinstance(pts_raw, list) or len(pts_raw) < 3:
        errors.append(f"{ctx}.points: extrude requires at least 3 outline points")
        return []

    is_2d = isinstance(pts_raw[0], (list, tuple)) and len(pts_raw[0]) == 2
    holes_raw = raw.get("holes") or []
    if not isinstance(holes_raw, list):
        errors.append(f"{ctx}.holes: expected a list of hole loops")
        return []

    if is_2d:
        plane = raw.get("plane", "xy")
        if plane not in ("xy", "xz", "yz"):
            errors.append(f"{ctx}.plane: expected 'xy', 'xz', or 'yz', got {plane!r}")
            return []
        origin = (
            _parse_point3(raw["origin"], f"{ctx}.origin", unit_scale, errors)
            if "origin" in raw and raw["origin"] is not None
            else (0.0, 0.0, 0.0)
        )
        if origin is None:
            return []
        ox, oy, oz = origin

        def _to3(u: float, v: float) -> Point3:
            if plane == "xy":
                return (ox + u, oy + v, oz)
            if plane == "xz":
                return (ox + u, oy, oz + v)
            return (ox, oy + u, oz + v)

        outer_3d: list[Point3] = []
        for idx, p in enumerate(pts_raw):
            p2 = _parse_point2(p, f"{ctx}.points[{idx}]", unit_scale, errors)
            if p2 is not None:
                outer_3d.append(_to3(p2[0], p2[1]))
        if len(outer_3d) != len(pts_raw):
            return []

        holes_3d: list[list[Point3]] = []
        for h_idx, h_loop in enumerate(holes_raw):
            if not isinstance(h_loop, list) or len(h_loop) < 3:
                errors.append(f"{ctx}.holes[{h_idx}]: hole must have at least 3 points")
                continue
            h3: list[Point3] = []
            for p_idx, p in enumerate(h_loop):
                p2 = _parse_point2(p, f"{ctx}.holes[{h_idx}][{p_idx}]", unit_scale, errors)
                if p2 is not None:
                    h3.append(_to3(p2[0], p2[1]))
            if len(h3) == len(h_loop):
                holes_3d.append(h3)
    else:
        if "plane" in raw or "origin" in raw:
            errors.append(f"{ctx}: 'plane' and 'origin' are only used with 2D [u, v] points")
        outer_3d = []
        for idx, p in enumerate(pts_raw):
            p3 = _parse_point3(p, f"{ctx}.points[{idx}]", unit_scale, errors)
            if p3 is not None:
                outer_3d.append(p3)
        if len(outer_3d) != len(pts_raw):
            return []
        holes_3d = []
        for h_idx, h_loop in enumerate(holes_raw):
            if not isinstance(h_loop, list) or len(h_loop) < 3:
                errors.append(f"{ctx}.holes[{h_idx}]: hole must have at least 3 points")
                continue
            h3 = []
            for p_idx, p in enumerate(h_loop):
                p3 = _parse_point3(p, f"{ctx}.holes[{h_idx}][{p_idx}]", unit_scale, errors)
                if p3 is not None:
                    h3.append(p3)
            if len(h3) == len(h_loop):
                holes_3d.append(h3)

    pre_errs = len(errors)
    validate_face_geometry(outer_3d, holes_3d, ctx, units, unit_scale, False, errors)
    if len(errors) > pre_errs:
        return []

    poly_n = _vunit(_newell_normal(outer_3d))

    has_vec = "vector" in raw and raw["vector"] is not None
    has_hd = ("height" in raw and raw["height"] is not None) or (
        "direction" in raw and raw["direction"] is not None
    )
    if has_vec and has_hd:
        errors.append(f"{ctx}: specify either 'vector' or ('height'/'direction'), not both")
        return []
    if not has_vec and "height" not in raw:
        errors.append(f"{ctx}: extrude requires either 'vector' [vx, vy, vz] or 'height'")
        return []

    if has_vec:
        disp = _parse_point3(raw["vector"], f"{ctx}.vector", unit_scale, errors)
        if disp is None:
            return []
        if _vnorm(disp) <= 1e-12:
            errors.append(f"{ctx}.vector: extrusion vector must be non-zero")
            return []
    else:
        height_in = _finite_number(raw.get("height"), f"{ctx}.height", errors)
        if height_in is None:
            return []
        height_in *= unit_scale
        if abs(height_in) <= 1e-9:
            errors.append(f"{ctx}.height: must be non-zero")
            return []
        if "direction" in raw and raw["direction"] is not None:
            dir_u = _parse_dir_vec3(raw["direction"], f"{ctx}.direction", errors)
            if dir_u is None:
                return []
        else:
            if is_2d:
                dir_u = {"xy": (0.0, 0.0, 1.0), "xz": (0.0, 1.0, 0.0), "yz": (1.0, 0.0, 0.0)}[
                    raw.get("plane", "xy")
                ]
            else:
                dir_u = poly_n
        disp = _vscale(dir_u, height_in)

    disp_len = _vnorm(disp)
    if abs(_vdot(poly_n, disp)) <= 1e-7 * disp_len:
        errors.append(
            f"{ctx}: extrusion direction lies parallel to the outline plane (zero volume); "
            f"extrude out of the polygon plane"
        )
        return []

    smooth = raw.get("smooth", True)
    if not isinstance(smooth, bool):
        errors.append(f"{ctx}.smooth: expected boolean")
        return []
    smooth_ang = 35.0
    if "smooth_angle_deg" in raw and raw["smooth_angle_deg"] is not None:
        sa = _finite_number(raw["smooth_angle_deg"], f"{ctx}.smooth_angle_deg", errors)
        if sa is not None:
            if not (0.0 <= sa <= 180.0):
                errors.append(f"{ctx}.smooth_angle_deg: must be in [0, 180], got {sa}")
                return []
            smooth_ang = sa

    # Orient outer loop so its normal points along +disp (top cap normal = +disp)
    outer_top_loop = list(reversed(outer_3d)) if _vdot(poly_n, disp) < 0.0 else list(outer_3d)

    # Orient each hole opposite to outer_top_loop (normal opposite +disp)
    holes_oriented: list[list[Point3]] = []
    for h in holes_3d:
        hn = _vunit(_newell_normal(h))
        holes_oriented.append(list(reversed(h)) if _vdot(hn, disp) > 0.0 else list(h))

    base_outer = outer_top_loop
    top_outer = [_vadd(p, disp) for p in base_outer]
    base_holes = holes_oriented
    top_holes = [[_vadd(p, disp) for p in h] for h in base_holes]

    # Basis for cap UV projection
    u_cap, v_cap, _ = _orthonormal_basis_from_normal(disp)
    cap_orig = base_outer[0]

    faces: list[dict[str, Any]] = []
    # Emit caps first with sharp edges so rim edges remain crisp
    base_cap_pts = list(reversed(base_outer))
    base_cap_holes = [list(reversed(h)) for h in base_holes]
    faces.append(
        _make_face_spec(
            base_cap_pts,
            holes=base_cap_holes,
            **common,
            front_uv=_planar_pins(base_cap_pts, cap_orig, u_cap, v_cap, uv_scale),
        )
    )
    faces.append(
        _make_face_spec(
            top_outer,
            holes=top_holes,
            **common,
            front_uv=_planar_pins(top_outer, top_outer[0], u_cap, v_cap, uv_scale),
        )
    )

    disp_u = _vunit(disp)
    tw, th = uv_scale if uv_scale is not None else (1.0, 1.0)
    h_proj = abs(_vdot(disp, poly_n))
    v_top = (disp_len if h_proj > 0 else disp_len) / th

    def _emit_loop_sides(loop_bot: list[Point3], loop_top: list[Point3]) -> None:
        m = len(loop_bot)
        # Check which vertical corner edges meet smoothly so sharp corners stay crisp
        wall_normals: list[Point3] = []
        for i in range(m):
            j = (i + 1) % m
            edge = _vsub(loop_bot[j], loop_bot[i])
            wall_normals.append(_vunit(_vcross(edge, disp_u)))
        corner_smooth = [
            smooth
            and _vdot(wall_normals[(i - 1) % m], wall_normals[i])
            >= math.cos(math.radians(smooth_ang))
            for i in range(m)
        ]
        # Emit sharp-corner faces BEFORE smooth faces so add_face preserves sharp edges
        # and only newly creates soft/smooth edges between genuinely smooth chord steps.
        order = sorted(
            range(m),
            key=lambda i: 1 if (corner_smooth[i] or corner_smooth[(i + 1) % m]) else 0,
        )
        cum_u = [0.0]
        for i in range(m):
            j = (i + 1) % m
            cum_u.append(cum_u[-1] + _dist3(loop_bot[i], loop_bot[j]))

        for i in order:
            j = (i + 1) % m
            quad = [loop_bot[i], loop_bot[j], loop_top[j], loop_top[i]]
            is_soft = corner_smooth[i] and corner_smooth[j]
            pins = (
                [
                    (quad[0], (cum_u[i] / tw, 0.0)),
                    (quad[1], (cum_u[i + 1] / tw, 0.0)),
                    (quad[2], (cum_u[i + 1] / tw, v_top)),
                ]
                if uv_scale is not None
                else None
            )
            faces.append(
                _make_face_spec(
                    quad,
                    **common,
                    soft_edges=is_soft,
                    smooth_edges=is_soft,
                    front_uv=pins,
                )
            )

    _emit_loop_sides(base_outer, top_outer)
    for bh, th_loop in zip(base_holes, top_holes, strict=True):
        _emit_loop_sides(bh, th_loop)
    return faces


def _parse_axis_endpoints(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    errors: list[str],
) -> tuple[Point3, Point3] | None:
    has_endpoints = "start" in raw or "end" in raw
    has_origin_h = "origin" in raw or "height" in raw or "axis" in raw
    if has_endpoints and has_origin_h:
        errors.append(
            f"{ctx}: specify either ('start' and 'end') or ('height' with optional 'origin'/'axis'), not both"
        )
        return None
    if has_endpoints:
        start = _parse_point3(raw.get("start"), f"{ctx}.start", unit_scale, errors)
        end = _parse_point3(raw.get("end"), f"{ctx}.end", unit_scale, errors)
        if start is None or end is None:
            return None
        if _dist3(start, end) <= 1e-9:
            errors.append(f"{ctx}: 'start' and 'end' must differ ({units})")
            return None
        return start, end

    height = _pos_number(raw.get("height"), f"{ctx}.height", errors)
    origin = (
        _parse_point3(raw["origin"], f"{ctx}.origin", unit_scale, errors)
        if "origin" in raw and raw["origin"] is not None
        else (0.0, 0.0, 0.0)
    )
    axis = (
        _parse_dir_vec3(raw["axis"], f"{ctx}.axis", errors)
        if "axis" in raw and raw["axis"] is not None
        else (0.0, 0.0, 1.0)
    )
    if height is None or origin is None or axis is None:
        return None
    start = origin
    end = _vadd(origin, _vscale(axis, height * unit_scale))
    return start, end


def _build_cylinder_or_cone_faces(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
    *,
    is_cone: bool,
) -> list[dict[str, Any]]:
    if is_cone:
        if "radius" in raw and "bottom_radius" in raw:
            errors.append(f"{ctx}: specify either 'radius' or 'bottom_radius', not both")
            return []
        r_key = "bottom_radius" if "bottom_radius" in raw else "radius"
        r_bot = _pos_number(raw.get(r_key), f"{ctx}.{r_key}", errors, allow_zero=True)
        r_top = (
            _pos_number(raw["top_radius"], f"{ctx}.top_radius", errors, allow_zero=True)
            if "top_radius" in raw and raw["top_radius"] is not None
            else 0.0
        )
        if r_bot is None or r_top is None:
            return []
        if r_bot <= 0.0 and r_top <= 0.0:
            errors.append(f"{ctx}: cone requires at least one positive radius (> 0)")
            return []
        r_bot *= unit_scale
        r_top *= unit_scale
    else:
        r_bot_raw = _pos_number(raw.get("radius"), f"{ctx}.radius", errors)
        if r_bot_raw is None:
            return []
        r_bot = r_top = r_bot_raw * unit_scale

    segments = _pos_int(
        raw.get("segments", 24),
        f"{ctx}.segments",
        errors,
        min_val=3,
        max_val=_MAX_RADIAL_OR_SWEEP_SEGMENTS,
    )
    smooth = raw.get("smooth", True)
    if not isinstance(smooth, bool):
        errors.append(f"{ctx}.smooth: expected boolean")
        return []

    pts_se = _parse_axis_endpoints(raw, ctx, units, unit_scale, errors)
    if segments is None or pts_se is None:
        return []

    start, end = pts_se
    axis_vec = _vsub(end, start)
    height_in = _vnorm(axis_vec)
    u_ax, v_ax, _ = _orthonormal_basis_from_normal(axis_vec)

    def _ring(center: Point3, radius: float) -> list[Point3]:
        out: list[Point3] = []
        for i in range(segments):
            ang = 2.0 * math.pi * i / segments
            c, s = math.cos(ang), math.sin(ang)
            out.append(
                (
                    center[0] + radius * (c * u_ax[0] + s * v_ax[0]),
                    center[1] + radius * (c * u_ax[1] + s * v_ax[1]),
                    center[2] + radius * (c * u_ax[2] + s * v_ax[2]),
                )
            )
        return out

    faces: list[dict[str, Any]] = []
    bot_ring = _ring(start, r_bot) if r_bot > 0.0 else []
    top_ring = _ring(end, r_top) if r_top > 0.0 else []

    # Caps FIRST (sharp edges -> crisp rim circles)
    if bot_ring:
        cap = list(reversed(bot_ring))
        faces.append(
            _make_face_spec(
                cap,
                **common,
                front_uv=_planar_pins(cap, start, u_ax, v_ax, uv_scale),
            )
        )
    if top_ring:
        faces.append(
            _make_face_spec(
                top_ring,
                **common,
                front_uv=_planar_pins(top_ring, end, u_ax, v_ax, uv_scale),
            )
        )

    tw, th = uv_scale if uv_scale is not None else (1.0, 1.0)
    r_mid = 0.5 * (r_bot + r_top)
    slant_h = math.hypot(height_in, r_bot - r_top)
    circ_u = 2.0 * math.pi * r_mid / tw
    v_h = slant_h / th

    for i in range(segments):
        j = (i + 1) % segments
        u0 = circ_u * (i / segments)
        u1 = circ_u * ((i + 1) / segments)
        if bot_ring and top_ring:
            quad = [bot_ring[i], bot_ring[j], top_ring[j], top_ring[i]]
            pins = (
                [(quad[0], (u0, 0.0)), (quad[1], (u1, 0.0)), (quad[2], (u1, v_h))]
                if uv_scale is not None
                else None
            )
        elif bot_ring:
            quad = [bot_ring[i], bot_ring[j], end]
            pins = (
                [(quad[0], (u0, 0.0)), (quad[1], (u1, 0.0)), (quad[2], (0.5 * (u0 + u1), v_h))]
                if uv_scale is not None
                else None
            )
        else:
            quad = [top_ring[j], top_ring[i], start]
            pins = (
                [(quad[0], (u1, v_h)), (quad[1], (u0, v_h)), (quad[2], (0.5 * (u0 + u1), 0.0))]
                if uv_scale is not None
                else None
            )
        faces.append(
            _make_face_spec(
                quad,
                **common,
                soft_edges=smooth,
                smooth_edges=smooth,
                front_uv=pins,
            )
        )
    return faces


def _build_sphere_faces(
    raw: dict[str, Any],
    ctx: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
) -> list[dict[str, Any]]:
    radius = _pos_number(raw.get("radius"), f"{ctx}.radius", errors)
    center = (
        _parse_point3(raw["center"], f"{ctx}.center", unit_scale, errors)
        if "center" in raw and raw["center"] is not None
        else (0.0, 0.0, 0.0)
    )
    segments = _pos_int(
        raw.get("segments", 24),
        f"{ctx}.segments",
        errors,
        min_val=6,
        max_val=_MAX_RADIAL_OR_SWEEP_SEGMENTS,
    )
    default_rings = max(8, (segments or 24) // 2)
    rings = _pos_int(
        raw.get("rings", default_rings),
        f"{ctx}.rings",
        errors,
        min_val=4,
        max_val=_MAX_RADIAL_OR_SWEEP_SEGMENTS,
    )
    smooth = raw.get("smooth", True)
    if not isinstance(smooth, bool):
        errors.append(f"{ctx}.smooth: expected boolean")
        return []
    if radius is None or center is None or segments is None or rings is None:
        return []

    r_in = radius * unit_scale
    cx, cy, cz = center
    south_pole: Point3 = (cx, cy, cz - r_in)
    north_pole: Point3 = (cx, cy, cz + r_in)

    lat_rings: list[list[Point3]] = []
    for k in range(1, rings):
        lat = -0.5 * math.pi + math.pi * (k / rings)
        rho = r_in * math.cos(lat)
        z = cz + r_in * math.sin(lat)
        ring: list[Point3] = []
        for i in range(segments):
            lon = 2.0 * math.pi * i / segments
            ring.append((cx + rho * math.cos(lon), cy + rho * math.sin(lon), z))
        lat_rings.append(ring)

    tw, th = uv_scale if uv_scale is not None else (1.0, 1.0)
    circ_u = 2.0 * math.pi * r_in / tw
    meridian_v = math.pi * r_in / th

    faces: list[dict[str, Any]] = []
    # South pole fan
    first_ring = lat_rings[0]
    v_first = meridian_v * (1.0 / rings)
    for i in range(segments):
        j = (i + 1) % segments
        u0 = circ_u * (i / segments)
        u1 = circ_u * ((i + 1) / segments)
        tri = [south_pole, first_ring[j], first_ring[i]]
        pins = (
            [(tri[0], (0.5 * (u0 + u1), 0.0)), (tri[1], (u1, v_first)), (tri[2], (u0, v_first))]
            if uv_scale is not None
            else None
        )
        faces.append(
            _make_face_spec(tri, **common, soft_edges=smooth, smooth_edges=smooth, front_uv=pins)
        )

    # Middle latitude bands
    for band_idx in range(len(lat_rings) - 1):
        r0 = lat_rings[band_idx]
        r1 = lat_rings[band_idx + 1]
        v0 = meridian_v * ((band_idx + 1) / rings)
        v1 = meridian_v * ((band_idx + 2) / rings)
        for i in range(segments):
            j = (i + 1) % segments
            u0 = circ_u * (i / segments)
            u1 = circ_u * ((i + 1) / segments)
            quad = [r0[i], r0[j], r1[j], r1[i]]
            pins = (
                [(quad[0], (u0, v0)), (quad[1], (u1, v0)), (quad[2], (u1, v1))]
                if uv_scale is not None
                else None
            )
            faces.append(
                _make_face_spec(
                    quad, **common, soft_edges=smooth, smooth_edges=smooth, front_uv=pins
                )
            )

    # North pole fan
    last_ring = lat_rings[-1]
    v_last = meridian_v * ((rings - 1) / rings)
    for i in range(segments):
        j = (i + 1) % segments
        u0 = circ_u * (i / segments)
        u1 = circ_u * ((i + 1) / segments)
        tri = [last_ring[i], last_ring[j], north_pole]
        pins = (
            [
                (tri[0], (u0, v_last)),
                (tri[1], (u1, v_last)),
                (tri[2], (0.5 * (u0 + u1), meridian_v)),
            ]
            if uv_scale is not None
            else None
        )
        faces.append(
            _make_face_spec(tri, **common, soft_edges=smooth, smooth_edges=smooth, front_uv=pins)
        )
    return faces


def _build_revolve_faces(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
) -> list[dict[str, Any]]:
    prof_raw = raw.get("profile")
    if not isinstance(prof_raw, list) or len(prof_raw) < 2:
        errors.append(f"{ctx}.profile: revolve requires at least 2 profile points")
        return []

    origin = (
        _parse_point3(raw["origin"], f"{ctx}.origin", unit_scale, errors)
        if "origin" in raw and raw["origin"] is not None
        else (0.0, 0.0, 0.0)
    )
    axis = (
        _parse_dir_vec3(raw["axis"], f"{ctx}.axis", errors)
        if "axis" in raw and raw["axis"] is not None
        else (0.0, 0.0, 1.0)
    )
    angle_deg = _pos_number(raw.get("angle_deg", 360.0), f"{ctx}.angle_deg", errors)
    start_angle_deg = _finite_number(
        raw.get("start_angle_deg", 0.0), f"{ctx}.start_angle_deg", errors
    )
    segments = _pos_int(
        raw.get("segments", 24),
        f"{ctx}.segments",
        errors,
        min_val=3,
        max_val=_MAX_RADIAL_OR_SWEEP_SEGMENTS,
    )
    smooth = raw.get("smooth", True)
    if not isinstance(smooth, bool):
        errors.append(f"{ctx}.smooth: expected boolean")
        return []
    if angle_deg is not None and angle_deg > 360.0:
        errors.append(f"{ctx}.angle_deg: must be in (0, 360], got {angle_deg}")
        return []
    if (
        origin is None
        or axis is None
        or angle_deg is None
        or start_angle_deg is None
        or segments is None
    ):
        return []

    u_ax, v_ax, w_ax = _orthonormal_basis_from_normal(axis)
    is_2d = isinstance(prof_raw[0], (list, tuple)) and len(prof_raw[0]) == 2
    rh_pts: list[Point2] = []

    if is_2d:
        for idx, p in enumerate(prof_raw):
            p2 = _parse_point2(p, f"{ctx}.profile[{idx}]", unit_scale, errors)
            if p2 is None:
                return []
            r, h = p2
            if r < -1e-9:
                errors.append(
                    f"{ctx}.profile[{idx}][0]: radius must be >= 0, got {r / unit_scale:g} {units}"
                )
                return []
            rh_pts.append((0.0 if abs(r) <= 1e-9 else r, h))
    else:
        e_r_ref: Point3 | None = None
        for idx, p in enumerate(prof_raw):
            p3 = _parse_point3(p, f"{ctx}.profile[{idx}]", unit_scale, errors)
            if p3 is None:
                return []
            rel = _vsub(p3, origin)
            h = _vdot(rel, w_ax)
            rad_vec = _vsub(rel, _vscale(w_ax, h))
            r = _vnorm(rad_vec)
            if r <= 1e-9:
                rh_pts.append((0.0, h))
            else:
                e_r = (rad_vec[0] / r, rad_vec[1] / r, rad_vec[2] / r)
                if e_r_ref is None:
                    e_r_ref = e_r
                    # Align u_ax to e_r_ref so start_angle_deg=0 begins at the 3D profile
                    u_ax = e_r_ref
                    v_ax = _vunit(_vcross(w_ax, u_ax))
                else:
                    if _vdot(e_r, e_r_ref) < 1.0 - 1e-5:
                        errors.append(
                            f"{ctx}.profile[{idx}]: 3D revolve profile points must lie in one meridian half-plane containing the axis"
                        )
                        return []
                rh_pts.append((r, h))

    # Strip repeated adjacent points? Reject explicitly so caller sees clean error
    for i in range(len(rh_pts) - 1):
        if math.hypot(rh_pts[i + 1][0] - rh_pts[i][0], rh_pts[i + 1][1] - rh_pts[i][1]) <= 1e-9:
            errors.append(f"{ctx}.profile[{i + 1}]: repeated consecutive point")
            return []

    touches_axis_both = rh_pts[0][0] == 0.0 and rh_pts[-1][0] == 0.0
    if not touches_axis_both and len(rh_pts) < 3:
        errors.append(
            f"{ctx}.profile: off-axis closed cross-section requires at least 3 points "
            f"(or start and end both on axis r=0)"
        )
        return []

    # Verify non-self-crossing polygon in (r, h)
    loop_for_area = list(rh_pts)
    poly_2d = Polygon(loop_for_area)
    if not LinearRing(loop_for_area).is_simple or not poly_2d.is_valid:
        errors.append(
            f"{ctx}.profile: revolve profile must not self-intersect ({explain_validity(poly_2d)})"
        )
        return []

    area = _signed_area_2d(loop_for_area)
    if abs(area) <= 1e-12:
        errors.append(f"{ctx}.profile: revolve profile encloses zero area")
        return []
    if area < 0.0:
        rh_pts = list(reversed(rh_pts))

    is_full = abs(angle_deg - 360.0) <= 1e-6
    step_count = segments
    start_rad = math.radians(start_angle_deg)
    sweep_rad = math.radians(angle_deg)

    def _pt_at(theta: float, r: float, h: float) -> Point3:
        if r == 0.0:
            return (
                origin[0] + h * w_ax[0],
                origin[1] + h * w_ax[1],
                origin[2] + h * w_ax[2],
            )
        c, s = math.cos(theta), math.sin(theta)
        return (
            origin[0] + r * (c * u_ax[0] + s * v_ax[0]) + h * w_ax[0],
            origin[1] + r * (c * u_ax[1] + s * v_ax[1]) + h * w_ax[1],
            origin[2] + r * (c * u_ax[2] + s * v_ax[2]) + h * w_ax[2],
        )

    # Precompute meridian rings (shared canonical vertex tuples)
    ring_angles = [
        start_rad + sweep_rad * (k / step_count)
        for k in range(step_count if is_full else step_count + 1)
    ]
    axis_cache: dict[float, Point3] = {}
    rings_3d: list[list[Point3]] = []
    for theta in ring_angles:
        ring: list[Point3] = []
        for r, h in rh_pts:
            if r == 0.0:
                if h not in axis_cache:
                    axis_cache[h] = _pt_at(0.0, 0.0, h)
                ring.append(axis_cache[h])
            else:
                ring.append(_pt_at(theta, r, h))
        rings_3d.append(ring)

    faces: list[dict[str, Any]] = []
    # For partial revolves (< 360), emit start & end caps FIRST (sharp rims)
    if not is_full:
        # Remove consecutive duplicate axis point if start & end share identical coords
        cap_start = rings_3d[0]
        cap_end = list(reversed(rings_3d[-1]))
        u0_c = (
            math.cos(ring_angles[0]) * u_ax[0] + math.sin(ring_angles[0]) * v_ax[0],
            math.cos(ring_angles[0]) * u_ax[1] + math.sin(ring_angles[0]) * v_ax[1],
            math.cos(ring_angles[0]) * u_ax[2] + math.sin(ring_angles[0]) * v_ax[2],
        )
        u1_c = (
            math.cos(ring_angles[-1]) * u_ax[0] + math.sin(ring_angles[-1]) * v_ax[0],
            math.cos(ring_angles[-1]) * u_ax[1] + math.sin(ring_angles[-1]) * v_ax[1],
            math.cos(ring_angles[-1]) * u_ax[2] + math.sin(ring_angles[-1]) * v_ax[2],
        )
        faces.append(
            _make_face_spec(
                cap_start, **common, front_uv=_planar_pins(cap_start, origin, u0_c, w_ax, uv_scale)
            )
        )
        faces.append(
            _make_face_spec(
                cap_end, **common, front_uv=_planar_pins(cap_end, origin, u1_c, w_ax, uv_scale)
            )
        )

    m_prof = len(rh_pts)
    n_edges = m_prof - 1 if touches_axis_both else m_prof
    cum_s = [0.0]
    for i in range(n_edges):
        j = (i + 1) % m_prof
        cum_s.append(
            cum_s[-1] + math.hypot(rh_pts[j][0] - rh_pts[i][0], rh_pts[j][1] - rh_pts[i][1])
        )

    tw, th = uv_scale if uv_scale is not None else (1.0, 1.0)
    r_mean = sum(r for r, _ in rh_pts) / m_prof or 1.0
    circ_total = sweep_rad * r_mean / tw

    num_ring_steps = step_count if is_full else step_count
    for k in range(num_ring_steps):
        k_next = (k + 1) % step_count if is_full else k + 1
        rA = rings_3d[k]
        rB = rings_3d[k_next]
        u0 = circ_total * (k / step_count)
        u1 = circ_total * ((k + 1) / step_count)
        for i in range(n_edges):
            j = (i + 1) % m_prof
            ri, _ = rh_pts[i]
            rj, _ = rh_pts[j]
            v0 = cum_s[i] / th
            v1 = cum_s[i + 1] / th
            if ri == 0.0 and rj == 0.0:
                continue
            if ri == 0.0:
                face_pts = [rA[i], rB[j], rA[j]]
                pins = (
                    [
                        (face_pts[0], (0.5 * (u0 + u1), v0)),
                        (face_pts[1], (u1, v1)),
                        (face_pts[2], (u0, v1)),
                    ]
                    if uv_scale is not None
                    else None
                )
            elif rj == 0.0:
                face_pts = [rA[i], rB[i], rA[j]]
                pins = (
                    [
                        (face_pts[0], (u0, v0)),
                        (face_pts[1], (u1, v0)),
                        (face_pts[2], (0.5 * (u0 + u1), v1)),
                    ]
                    if uv_scale is not None
                    else None
                )
            else:
                face_pts = [rA[i], rB[i], rB[j], rA[j]]
                pins = (
                    [(face_pts[0], (u0, v0)), (face_pts[1], (u1, v0)), (face_pts[2], (u1, v1))]
                    if uv_scale is not None
                    else None
                )
            faces.append(
                _make_face_spec(
                    face_pts,
                    **common,
                    soft_edges=smooth,
                    smooth_edges=smooth,
                    front_uv=pins,
                )
            )
    return faces


def _build_sweep_faces(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
) -> list[dict[str, Any]]:
    path_raw = raw.get("path")
    if not isinstance(path_raw, list) or len(path_raw) < 2:
        errors.append(f"{ctx}.path: sweep requires at least 2 path points")
        return []

    closed = raw.get("closed", False)
    if not isinstance(closed, bool):
        errors.append(f"{ctx}.closed: expected boolean")
        return []
    if closed and len(path_raw) < 3:
        errors.append(f"{ctx}.path: closed sweep requires at least 3 path points")
        return []

    path: list[Point3] = []
    for idx, p in enumerate(path_raw):
        p3 = _parse_point3(p, f"{ctx}.path[{idx}]", unit_scale, errors)
        if p3 is None:
            return []
        path.append(p3)

    n_path = len(path)
    n_segs = n_path if closed else n_path - 1
    tangents: list[Point3] = []
    seg_lens: list[float] = []
    for k in range(n_segs):
        p_a = path[k]
        p_b = path[(k + 1) % n_path]
        d = _vsub(p_b, p_a)
        L = _vnorm(d)
        if L <= 1e-7:
            errors.append(
                f"{ctx}.path[{(k + 1) % n_path}]: repeated consecutive point in sweep path"
            )
            return []
        tangents.append((d[0] / L, d[1] / L, d[2] / L))
        seg_lens.append(L)

    has_rad = "radius" in raw and raw["radius"] is not None
    has_prof = "profile" in raw and raw["profile"] is not None
    if has_rad == has_prof:
        errors.append(f"{ctx}: sweep requires either 'radius' or 'profile', not both or neither")
        return []

    holes_2d: list[list[Point2]] = []
    if has_rad:
        if "holes" in raw and raw["holes"]:
            errors.append(f"{ctx}.holes: holes are only supported with 'profile', not 'radius'")
            return []
        rad = _pos_number(raw["radius"], f"{ctx}.radius", errors)
        segs = _pos_int(
            raw.get("segments", 16),
            f"{ctx}.segments",
            errors,
            min_val=3,
            max_val=_MAX_RADIAL_OR_SWEEP_SEGMENTS,
        )
        if rad is None or segs is None:
            return []
        r_in = rad * unit_scale
        outer_2d: list[Point2] = [
            (r_in * math.cos(2.0 * math.pi * i / segs), r_in * math.sin(2.0 * math.pi * i / segs))
            for i in range(segs)
        ]
        default_smooth = True
    else:
        if "segments" in raw and raw["segments"] is not None:
            errors.append(f"{ctx}.segments: only valid with 'radius', not 'profile'")
            return []
        prof_raw = raw["profile"]
        if not isinstance(prof_raw, list) or len(prof_raw) < 3:
            errors.append(f"{ctx}.profile: sweep profile must have at least 3 [u, v] points")
            return []
        outer_2d = []
        for idx, pt in enumerate(prof_raw):
            p2 = _parse_point2(pt, f"{ctx}.profile[{idx}]", unit_scale, errors)
            if p2 is None:
                return []
            outer_2d.append(p2)
        for i in range(len(outer_2d)):
            j = (i + 1) % len(outer_2d)
            if math.hypot(outer_2d[j][0] - outer_2d[i][0], outer_2d[j][1] - outer_2d[i][1]) <= 1e-9:
                errors.append(f"{ctx}.profile[{i}]: repeated consecutive point")
                return []
        op = Polygon(outer_2d)
        if not LinearRing(outer_2d).is_simple or not op.is_valid or op.area <= 1e-12:
            errors.append(
                f"{ctx}.profile: self-intersecting or degenerate profile ({explain_validity(op)})"
            )
            return []
        if _signed_area_2d(outer_2d) < 0.0:
            outer_2d = list(reversed(outer_2d))
            op = Polygon(outer_2d)

        for h_idx, h_raw in enumerate(raw.get("holes") or []):
            if not isinstance(h_raw, list) or len(h_raw) < 3:
                errors.append(f"{ctx}.holes[{h_idx}]: hole must have at least 3 [u, v] points")
                return []
            h2: list[Point2] = []
            for p_idx, pt in enumerate(h_raw):
                p2 = _parse_point2(pt, f"{ctx}.holes[{h_idx}][{p_idx}]", unit_scale, errors)
                if p2 is None:
                    return []
                h2.append(p2)
            hp = Polygon(h2)
            if not LinearRing(h2).is_simple or not hp.is_valid or hp.area <= 1e-12:
                errors.append(f"{ctx}.holes[{h_idx}]: degenerate or self-intersecting hole")
                return []
            if not op.contains_properly(hp):
                errors.append(f"{ctx}.holes[{h_idx}]: hole must lie strictly inside sweep profile")
                return []
            for prev_h in holes_2d:
                if Polygon(prev_h).intersects(hp):
                    errors.append(f"{ctx}.holes[{h_idx}]: holes must not overlap")
                    return []
            if _signed_area_2d(h2) > 0.0:
                h2 = list(reversed(h2))
            holes_2d.append(h2)
        default_smooth = False

    smooth = raw.get("smooth", default_smooth)
    if not isinstance(smooth, bool):
        errors.append(f"{ctx}.smooth: expected boolean")
        return []

    # Initial frame (u_right, v_up, t0) where u_right x v_up = -t0
    t0 = tangents[0]
    if "up" in raw and raw["up"] is not None:
        up_vec = _parse_dir_vec3(raw["up"], f"{ctx}.up", errors)
        if up_vec is None:
            return []
        if _vnorm(_vcross(t0, up_vec)) <= 1e-6:
            errors.append(f"{ctx}.up: reference up vector is parallel to starting path segment")
            return []
    else:
        up_vec = (0.0, 1.0, 0.0) if abs(t0[2]) > 0.99 else (0.0, 0.0, 1.0)

    u0 = _vunit(_vcross(t0, up_vec))
    v0 = _vunit(_vcross(u0, t0))  # u0 x v0 == -t0

    seg_u = [u0]
    seg_v = [v0]
    for k in range(1, n_segs):
        t_prev, t_cur = tangents[k - 1], tangents[k]
        if _vdot(t_prev, t_cur) <= -0.9999:
            errors.append(f"{ctx}.path[{k}]: sweep path folds 180 degrees back onto itself")
            return []
        uk, vk = _parallel_transport(seg_u[-1], seg_v[-1], t_prev, t_cur)
        seg_u.append(uk)
        seg_v.append(vk)

    if closed:
        t_last, t_first = tangents[-1], tangents[0]
        if _vdot(t_last, t_first) <= -0.9999:
            errors.append(f"{ctx}.path[0]: closed sweep folds 180 degrees back onto itself")
            return []
        u_wrap, _ = _parallel_transport(seg_u[-1], seg_v[-1], t_last, t_first)
        holonomy = math.atan2(_vdot(u_wrap, v0), _vdot(u_wrap, u0))
        if abs(holonomy) > 1e-5:
            # Distribute holonomy twist smoothly on non-planar closed 3D loops
            for k in range(1, n_segs):
                ang = -holonomy * (k / n_segs)
                uk = _vunit(_rotate_vec_around_axis(seg_u[k], tangents[k], ang))
                vk = _vunit(_rotate_vec_around_axis(seg_v[k], tangents[k], ang))
                seg_u[k], seg_v[k] = uk, vk

    def _project_ring(loop2: list[Point2]) -> list[list[Point3]]:
        rings: list[list[Point3]] = []
        if not closed:
            # Open path vertex 0: perpendicular to t0
            rings.append(
                [
                    _vadd(path[0], _vadd(_vscale(seg_u[0], u), _vscale(seg_v[0], v)))
                    for u, v in loop2
                ]
            )
            interior_indices = range(1, n_path - 1)
        else:
            interior_indices = range(n_path)

        for k in interior_indices:
            prev_seg = (k - 1) % n_segs
            cur_seg = k % n_segs
            t_in = tangents[prev_seg]
            t_out = tangents[cur_seg]
            m_sum = _vadd(t_in, t_out)
            m_len = _vnorm(m_sum)
            if m_len <= 1e-7:
                errors.append(f"{ctx}.path[{k}]: sweep corner bends too sharply (>= 180 deg)")
                return []
            miter_n = (m_sum[0] / m_len, m_sum[1] / m_len, m_sum[2] / m_len)
            denom = _vdot(t_in, miter_n)
            if denom <= 0.05:
                errors.append(f"{ctx}.path[{k}]: sweep corner bend angle is too acute (< ~6 deg)")
                return []
            uk, vk = seg_u[prev_seg], seg_v[prev_seg]
            ring_k: list[Point3] = []
            for u, v in loop2:
                offset = _vadd(_vscale(uk, u), _vscale(vk, v))
                shift = _vdot(offset, miter_n) / denom
                ring_k.append(_vadd(path[k], _vsub(offset, _vscale(t_in, shift))))
            rings.append(ring_k)

        if not closed:
            rings.append(
                [
                    _vadd(
                        path[-1],
                        _vadd(_vscale(seg_u[-1], u), _vscale(seg_v[-1], v)),
                    )
                    for u, v in loop2
                ]
            )
        return rings

    outer_rings = _project_ring(outer_2d)
    if not outer_rings:
        return []
    hole_ring_sets: list[list[list[Point3]]] = []
    for h2 in holes_2d:
        hr = _project_ring(h2)
        if not hr:
            return []
        hole_ring_sets.append(hr)

    # Check no segment inverted by a tight bend larger than bend radius
    for k in range(n_segs):
        k_next = (k + 1) % n_path if closed else k + 1
        tk = tangents[k]
        for i in range(len(outer_2d)):
            if _vdot(_vsub(outer_rings[k_next][i], outer_rings[k][i]), tk) <= 1e-7:
                errors.append(
                    f"{ctx}.path[{k}]: bend is too tight for the cross-section size (self-overlapping miter in {units})"
                )
                return []

    faces: list[dict[str, Any]] = []
    # Caps FIRST (for open sweep) -> sharp rim edges
    if not closed:
        start_holes = [hr[0] for hr in hole_ring_sets]
        end_holes = [list(reversed(hr[-1])) for hr in hole_ring_sets]
        end_outer = list(reversed(outer_rings[-1]))
        faces.append(
            _make_face_spec(
                outer_rings[0],
                holes=start_holes,
                **common,
                front_uv=_planar_pins(outer_rings[0], path[0], seg_u[0], seg_v[0], uv_scale),
            )
        )
        faces.append(
            _make_face_spec(
                end_outer,
                holes=end_holes,
                **common,
                front_uv=_planar_pins(end_outer, path[-1], seg_u[-1], seg_v[-1], uv_scale),
            )
        )

    tw, th = uv_scale if uv_scale is not None else (1.0, 1.0)
    cum_path = [0.0]
    for L in seg_lens:
        cum_path.append(cum_path[-1] + L)

    need_tri = closed and any(
        _vnorm(_vcross(_vsub(outer_rings[(k + 1) % n_path][i], outer_rings[k][i]), tangents[k]))
        > 1e-5
        for k in range(n_segs)
        for i in range(len(outer_2d))
    )

    def _emit_sweep_wall(rings_list: list[list[Point3]], loop2: list[Point2]) -> None:
        m = len(loop2)
        cum_u = [0.0]
        for i in range(m):
            j = (i + 1) % m
            cum_u.append(
                cum_u[-1] + math.hypot(loop2[j][0] - loop2[i][0], loop2[j][1] - loop2[i][1])
            )
        for k in range(n_segs):
            k_next = (k + 1) % n_path if closed else k + 1
            r0 = rings_list[k]
            r1 = rings_list[k_next]
            v0 = cum_path[k] / th
            v1 = cum_path[k + 1] / th
            for i in range(m):
                j = (i + 1) % m
                u0_uv = cum_u[i] / tw
                u1_uv = cum_u[i + 1] / tw
                if need_tri:
                    t1 = [r0[j], r0[i], r1[i]]
                    t2 = [r0[j], r1[i], r1[j]]
                    p1 = (
                        [(t1[0], (u1_uv, v0)), (t1[1], (u0_uv, v0)), (t1[2], (u0_uv, v1))]
                        if uv_scale is not None
                        else None
                    )
                    p2 = (
                        [(t2[0], (u1_uv, v0)), (t2[1], (u0_uv, v1)), (t2[2], (u1_uv, v1))]
                        if uv_scale is not None
                        else None
                    )
                    faces.append(
                        _make_face_spec(
                            t1, **common, soft_edges=smooth, smooth_edges=smooth, front_uv=p1
                        )
                    )
                    faces.append(
                        _make_face_spec(
                            t2, **common, soft_edges=smooth, smooth_edges=smooth, front_uv=p2
                        )
                    )
                else:
                    quad = [r0[j], r0[i], r1[i], r1[j]]
                    pins = (
                        [(quad[0], (u1_uv, v0)), (quad[1], (u0_uv, v0)), (quad[2], (u0_uv, v1))]
                        if uv_scale is not None
                        else None
                    )
                    faces.append(
                        _make_face_spec(
                            quad, **common, soft_edges=smooth, smooth_edges=smooth, front_uv=pins
                        )
                    )

    _emit_sweep_wall(outer_rings, outer_2d)
    for hr, h2 in zip(hole_ring_sets, holes_2d, strict=True):
        _emit_sweep_wall(hr, h2)
    return faces


def _build_member_faces(
    raw: dict[str, Any],
    ctx: str,
    units: str,
    unit_scale: float,
    common: dict[str, Any],
    uv_scale: tuple[float, float] | None,
    errors: list[str],
) -> list[dict[str, Any]]:
    """Straight beam, column or stud: a named standard section from *start* to *end*."""
    section: Section | None = None
    name = raw.get("section")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"{ctx}.section: required section name, for example 'IPE 200' or 'W8x31'")
    else:
        try:
            section = resolve_section(name)
        except ValueError as exc:
            errors.append(f"{ctx}.section: {exc}")

    start = _parse_point3(raw.get("start"), f"{ctx}.start", unit_scale, errors)
    end = _parse_point3(raw.get("end"), f"{ctx}.end", unit_scale, errors)

    align = raw.get("align", "center")
    if not isinstance(align, str) or align not in MEMBER_ALIGNMENTS:
        errors.append(
            f"{ctx}.align: expected one of ({', '.join(sorted(MEMBER_ALIGNMENTS))}), got {align!r}"
        )
        return []

    roll: float | None = 0.0
    if raw.get("roll_deg") is not None:
        roll = _finite_number(raw["roll_deg"], f"{ctx}.roll_deg", errors)

    up: Point3 | None = None
    if raw.get("up") is not None:
        up = _parse_dir_vec3(raw["up"], f"{ctx}.up", errors)
        if up is None:
            return []

    if section is None or start is None or end is None or roll is None:
        return []
    if _dist3(start, end) <= 1e-7:
        errors.append(f"{ctx}: 'start' and 'end' must differ ({units})")
        return []

    along = _vunit(_vsub(end, start))
    if up is None:
        up = (0.0, 1.0, 0.0) if abs(along[2]) > 0.99 else (0.0, 0.0, 1.0)
    elif _vnorm(_vcross(along, up)) <= 1e-6:
        errors.append(f"{ctx}.up: must not be parallel to the member")
        return []

    # Looking from start to end: *right* is the section's u axis and *top* its v axis
    right = _vunit(_vcross(along, up))
    top = _vunit(_vcross(right, along))
    if roll:
        right = _rotate_vec_around_axis(right, along, math.radians(roll))
        top = _rotate_vec_around_axis(top, along, math.radians(roll))

    du = section.width_mm / 2.0 * (("left" in align) - ("right" in align))
    dv = section.depth_mm / 2.0 * (("bottom" in align) - ("top" in align))

    def _place(loop: tuple[Point2, ...]) -> list[Point3]:
        return [
            _vadd(
                start,
                _vadd(_vscale(right, (u + du) / MM_PER_INCH), _vscale(top, (v + dv) / MM_PER_INCH)),
            )
            for u, v in loop
        ]

    # The outline is already in inches, so it goes to the extruder unscaled
    return _build_extrude_faces(
        {
            "points": _place(section.outline),
            "holes": [_place(hole) for hole in section.holes],
            "vector": _vsub(end, start),
        },
        ctx,
        "in",
        1.0,
        common,
        uv_scale,
        errors,
    )


def member_attributes(raw_shapes: Any, unit_scale: float) -> dict[str, Any] | None:
    """Section, length and mass of a definition that is exactly one valid ``member`` shape.

    Written on the definition, so a parts list can name the section instead of guessing it
    from the geometry. Call it only on shapes that already passed validation.
    """
    if not isinstance(raw_shapes, list) or len(raw_shapes) != 1:
        return None
    raw = raw_shapes[0]
    if not isinstance(raw, dict) or raw.get("type") != "member":
        return None
    ignored: list[str] = []
    start = _parse_point3(raw.get("start"), "start", unit_scale, ignored)
    end = _parse_point3(raw.get("end"), "end", unit_scale, ignored)
    try:
        section = resolve_section(raw["section"])
    except (KeyError, AttributeError, TypeError, ValueError):
        return None
    if start is None or end is None:
        return None
    length_mm = _dist3(start, end) * MM_PER_INCH
    out: dict[str, Any] = {
        "section": section.name,
        "standard": section.standard,
        "length_mm": round(length_mm, 3),
    }
    if section.kg_per_m is not None:
        out["kg_per_m"] = round(section.kg_per_m, 3)
        out["mass_kg"] = round(section.kg_per_m * length_mm / 1000.0, 3)
    return out


# ---------------------------------------------------------------------------
# Public shape & array dispatchers
# ---------------------------------------------------------------------------


def expand_shape_spec(
    raw: Any,
    ctx: str,
    units: str,
    unit_scale: float,
    valid_materials: set[str],
    valid_tags: set[str],
    material_uv_sizes: dict[str, tuple[float, float] | None],
    plan_has_textures: bool,
    parse_attr_dicts_fn: Any,
    errors: list[str],
) -> list[dict[str, Any]]:
    """Validate one shape object and expand it into normalized ``file_build`` face dicts."""
    if not isinstance(raw, dict):
        errors.append(f"{ctx}: expected a shape object, got {type(raw).__name__}")
        return []

    stype = raw.get("type")
    if not isinstance(stype, str) or stype not in SHAPE_TYPES:
        allowed_list = ", ".join(sorted(SHAPE_TYPES))
        errors.append(f"{ctx}.type: expected one of ({allowed_list}), got {stype!r}")
        return []

    allowed_keys = SHAPE_TYPE_KEYS[stype]
    unknown = sorted(set(raw) - allowed_keys)
    if unknown:
        errors.append(f"{ctx}: unknown key(s) for {stype}: {', '.join(repr(k) for k in unknown)}")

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

    if "hidden" in raw and not isinstance(raw["hidden"], bool):
        errors.append(f"{ctx}.hidden: expected boolean, got {type(raw['hidden']).__name__}")

    attrs = parse_attr_dicts_fn(raw.get("attributes"), f"{ctx}.attributes", errors)

    common = {
        "material": mat_name if isinstance(mat_name, str) and mat_name in valid_materials else None,
        "back_material": (
            back_mat_name
            if isinstance(back_mat_name, str) and back_mat_name in valid_materials
            else None
        ),
        "tag": tag_name if isinstance(tag_name, str) and tag_name in valid_tags else None,
        "hidden": bool(raw.get("hidden", False)),
        "attribute_dicts": attrs,
    }
    uv_scale = _uv_scale_for_shape(common["material"], material_uv_sizes, plan_has_textures)

    if stype == "member":
        return _build_member_faces(raw, ctx, units, unit_scale, common, uv_scale, errors)
    if stype == "box":
        return _build_box_faces(raw, ctx, units, unit_scale, common, uv_scale, errors)
    if stype == "extrude":
        return _build_extrude_faces(raw, ctx, units, unit_scale, common, uv_scale, errors)
    if stype == "cylinder":
        return _build_cylinder_or_cone_faces(
            raw, ctx, units, unit_scale, common, uv_scale, errors, is_cone=False
        )
    if stype == "cone":
        return _build_cylinder_or_cone_faces(
            raw, ctx, units, unit_scale, common, uv_scale, errors, is_cone=True
        )
    if stype == "sphere":
        return _build_sphere_faces(raw, ctx, unit_scale, common, uv_scale, errors)
    if stype == "revolve":
        return _build_revolve_faces(raw, ctx, units, unit_scale, common, uv_scale, errors)
    return _build_sweep_faces(raw, ctx, units, unit_scale, common, uv_scale, errors)


def expand_instance_array(
    base_inst: dict[str, Any],
    array_raw: Any,
    ctx: str,
    unit_scale: float,
    rodrigues_fn: Any,
    matmul3_fn: Any,
    errors: list[str],
) -> list[dict[str, Any]]:
    """Validate and expand ``instance.array`` (``linear``, ``grid``, ``radial``) with numbered names."""
    if not isinstance(array_raw, dict):
        errors.append(f"{ctx}.array: expected an object, got {type(array_raw).__name__}")
        return [base_inst]

    atype = array_raw.get("type")
    if not isinstance(atype, str) or atype not in ARRAY_TYPES:
        errors.append(f"{ctx}.array.type: expected 'linear', 'grid', or 'radial', got {atype!r}")
        return [base_inst]

    unknown = sorted(set(array_raw) - ARRAY_TYPE_KEYS[atype])
    if unknown:
        errors.append(
            f"{ctx}.array: unknown key(s) for {atype}: {', '.join(repr(k) for k in unknown)}"
        )

    base_name = base_inst["name"] or base_inst["definition"]
    t0: Point3 = base_inst["translation"]
    m0 = base_inst["matrix3x3"]
    identity = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    m0_mat = m0 if m0 is not None else identity

    out: list[dict[str, Any]] = []

    if atype == "linear":
        count = _pos_int(
            array_raw.get("count"),
            f"{ctx}.array.count",
            errors,
            min_val=1,
            max_val=_MAX_ARRAY_COPIES,
        )
        step = _parse_point3(array_raw.get("step"), f"{ctx}.array.step", unit_scale, errors)
        if count is None or step is None:
            return [base_inst]
        for i in range(count):
            copy = dict(base_inst)
            copy["name"] = f"{base_name}_{i + 1}"
            copy["translation"] = (
                t0[0] + i * step[0],
                t0[1] + i * step[1],
                t0[2] + i * step[2],
            )
            out.append(copy)
        return out

    if atype == "grid":
        counts_raw = array_raw.get("counts")
        steps_raw = array_raw.get("steps")
        if not isinstance(counts_raw, list) or len(counts_raw) not in (2, 3):
            errors.append(f"{ctx}.array.counts: expected 2 or 3 positive integers [nx, ny[, nz]]")
            return [base_inst]
        if not isinstance(steps_raw, list) or len(steps_raw) != len(counts_raw):
            errors.append(
                f"{ctx}.array.steps: expected {len(counts_raw)} step vectors [dx, dy, dz]"
            )
            return [base_inst]
        counts: list[int] = []
        steps: list[Point3] = []
        total = 1
        for k, c_raw in enumerate(counts_raw):
            c = _pos_int(
                c_raw, f"{ctx}.array.counts[{k}]", errors, min_val=1, max_val=_MAX_ARRAY_COPIES
            )
            if c is None:
                return [base_inst]
            total *= c
            counts.append(c)
        if total > _MAX_ARRAY_COPIES:
            errors.append(f"{ctx}.array: grid total {total} exceeds max {_MAX_ARRAY_COPIES}")
            return [base_inst]
        for k, s_raw in enumerate(steps_raw):
            sp = _parse_point3(s_raw, f"{ctx}.array.steps[{k}]", unit_scale, errors)
            if sp is None:
                return [base_inst]
            steps.append(sp)

        if len(counts) == 2:
            nx, ny = counts
            sx, sy = steps
            for ix in range(nx):
                for iy in range(ny):
                    copy = dict(base_inst)
                    copy["name"] = f"{base_name}_{ix + 1}_{iy + 1}"
                    copy["translation"] = (
                        t0[0] + ix * sx[0] + iy * sy[0],
                        t0[1] + ix * sx[1] + iy * sy[1],
                        t0[2] + ix * sx[2] + iy * sy[2],
                    )
                    out.append(copy)
        else:
            nx, ny, nz = counts
            sx, sy, sz = steps
            for ix in range(nx):
                for iy in range(ny):
                    for iz in range(nz):
                        copy = dict(base_inst)
                        copy["name"] = f"{base_name}_{ix + 1}_{iy + 1}_{iz + 1}"
                        copy["translation"] = (
                            t0[0] + ix * sx[0] + iy * sy[0] + iz * sz[0],
                            t0[1] + ix * sx[1] + iy * sy[1] + iz * sz[1],
                            t0[2] + ix * sx[2] + iy * sy[2] + iz * sz[2],
                        )
                        out.append(copy)
        return out

    # radial
    count = _pos_int(
        array_raw.get("count"), f"{ctx}.array.count", errors, min_val=1, max_val=_MAX_ARRAY_COPIES
    )
    center = (
        _parse_point3(array_raw["center"], f"{ctx}.array.center", unit_scale, errors)
        if "center" in array_raw and array_raw["center"] is not None
        else (0.0, 0.0, 0.0)
    )
    axis = (
        _parse_dir_vec3(array_raw["axis"], f"{ctx}.array.axis", errors)
        if "axis" in array_raw and array_raw["axis"] is not None
        else (0.0, 0.0, 1.0)
    )
    rotate = array_raw.get("rotate", True)
    if not isinstance(rotate, bool):
        errors.append(f"{ctx}.array.rotate: expected boolean")
        return [base_inst]

    has_step = "step_deg" in array_raw and array_raw["step_deg"] is not None
    has_angle = "angle_deg" in array_raw and array_raw["angle_deg"] is not None
    if has_step and has_angle:
        errors.append(f"{ctx}.array: specify either 'angle_deg' or 'step_deg', not both")
        return [base_inst]
    step_deg: float | None = None
    if has_step:
        step_deg = _finite_number(array_raw["step_deg"], f"{ctx}.array.step_deg", errors)
    else:
        angle_deg = _finite_number(
            array_raw.get("angle_deg", 360.0), f"{ctx}.array.angle_deg", errors
        )
        if angle_deg is not None and count is not None:
            if count == 1:
                step_deg = 0.0
            elif abs(abs(angle_deg) - 360.0) <= 1e-6:
                step_deg = angle_deg / count
            else:
                step_deg = angle_deg / (count - 1)

    if count is None or center is None or axis is None or step_deg is None:
        return [base_inst]

    rel_t = _vsub(t0, center)
    for k in range(count):
        ang_rad = math.radians(k * step_deg)
        rk = rodrigues_fn(axis, ang_rad)
        rot_rel = (
            rk[0] * rel_t[0] + rk[1] * rel_t[1] + rk[2] * rel_t[2],
            rk[3] * rel_t[0] + rk[4] * rel_t[1] + rk[5] * rel_t[2],
            rk[6] * rel_t[0] + rk[7] * rel_t[1] + rk[8] * rel_t[2],
        )
        copy = dict(base_inst)
        copy["name"] = f"{base_name}_{k + 1}"
        copy["translation"] = _vadd(center, rot_rel)
        if rotate:
            copy["matrix3x3"] = matmul3_fn(rk, m0_mat)
        out.append(copy)
    return out
