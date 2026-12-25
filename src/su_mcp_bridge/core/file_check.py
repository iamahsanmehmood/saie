"""core/file_check.py — Overlapping and floating objects in a saved ``.skp`` file, offline.

Two faults that are easy to miss in a picture and hard to see in numbers:

* **Clashes:** two objects occupy the same space (a cupboard that stands in a wall). Found with
  cross-sections of the real solids, not with their boxes, so a chair under a table is fine.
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


class _Body:
    """The triangles of one placed definition, in model millimetres."""

    __slots__ = ("tris", "lo", "hi", "closed")

    def __init__(self, tris: np.ndarray, closed: bool) -> None:
        self.tris = tris
        points = tris.reshape(-1, 3)
        self.lo, self.hi = points.min(0), points.max(0)
        self.closed = closed


class _Object:
    __slots__ = ("path", "tag", "bodies", "lo", "hi")

    def __init__(self, path: str, tag: str, bodies: list[_Body]) -> None:
        self.path, self.tag, self.bodies = path, tag, bodies
        self.lo = np.min([b.lo for b in bodies], axis=0)
        self.hi = np.max([b.hi for b in bodies], axis=0)


def _collect_objects(model: Any) -> list[_Object]:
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
            if not getattr(inst, "hidden", False):
                yield (
                    inst,
                    child,
                    _multiply_matrices(matrix, _normalize_matrix(inst.matrix)),
                    _effective_tag(_entity_tag_str(inst), tag),
                    child_path,
                )

    def all_bodies(defn: Any, matrix: tuple[float, ...]) -> list[_Body]:
        own = body(defn, matrix)
        found = [own] if own is not None else []
        for _inst, child, child_matrix, _tag, _path in children(defn, matrix, "", ""):
            found.extend(all_bodies(child, child_matrix))
        return found

    objects: list[_Object] = []

    def walk(defn: Any, matrix: tuple[float, ...], tag: str, path: str) -> None:
        own = body(defn, matrix)
        if own is not None:
            objects.append(_Object(path or "(loose geometry)", tag, [own]))
        for inst, child, child_matrix, child_tag, child_path in children(defn, matrix, tag, path):
            if _instance_kind(inst, child) == "component":
                bodies = all_bodies(child, child_matrix)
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
    height = body.tris[:, :, 2] - z
    cut = (height.min(1) < 0) & (height.max(1) > 0)
    tris, height = body.tris[cut], height[cut]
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


def _section(body: _Body, z: float, lo: np.ndarray, hi: np.ndarray) -> Any:
    """The cross-section of a closed body at *z* inside a box, as a shapely geometry or None."""
    import shapely

    outline = _outline(body, z)
    if not len(outline):
        return None
    low, high = outline.min(1), outline.max(1)
    if not ((low < hi[:2]) & (high > lo[:2])).all(1).any():
        # No line in the box: all of it is inside the body, or nothing
        x, y = (lo[:2] + hi[:2]) / 2
        return shapely.box(*lo[:2], *hi[:2]) if _is_inside(outline, x, y) else None
    lines = shapely.union_all(shapely.linestrings(outline))
    inside = []
    for face in shapely.get_parts(shapely.polygonize(shapely.get_parts(lines))):
        point = shapely.point_on_surface(face)
        if _is_inside(outline, point.x, point.y):
            inside.append(face)
    return shapely.union_all(inside) if inside else None


def _clash(a: _Object, b: _Object, tol: float) -> dict[str, Any] | None:
    """The deepest overlap of two objects, or None when it is not deeper than *tol*."""
    import shapely

    best: dict[str, Any] | None = None
    for p in a.bodies:
        for q in b.bodies:
            lo, hi = np.maximum(p.lo, q.lo), np.minimum(p.hi, q.hi)
            if not (p.closed and q.closed) or (hi - lo).min() <= tol:
                continue
            height = hi[2] - lo[2]
            areas, shapes = [], []
            for share in (0.5, 0.15, 0.85):
                z = lo[2] + share * height + 0.0137  # beside faces at a round height
                small, large = sorted((p, q), key=lambda x: len(x.tris))
                first = _section(small, z, lo, hi)
                second = _section(large, z, lo, hi) if first is not None else None
                if first is None or second is None:
                    continue
                common = first.intersection(second)
                common = shapely.clip_by_rect(common, *lo[:2], *hi[:2])
                if common.geom_type == "GeometryCollection":  # shared edges beside the overlap
                    parts = shapely.get_parts(common)
                    common = shapely.union_all(parts[shapely.area(parts) > 0])
                if common.area > 0 and not common.buffer(-tol / 2).is_empty:
                    areas.append(common.area)
                    shapes.append(common)
            if not shapes:
                continue
            widest = max(shapes, key=lambda s: s.area)
            width = 2 * shapely.maximum_inscribed_circle(widest).length
            depth = float(min(width, height))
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
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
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
            inward = np.cross(normal[cols], edge)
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


def _hovering(objects: list[_Object], skip: list[bool], tol: float) -> list[dict[str, Any]]:
    """Tall, heavy objects with nothing under them but a gap."""
    places, owner = [], []
    random = np.random.default_rng(1)
    for i, item in enumerate(objects):
        if skip[i] or item.hi[2] - item.lo[2] < _HOVER_HEIGHT_MM:
            continue
        tris = np.concatenate([b.tris for b in item.bodies])
        cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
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
        Overlaps up to this depth and gaps up to this width are accepted (default 5 mm).
    ignore_tags:
        Tags whose objects are not reported. They still support other objects.
    max_results:
        Longest list returned, worst first (default 50). The counts are always complete.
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
    ignored = {t.strip().lower() for t in ignore_tags or []}
    unknown = ignored - {layer.name.strip().lower() for layer in model.layers}
    objects = _collect_objects(model)
    skip = [o.tag.strip().lower() in ignored for o in objects]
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

    clashes: list[dict[str, Any]] = []
    touching: list[tuple[int, int]] = []
    first, second = shapely.STRtree(boxes).query(boxes) if objects else ([], [])
    for i, j in zip(first, second, strict=True):
        a, b = objects[i], objects[j]
        if i >= j or a.lo[2] > b.hi[2] + tol or b.lo[2] > a.hi[2] + tol:
            continue
        found = None
        if not (skip[i] or skip[j]):
            found = _clash(a, b, tol)
        if found is None:
            touching.append((i, j))
            continue
        parent[find(i)] = find(j)
        clashes.append({"a": a.path, "tag_a": a.tag, "b": b.path, "tag_b": b.tag, **found})
    for i, j in touching:
        if find(i) != find(j) and _touch(objects[i], objects[j], tol):
            parent[find(i)] = find(j)

    groups: dict[int, list[int]] = {}
    for i in range(len(objects)):
        groups.setdefault(find(i), []).append(i)
    floating: list[dict[str, Any]] = []
    if groups:
        main = max(groups.values(), key=len)
        ground = min(objects[i].lo[2] for i in main)
        for group in groups.values():
            bottom = min(float(objects[i].lo[2]) for i in group)
            if group is main or bottom <= ground + tol or all(skip[i] for i in group):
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
    hovering = _hovering(objects, skip, tol)
    by_tags = Counter(" / ".join(sorted((c["tag_a"], c["tag_b"]))) for c in clashes)
    open_bodies = sum(any(not b.closed for b in o.bodies) for o in objects)
    result: dict[str, Any] = {
        "status": "ok" if not (clashes or floating or hovering) else "issues_found",
        "path": str(resolved),
        "tolerance_mm": tol,
        "objects_checked": len(objects),
        "clash_count": len(clashes),
        "clashes_by_tags": dict(by_tags.most_common()),
        "clashes": clashes[:max_results],
        "floating_count": len(floating),
        "floating": floating[:max_results],
        "hovering_count": len(hovering),
        "hovering": hovering[:max_results],
    }
    notes = []
    if open_bodies:
        notes.append(
            f"{open_bodies} objects have a body that is not a closed solid. "
            "Such bodies are not checked for overlaps."
        )
    if unknown:
        notes.append(f"No such tag: {', '.join(sorted(unknown))}")
    if notes:
        result["notes"] = notes
    return result
