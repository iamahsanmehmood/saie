"""core/frame_check.py — Does the frame fit the building? Two models laid over each other, offline.

Compares the walls, openings, floors and the roof of a building with its timber or steel frame,
from one ``.skp`` file with both or from two files. Four faults that nobody sees in either model
alone:

* **Walls without a frame:** a stretch of wall with no stud, post or rail in it.
* **Frame parts outside:** beyond the outer walls, above the roof, or upright in a room where the
  building has no wall.
* **Openings without a header:** no part of the frame spans the top of a window or door, or a part
  stands in the opening.
* **Covered floor openings:** sheets or joists of the frame across a hole in the floor or in the
  way of a person on the stair.

This is geometry only. It does not know how strong a part is, and it does not replace the
calculation of an engineer. What could not be judged is counted under ``not_checked``.
"""

from __future__ import annotations

import re
from typing import Any

import numpy as np

from su_mcp_bridge.core.file_check import (
    _Body,
    _collect_objects,
    _count,
    _cut_to_box,
    _edge_points,
    _ignored_objects,
    _Object,
    _section,
    _tags,
)
from su_mcp_bridge.core.file_mode import _open_and_parse
from su_mcp_bridge.core.file_walk import find_stairs
from su_mcp_bridge.core.surfaces import Surfaces

# What a wall looks like: taller than a cupboard is deep, thicker than a board, thinner than a room
_WALL_HEIGHT_MM, _WALL_THICKNESS_MM = 1500.0, (40.0, 700.0)
_WALL_WORDS = re.compile(r"wall|partition|\bwand|\bmur\b|\bmurs\b|pared|parede|muro", re.I)
_NOT_WALL_WORDS = re.compile(r"curtain|cabinet|lamp|light|paper|tile|cupboard|retaining", re.I)
_FRAME_WORDS = re.compile(r"fram|\bstuds?\b|\blgs\b|joist|rafter|truss", re.I)
_NOT_FRAME_WORDS = re.compile(r"window|door|picture|mirror", re.I)
# A frame often stands beside the layer that is drawn as the wall: a cavity, a lining
_BESIDE_MM = 150.0
# One storey, for walls that are drawn through several
_STOREY_MM = 3000.0
# Shorter pieces of wall than this are not worth a stud of their own
_SHORT_MM = 300.0
# A board is thin and wide, a screw is slim in two directions
_BOARD_MM, _BOARD_WIDTH_MM, _SCREW_MM = 60.0, 300.0, 15.0
# A header lies this close above an opening, and may start this much below its top
_HEADER_MM = (100.0, 300.0)
# Rafters and their ends lie this close below the roof, also outside the walls
_BELOW_ROOF_MM = 800.0
# The least opening and the least hole in a floor that count
_OPENING_MM, _HOLE_M2 = 350.0, 0.5


class _Part:
    """One part of the frame, with its size along its own axes."""

    __slots__ = ("item", "body", "size", "axis", "screw", "board")

    def __init__(self, item: _Object) -> None:
        self.item, self.body = item, item.bodies[0]
        points = self.body.tris.reshape(-1, 3)
        # A box that lies square in the model is measured as it is, any other along its own axes
        axes = np.eye(3)
        cross = np.cross(
            self.body.tris[:, 1] - self.body.tris[:, 0], self.body.tris[:, 2] - self.body.tris[:, 0]
        )
        length = np.linalg.norm(cross, axis=1)
        square = np.abs(cross).max(1) > 0.999 * length
        if length[square].sum() < 0.9 * length.sum():
            centred = points - points.mean(0)
            axes = np.linalg.eigh(centred.T @ centred)[1]
        extent = np.ptp(points @ axes, axis=0)
        order = np.argsort(extent)
        self.size = extent[order]
        self.axis = axes[:, order[2]]
        self.screw = bool(self.size[1] <= _SCREW_MM)
        self.board = bool(self.size[0] <= _BOARD_MM and self.size[1] >= _BOARD_WIDTH_MM)


class _Wall:
    """A piece of wall in one storey, seen from above at the height *z*."""

    __slots__ = ("item", "shape", "z", "low", "high", "thickness", "along", "zone")

    def __init__(self, item: _Object, shape: Any, z: float, low: float, high: float) -> None:
        import shapely

        self.item, self.shape, self.z, self.low, self.high = item, shape, z, low, high
        # Of a wall with corners the mean: the widest place would be a corner
        self.thickness = float(2 * shape.area / max(shape.length, 1.0))
        box = shapely.minimum_rotated_rectangle(shape)
        self.along: np.ndarray | None = None
        if box.geom_type == "Polygon" and shape.area > 0.9 * box.area:
            corners = shapely.get_coordinates(box)[:4]
            sides = corners[1] - corners[0], corners[2] - corners[1]
            long, short = sorted(sides, key=lambda s: -float(np.hypot(*s)))
            self.along = long / np.hypot(*long)
            self.thickness = float(np.hypot(*short))
            # Beside the wall, not beyond its ends: what stands there belongs to the next wall
            step = short / np.hypot(*short) * _BESIDE_MM
            middle = corners.mean(0)
            away = ((corners - middle) @ short > 0) * 2 - 1
            self.zone = shapely.polygons(corners + away[:, None] * step)
        else:
            self.zone = shapely.buffer(shape, _BESIDE_MM, join_style="mitre")

    @property
    def length(self) -> float:
        return float(self.shape.area / max(self.thickness, 1.0))


