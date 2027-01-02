"""core/file_check.py — Overlapping and floating objects in a saved ``.skp`` file, offline.

Two faults that are easy to miss in a picture and hard to see in numbers:

* **Clashes:** two objects occupy the same space (a cupboard that stands in a wall). Found with
  cross-sections of the real solids, not with their boxes, so a chair under a table is fine.
  An overlap thinner than the tolerance counts too when a part goes through another one: a
  1.4 mm steel truss in a roof would have to move far to be clear of it. A thin part that lies
  wholly inside another one is not reported: a frame is often drawn inside a solid wall.
* **Floating objects:** objects that touch nothing which leads to the rest of the model (a car
  that hovers above the road). Objects at the lowest level of the main group are not reported,
  because the ground is often not modelled.
* **Hovering walls:** heavy, tall objects that stand on nothing, a little above what should carry
  them. A whole storey can hover like this while a stair or a pipe still joins it to the rest, so
  it does not count as floating.

An object is a component up to 5 m wide with all its parts, or else a single body. Parts of one
object are not checked against each other: a tap may well stick into its basin.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

import numpy as np

from su_mcp_bridge.core.file_mode import (
    _build_unique_child_paths,
    _effective_tag,
    _instance_kind,
    _is_manifold_solid,
    _multiply_matrices,
    _normalize_matrix,
    _open_and_parse,
)
from su_mcp_bridge.core.file_view import (
    _IDENTITY_MAT,
    DEFAULT_TAG,
    _entity_tag_str,
    _LocalDefMesh,
    _transform_points_mm,
)
from su_mcp_bridge.core.surfaces import Surfaces

# A component up to this width counts as one object, a larger one as a container (a storey, a wing)
_OBJECT_MAX_MM = 5000.0
# Point-triangle pairs per step, to keep memory low
_CHUNK = 1_000_000
# What hovers: tall and heavy like a wall or a chimney, over something within this distance.
# Windows and cupboards hang in or on a wall, so lighter objects are not looked at.
_HOVER_HEIGHT_MM, _HOVER_VOLUME_M3, _HOVER_REACH_MM = 1000.0, 0.3, 1000.0
# A gap that people leave on purpose: a joint, a frame
_HOVER_LEAST_MM = 30.0
# A ceiling board or a parapet that touches a small share of a wall does not carry it
_HOVER_CARRIED = 0.2
# Thinner overlaps than this come from rounding
_THIN_LEAST_MM = 0.2
# Screws, nails and wires go through other parts on purpose: slim in two directions
_FASTENER_MM = 15.0
_NOT_MADE = object()


def _cross(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """np.cross for rows of three numbers. It is called very often, for only a few rows."""
    a0, a1, a2 = a[..., 0], a[..., 1], a[..., 2]
    b0, b1, b2 = b[..., 0], b[..., 1], b[..., 2]
    result = np.empty(np.broadcast_shapes(a.shape, b.shape))
    result[..., 0] = a1 * b2 - a2 * b1
    result[..., 1] = a2 * b0 - a0 * b2
    result[..., 2] = a0 * b1 - a1 * b0
    return result


class _Body:
    """The triangles of one placed definition, in model millimetres."""

    __slots__ = ("tris", "low", "high", "lo", "hi", "closed", "cuts", "_faces")

    def __init__(self, tris: np.ndarray, closed: bool) -> None:
        self.tris = tris
        self.low, self.high = tris[:, :, 2].min(1), tris[:, :, 2].max(1)
        points = tris.reshape(-1, 3)
        self.lo, self.hi = points.min(0), points.max(0)
        self.closed = closed
        self.cuts: dict[float, _Cut] = {}
        self._faces: tuple[np.ndarray, ...] | None = None

    def faces(self) -> tuple[np.ndarray, ...]:
        """Of every triangle the first corner, two edges, the direction it faces and its length."""
        if self._faces is None:
            a = self.tris[:, 0]
            u, v = self.tris[:, 1] - a, self.tris[:, 2] - a
            normal = _cross(u, v)
            self._faces = a, u, v, normal, np.linalg.norm(normal, axis=1)
        return self._faces


class _Cut:
    """Where a body crosses one height. Kept, because its neighbours ask for the same heights."""

    __slots__ = ("outline", "low", "high", "lo", "hi", "_shape")

    def __init__(self, outline: np.ndarray) -> None:
        self.outline = outline
        self._shape: Any = _NOT_MADE
        if len(outline):
            self.low, self.high = outline.min(1), outline.max(1)
            self.lo, self.hi = self.low.min(0), self.high.max(0)

    def in_box(self, lo: np.ndarray, hi: np.ndarray) -> bool | None:
        """True when the box is inside the body, False when outside, None when a line crosses it."""
        if ((self.low < hi) & (self.high > lo)).all(1).any():
            return None
        x, y = (lo + hi) / 2
        return _is_inside(self.outline, x, y)

    def shape(self) -> Any:
        """The whole cross-section, as a shapely geometry or None."""
        import shapely

        if self._shape is _NOT_MADE:
            lines = shapely.union_all(shapely.linestrings(self.outline))
            inside = []
            for face in shapely.get_parts(shapely.polygonize(shapely.get_parts(lines))):
                point = shapely.point_on_surface(face)
                if _is_inside(self.outline, point.x, point.y):
                    inside.append(face)
            self._shape = shapely.union_all(inside) if inside else None
        return self._shape


class _Object:
    __slots__ = ("path", "tag", "bodies", "lo", "hi")

    def __init__(self, path: str, tag: str, bodies: list[_Body]) -> None:
        self.path, self.tag, self.bodies = path, tag, bodies
        self.lo = np.min([b.lo for b in bodies], axis=0)
        self.hi = np.max([b.hi for b in bodies], axis=0)


def _collect_objects(
    model: Any, hidden: set[str] | None = None, ai_ids: dict[str, str] | None = None
) -> list[_Object]:
    """The visible objects of a model.

    The paths of hidden ones are added to *hidden*, and the ids that the live tools gave to
    objects to *ai_ids*, by path. A part inside such an object has the id of that object.
    """
    meshes: dict[int, tuple[np.ndarray, bool] | None] = {}

    def local_mesh(defn: Any) -> tuple[np.ndarray, bool] | None:
        if id(defn) not in meshes:
            mesh = _LocalDefMesh(defn)
            visible = ~np.asarray(mesh.face_hidden, dtype=bool)
            if len(mesh.face_tri_v0) and visible.any():
                corners = (mesh.face_tri_v0, mesh.face_tri_v1, mesh.face_tri_v2)
                tris = np.stack([np.asarray(c)[visible] for c in corners], axis=1)
                meshes[id(defn)] = (tris, bool(visible.all()) and _is_manifold_solid(defn))
            else:
                meshes[id(defn)] = None
        return meshes[id(defn)]

    def body(defn: Any, matrix: tuple[float, ...]) -> _Body | None:
        mesh = local_mesh(defn)
        if mesh is None:
            return None
        points = _transform_points_mm(mesh[0].reshape(-1, 3), matrix)
        return _Body(np.asarray(points, dtype=np.float64).reshape(-1, 3, 3), mesh[1])

    def children(defn: Any, matrix: tuple[float, ...], tag: str, path: str):
        for inst, child, child_path in _build_unique_child_paths(defn.instances, model, path):
            if getattr(inst, "hidden", False):
                if hidden is not None:
                    hidden.add(child_path)
                continue
            if ai_ids is not None:
                own_id = (inst.attribute_dictionaries or {}).get("su_mcp_bridge", {}).get("ai_id")
                ai_id = own_id or ai_ids.get(path)
                if ai_id:
                    ai_ids[child_path] = str(ai_id)
            yield (
                inst,
                child,
                _multiply_matrices(matrix, _normalize_matrix(inst.matrix)),
                _effective_tag(_entity_tag_str(inst), tag),
                child_path,
            )

    def all_bodies(defn: Any, matrix: tuple[float, ...], path: str) -> list[_Body]:
        own = body(defn, matrix)
        found = [own] if own is not None else []
        for _inst, child, child_matrix, _tag, child_path in children(defn, matrix, "", path):
            found.extend(all_bodies(child, child_matrix, child_path))
        return found

    objects: list[_Object] = []

    def walk(defn: Any, matrix: tuple[float, ...], tag: str, path: str) -> None:
        own = body(defn, matrix)
        if own is not None:
            objects.append(_Object(path or "(loose geometry)", tag, [own]))
        for inst, child, child_matrix, child_tag, child_path in children(defn, matrix, tag, path):
            if _instance_kind(inst, child) == "component":
                bodies = all_bodies(child, child_matrix, child_path)
                if not bodies:
                    continue
                whole = _Object(child_path, child_tag, bodies)
                if (whole.hi - whole.lo)[:2].max() <= _OBJECT_MAX_MM:
                    objects.append(whole)
                    continue
            walk(child, child_matrix, child_tag, child_path)

    walk(model.root, _IDENTITY_MAT, DEFAULT_TAG, "")
    return objects


def _outline(body: _Body, z: float) -> np.ndarray:
    """The lines in which a body crosses a horizontal plane, as an (n, 2, 2) array."""
    tris = body.tris[(body.low < z) & (body.high > z)]
    height = tris[:, :, 2] - z
    ends = np.full((len(tris), 2, 2), np.nan)
    filled = np.zeros(len(tris), dtype=int)
    for i in range(3):
        j = (i + 1) % 3
        rows = np.flatnonzero((height[:, i] < 0) != (height[:, j] < 0))
        share = height[rows, i] / (height[rows, i] - height[rows, j])
        points = tris[rows, i] + (tris[rows, j] - tris[rows, i]) * share[:, None]
        ends[rows, filled[rows]] = points[:, :2]
        filled[rows] += 1
    ends = ends[filled == 2].round(2)
    return ends[(ends[:, 0] != ends[:, 1]).any(1)]


def _is_inside(outline: np.ndarray, x: float, y: float) -> bool:
    a, b = outline[:, 0], outline[:, 1]
    rows = (a[:, 1] > y) != (b[:, 1] > y)
    a, b = a[rows], b[rows]
    crossing = a[:, 0] + (y - a[:, 1]) / (b[:, 1] - a[:, 1]) * (b[:, 0] - a[:, 0])
    return bool((crossing > x).sum() % 2)


def _cut(body: _Body, z: float) -> _Cut:
    cut = body.cuts.get(z)
    if cut is None:
        cut = body.cuts[z] = _Cut(_outline(body, z))
    return cut


def _section(body: _Body, z: float, lo: np.ndarray, hi: np.ndarray) -> Any:
    """The cross-section of a closed body at *z* inside a box, as a shapely geometry or None."""
    import shapely

    cut = _cut(body, z)
    if not len(cut.outline):
        return None
    inside = cut.in_box(lo[:2], hi[:2])
    if inside is None:
        return cut.shape()
    # No line in the box: all of it is inside the body, or nothing
    return shapely.box(*lo[:2], *hi[:2]) if inside else None


def _apart(p: _Body, q: _Body, z: float, lo: np.ndarray, hi: np.ndarray) -> bool:
    """Whether two bodies surely share nothing at a height, seen without making their shapes."""
    a, b = _cut(p, z), _cut(q, z)
    if not len(a.outline) or not len(b.outline):
        return True
    lo, hi = np.maximum(np.maximum(a.lo, b.lo), lo[:2]), np.minimum(np.minimum(a.hi, b.hi), hi[:2])
    if (lo >= hi).any():
        return True
    return a.in_box(lo, hi) is False or b.in_box(lo, hi) is False


def _cut_to_box(tris: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """The corners of what is left of triangles inside a box."""
    corners = [np.empty((0, 3))]
    for shape in tris[((tris.min(1) <= hi) & (tris.max(1) >= lo)).all(1)]:
        for axis in range(3):
            for side, wall in ((1.0, lo[axis]), (-1.0, -hi[axis])):
                inward = side * shape[:, axis] - wall
                kept = []
                for i, here in enumerate(inward):
                    before = inward[i - 1]
                    if (here < 0) != (before < 0):
                        share = before / (before - here)
                        kept.append(shape[i - 1] + share * (shape[i] - shape[i - 1]))
                    if here >= 0:
                        kept.append(shape[i])
                shape = np.array(kept).reshape(-1, 3)
                if not len(shape):
                    break
            if not len(shape):
                break
        corners.append(shape)
    return np.concatenate(corners)


class _WayOut:
    """How far a body goes on from a point inside it along a direction, inf when far.

    Up to a face square to the direction, the distance along the line. A face at an angle goes on
    beside the line, so there it is the farthest corner within *reach* that counts.
    """

    def __init__(self, body: _Body, point: np.ndarray, reach: float) -> None:
        self.body, self.point, self.reach = body, point, reach
        a, u, self.v, self.normal, self.size = body.faces()
        self.out = point - a
        self.side, self.above = _cross(self.out, u), (self.out * self.normal).sum(1)
        self.corners: np.ndarray | None = None

    def along(self, way: np.ndarray) -> float:
        facing = -(self.normal @ way)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = self.above / facing
            # The crossing in shares of both edges, with a little more, so none slips between two
            first = (self.out * _cross(way, self.v)).sum(1) / facing
            second = (self.side @ way) / facing
            hit = (t > 0) & (first >= -1e-9) & (second >= -1e-9) & (first + second <= 1 + 1e-9)
        if not hit.any():
            return float("inf")
        nearest = t[hit].min()
        if (np.abs(facing[hit]) > 0.999 * self.size[hit])[t[hit] <= nearest + 1e-3].any():
            return float(nearest)
        point, reach = self.point, self.reach
        if self.corners is None:
            self.corners = _cut_to_box(self.body.tris, point - reach, point + reach) - point
        far = self.corners @ way
        if len(far):
            # Cut off by a side of the box that faces this way: the body goes on behind it
            cut = self.corners[far >= far.max() - 1e-6] * np.sign(way) >= reach - 1e-6
            if not (cut & (np.abs(way) > 1e-3)).any():
                return float(far.max())
        return float("inf")


def _distance_to_clear(
    p: _Body, q: _Body, point: np.ndarray, tol: float, enough: float = 0.0
) -> float:
    """How far one body has to move to be clear of the other around a point where both are.

    Stops at the first way that is not longer than *enough*: then the shortest is not either.
    """
    ways = [np.array([[0.0, 0.0, 1.0]])]
    reach = 3 * tol
    for body in (p, q):
        tris, (*_rest, normal, length) = body.tris, body.faces()
        near = ((tris.min(1) <= point + reach) & (tris.max(1) >= point - reach)).all(1)
        normal, length = normal[near], length[near]
        order = np.argsort(-length)[:200]
        order = order[length[order] > 1e-6]
        ways.append(normal[order] / length[order, None])
    directions = np.concatenate(ways).round(4)
    first = directions[np.arange(len(directions)), np.abs(directions).argmax(1)]
    directions = directions * np.sign(first)[:, None]  # there or back is one
    out_p, out_q = _WayOut(p, point, reach), _WayOut(q, point, reach)
    shortest = float("inf")
    # Large faces first: across them a thin part is soon clear
    for x, y, z in dict.fromkeys(map(tuple, (directions + 0.0).tolist())):
        way = np.array([x, y, z])
        for one, other in ((out_p, out_q), (out_q, out_p)):
            there = one.along(way)
            if there < shortest:
                shortest = min(shortest, there + other.along(-way))
        if shortest <= enough:
            break
    return shortest


def _is_fastener(body: _Body) -> bool:
    points = body.tris.reshape(-1, 3)
    points = points - points.mean(0)
    axes = np.linalg.eigh(points.T @ points)[1]
    return bool(np.sort(np.ptp(points @ axes, axis=0))[1] <= _FASTENER_MM)


class _Places:
    """Where to measure how deep a common part is. Without any when it is too thin to count."""

    def __init__(self, part: Any) -> None:
        import shapely

        # Not only the widest place: in an angle that is its corner, where no way leads out
        pieces = shapely.get_parts(shapely.delaunay_triangles(part))
        middles = shapely.centroid(pieces[np.argsort(-shapely.area(pieces))][:3])
        self.part = part
        self.middles = [m.coords[0] for m in middles if part.contains(m)]
        self._widest: list[Any] | None = None

    def __iter__(self) -> Iterator[Any]:
        yield from self.middles
        yield from self.widest()

    def widest(self) -> list[Any]:
        """The middle of the largest circle in the part. Slow to find, so only when needed."""
        import shapely

        if self._widest is None:
            circle = shapely.maximum_inscribed_circle(self.part)
            self._widest = [circle.coords[0]] if 2 * circle.length >= _THIN_LEAST_MM else []
        return self._widest


def _goes_through(
    p: _Body, q: _Body, sections: list[tuple[float, Any, Any, Any]], tol: float
) -> float:
    """How deep a part sits in another one where the overlap itself is thinner than *tol*.

    0 when it is not deeper than *tol*, or when one of the two lies wholly inside the other.
    """
    import shapely

    p_out = p.lo[2] < q.lo[2] - tol or p.hi[2] > q.hi[2] + tol
    q_out = q.lo[2] < p.lo[2] - tol or q.hi[2] > p.hi[2] + tol
    for _z, _common, of_p, of_q in sections:
        p_out = p_out or not of_q.buffer(tol).covers(of_p)
        q_out = q_out or not of_p.buffer(tol).covers(of_q)
    if not (p_out and q_out) or _is_fastener(p) or _is_fastener(q):
        return 0.0
    deepest = 0.0
    known: dict[bytes, _Places] = {}  # an upright part has the same shape at every height
    for z, common, _of_p, _of_q in sections:
        parts = shapely.get_parts(common)
        for part in parts[np.argsort(-shapely.area(parts))][:6]:
            shape = part.wkb
            places = known.get(shape)
            if places is None:
                places = known[shape] = _Places(part)
            # The least of all places counts. At or below this one the part changes nothing
            least = max(deepest, tol)
            depth = float("inf")
            for xy in places:
                depth = min(depth, _distance_to_clear(p, q, np.array([*xy, z]), tol, least))
                if depth <= least:
                    break
            if least < depth < float("inf") and places.widest():
                deepest = depth
    return deepest if deepest > tol + 0.01 else 0.0


def _surface_heights(body: _Body, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """The lowest and highest place of a body's surface in a box, never too narrow. Or empty."""
    tris = body.tris[(body.low <= hi[2]) & (body.high >= lo[2])]
    tris = tris[((tris.min(1) <= hi) & (tris.max(1) >= lo)).all(1)]
    if not len(tris):
        return np.empty(0)
    normal = _cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    low, high = tris[:, :, 2].min(1), tris[:, :, 2].max(1)
    level = np.abs(normal[:, 2]) > 1e-6 * np.linalg.norm(normal, axis=1)
    n, corner = normal[level], tris[level, 0]
    x, y = np.array([(x, y) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])]).T
    sides = (x - corner[:, :1]) * n[:, :1] + (y - corner[:, 1:2]) * n[:, 1:2]
    plane = corner[:, 2:] - sides / n[:, 2:]
    low[level] = np.maximum(low[level], plane.min(1))
    high[level] = np.minimum(high[level], plane.max(1))
    here = (low <= hi[2]) & (high >= lo[2]) & (low <= high + 1e-6)
    return np.concatenate([low[here], high[here]])


