"""Roof surfaces for building parts: flat facets over a plan, made to fit without gaps.

A surface is a list of facets, each a plan polygon with a plane ``z = a*x + b*y + c``. The
ready-made forms and a roof given as free facets both end up here, and roof solids and the
tops of walls that run up to a roof are cut from the same facets, so that they meet exactly.

A hip or gable roof is the lowest of its planes over a convex outline. Over an outline with
only right angles (L, T, U, ...) it is the highest of the roofs over the largest rectangles
that fit inside, which gives the valleys.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
from collections.abc import Iterable, Sequence

import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

Point2 = tuple[float, float]
Point3 = tuple[float, float, float]
Plane = tuple[float, float, float]

_MAX_RECT_CORNERS = 40
# In grid steps: corners closer than this are one corner. Three planes that cross at a flat
# angle meet several steps apart once each crossing is rounded to the grid.
_SAME_CORNER = 30


class SurfaceError(ValueError):
    """The facets cannot form one continuous roof."""


@dataclasses.dataclass
class Facet:
    area: Polygon
    plane: Plane


@dataclasses.dataclass
class MeshFace:
    """A flat piece with corners shared by its neighbours: outer ring CCW, holes CW."""

    outer: list[Point2]
    holes: list[list[Point2]]


def height_at(plane: Plane, p: Sequence[float]) -> float:
    return plane[0] * p[0] + plane[1] * p[1] + plane[2]


def _polygons(geometry: shapely.Geometry, grid: float) -> list[Polygon]:
    """The areas in a result, without the slivers that rounding to the grid leaves."""
    parts = getattr(geometry, "geoms", [geometry])
    return [g for g in parts if g.geom_type == "Polygon" and g.area > 5 * grid * g.length]


def _cut(a: shapely.Geometry, b: shapely.Geometry, grid: float) -> shapely.Geometry:
    """Common area only: touching edges and corners are left out."""
    return shapely.MultiPolygon(_polygons(shapely.intersection(a, b, grid_size=grid), grid))


def _less(a: shapely.Geometry, b: shapely.Geometry, grid: float) -> shapely.Geometry:
    return shapely.MultiPolygon(_polygons(shapely.difference(a, b, grid_size=grid), grid))


class Mesh:
    """Facet pieces whose corners are shared, so that the solid made from them is closed."""

    def __init__(self, facets: Iterable[Facet], tolerance: float, seeds: Iterable[Point2] = ()):
        self.tolerance = tolerance
        self.near = _SAME_CORNER * tolerance
        facets, seeds = list(facets), list(seeds)
        for _ in range(10):
            pinched = self._lay(facets, seeds)
            if pinched is None:
                break
            facets = pinched
        else:
            raise SurfaceError("the roof surfaces are too intricate")
        starts = [p for p, _ in self.boundary()]
        if len(set(starts)) < len(starts):
            x, y = next(p for i, p in enumerate(starts) if p in starts[:i])
            raise SurfaceError(f"the edge of the roof touches itself at ({x:g}, {y:g})")

    def _lay(self, facets: list[Facet], seeds: list[Point2]) -> list[Facet] | None:
        """Make the faces, or return the facets with one that touches itself cut in two."""
        self.nodes: list[Point2] = []
        self._cells: dict[tuple[int, int], list[int]] = {}
        self._heights: dict[Point2, float] = {}
        self.faces: list[MeshFace] = []
        for p in seeds:
            self._node(p)
        rings: list[tuple[Facet, list[list[Point2]]]] = []
        for facet in facets:
            area = orient(facet.area)
            loops = [self._loop(r.coords) for r in (area.exterior, *area.interiors)]
            if len(loops[0]) >= 3:
                rings.append((facet, [r for r in loops if len(r) >= 3]))
        for facet, loops in rings:
            full = [self._with_nodes_between(loop) for loop in loops]
            corners = list(itertools.chain(*full))
            if len(set(corners)) < len(corners):
                node = next(p for i, p in enumerate(corners) if p in corners[:i])
                return [f for f in facets if f is not facet] + self._split(facet, node)
            for p in corners:
                z = height_at(facet.plane, p)
                if abs(self._heights.setdefault(p, z) - z) > 1000 * self.tolerance:
                    raise SurfaceError(
                        f"two roof surfaces do not meet at ({p[0]:g}, {p[1]:g}): "
                        f"{self._heights[p]:.4g} and {z:.4g} high"
                    )
            self.faces.append(MeshFace(full[0], full[1:]))
        return None

    def _split(self, facet: Facet, p: Point2) -> list[Facet]:
        """Cut a facet along a line through ``p`` that really divides it."""
        x0, y0, x1, y1 = facet.area.bounds
        whole = (x0 - 1, y0 - 1, x1 + 1, y1 + 1)
        pieces: list[Polygon] = []
        for axis in (0, 1):
            low, high = list(whole), list(whole)
            low[axis + 2] = high[axis] = p[axis]
            pieces = [
                piece
                for half in (low, high)
                for piece in _polygons(
                    _cut(facet.area, shapely.box(*half), self.tolerance), self.tolerance
                )
            ]
            if len(pieces) > 1:
                break
        return [Facet(piece, facet.plane) for piece in pieces]

    def _node(self, p: Sequence[float]) -> Point2:
        """The shared corner at ``p``: one that is already there, or a new one."""
        size = self.near
        cx, cy = math.floor(p[0] / size), math.floor(p[1] / size)
        for i, j in itertools.product((-1, 0, 1), repeat=2):
            for k in self._cells.get((cx + i, cy + j), ()):
                if math.dist(self.nodes[k], p[:2]) <= self.near:
                    return self.nodes[k]
        node = (float(p[0]), float(p[1]))
        self._cells.setdefault((cx, cy), []).append(len(self.nodes))
        self.nodes.append(node)
        return node

    def _loop(self, coords: Iterable[Sequence[float]]) -> list[Point2]:
        loop: list[Point2] = []
        for p in list(coords)[:-1]:
            node = self._node(p)
            if not loop or node != loop[-1]:
                loop.append(node)
        while len(loop) > 1 and loop[0] == loop[-1]:
            loop.pop()
        return loop

    def between(self, p: Point2, q: Point2) -> list[Point2]:
        """Corners strictly between two points, in order."""
        dx, dy = q[0] - p[0], q[1] - p[1]
        length = math.hypot(dx, dy)
        if length == 0:
            return []
        near = self.near
        found = []
        for node in self.nodes:
            x, y = node[0] - p[0], node[1] - p[1]
            along = (x * dx + y * dy) / length
            if near < along < length - near and abs(x * dy - y * dx) / length <= near:
                found.append((along, node))
        return [node for _, node in sorted(found)]

    def _with_nodes_between(self, loop: list[Point2]) -> list[Point2]:
        out: list[Point2] = []
        for p, q in zip(loop, [*loop[1:], loop[0]], strict=True):
            out += [p, *self.between(p, q)]
        return out

    def height(self, p: Point2) -> float:
        return self._heights[self._node(p)]

    @property
    def heights(self) -> list[float]:
        return list(self._heights.values())

    def boundary(self) -> list[tuple[Point2, Point2]]:
        """Outer edges, with the surface on their left."""
        edges = [
            edge
            for face in self.faces
            for ring in (face.outer, *face.holes)
            for edge in zip(ring, [*ring[1:], ring[0]], strict=True)
        ]
        known = set(edges)
        return [(p, q) for p, q in edges if (q, p) not in known]


class Surface:
    """Facets of one roof. ``tolerance`` is the grid everything is laid on."""

    def __init__(self, facets: list[Facet], tolerance: float) -> None:
        self.facets = facets
        self.tolerance = tolerance
        self.area = shapely.union_all([f.area for f in facets], grid_size=tolerance)

    def over(self, region: shapely.Geometry) -> list[Facet]:
        return [
            Facet(piece, f.plane)
            for f in self.facets
            for piece in _polygons(_cut(f.area, region, self.tolerance), self.tolerance)
        ]

    def mesh(self, region: shapely.Geometry | None = None, seeds: Iterable[Point2] = ()) -> Mesh:
        facets = self.facets if region is None else self.over(region)
        return Mesh(facets, self.tolerance, seeds)

    def without(self, holes: list[Polygon]) -> Surface:
        region = self.area
        for hole in holes:
            region = _less(region, hole, self.tolerance)
        return Surface(self.over(region), self.tolerance)


# -- building the ready-made forms ------------------------------------------


def _lower_side(first: Plane, second: Plane, around: Polygon) -> Polygon | None:
    """Where ``first`` is below ``second``, as a polygon that covers ``around``.

    ``None`` means nowhere. Of two equal planes the caller keeps the first.
    """
    a, b, c = (first[i] - second[i] for i in range(3))
    x0, y0, x1, y1 = around.bounds
    size = 4 * math.hypot(x1 - x0, y1 - y0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    slope = math.hypot(a, b)
    if slope < 1e-9:
        return shapely.box(cx - size, cy - size, cx + size, cy + size) if c <= 0 else None
    away = (a * cx + b * cy + c) / slope  # distance of the middle to the far side of the line
    nx, ny = a / slope, b / slope
    px, py = cx - nx * away, cy - ny * away
    depth = size + abs(away)
    return Polygon(
        [
            (px - ny * depth, py + nx * depth),
            (px + ny * depth, py - nx * depth),
            (px + ny * depth - nx * depth, py - nx * depth - ny * depth),
            (px - ny * depth - nx * depth, py + nx * depth - ny * depth),
        ]
    )


def lowest(area: Polygon, planes: list[Plane], tolerance: float) -> list[Facet]:
    """The underside of several planes over one outline."""
    kept: list[Plane] = []
    for plane in planes:
        if all(max(abs(u - v) for u, v in zip(plane, k, strict=True)) > 1e-9 for k in kept):
            kept.append(plane)
    facets = []
    for i, plane in enumerate(kept):
        region: shapely.Geometry = area
        for j, other in enumerate(kept):
            if i != j and not region.is_empty:
                side = _lower_side(plane, other, area)
                region = Polygon() if side is None else _cut(region, side, tolerance)
        facets += [Facet(p, plane) for p in _polygons(region, tolerance)]
    return facets


def highest(pieces: list[list[Facet]], tolerance: float) -> list[Facet]:
    """The top of several overlapping roofs, with facets in the same plane joined."""
    seen: list[Facet] = []
    for i, facets in enumerate(pieces):
        for f in facets:
            region: shapely.Geometry = f.area
            for j, others in enumerate(pieces):
                for g in others if i != j else []:
                    same = max(abs(u - v) for u, v in zip(f.plane, g.plane, strict=True)) < 1e-6
                    if same:
                        hidden = g.area if j < i else None
                    else:
                        side = _lower_side(f.plane, g.plane, g.area)
                        hidden = None if side is None else _cut(g.area, side, tolerance)
                    if hidden is not None:
                        region = _less(region, hidden, tolerance)
            seen += [Facet(p, f.plane) for p in _polygons(region, tolerance)]
    joined: list[tuple[Plane, list[Polygon]]] = []
    for f in seen:
        for plane, areas in joined:
            if max(abs(u - v) for u, v in zip(plane, f.plane, strict=True)) < 1e-6:
                areas.append(f.area)
                break
        else:
            joined.append((f.plane, [f.area]))
    return [
        Facet(p, plane)
        for plane, areas in joined
        for p in _polygons(shapely.union_all(areas, grid_size=tolerance), tolerance)
    ]


def _edge_directions(outline: list[Point2]) -> list[Point2]:
    out = []
    for p, q in zip(outline, [*outline[1:], outline[0]], strict=True):
        d = math.dist(p, q)
        if d > 0:
            out.append(((q[0] - p[0]) / d, (q[1] - p[1]) / d))
    return out


def is_convex(outline: list[Point2]) -> bool:
    shape = Polygon(outline)
    return shape.convex_hull.area - shape.area < 1e-6 * shape.area


def square_axis(outline: list[Point2]) -> Point2 | None:
    """The direction of the sides when all corners are right angles, else ``None``."""
    edges = zip(outline, [*outline[1:], outline[0]], strict=True)
    p, q = max(edges, key=lambda e: math.dist(*e))
    length = math.dist(p, q)
    ux, uy = (q[0] - p[0]) / length, (q[1] - p[1]) / length
    off = max(
        min(abs(d[0] * ux + d[1] * uy), abs(d[0] * uy - d[1] * ux))
        for d in _edge_directions(outline)
    )
    return (ux, uy) if off < 1e-6 else None


def largest_rectangles(outline: list[Point2], tolerance: float) -> list[list[Point2]]:
    """The rectangles that cannot grow inside an outline whose sides run along x and y."""

    def levels(values: Iterable[float]) -> list[float]:
        out: list[float] = []
        for v in sorted(values):
            if not out or v - out[-1] > 10 * tolerance:
                out.append(v)
        return out

    xs, ys = levels(p[0] for p in outline), levels(p[1] for p in outline)
    shape = Polygon(outline).buffer(20 * tolerance, join_style="mitre")
    shapely.prepare(shape)
    spans = [
        (x0, y0, x1, y1)
        for (x0, x1), (y0, y1) in itertools.product(
            itertools.combinations(xs, 2), itertools.combinations(ys, 2)
        )
    ]
    boxes = shapely.box(*zip(*spans, strict=True))
    inside = [s for s, ok in zip(spans, shapely.covers(shape, boxes), strict=True) if ok]
    best = [
        s
        for s in inside
        if not any(
            o != s and o[0] <= s[0] and o[1] <= s[1] and o[2] >= s[2] and o[3] >= s[3]
            for o in inside
        )
    ]
    best.sort(key=lambda s: -(s[2] - s[0]) * (s[3] - s[1]))
    return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)] for x0, y0, x1, y1 in best]


def _grown(outline: list[Point2], by: float) -> Polygon:
    shape = orient(Polygon(outline))
    return shape.buffer(by, join_style="mitre", mitre_limit=20.0) if by > 0 else shape


def shed_planes(outline: list[Point2], slope: float, base: float, downhill: Point2) -> list[Plane]:
    """One plane; the lowest corner of the outline is at ``base``."""
    low = max(p[0] * downhill[0] + p[1] * downhill[1] for p in outline)
    return [(-slope * downhill[0], -slope * downhill[1], base + slope * low)]


def gable_planes(
    outline: list[Point2], slope: float, base: float, along: Point2, through: Point2 | None
) -> list[Plane]:
    """Two planes that meet over a ridge; the lower eave is at ``base``."""
    nx, ny = -along[1], along[0]
    across = [p[0] * nx + p[1] * ny for p in outline]
    middle = (
        (min(across) + max(across)) / 2 if through is None else through[0] * nx + through[1] * ny
    )
    top = base + slope * max(max(across) - middle, middle - min(across))
    return [
        (-slope * nx, -slope * ny, top + slope * middle),
        (slope * nx, slope * ny, top - slope * middle),
    ]


def hip_planes(outline: list[Point2], slope: float, base: float) -> list[Plane]:
    """One plane rising from every edge of a convex outline."""
    ring = list(orient(Polygon(outline)).exterior.coords)[:-1]
    planes = []
    for p, d in zip(ring, _edge_directions(ring), strict=True):
        nx, ny = -d[1], d[0]  # inwards
        planes.append((slope * nx, slope * ny, base - slope * (p[0] * nx + p[1] * ny)))
    return planes


def longer_side(rectangle: list[Point2]) -> Point2:
    a, b = rectangle[1], rectangle[0]
    c, d = rectangle[2], rectangle[1]
    p, q = (b, a) if math.dist(a, b) >= math.dist(c, d) - 1e-9 else (d, c)
    length = math.dist(p, q)
    return ((q[0] - p[0]) / length, (q[1] - p[1]) / length)


def make_surface(
    form: str,
    outline: list[Point2],
    slope: float,
    base: float,
    overhang: float,
    direction: Point2 | None,
    through: Point2 | None,
    tolerance: float,
) -> Surface:
    """The underside of a ready-made roof that touches ``base`` at the outline."""
    whole = _grown(outline, overhang)
    if form == "flat":
        return Surface([Facet(whole, (0.0, 0.0, base))], tolerance)
    if form == "shed":
        if direction is None:  # down across the longer side
            box = list(shapely.minimum_rotated_rectangle(Polygon(outline)).exterior.coords)
            along = longer_side(box)
            direction = max(
                (along[1], -along[0]), (-along[1], along[0]), key=lambda d: (-d[1], d[0])
            )
        return Surface([Facet(whole, shed_planes(outline, slope, base, direction)[0])], tolerance)

    axis = None if is_convex(outline) else square_axis(outline)
    if form == "gable" and (direction is not None or through is not None or axis is None):
        if direction is None:
            box = list(shapely.minimum_rotated_rectangle(Polygon(outline)).exterior.coords)
            direction = longer_side(box)
        planes = gable_planes(outline, slope, base, direction, through)
        return Surface(lowest(whole, planes, tolerance), tolerance)
    if form == "hip" and is_convex(outline):
        return Surface(lowest(whole, hip_planes(outline, slope, base), tolerance), tolerance)
    if axis is None or len(outline) > _MAX_RECT_CORNERS:
        raise SurfaceError(
            "a hip roof is ready-made only for outlines without inward corners, or with right "
            "angles everywhere"
        )

    # Worked out square to the building and turned back at the end, so that rounding treats
    # every wing alike
    ux, uy = axis
    x0, y0 = outline[0]
    square = [((x - x0) * ux + (y - y0) * uy, (y - y0) * ux - (x - x0) * uy) for x, y in outline]
    facets = _right_angled(form, square, slope, base, overhang, tolerance)

    def back(x: float, y: float) -> Point2:
        return (x0 + x * ux - y * uy, y0 + x * uy + y * ux)

    turned = []
    for f in facets:
        a, b = f.plane[0] * ux - f.plane[1] * uy, f.plane[0] * uy + f.plane[1] * ux
        rings = [[back(*p) for p in ring.coords] for ring in (f.area.exterior, *f.area.interiors)]
        turned.append(Facet(Polygon(rings[0], rings[1:]), (a, b, f.plane[2] - a * x0 - b * y0)))
    return Surface(turned, tolerance)


def _right_angled(
    form: str,
    outline: list[Point2],
    slope: float,
    base: float,
    overhang: float,
    tolerance: float,
) -> list[Facet]:
    """Hip or gable roof over an L, T, U or other outline with sides along x and y."""
    rectangles = largest_rectangles(outline, tolerance)
    if form == "hip":
        return highest(
            [
                lowest(_grown(r, overhang), hip_planes(r, slope, base), tolerance)
                for r in rectangles
            ],
            tolerance,
        )
    # Each rectangle has its own ridge. The longer side is tried first; a short wing may need
    # its ridge the other way to run into the main roof.
    if len(rectangles) > 6:
        raise SurfaceError(
            "the outline has too many wings for a ready-made gable roof; give 'direction' for one "
            "ridge over everything"
        )
    boxes = [(*r[0], *r[2]) for r in rectangles]
    longer = [0 if b[2] - b[0] >= b[3] - b[1] - 1e-9 else 1 for b in boxes]
    whole = _grown(outline, overhang)
    for turned in sorted(itertools.product((0, 1), repeat=len(boxes)), key=sum):
        axes = [a ^ t for a, t in zip(longer, turned, strict=True)]
        pieces = []
        for r, axis, area in zip(
            rectangles, axes, _wing_areas(boxes, axes, overhang, tolerance), strict=True
        ):
            along = (1.0, 0.0) if axis == 0 else (0.0, 1.0)
            if area is not None:
                planes = gable_planes(r, slope, base, along, None)
                pieces.append(lowest(area, planes, tolerance))
        facets = highest(pieces, tolerance)
        try:
            Mesh(facets, tolerance)
        except SurfaceError:
            continue
        if abs(sum(f.area.area for f in facets) - whole.area) < 1e-6 * whole.area:
            return facets
    raise SurfaceError(
        "the gables of this outline do not run into each other; give 'direction' for one ridge over "
        "everything"
    )


def _wing_areas(
    boxes: list[tuple[float, ...]], axes: list[int], overhang: float, tolerance: float
) -> list[Polygon | None]:
    """What each gable covers. A wing that ends at the eave of a wider one stops at its ridge.

    Otherwise the wing would run through and show a gable on the far side, above the wall.
    """
    ends = [list(b) for b in boxes]
    grow = [[-overhang, -overhang, overhang, overhang] for _ in boxes]
    half = [(b[3 - a] - b[1 - a]) / 2 for b, a in zip(boxes, axes, strict=True)]
    order = sorted(range(len(boxes)), key=lambda i: -round(half[i] / (10 * tolerance)))
    near = 20 * tolerance
    for place, i in enumerate(order):
        along, across = axes[i], 1 - axes[i]
        for side, j in itertools.product((along, along + 2), order[:place]):
            if (
                axes[j] == across
                and grow[i][side] != 0.0
                and abs(boxes[i][side] - boxes[j][side]) < near
                and ends[j][across] < boxes[i][across] + near
                and ends[j][across + 2] > boxes[i][across + 2] - near
            ):
                ends[i][side] = (boxes[j][along] + boxes[j][along + 2]) / 2
                grow[i][side] = 0.0
    areas: list[Polygon | None] = []
    for e, g, axis in zip(ends, grow, axes, strict=True):
        x0, y0, x1, y1 = (u + v for u, v in zip(e, g, strict=True))
        areas.append(shapely.box(x0, y0, x1, y1) if e[axis + 2] - e[axis] > near else None)
    return areas