def _shadow(body: _Body) -> Any:
    """What a body covers, seen from above."""
    import shapely

    shapes = shapely.polygons(body.tris[:, :, :2])
    shapes = shapes[shapely.area(shapes) > 1.0]
    return shapely.make_valid(shapely.union_all(shapes, grid_size=0.1))


def _polygons(shape: Any, least: float = 1.0) -> list[Any]:
    import shapely

    if shape is None or shape.is_empty:
        return []
    return [
        p for p in shapely.get_parts(shape) if p.geom_type == "Polygon" and p.area > max(least, 1.0)
    ]


def _line(shape: Any) -> list[list[float]]:
    """Both ends of the middle line of a long shape."""
    import shapely

    corners = shapely.get_coordinates(shapely.minimum_rotated_rectangle(shape))[:4]
    if np.hypot(*(corners[1] - corners[0])) > np.hypot(*(corners[2] - corners[1])):
        corners = np.roll(corners, -1, axis=0)
    ends = (corners[0] + corners[1]) / 2, (corners[2] + corners[3]) / 2
    return [[round(float(v), 1) for v in p] for p in sorted(ends, key=lambda p: tuple(p))]


def _place(shape: Any) -> dict[str, Any]:
    """Where a piece of wall is: its middle line, or the box around one that turns a corner."""
    import shapely

    if shape.area > 0.9 * shapely.minimum_rotated_rectangle(shape).area:
        return {"line": _line(shape)}
    x0, y0, x1, y1 = shape.bounds
    return {"around": [[round(x0, 1), round(y0, 1)], [round(x1, 1), round(y1, 1)]]}


def _bounds(lo: Any, hi: Any) -> list[list[float]]:
    return [[round(float(v), 1) for v in p] for p in (lo, hi)]


class _Frame:
    """The parts of the frame, to ask which of them lie in a box."""

    def __init__(self, parts: list[_Part]) -> None:
        import shapely

        self.parts = parts
        lo = np.array([p.body.lo for p in parts])
        hi = np.array([p.body.hi for p in parts])
        self.tree = shapely.STRtree(shapely.box(lo[:, 0], lo[:, 1], hi[:, 0], hi[:, 1]))

    def within(self, shape: Any, low: float, high: float) -> list[tuple[_Part, np.ndarray]]:
        """The parts that reach into the space above *shape* between two heights, each with the
        points of its edges there."""
        import shapely

        x0, y0, x1, y1 = shape.bounds
        lo, hi = np.array([x0, y0, low]), np.array([x1, y1, high])
        found = []
        for i in sorted(self.tree.query(shape)):
            part = self.parts[i]
            if part.screw or part.body.lo[2] >= high or part.body.hi[2] <= low:
                continue
            points = _edge_points(part.body.tris, lo, hi)
            if part.size[1] >= _BOARD_WIDTH_MM:
                # A wide sheet can cover the box without an edge in it
                points = np.concatenate([points, _cut_to_box(part.body.tris, lo, hi)])
            if not len(points):
                continue
            flat = shapely.convex_hull(shapely.multipoints(points[:, :2]))
            if shapely.intersects(flat, shape):
                found.append((part, points))
        return found


def _hull(points: np.ndarray) -> Any:
    import shapely

    return shapely.convex_hull(shapely.multipoints(points[:, :2]))