def _common_sections(
    p: _Body, q: _Body, lo: np.ndarray, hi: np.ndarray
) -> list[tuple[float, Any, Any, Any]]:
    """What two bodies share in a box at three heights: height, shared part, section of each."""
    import shapely

    found = []
    for share in (0.5, 0.15, 0.85):
        z = float(lo[2] + share * (hi[2] - lo[2]))
        z += min(0.0137, 0.1 * (hi[2] - lo[2]))  # beside faces at a round height
        if _apart(p, q, z, lo, hi):
            continue
        small, large = sorted((p, q), key=lambda x: len(x.tris))
        first = _section(small, z, lo, hi)
        second = _section(large, z, lo, hi) if first is not None else None
        if first is None or second is None:
            continue
        common = shapely.clip_by_rect(first.intersection(second), *lo[:2], *hi[:2])
        if common.geom_type == "GeometryCollection":  # shared edges beside the overlap
            parts = shapely.get_parts(common)
            common = shapely.union_all(parts[shapely.area(parts) > 0])
        if common.area > 0:
            found.append((z, common, *((first, second) if small is p else (second, first))))
    return found


def _clash(a: _Object, b: _Object, tol: float) -> dict[str, Any] | None:
    """The deepest overlap of two objects, or None when it is not deeper than *tol*."""
    import shapely

    best: dict[str, Any] | None = None
    for p in a.bodies:
        for q in b.bodies:
            lo, hi = np.maximum(p.lo, q.lo), np.minimum(p.hi, q.hi)
            if not (p.closed and q.closed) or (hi - lo).min() <= min(tol, _THIN_LEAST_MM):
                continue
            if min((p.hi - q.lo).min(), (q.hi - p.lo).min()) <= tol:
                continue  # a small step to the side and they are apart
            thin = _common_sections(p, q, lo, hi)
            if not thin:
                # A post can cross a sloping roof between those heights: look where both are
                for body in (p, q):
                    at = _surface_heights(body, lo, hi)
                    if len(at):
                        lo[2], hi[2] = max(lo[2], at.min()), min(hi[2], at.max())
                    if hi[2] - lo[2] <= _THIN_LEAST_MM:
                        break
                else:
                    thin = _common_sections(p, q, lo, hi)
            height = hi[2] - lo[2]
            shapes = [s[1] for s in thin if not s[1].buffer(-tol / 2).is_empty]
            areas = [s.area for s in shapes]
            depth = 0.0
            if shapes:
                widest = max(shapes, key=lambda s: s.area)
                width = 2 * shapely.maximum_inscribed_circle(widest).length
                depth = float(min(width, height))
            if depth <= tol and thin:
                depth = _goes_through(p, q, thin, tol)
                shapes = [item[1] for item in thin]
                areas = [common.area for common in shapes]
            if depth > tol and (best is None or depth > best["depth_mm"]):
                x0, y0, x1, y1 = shapely.union_all(shapes).bounds
                best = {
                    "depth_mm": round(depth, 1),
                    "volume_l": round(sum(areas) / 3 * float(height) / 1e6, 2),
                    "bounds_mm": [
                        [round(float(v), 1) for v in (x0, y0, lo[2])],
                        [round(float(v), 1) for v in (x1, y1, hi[2])],
                    ],
                }
    return best