def _find_walls(
    objects: list[_Object], wall_tags: list[str] | None
) -> tuple[list[_Object], str, int, int, int]:
    """The walls, how they were recognised, and how many are left out because they are not closed,
    too thin and too thick."""

    def like_a_wall(item: _Object) -> bool:
        return bool(item.hi[2] - item.lo[2] >= _WALL_HEIGHT_MM)

    def named(text: str) -> bool:
        return bool(_WALL_WORDS.search(text)) and not _NOT_WALL_WORDS.search(text)

    tall = [o for o in objects if like_a_wall(o)]
    if wall_tags:
        wanted = {t.strip().lower() for t in wall_tags}
        chosen, by = [o for o in tall if o.tag.strip().lower() in wanted], "wall_tags"
    else:
        chosen, by = [o for o in tall if named(o.tag)], "the word wall in the tag"
        if not chosen:
            chosen, by = [o for o in tall if named(o.path)], "the word wall in the name"
        if not chosen:
            chosen, by = tall, "shape"
    walls, left_open, thin, thick_ones = [], 0, 0, 0
    for item in chosen:
        body = item.bodies[0]
        if not body.closed:
            left_open += by != "shape"
            continue
        z = float(body.lo[2] + 0.45 * (body.hi[2] - body.lo[2])) + 0.0137
        parts = _polygons(_section(body, z, body.lo, body.hi))
        if not parts:
            continue
        # The usual thickness: one thick pier does not make it something else
        thick = 2 * sum(p.area for p in parts) / sum(p.length for p in parts)
        long = max(_length(p) for p in parts)
        if thick < _WALL_THICKNESS_MM[0]:
            thin += by != "shape"
        elif thick <= _WALL_THICKNESS_MM[1] and (by != "shape" or long >= 3 * thick):
            walls.append(item)
        else:
            thick_ones += by != "shape"
    return walls, by, left_open, thin, thick_ones


def _length(shape: Any) -> float:
    import shapely

    corners = shapely.get_coordinates(shapely.minimum_rotated_rectangle(shape))
    return float(np.hypot(*np.diff(corners, axis=0).T).max()) if len(corners) > 1 else 0.0


def _pieces(walls: list[_Object]) -> list[_Wall]:
    """Every wall cut into storeys, and into the pieces between its openings."""
    found = []
    for item in walls:
        body = item.bodies[0]
        height = body.hi[2] - body.lo[2]
        storeys = max(1, round(height / _STOREY_MM))
        for n in range(storeys):
            low = float(body.lo[2] + n * height / storeys)
            high = float(low + height / storeys)
            z = low + 0.45 * (high - low) + 0.0137
            for shape in _polygons(_section(body, z, body.lo, body.hi), 1e3):
                found.append(_Wall(item, shape, z, low, high))
    return found


def _cover(wall: _Wall, pieces: list[_Wall], tree: Any, frame: _Frame) -> Any:
    """Where the frame stands in a piece of wall, seen from above."""
    import shapely

    others = []
    for i in tree.query(wall.zone, predicate="intersects"):
        other = pieces[i]
        if other.item is wall.item or other.high < wall.z or other.low > wall.z:
            continue
        beside = (
            wall.along is not None
            and other.along is not None
            and abs(float(wall.along @ other.along)) > 0.87
        )
        if not beside:  # the studs at the end of a wall that meets this one are not its own
            others.append(other.shape)
    zone = wall.zone
    if others:
        zone = shapely.union_all([zone.difference(shapely.union_all(others)), wall.shape])
    height = wall.high - wall.low
    hulls = [
        _hull(points)
        for part, points in frame.within(zone, wall.low + 0.2 * height, wall.high - 0.2 * height)
        if not part.board
    ]
    return shapely.intersection(shapely.union_all(hulls), zone) if hulls else shapely.Polygon()


def _gaps(wall: _Wall, cover: Any, stud_gap: float) -> list[tuple[Any, float]]:
    """The stretches of a wall that are farther from the frame than half of *stud_gap*."""
    import shapely

    if cover.is_empty:
        return [(wall.shape, wall.length)] if wall.length >= _SHORT_MM else []
    near = shapely.buffer(cover, stud_gap / 2, join_style="mitre")
    found = []
    for rest in _polygons(wall.shape.difference(near), wall.thickness):
        whole = shapely.intersection(
            shapely.buffer(rest, stud_gap / 2, join_style="mitre"), wall.shape
        )
        whole = max(_polygons(whole.difference(cover)) or [rest], key=lambda p: p.area)
        straight = whole.area > 0.9 * shapely.minimum_rotated_rectangle(whole).area
        length = _length(whole) if straight else float(whole.area / max(wall.thickness, 1.0))
        if length >= _SHORT_MM:
            found.append((whole, length))
    return found


def _openings(walls: list[_Object]) -> list[dict[str, Any]]:
    """Windows and doors: places with wall above them, but none at the height of a person."""
    import shapely

    found: list[dict[str, Any]] = []
    surfaces = Surfaces(walls, set())
    for n, item in enumerate(walls):
        body = item.bodies[0]
        shadow = _shadow(body)
        height = body.hi[2] - body.lo[2]
        mine: list[dict[str, Any]] = []
        for z in np.linspace(body.lo[2] + 250, body.hi[2] - 120, max(3, round(height / 450))):
            section = _section(body, float(z) + 0.0137, body.lo, body.hi)
            if section is None:
                continue
            missing = shapely.buffer(shapely.buffer(shadow.difference(section), -15), 15)
            for shape in _polygons(missing, 1e3):
                for known in mine:
                    common = known["shape"].intersection(shape).area
                    if (
                        common > 0.5 * min(known["shape"].area, shape.area)
                        and z - known["z"][-1] < 700
                    ):
                        known["shape"] = max((known["shape"], shape), key=lambda p: p.area)
                        known["z"].append(float(z))
                        break
                else:
                    mine.append({"shape": shape, "z": [float(z)], "item": item, "n": n})
        found += mine
    openings = []
    for known in found:
        ends = np.array(_line(known["shape"]))
        width = float(np.hypot(*(ends[1] - ends[0])))
        if width < _OPENING_MM:
            continue
        points = ends[0] + (ends[1] - ends[0]) * np.linspace(0.12, 0.88, 5)[:, None]
        middle = known["z"][len(known["z"]) // 2]
        heads, sills = [], []
        for level, side, owner in surfaces.at(points + (0.0731, 0.137)):
            own = owner == known["n"]
            over = level[own & (level > middle) & (side < 0)]
            under = level[own & (level < middle) & (side > 0)]
            if len(over):
                heads.append(float(over.min()))
            if len(under):
                sills.append(float(under.max()))
        if len(heads) < 3:
            continue  # open up to the top: a gap between two walls, or the slope of a gable
        known |= {
            "ends": ends,
            "width": width,
            "head": float(np.median(heads)),
            "sill": max(sills) if len(sills) >= 3 else float(known["item"].lo[2]),
        }
        # A wall of two layers has the same opening twice
        centre = ends.mean(0)
        if any(
            np.hypot(*(o["ends"].mean(0) - centre)) < 400 and abs(o["head"] - known["head"]) < 400
            for o in openings
        ):
            continue
        openings.append(known)
    return openings


def _spans(opening: dict[str, Any], frame: _Frame) -> bool:
    """Whether a part of the frame, or several in a row, reach over the whole opening."""
    import shapely

    start, end = opening["ends"]
    along = (end - start) / opening["width"]
    zone = shapely.buffer(shapely.linestrings([start, end]), _BESIDE_MM + 100, cap_style="flat")
    spans = []
    for part, points in frame.within(
        zone, opening["head"] - _HEADER_MM[0], opening["head"] + _HEADER_MM[1]
    ):
        if part.board or abs(part.axis[2]) > 0.26 or part.body.hi[2] < opening["head"] - 20:
            continue
        inside = shapely.get_coordinates(shapely.intersection(_hull(points), zone))
        if len(inside):
            far = (inside - start) @ along
            spans.append((float(far.min()), float(far.max())))
    reached = 50.0
    for first, last in sorted(spans):
        if first > reached + 10:
            return False
        reached = max(reached, last)
    return bool(spans) and reached >= opening["width"] - 50


def _in_opening(opening: dict[str, Any], frame: _Frame) -> list[_Part]:
    import shapely

    inner = shapely.buffer(opening["shape"], -40)
    low, high = opening["sill"] + 100, opening["head"] - 100
    if inner.is_empty or high - low < 100:
        return []
    return [
        part
        for part, points in frame.within(inner, low, high)
        if not part.board and shapely.intersection(_hull(points), inner).area > 50
    ]


def _floor_holes(objects: list[_Object]) -> list[tuple[Any, float, float, str]]:
    """Holes in flat bodies, large enough for a stair or a shaft."""
    import shapely

    found = []
    for item in objects:
        body = item.bodies[0]
        size = body.hi - body.lo
        if not body.closed or size[2] > 700 or size[0] * size[1] < 4e6:
            continue
        for shape in _polygons(
            _section(body, float(body.lo[2] + body.hi[2]) / 2 + 0.0137, body.lo, body.hi)
        ):
            for ring in shape.interiors:
                hole = shapely.Polygon(ring)
                if hole.area >= _HOLE_M2 * 1e6 and not shapely.buffer(hole, -200).is_empty:
                    found.append((hole, float(body.lo[2]), float(body.hi[2]), item.path))
    return found


def _covered(
    holes: list[tuple[Any, float, float, str]], stairs: list[Any], frame: _Frame
) -> list[dict[str, Any]]:
    """Sheets and joists of the frame over a hole in the floor or over the steps of a stair."""
    import shapely

    found = []
    for hole, low, high, path in holes:
        inner = shapely.buffer(hole, -50)
        parts = [
            (part, shapely.intersection(_hull(points), inner))
            for part, points in frame.within(inner, low - 300, high + 100)
            if part.size[2] >= _BOARD_WIDTH_MM and part.body.hi[2] - part.body.lo[2] < 700
        ]
        parts = [(part, shape) for part, shape in parts if shape.area > 1e4]
        if parts:
            found.append(
                {
                    "kind": "hole in the floor",
                    "floor": path,
                    "covered_percent": round(
                        100 * shapely.union_all([s for _p, s in parts]).area / inner.area
                    ),
                    "parts": [p.item.path for p, _s in parts[:5]],
                    "part_count": len(parts),
                    "bounds_mm": _bounds((*hole.bounds[:2], low), (*hole.bounds[2:], high)),
                }
            )
    for stair in stairs:
        steps = [(z, shapely.buffer(shape, -60)) for z, shape in stair[1:-1]]
        over: dict[int, tuple[_Part, float]] = {}
        for z, shape in steps:
            if shape.is_empty:
                continue
            for part, points in frame.within(shape, z + 100, z + 1900):
                if shapely.intersection(_hull(points), shape).area > 1e3:
                    room = float(points[:, 2].min() - z)
                    if id(part) not in over or room < over[id(part)][1]:
                        over[id(part)] = (part, room)
        if over:
            boxes = np.array([s.bounds for _z, s in steps if not s.is_empty])
            listed = sorted(over.values(), key=lambda p: p[1])
            found.append(
                {
                    "kind": "stair",
                    "headroom_mm": round(listed[0][1], 1),
                    "parts": [p.item.path for p, _room in listed[:5]],
                    "part_count": len(listed),
                    "bounds_mm": _bounds(
                        (*boxes[:, :2].min(0), steps[0][0]), (*boxes[:, 2:].max(0), steps[-1][0])
                    ),
                }
            )
    return found


class _Inside:
    """Where the building is: inside its outer walls at a height, and below its roof."""

    def __init__(self, walls: list[_Object], objects: list[_Object]) -> None:
        import shapely

        self.walls = [(w.lo[2], w.hi[2], _shadow(w.bodies[0])) for w in walls]
        self.objects = objects
        self.boxes = shapely.STRtree(
            shapely.box(
                [o.lo[0] for o in objects],
                [o.lo[1] for o in objects],
                [o.hi[0] for o in objects],
                [o.hi[1] for o in objects],
            )
        )
        self.shadows: dict[int, Any] = {}
        self.surfaces = Surfaces(objects, set())
        self.storeys: dict[tuple[int, ...], Any] = {}
        self.around = np.array([[*w.lo[:2] - 3000, *w.hi[:2] + 3000, w.hi[2]] for w in walls])
        # Floors tell where the building is when its front is glass. The ground reaches farther
        hull = shapely.buffer(
            shapely.convex_hull(shapely.union_all([s for _l, _h, s in self.walls])), 300
        )
        self.floors = []
        for o in objects:
            size = o.hi - o.lo
            if size[2] <= 700 and size[0] * size[1] >= 4e6:
                shadow = _shadow(o.bodies[0])
                if shapely.intersection(shadow, hull).area >= 0.7 * shadow.area:
                    self.floors.append((o.hi[2], shadow))
        # Is there a roof at all? Ask at places all over the building
        x0, y0, x1, y1 = hull.bounds
        grid = np.stack(np.meshgrid(np.linspace(x0, x1, 20), np.linspace(y0, y1, 20)), -1)
        grid = grid.reshape(-1, 2)
        grid = grid[shapely.contains_xy(shapely.buffer(hull, -600), grid)] + (0.137, 0.0731)
        covered = [
            self.has_roof(point, level)
            for point, (level, _side, _owner) in zip(grid, self.surfaces.at(grid), strict=True)
        ]
        self.roof = bool(covered) and float(np.mean(covered)) > 0.5

    def wall_top(self, point: np.ndarray) -> float:
        """How high the walls around a place go."""
        x, y = point[:2]
        a = self.around
        near = (a[:, 0] <= x) & (a[:, 1] <= y) & (a[:, 2] >= x) & (a[:, 3] >= y)
        return float(a[near, 4].max()) if near.any() else float("inf")

    def has_roof(self, point: np.ndarray, level: np.ndarray) -> bool:
        return bool(len(level)) and level.max() > self.wall_top(point) - 1000

    def footprint(self, z: float) -> Any:
        """The ground inside the outer walls at a height, the walls included."""
        import shapely

        here = tuple(i for i, (low, high, _s) in enumerate(self.walls) if low - 1 <= z <= high + 1)
        if not here:  # a foundation below the walls, or rafters above them
            below = z < min(low for low, _high, _s in self.walls)
            level = (
                min(low for low, _h, _s in self.walls) + 1
                if below
                else max(high for _l, high, _s in self.walls if high <= z) - 1
            )
            here = tuple(
                i for i, (low, high, _s) in enumerate(self.walls) if low - 1 <= level <= high + 1
            )
        if here not in self.storeys:
            joined = shapely.union_all([self.walls[i][2] for i in here])
            # Over openings that go up to the ceiling, then without the rooms inside
            joined = shapely.buffer(joined, 1500, join_style="mitre")
            joined = shapely.union_all([shapely.Polygon(p.exterior) for p in _polygons(joined)])
            joined = shapely.buffer(joined, -1500, join_style="mitre")
            low = min(self.walls[i][0] for i in here)
            high = max(self.walls[i][1] for i in here)
            floors = [shape for top, shape in self.floors if low - 1500 <= top <= high]
            self.storeys[here] = shapely.union_all([joined, *floors])
        return self.storeys[here]

    def in_something(self, point: np.ndarray, within: float) -> bool:
        """Whether the building has a body there, such as a post of a porch."""
        import shapely

        spot = shapely.points(point[:2])
        for i in self.boxes.query(shapely.buffer(spot, within)):
            item = self.objects[i]
            if not item.lo[2] - within <= point[2] <= item.hi[2] + within:
                continue
            if i not in self.shadows:
                self.shadows[i] = _shadow(item.bodies[0])
            if shapely.distance(self.shadows[i], spot) <= within:
                return True
        return False


def _outside(
    parts: list[_Part], inside: _Inside, pieces: list[_Wall], tol: float
) -> list[dict[str, Any]]:
    import shapely

    found = []
    zones = [shapely.buffer(w.shape, _BESIDE_MM, join_style="mitre") for w in pieces]
    tree = shapely.STRtree(zones)
    for part in parts:
        if part.screw:
            continue
        points = np.unique(part.body.tris.reshape(-1, 3).round(1), axis=0)
        points = points[np.linspace(0, len(points) - 1, min(24, len(points))).astype(int)]
        middle = points.mean(0)
        points = np.concatenate([points + (middle - points) * 1e-3, [middle]])
        beyond = above = 0.0
        for point, (level, _side, _owner) in zip(
            points, inside.surfaces.at(points[:, :2]), strict=True
        ):
            over = level[level >= point[2] - tol]
            if not len(over) and inside.has_roof(point, level):
                above = max(above, float(point[2] - level.max()))
                continue
            away = float(shapely.distance(inside.footprint(point[2]), shapely.points(point[:2])))
            if away <= tol or away <= beyond:
                continue
            if (
                len(over)
                and over.min() - point[2] <= _BELOW_ROOF_MM
                and point[2] > inside.wall_top(point) - 1500
            ):
                continue  # the end of a rafter below the eaves
            if not inside.in_something(point, tol):
                beyond = away
        kind, distance = None, 0.0
        if beyond > tol or above > tol:
            kind = "outside the walls" if beyond >= above else "above the roof"
            distance = max(beyond, above)
        elif abs(part.axis[2]) > 0.97 and part.size[2] >= _WALL_HEIGHT_MM and not part.board:
            # An upright part in a room: a wall that was moved, and its frame was not
            spot = shapely.points(middle[:2])
            near = [
                i
                for i in tree.query(spot, predicate="intersects")
                if pieces[i].low - 300 <= middle[2] <= pieces[i].high + 300
            ]
            if not near and not inside.in_something(middle, _BESIDE_MM):
                away = min(
                    (
                        shapely.distance(w.shape, spot)
                        for w in pieces
                        if w.low <= middle[2] <= w.high
                    ),
                    default=None,
                )
                if away is not None:
                    kind, distance = "in a room, not in a wall", float(away)
        if kind:
            found.append(
                {
                    "object": part.item.path,
                    "tag": part.item.tag,
                    "kind": kind,
                    "distance_mm": round(distance, 1),
                    "bounds_mm": _bounds(part.item.lo, part.item.hi),
                }
            )
    return sorted(found, key=lambda f: -f["distance_mm"])


@np.errstate(divide="ignore", invalid="ignore")
def frame_check(
    path: str,
    frame_path: str | None = None,
    *,
    frame_tags: list[str] | None = None,
    wall_tags: list[str] | None = None,
    ignore_tags: list[str] | None = None,
    stud_gap_mm: float = 1300.0,
    tolerance_mm: float = 50.0,
    frame_offset_mm: list[float] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Compare the walls, openings, floors and the roof of a building with its frame.

    Parameters
    ----------
    path:
        The ``.skp`` file of the building, with the frame in it or not.
    frame_path:
        The ``.skp`` file of the frame, when it has its own.
    frame_tags:
        Tags of the frame. Needed in one file when no tag says frame, stud, joist, rafter or truss.
    wall_tags:
        Tags of the walls. Without them the walls are found by the word wall, or by their shape.
    ignore_tags:
        Tags that are left out, such as walls of concrete, which need no frame.
    stud_gap_mm:
        The widest distance between two studs that is not a fault (default 1300 mm, room for one
        stud that an opening replaces). Use the distance of the posts for a hall.
    tolerance_mm:
        How far a part may stick out of the building (default 50 mm).
    frame_offset_mm:
        ``[x, y, z]`` to move the frame by, when the two files have different origins.
    max_results:
        Longest list returned (default 50). The counts are always complete.
    """
    import shapely

    for label, value, low, high in (
        ("stud_gap_mm", stud_gap_mm, 100, 20000),
        ("tolerance_mm", tolerance_mm, 1, 1000),
        ("max_results", max_results, 1, 10000),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return {"error": f"{label} must be a number, got {value!r}"}
        if not low <= value <= high:
            return {"error": f"{label} must be from {low} to {high}, got {value!r}"}
    offset = np.zeros(3)
    if frame_offset_mm is not None:
        try:
            offset = np.array([float(v) for v in frame_offset_mm])
        except (TypeError, ValueError):
            offset = np.empty(0)
        if offset.shape != (3,) or not np.isfinite(offset).all():
            return {"error": f"frame_offset_mm must be [x, y, z] in mm, got {frame_offset_mm!r}"}
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or model is None:
        return err or {"error": f"Failed to parse {path}"}
    hidden: set[str] = set()
    objects = _collect_objects(model, hidden, every_part=True)
    ignored, tags, notes = _ignored_objects(model, objects, ignore_tags)
    objects = [o for o, out in zip(objects, ignored, strict=True) if not out]

    def is_frame(tag: str) -> bool:
        if frame_tags:
            return tag.strip().lower() in {t.strip().lower() for t in frame_tags}
        return bool(_FRAME_WORDS.search(tag)) and not _NOT_FRAME_WORDS.search(tag)

    frame_resolved = resolved
    if frame_path is None:
        frame_items = [o for o in objects if is_frame(o.tag)]
        objects = [o for o in objects if not is_frame(o.tag)]
        if not frame_items:
            known = ", ".join(sorted({o.tag for o in objects})) or "none"
            return {
                "error": "No frame found in this file. Give the file of the frame as frame_path, "
                f"or the tags of the frame as frame_tags. Tags with visible objects: {known}"
            }
    else:
        frame_resolved, _skp, frame_model, err = _open_and_parse(frame_path)
        if err is not None or frame_model is None:
            return err or {"error": f"Failed to parse {frame_path}"}
        frame_items = _collect_objects(frame_model, hidden, every_part=True)
        if frame_tags:
            frame_items = [o for o in frame_items if is_frame(o.tag)]
    if offset.any():
        frame_items = [
            _Object(o.path, o.tag, [_Body(b.tris + offset, b.closed) for b in o.bodies])
            for o in frame_items
        ]
    parts = [_Part(o) for o in frame_items]
    walls, found_by, open_walls, thin_walls, thick_walls = _find_walls(objects, wall_tags)
    boards = sum(p.board for p in parts)
    members = [p for p in parts if not p.board and not p.screw]
    out: dict[str, Any] = {
        "status": "nothing_checked",
        "building": str(resolved),
        "frame": str(frame_resolved),
        "compared": {
            "walls": len(walls),
            "walls_found_by": found_by,
            "frame_members": len(members),
            "frame_boards": boards,
        },
    }
    if tags:
        out["ignored"] = {"tags": tags, "objects": sum(ignored)}
        notes.insert(
            0,
            f"Ignored: {_count(sum(ignored), 'object')} with the {_tags(tags)}. "
            "They were not looked at.",
        )
    if not walls or not members:
        notes.append(
            "No wall was found in the building"
            + (f" with the tag {', '.join(wall_tags)}." if wall_tags else ": give wall_tags.")
            if not walls
            else "The frame has no part longer than it is wide."
        )
        return out | {"notes": notes}
    lo = np.min([w.lo for w in walls], axis=0)
    hi = np.max([w.hi for w in walls], axis=0)
    frame_lo = np.min([p.body.lo for p in members], axis=0)
    frame_hi = np.max([p.body.hi for p in members], axis=0)
    common = np.minimum(hi, frame_hi) - np.maximum(lo, frame_lo)
    least = 0.2 * np.minimum(hi - lo, frame_hi - frame_lo) * (1, 1, 0)
    if (common <= least).any():
        out["building_bounds_mm"], out["frame_bounds_mm"] = (
            _bounds(lo, hi),
            _bounds(frame_lo, frame_hi),
        )
        notes.append(
            "The walls and the frame do not lie in the same place, so nothing was compared. "
            "Give frame_offset_mm to move the frame."
        )
        return out | {"notes": notes}

    frame = _Frame(parts)
    pieces = _pieces(walls)
    tree = shapely.STRtree([w.shape for w in pieces])
    covers = [_cover(w, pieces, tree, frame) for w in pieces]
    bare: list[dict[str, Any]] = []
    for item in walls:
        mine = [(w, c) for w, c in zip(pieces, covers, strict=True) if w.item is item]
        gaps = [(w, *gap) for w, c in mine for gap in _gaps(w, c, float(stud_gap_mm))]
        if not gaps:
            continue
        total = sum(w.length for w, _c in mine)
        without = sum(length for _w, _shape, length in gaps)
        bare.append(
            {
                "object": item.path,
                "tag": item.tag,
                "frame": "none" if all(c.is_empty for _w, c in mine) else "partly",
                "length_mm": round(total),
                "without_frame_mm": round(min(without, total)),
                "places": [
                    _place(shape) | {"z": [round(w.low), round(w.high)], "length_mm": round(n)}
                    for w, shape, n in sorted(gaps, key=lambda g: -g[2])[:5]
                ],
            }
        )
    bare.sort(key=lambda b: -b["without_frame_mm"])

    framed = shapely.union_all([c for c in covers if not c.is_empty])
    openings = _openings(walls)
    no_header, blocked, in_bare_walls = [], [], 0
    for opening in openings:
        if shapely.distance(framed, opening["shape"]) > stud_gap_mm / 2:
            in_bare_walls += 1
            continue
        entry = {
            "wall": opening["item"].path,
            "width_mm": round(opening["width"]),
            "sill_z": round(opening["sill"], 1),
            "head_z": round(opening["head"], 1),
            "line": [[round(float(v), 1) for v in p] for p in opening["ends"]],
        }
        if not _spans(opening, frame):
            no_header.append(entry)
        if standing := _in_opening(opening, frame):
            blocked.append(
                entry | {"parts": [p.item.path for p in standing[:5]], "part_count": len(standing)}
            )
    no_header.sort(key=lambda o: -o["width_mm"])

    inside = _Inside(walls, objects)
    outside = _outside(parts, inside, pieces, float(tolerance_mm))
    stairs = find_stairs(Surfaces(objects, set()))
    holes = _floor_holes(objects)
    covered = _covered(holes, stairs, frame)

    windows = sum(bool(re.search(r"window|door", o.path.rsplit("/", 1)[-1], re.I)) for o in objects)
    not_checked: dict[str, Any] = {}
    if open_walls:
        not_checked["walls_not_closed"] = open_walls
        notes.append(
            f"{_count(open_walls, 'wall is', 'walls are')} not a closed solid and was not compared."
            if open_walls == 1
            else f"{open_walls} walls are not closed solids and were not compared."
        )
    if thick_walls:
        not_checked["walls_too_thick"] = thick_walls
        notes.append(
            f"{_count(thick_walls, 'wall')} thicker than {_WALL_THICKNESS_MM[1]:.0f} mm left out."
        )
    if in_bare_walls:
        not_checked["openings_in_walls_without_frame"] = in_bare_walls
    if hidden:
        not_checked["hidden_objects"] = len(hidden)
        notes.append(f"{_count(len(hidden), 'hidden object was', 'hidden objects were')} left out.")
    if not openings:
        not_checked["openings"] = (
            "No opening was found in the walls. Windows and doors that do not cut the wall, or "
            "that go up to its top, cannot be seen."
        )
    if not inside.roof:
        not_checked["roof"] = (
            "No roof was found over the walls, so parts above it are not reported."
        )
    if not holes and not stairs:
        not_checked["floor_openings"] = "No stair and no hole in a floor was found."
    if found_by == "shape":
        notes.append(
            "No tag or name says wall, so tall, long bodies were taken for walls. "
            "Give wall_tags to be sure."
        )
    if thin_walls:
        notes.append(
            f"{_count(thin_walls, 'wall')} thinner than {_WALL_THICKNESS_MM[0]:.0f} mm counted as "
            "a lining, not as a wall."
        )
    if windows and not openings:
        notes.append("There are windows or doors, but no opening in the walls for them.")
    notes.append("Geometry only: whether a part is strong enough was not checked.")
    faults = bool(bare or outside or no_header or blocked or covered)
    unsure = bool(set(not_checked) - {"openings_in_walls_without_frame"}) or found_by == "shape"
    out["status"] = "issues_found" if faults else "partly_checked" if unsure or tags else "ok"
    out["compared"] |= {
        "openings": len(openings),
        "floor_holes": len(holes),
        "stairs": len(stairs),
        "roof": inside.roof,
    }
    for name, items in (
        ("walls_without_frame", bare),
        ("frame_outside", outside),
        ("openings_without_header", no_header),
        ("openings_with_frame_in_them", blocked),
        ("covered_floor_openings", covered),
    ):
        out[f"{name}_count"] = len(items)
        out[name] = items[: int(max_results)]
    if not_checked:
        out["not_checked"] = not_checked
    return out | {"notes": notes}