def _edge_points(tris: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """Points on the triangle edges inside a box: both ends of what is left of each edge."""
    start = tris.reshape(-1, 3)
    end = tris[:, (1, 2, 0)].reshape(-1, 3)
    step = end - start
    with np.errstate(divide="ignore", invalid="ignore"):
        t0, t1 = (lo - start) / step, (hi - start) / step
    flat = step == 0
    outside = (flat & ((start < lo) | (start > hi))).any(1)
    enter = np.where(flat, -np.inf, np.minimum(t0, t1)).max(1).clip(0, 1)
    leave = np.where(flat, np.inf, np.maximum(t0, t1)).min(1).clip(0, 1)
    keep = ~outside & (enter <= leave)
    start, step, enter, leave = start[keep], step[keep], enter[keep, None], leave[keep, None]
    points = np.concatenate([start + step * enter, start + step * leave])
    points = points[((points >= lo - 0.5) & (points <= hi + 0.5)).all(1)]
    return np.unique(points.round(1), axis=0)


def _any_point_on(points: np.ndarray, tris: np.ndarray, tol: float) -> bool:
    """Whether a point lies within *tol* of a triangle."""
    normal = _cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normal, axis=1)
    tris, normal = tris[length > 1e-6], normal[length > 1e-6] / length[length > 1e-6][:, None]
    if not len(tris) or not len(points):
        return False
    size = max(1, _CHUNK // len(tris))
    for at in range(0, len(points), size):
        p = points[at : at + size]
        distance = p @ normal.T - (normal * tris[:, 0]).sum(1)
        rows, cols = np.nonzero(np.abs(distance) <= tol)
        inside = np.ones(len(rows), dtype=bool)
        for i in range(3):
            corner = tris[cols, i]
            edge = tris[cols, (i + 1) % 3] - corner
            inward = _cross(normal[cols], edge)
            inward /= np.linalg.norm(edge, axis=1)[:, None] + 1e-12
            inside &= ((p[rows] - corner) * inward).sum(1) >= -tol
        if inside.any():
            return True
    return False


def _touch(a: _Object, b: _Object, tol: float) -> bool:
    for p in a.bodies:
        for q in b.bodies:
            lo, hi = np.maximum(p.lo, q.lo) - tol, np.minimum(p.hi, q.hi) + tol
            if (hi < lo).any():
                continue
            near = [x.tris[((x.tris.min(1) <= hi) & (x.tris.max(1) >= lo)).all(1)] for x in (p, q)]
            if not (len(near[0]) and len(near[1])):
                continue
            for these, others in (near, near[::-1]):
                if _any_point_on(_edge_points(these, lo, hi), others, tol):
                    return True
    return False


def _gap_below(
    group: list[int], objects: list[_Object], bottom: float
) -> tuple[float | None, str | None]:
    """The smallest distance down to another object, and its path."""
    points = np.concatenate([b.tris.reshape(-1, 3) for i in group for b in objects[i].bodies])
    points = np.unique(points[points[:, 2] < bottom + 3].round(), axis=0)
    points = points[np.linspace(0, len(points) - 1, min(24, len(points))).astype(int)]
    members, best, below = set(group), None, None
    for i, other in enumerate(objects):
        if i in members or other.lo[2] > bottom:
            continue
        under = ((points[:, :2] >= other.lo[:2]) & (points[:, :2] <= other.hi[:2])).all(1)
        if not under.any() or (best is not None and bottom - other.hi[2] > best):
            continue
        tris = np.concatenate([b.tris for b in other.bodies])
        a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
        area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
        flat = np.abs(area) > 1e-3
        a, b, c, area = a[flat], b[flat], c[flat], area[flat]
        for x, y, z in points[under]:
            u = ((x - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (y - a[:, 1])) / area
            v = ((b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (x - a[:, 0]) * (b[:, 1] - a[:, 1])) / area
            hit = (u >= 0) & (v >= 0) & (u + v <= 1)
            level = a[hit, 2] + u[hit] * (b[hit, 2] - a[hit, 2]) + v[hit] * (c[hit, 2] - a[hit, 2])
            level = level[level <= z + 0.01]
            if len(level) and (best is None or z - level.max() < best):
                best, below = float(z - level.max()), other.path
    return (None if best is None else round(best, 1)), below


def _ignored_objects(
    model: Any, objects: list[_Object], ignore_tags: list[str] | None
) -> tuple[list[bool], dict[str, int], list[str]]:
    """Which objects have an ignored tag, how many each of these tags has, and notes about them."""
    wanted = {t.strip().lower() for t in ignore_tags or []}
    names = {layer.name.strip().lower(): layer.name for layer in model.layers}
    ignored = [o.tag.strip().lower() in wanted for o in objects]
    tags = dict(Counter(o.tag for o, out in zip(objects, ignored, strict=True) if out))
    notes = []
    if unknown := sorted(wanted - set(names)):
        notes.append(f"No such tag: {', '.join(unknown)}")
    used = {t.strip().lower() for t in tags}
    if unused := sorted(names[t] for t in (wanted & set(names)) - used):
        notes.append(
            f"No object has the tag {', '.join(unused)}, so nothing was ignored for it. "
            "A tag on a part inside an object does not count."
        )
    return ignored, tags, notes


def _count(number: int, one: str, more: str = "") -> str:
    return f"{number} {one if number == 1 else more or one + 's'}"


def _tags(tags: dict[str, int]) -> str:
    return f"{'tag' if len(tags) == 1 else 'tags'} {', '.join(sorted(tags))}"


def _hovering(objects: list[_Object], tol: float) -> list[dict[str, Any]]:
    """Tall, heavy objects with nothing under them but a gap."""
    places, owner = [], []
    random = np.random.default_rng(1)
    for i, item in enumerate(objects):
        if item.hi[2] - item.lo[2] < _HOVER_HEIGHT_MM:
            continue
        tris = np.concatenate([b.tris for b in item.bodies])
        cross = _cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        middle = (item.lo + item.hi) / 2
        volume = abs(((tris[:, 0] - middle) * cross).sum()) / 6e9
        if volume < _HOVER_VOLUME_M3:
            continue
        foot = (tris[:, :, 2].max(1) < item.lo[2] + 3) & (np.abs(cross[:, 2]) > 2)
        tris, area = tris[foot], np.abs(cross[foot, 2]) / 2
        if not len(tris):
            continue
        count = int(np.clip(area.sum() / 1e4, 40, 400))
        pick = random.choice(len(tris), count, p=area / area.sum())
        u, v = random.random((2, count))
        fold = u + v > 1
        u[fold], v[fold] = 1 - u[fold], 1 - v[fold]
        a, b, c = (tris[pick, k] for k in range(3))
        places.append(a + (b - a) * u[:, None] + (c - a) * v[:, None])
        owner.append(np.full(count, i))
    if not places:
        return []
    points, who = np.concatenate(places), np.concatenate(owner)
    gap, below = np.full(len(points), np.inf), np.full(len(points), -1)
    for n, (level, side, of) in enumerate(Surfaces(objects, set()).at(points[:, :2])):
        under = np.flatnonzero((of != who[n]) & (level <= points[n, 2] + tol))
        if len(under):
            top = under[-1]
            # An underside as the nearest face below: the point is inside that solid
            gap[n] = 0.0 if side[top] < 0 else max(0.0, points[n, 2] - level[top])
            below[n] = of[top]
    found = []
    for i in np.unique(who):
        mine = who == i
        near = (gap[mine] > max(tol, _HOVER_LEAST_MM)) & (gap[mine] <= _HOVER_REACH_MM)
        carried = float((gap[mine] <= max(tol, _HOVER_LEAST_MM)).mean())
        if carried > _HOVER_CARRIED or near.mean() < 0.3:
            continue
        under = int(np.bincount(below[mine][near]).argmax())
        item, base = objects[i], objects[under]
        # Something hung above a bench or a floor is not a fault, a storey above another one is
        tall = item.hi[2] - item.lo[2] >= 2 * _HOVER_HEIGHT_MM
        if not tall and base.hi[2] - base.lo[2] < _HOVER_HEIGHT_MM:
            continue
        found.append(
            {
                "index": int(i),
                "object": item.path,
                "tag": item.tag,
                "gap_mm": round(float(np.median(gap[mine][near])), 1),
                "above": base.path,
                "carried_percent": round(carried * 100),
                "bounds_mm": [[round(float(v), 1) for v in p] for p in (item.lo, item.hi)],
            }
        )
    return sorted(found, key=lambda f: -f["gap_mm"])


def file_check(
    path: str,
    *,
    tolerance_mm: float = 5.0,
    ignore_tags: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Find objects that overlap, float or hover above their support in a ``.skp`` file.

    Parameters
    ----------
    path:
        Path to a ``.skp`` file on disk.
    tolerance_mm:
        Overlaps up to this depth and gaps up to this width are accepted (default 5 mm). The
        depth of a thin part that goes through another one is how far it has to move to be clear.
    ignore_tags:
        Tags whose objects are not reported. They still support other objects. The reply names
        these tags under ``ignored``, with the number of objects and of findings left out.
    max_results:
        Longest list returned, worst first (default 50). The counts are always complete.

    ``status`` is ``ok`` only when everything was checked and nothing was found. Otherwise it is
    ``issues_found``, ``issues_ignored`` (the only findings are at ignored tags),
    ``partly_checked`` (nothing found, but hidden objects or open bodies were not checked) or
    ``nothing_checked`` (no object in the file).
    """
    import shapely

    if isinstance(tolerance_mm, bool) or not isinstance(tolerance_mm, (int, float)):
        return {"error": f"tolerance_mm must be a number, got {tolerance_mm!r}"}
    if not 0 < tolerance_mm <= 1000:
        return {"error": f"tolerance_mm must be above 0 and at most 1000, got {tolerance_mm!r}"}
    if isinstance(max_results, bool) or not isinstance(max_results, int) or max_results < 1:
        return {"error": f"max_results must be a positive integer, got {max_results!r}"}
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or model is None:
        return err or {"error": f"Failed to parse {path}"}

    tol = float(tolerance_mm)
    hidden: set[str] = set()
    ai_ids: dict[str, str] = {}
    objects = _collect_objects(model, hidden, ai_ids)
    ignored, tags, tag_notes = _ignored_objects(model, objects, ignore_tags)
    boxes = shapely.box(
        [o.lo[0] - tol for o in objects],
        [o.lo[1] - tol for o in objects],
        [o.hi[0] + tol for o in objects],
        [o.hi[1] + tol for o in objects],
    )
    parent = list(range(len(objects)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # Objects with an ignored tag are checked too, so that the reply can say what it leaves out
    clashes: list[dict[str, Any]] = []
    clashes_ignored: list[dict[str, Any]] = []
    touching: list[tuple[int, int]] = []
    first, second = shapely.STRtree(boxes).query(boxes) if objects else ([], [])
    for i, j in zip(first, second, strict=True):
        a, b = objects[i], objects[j]
        if i >= j or a.lo[2] > b.hi[2] + tol or b.lo[2] > a.hi[2] + tol:
            continue
        found = _clash(a, b, tol)
        if found is None:
            touching.append((i, j))
            continue
        parent[find(i)] = find(j)
        clash = {"a": a.path, "tag_a": a.tag, "b": b.path, "tag_b": b.tag, **found}
        (clashes_ignored if ignored[i] or ignored[j] else clashes).append(clash)
    for i, j in touching:
        if find(i) != find(j) and _touch(objects[i], objects[j], tol):
            parent[find(i)] = find(j)

    groups: dict[int, list[int]] = {}
    for i in range(len(objects)):
        groups.setdefault(find(i), []).append(i)
    floating: list[dict[str, Any]] = []
    floating_ignored = 0
    if groups:
        main = max(groups.values(), key=len)
        ground = min(objects[i].lo[2] for i in main)
        for group in groups.values():
            bottom = min(float(objects[i].lo[2]) for i in group)
            if group is main or bottom <= ground + tol:
                continue
            if all(ignored[i] for i in group):
                floating_ignored += 1
                continue
            gap, below = _gap_below(group, objects, bottom)
            lo = np.min([objects[i].lo for i in group], axis=0)
            hi = np.max([objects[i].hi for i in group], axis=0)
            floating.append(
                {
                    "objects": [objects[i].path for i in group[:5]],
                    "object_count": len(group),
                    "tags": sorted({objects[i].tag for i in group}),
                    "gap_below_mm": gap,
                    "below": below,
                    "bounds_mm": [[round(float(v), 1) for v in p] for p in (lo, hi)],
                }
            )

    clashes.sort(key=lambda c: -c["depth_mm"])
    floating.sort(key=lambda f: -(f["gap_below_mm"] or 0))
    hovering, hovering_ignored = [], 0
    for item in _hovering(objects, tol):
        if ignored[item.pop("index")]:
            hovering_ignored += 1
        else:
            hovering.append(item)

    def by_tags(items: list[dict[str, Any]]) -> dict[str, int]:
        pairs = Counter(" / ".join(sorted((c["tag_a"], c["tag_b"]))) for c in items)
        return dict(pairs.most_common())

    left_out = len(clashes_ignored) + floating_ignored + hovering_ignored
    open_bodies = sum(any(not b.closed for b in o.bodies) for o in objects)
    if clashes or floating or hovering:
        status = "issues_found"
    elif left_out:
        status = "issues_ignored"
    elif not objects:
        status = "nothing_checked"
    else:
        status = "partly_checked" if open_bodies or hidden else "ok"
    result: dict[str, Any] = {
        "status": status,
        "path": str(resolved),
        "tolerance_mm": tol,
        "objects_checked": len(objects) - sum(ignored),
        "clash_count": len(clashes),
        "clashes_by_tags": by_tags(clashes),
        "clashes": clashes[:max_results],
        "floating_count": len(floating),
        "floating": floating[:max_results],
        "hovering_count": len(hovering),
        "hovering": hovering[:max_results],
    }
    named = [p for c in result["clashes"] for p in (c["a"], c["b"])]
    named += [p for f in result["floating"] for p in (*f["objects"], f["below"])]
    named += [p for h in result["hovering"] for p in (h["object"], h["above"])]
    if any(p in ai_ids for p in named):
        result["ai_ids"] = {p: ai_ids[p] for p in named if p in ai_ids}
    notes = []
    if tags:
        result["ignored"] = {
            "tags": tags,
            "objects": sum(ignored),
            "findings": left_out,
            "clash_count": len(clashes_ignored),
            "clashes_by_tags": by_tags(clashes_ignored),
            "floating_count": floating_ignored,
            "hovering_count": hovering_ignored,
        }
        notes.append(
            f"Ignored: {_count(sum(ignored), 'object')} with the {_tags(tags)}. "
            f"Left out of this result: {_count(len(clashes_ignored), 'clash', 'clashes')}, "
            f"{floating_ignored} floating, {hovering_ignored} hovering."
        )
    if not objects:
        notes.append("There is no visible object with faces in this file.")
    if open_bodies:
        notes.append(
            f"{_count(open_bodies, 'object has', 'objects have')} a body that is not a closed "
            "solid. Such bodies are not checked for overlaps."
        )
    if hidden:
        notes.append(
            f"{_count(len(hidden), 'hidden object was', 'hidden objects were')} not checked."
        )
    notes += tag_notes
    if notes:
        result["notes"] = notes
    return result
