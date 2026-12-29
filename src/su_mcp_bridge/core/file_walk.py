"""core/file_walk.py — Can a person use the building? A walk through a saved ``.skp`` file, offline.

A model can be made of closed solids that neither overlap nor float, and still have a stair that
arrives at a hole in the floor, a wall that stands in the steps or a beam at head height. This
module walks: it follows a line through the model step by step, and looks for the floor below and
for what is in the way.

Without a line it finds the stairs by themselves: level faces that follow each other upwards, each
beside the one before. How they were made, or which name they have, does not matter.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from su_mcp_bridge.core.file_check import (
    _collect_objects,
    _count,
    _ignored_objects,
    _section,
    _tags,
)
from su_mcp_bridge.core.file_mode import _open_and_parse
from su_mcp_bridge.core.surfaces import Surfaces

# Distance between two looks along a line
_STEP_MM = 50.0
# A person can turn when leaving a stair: the directions tried, away from straight on
_TURNS = (0, 30, -30, 60, -60, 90, -90)
_WAY_ON_MM = 600.0
# A step: height, depth and width of what counts as one
_RISE = (90.0, 260.0)
_LEAST_TREAD = 140.0
_LEAST_WIDTH = 500.0
_LARGEST_TREAD_M2 = 4.0
# Steps of a stair differ by less than this
_EVEN_MM = 10.0
# Higher than this above the feet something is an obstacle, not a skirting or a nosing
_SHIN_MM = 300.0


def _places(points: np.ndarray, step: float = _STEP_MM) -> np.ndarray:
    """Points along a line, both ends included. Moved a hair, so none lies on an edge exactly."""
    out = [points[:1]]
    for a, b in zip(points[:-1], points[1:], strict=True):
        count = max(1, math.ceil(math.dist(a, b) / step))
        out.append(a + (b - a) * (np.arange(1, count + 1) / count)[:, None])
    return np.concatenate(out) + (0.137, 0.0731)


class _Walker:
    def __init__(self, surfaces: Surfaces, step: float, headroom: float, width: float) -> None:
        self.surfaces, self.step, self.headroom, self.width = surfaces, step, headroom, width

    def name(self, owner: Any) -> str:
        return self.surfaces.objects[int(owner)].path

    def walk(self, points: np.ndarray, z: float) -> dict[str, Any]:
        """Follow a line from height *z*. Faults that follow each other are one fault."""
        places = _places(np.asarray(points, dtype=np.float64))
        ahead = np.gradient(places, axis=0) if len(places) > 1 else np.array([[1.0, 0.0]])
        ahead /= np.maximum(np.linalg.norm(ahead, axis=1), 1e-9)[:, None]
        beside = np.stack([-ahead[:, 1], ahead[:, 0]], axis=1) * self.width / 2
        lines = [self.surfaces.at(places + beside * s) for s in (0, 1, -1)]
        height, faults = float(z), []
        least: dict[str, Any] | None = None

        def fault(kind: str, at: np.ndarray, key: str = "", **more: Any) -> None:
            last = faults[-1] if faults else None
            here = [round(float(v)) for v in (*at, height)]
            if last and last["kind"] == kind and last["object"] == (key or None):
                last["to"] = here
                for name in ("headroom_mm", "side_mm"):
                    if name in more:
                        last[name] = min(last[name], more[name])
                return
            faults.append({"kind": kind, "object": key or None, "from": here, "to": here, **more})

        for i, at in enumerate(places):
            level, side, owner = lines[0][i]
            top = side >= 0
            near = top & (np.abs(level - height) <= self.step)
            stand = float(level[near].max()) if near.any() else height
            # A top before any underside: here is the inside of a solid that stands on the floor
            above = np.flatnonzero((side != 0) & (level > stand + 5))
            if near.any() and len(above) and side[above[0]] > 0:
                n = above[0]
                rise = round(float(level[n]) - stand)
                fault("blocked", at, self.name(owner[n]), rise_mm=rise)
                continue
            if near.any():
                # The highest of them: a carpet lies on a floor
                height = stand
                # Is the way free above it?
                over = (side <= 0) & (level > height + 5)
                if over.any():
                    n = int(np.flatnonzero(over)[level[over].argmin()])
                    room = float(level[n] - height)
                    if least is None or room < least["headroom_mm"]:
                        spot = [round(float(v)) for v in (*at, height)]
                        name = self.name(owner[n])
                        least = {"headroom_mm": round(room), "at": spot, "object": name}
                    if room < self.headroom:
                        fault("low", at, self.name(owner[n]), headroom_mm=round(room))
                        continue
            else:
                # Inside something that goes on above the feet, or nothing to stand on?
                above = level > height + self.step
                below = level < height - self.step
                first = int(np.flatnonzero(above)[0]) if above.any() else -1
                if first >= 0 and side[first] >= 0 and level[first] < height + 3000:
                    rise = round(float(level[first]) - height)
                    fault("blocked", at, self.name(owner[first]), rise_mm=rise)
                else:
                    down = top & below
                    drop = round(height - float(level[down].max())) if down.any() else None
                    fault("no_floor", at, drop_mm=drop)
                continue
            for line, turn in ((lines[1][i], "left"), (lines[2][i], "right")) if self.width else ():
                level, side, owner = line
                # A solid at the side between shin and head: an underside, or a top of a solid
                body = (level > height + _SHIN_MM) & (level < height + self.headroom)
                tall = (side > 0) & (level >= height + self.headroom)
                inside = (
                    bool(tall.any()) and side[np.flatnonzero(level > height + self.step)[0]] > 0
                )
                if (body & (side >= 0)).any() or inside:
                    n = int(np.flatnonzero((body & (side >= 0)) | tall)[0])
                    fault("narrow", at, self.name(owner[n]), side=turn)
                    break
        return {"end_z": round(height, 1), "least": least, "faults": faults}


def _treads(surfaces: Surfaces) -> list[tuple[float, Any]]:
    """Level faces seen from above, as (height, polygon)."""
    import shapely

    t = surfaces.tris
    level = (np.ptp(t[:, :, 2], axis=1) < 1.0) & (surfaces.side >= 0)
    t = t[level]
    out: list[tuple[float, Any]] = []
    if not len(t):
        return out
    z = t[:, :, 2].mean(1)
    order = np.argsort(z)
    t, z = t[order], z[order]
    for rows in np.split(np.arange(len(z)), np.flatnonzero(np.diff(z) > 1.0) + 1):
        shapes = shapely.polygons(t[rows][:, :, :2])
        joined = shapely.union_all(shapes[shapely.area(shapes) > 1], grid_size=0.1)
        joined = shapely.buffer(shapely.buffer(joined, 1.0, join_style="mitre"), -1.0)
        for part in shapely.get_parts(joined):
            if part.geom_type != "Polygon" or part.area < _LEAST_TREAD * _LEAST_WIDTH:
                continue
            # Wide enough for a foot, and what is left of it is wide enough for a person
            foot = shapely.buffer(part, -_LEAST_TREAD / 2)
            if foot.is_empty:
                continue
            x0, y0, x1, y1 = part.bounds
            if math.hypot(x1 - x0, y1 - y0) >= _LEAST_WIDTH:
                out.append((float(z[rows].mean()), part))
    return out


def _largest(shape: Any) -> Any:
    import shapely

    return max(shapely.get_parts(shape), key=lambda p: p.area)


def find_stairs(surfaces: Surfaces) -> list[list[tuple[float, Any]]]:
    """Level faces that follow each other upwards: ``[(height, polygon), ...]`` from low to high.

    The first and the last one are the floors that the stair joins, where there are any.
    """
    import shapely

    treads = _treads(surfaces)
    if len(treads) < 3:
        return []
    # Nobody stands where something is right above, as on a shelf or on the slab below a finish.
    # A third of it free is enough: what stands on the rest of a landing is found by walking
    places, which = [], []
    for n, (_z, shape) in enumerate(treads):
        x0, y0, x1, y1 = shape.bounds
        share = (np.arange(5) + 0.5) / 5
        grid = np.stack(np.meshgrid(x0 + (x1 - x0) * share, y0 + (y1 - y0) * share), -1)
        grid = grid.reshape(-1, 2)
        grid = grid[shapely.contains_xy(shape, grid)]
        middle = shapely.point_on_surface(shape)
        places += [grid, [(middle.x, middle.y)]]
        which += [n] * (len(grid) + 1)
    clear, looked = np.zeros(len(treads)), np.zeros(len(treads))
    found = surfaces.at(np.concatenate(places) + (0.137, 0.0731))
    for n, (level, _side, _owner) in zip(which, found, strict=True):
        over = level[level > treads[n][0] + 5]
        clear[n] += not len(over) or over.min() > treads[n][0] + 900
        looked[n] += 1
    free = clear >= looked / 3
    treads = [t for t, ok in zip(treads, free, strict=True) if ok]
    if len(treads) < 3:
        return []
    height = np.array([z for z, _p in treads])
    shape = np.array([p for _z, p in treads], dtype=object)
    small = np.array([p.area < _LARGEST_TREAD_M2 * 1e6 for p in shape])
    centre = shapely.get_coordinates(shapely.centroid(shape))
    tree = shapely.STRtree(shape)
    pairs = []
    for i, j in zip(*tree.query(shape, predicate="dwithin", distance=60.0), strict=True):
        if not _RISE[0] <= height[j] - height[i] <= _RISE[1] or not (small[i] or small[j]):
            continue
        # The next step lies beside this one: what it leaves free is enough for a foot
        free_part = shapely.difference(shape[i], shape[j])
        if shapely.buffer(free_part, -_LEAST_TREAD / 2).is_empty:
            continue
        common = shape[i].area - free_part.area
        edge = shapely.intersection(shapely.buffer(shape[i], 61), shape[j]).length / 2
        if edge < _LEAST_WIDTH * 0.8:
            continue
        reach = math.dist(centre[i], centre[j]) if small[i] and small[j] else 1e4
        pairs.append((common, reach, int(i), int(j)))
    following: dict[int, int] = {}
    before: dict[int, int] = {}
    # Step to step first, then the floors at both ends
    for _common, _reach, i, j in sorted(pairs, key=lambda p: (p[1], p[0])):
        if i not in following and (j not in before or not small[j]):
            following[i] = j
            before.setdefault(j, i)
    stairs = []
    for start in range(len(treads)):
        if start not in following or (start in before and small[start]):
            continue
        chain = [start]
        while chain[-1] in following and (len(chain) == 1 or small[chain[-1]]):
            chain.append(following[chain[-1]])
        if sum(bool(small[i]) for i in chain) >= 2 and len(chain) >= 4:
            stairs.append(
                [
                    (float(height[i]), _largest(shapely.difference(shape[i], shape[j])))
                    for i, j in zip(chain, chain[1:], strict=False)
                ]
                + [(float(height[chain[-1]]), shape[chain[-1]])]
            )
    return stairs


def _middles(steps: list[tuple[float, Any]]) -> np.ndarray:
    """The line up the middle of a stair."""
    import shapely

    points = []
    for _z, p in steps:
        c = p.centroid
        points.append(c if p.contains(c) else shapely.point_on_surface(p))
    return np.array([(p.x, p.y) for p in points])


def _way_on(
    walker: _Walker, start: np.ndarray, ahead: np.ndarray, z: float, shape: Any
) -> dict[str, Any]:
    """Leave a stair: straight on or with a turn. The best of the directions, faults and all."""
    import shapely

    best: dict[str, Any] | None = None
    base = math.atan2(ahead[1], ahead[0])
    # To the edge of the last step, then on in any direction; from a landing also from its middle
    edge = start + ahead * (_reach(shape, start, ahead) + 100)
    ways = [np.array([start, edge])]
    if not shapely.buffer(shape, -_WAY_ON_MM / 2).is_empty:
        ways.append(np.array([start]))
    for way in ways:
        for turn in _TURNS:
            angle = base + math.radians(turn)
            last = way[-1] + np.array([math.cos(angle), math.sin(angle)]) * _WAY_ON_MM
            found = walker.walk(np.concatenate([way, [last]]), z)
            if not found["faults"]:
                return found
            if best is None or len(found["faults"]) < len(best["faults"]):
                best = found
    assert best is not None
    return best


def _standing(surfaces: Surfaces, z: float, shape: Any) -> Any:
    """The part of a step where nothing stands: a chimney may rise from a landing."""
    import shapely

    x0, y0, x1, y1 = shape.bounds
    at = z + _SHIN_MM
    lo, hi = np.array([x0, y0, at]), np.array([x1, y1, at])
    taken = []
    for n, item in enumerate(surfaces.objects):
        if n in surfaces.skipped or (item.lo > hi).any() or (item.hi < lo).any():
            continue
        for body in item.bodies:
            if body.closed and (body.lo <= hi).all() and (body.hi >= lo).all():
                section = _section(body, at + 0.0137, lo, hi)
                if section is not None:
                    taken.append(section)
    if not taken:
        return shape
    left = shapely.difference(shape, shapely.union_all(taken))
    room = shapely.buffer(shapely.buffer(left, -_LEAST_TREAD / 2), _LEAST_TREAD / 2)
    return shape if room.is_empty else _largest(room)


def _across(shape: Any, start: np.ndarray, middle: np.ndarray, end: np.ndarray) -> list[Any]:
    """From one edge of a step to another without leaving it: an L-shaped landing goes round a
    corner. Through the middle where that is possible."""
    import shapely

    inner = shapely.buffer(shape, -20)
    if inner.is_empty:
        return [middle]
    a, b = (
        shapely.get_coordinates(shapely.shortest_line(inner, shapely.Point(p)))[0]
        for p in (start, end)
    )
    room = shapely.prepared.prep(shapely.buffer(shape, 1))

    def free(points: list[Any]) -> bool:
        return room.covers(shapely.LineString(points))

    if free([a, middle, b]):
        return [middle]
    # Bends at the corners, as far from them as there is room for
    for away in (300, 200, 100, 40):
        corners = shapely.get_coordinates(shapely.buffer(shape, -away, join_style="mitre"))
        corners = np.unique(corners.round(1), axis=0)[:40]
        ways = [[c] for c in corners] + [[c, d] for c in corners for d in corners if c is not d]
        ways.sort(key=lambda w: sum(math.dist(p, q) for p, q in zip([a, *w], [*w, b], strict=True)))
        for way in ways:
            if free([a, *way, b]):
                return way
    return [middle]


def _way_up(steps: list[tuple[float, Any]], middles: np.ndarray) -> np.ndarray:
    """From the first middle to the last one, across the edges that the steps share."""
    import shapely

    edges = []
    for n, ((_a, low), (_b, high)) in enumerate(zip(steps, steps[1:], strict=False)):
        shared = shapely.intersection(shapely.buffer(low, 61), high)
        edge = shapely.centroid(shared)
        edges.append(middles[n + 1] if shared.is_empty else np.array([edge.x, edge.y]))
    line = [middles[0], edges[0]]
    for n in range(1, len(steps) - 1):
        line += _across(steps[n][1], edges[n - 1], middles[n], edges[n])
        line.append(edges[n])
    line.append(middles[-1])
    return np.array(line)


def _reach(shape: Any, start: np.ndarray, ahead: np.ndarray) -> float:
    """How far the outline of a step is from a point in it."""
    import shapely

    ray = shapely.LineString([start, start + ahead * 20000])
    inside = shapely.intersection(ray, shape)
    parts = [p for p in shapely.get_parts(inside) if p.distance(shapely.Point(start)) < 1]
    return float(parts[0].length) if parts else 0.0


def _away(shape: Any, neighbour: Any, start: np.ndarray, line: np.ndarray) -> np.ndarray:
    """The direction square to the edge that a step shares with its neighbour, away from it."""
    import shapely

    shared = shapely.intersection(shapely.buffer(neighbour, 61), shape)
    ahead = line
    if not shared.is_empty:
        middle = shapely.centroid(shared)
        box = shapely.minimum_rotated_rectangle(shared)
        if box.geom_type == "Polygon":
            corners = np.asarray(box.exterior.coords)
            sides = corners[1:3] - corners[:2]
            short = sides[np.linalg.norm(sides, axis=1).argmin()]
            way = start - (middle.x, middle.y)
            if abs(way @ short) > 1:
                ahead = short * np.sign(way @ short)
    return ahead / np.linalg.norm(ahead)


def _uneven(stair: list[tuple[float, Any]]) -> list[list[float]]:
    """The rises of every flight whose steps differ. A landing ends a flight."""
    import shapely

    flights, rises = [], []
    for n, ((low, _p), (high, shape)) in enumerate(zip(stair, stair[1:], strict=False)):
        rises.append(high - low)
        last = n == len(stair) - 2
        if last or not shapely.buffer(shape, -_WAY_ON_MM / 2).is_empty:
            flights.append(rises)
            rises = []
    return [[round(r, 1) for r in f] for f in flights if max(f) - min(f) > _EVEN_MM]


def _walk_stair(walker: _Walker, stair: list[tuple[float, Any]]) -> dict[str, Any]:
    steps = [
        (z, _standing(walker.surfaces, z, p)) for z, p in stair if p.area < _LARGEST_TREAD_M2 * 1e6
    ]
    line = _middles(steps)
    rises = np.diff([z for z, _p in stair])
    goings = np.linalg.norm(np.diff(line, axis=0), axis=1)
    main = walker.walk(_way_up(steps, line), steps[0][0])
    faults = [{**f, "place": "steps"} for f in main["faults"]]
    least = [main["least"]] if main["least"] else []
    ends = (
        ("bottom", line[0], line[0] - line[1], steps[0], steps[1][1]),
        ("top", line[-1], line[-1] - line[-2], steps[-1], steps[-2][1]),
    )
    for name, start, straight, (z, shape), neighbour in ends:
        found = _way_on(walker, start, _away(shape, neighbour, start, straight), z, shape)
        if found["least"]:
            least.append(found["least"])
        for fault in found["faults"]:
            # The ground around a building is often not modelled
            if name == "bottom" and fault["kind"] == "no_floor" and fault["drop_mm"] is None:
                continue
            faults.append({**fault, "place": name})
    for rise in _uneven(stair):
        faults.append({"kind": "uneven", "object": None, "rises_mm": rise, "place": "steps"})
    half = len(line) // 2
    levels, _side, owner = walker.surfaces.at(line[half] + 0.137)[0]
    name = walker.name(owner[np.abs(levels - steps[half][0]).argmin()]) if len(levels) else None
    return {
        "name": name,
        "from": [round(float(v)) for v in (*line[0], stair[0][0])],
        "to": [round(float(v)) for v in (*line[-1], stair[-1][0])],
        "rises": len(rises),
        "rise_mm": [round(float(rises.min()), 1), round(float(rises.max()), 1)],
        "going_mm": round(float(np.median(goings))),
        "least_headroom": min(least, key=lambda v: v["headroom_mm"]) if least else None,
        "faults": faults,
    }


def _same_stair(one: list[tuple[float, Any]], other: list[tuple[float, Any]]) -> bool:
    """Whether two stairs share a step, the floors at their ends not counted."""
    these, those = (
        [s for s in stair if s[1].area < _LARGEST_TREAD_M2 * 1e6] for stair in (one, other)
    )
    return any(abs(a - b) < 1 and p.intersection(q).area > 1 for a, p in these for b, q in those)


def _check_walk(raw: Any, at: str) -> tuple[str, np.ndarray, float]:
    if not isinstance(raw, dict):
        raise ValueError(f'{at}: expected {{"points": [[x, y], ...], "start_z": 0}}')
    unknown = sorted(set(raw) - {"name", "points", "start_z"})
    if unknown:
        raise ValueError(f"{at}: unknown {', '.join(unknown)}; use name, points, start_z")
    points, z = raw.get("points"), raw.get("start_z", 0.0)

    def number(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    good = isinstance(points, (list, tuple)) and len(points) >= 2
    if not good or not all(
        isinstance(p, (list, tuple)) and len(p) == 2 and all(number(v) for v in p) for p in points
    ):
        raise ValueError(f"{at}.points: expected two or more [x, y] in mm")
    if not number(z):
        raise ValueError(f"{at}.start_z: expected the height of the floor in mm")
    line = np.array(points, dtype=np.float64)
    length = np.linalg.norm(np.diff(line, axis=0), axis=1).sum()
    if not 1 <= length <= 1e6:
        raise ValueError(f"{at}: the line must be 1 mm to 1 km long")
    return str(raw.get("name") or at), line, float(z)


def file_walk(
    path: str,
    *,
    walks: list[dict[str, Any]] | None = None,
    headroom_mm: float = 2000.0,
    step_mm: float = 260.0,
    width_mm: float = 500.0,
    ignore_tags: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Walk through a ``.skp`` file: every stair in it, or the lines in *walks*.

    Parameters
    ----------
    path:
        Path to a ``.skp`` file on disk.
    walks:
        Lines to follow, ``[{"name": "...", "points": [[x, y], ...], "start_z": 0}]`` in mm.
        Without them, every stair is found and walked, and the floor at both its ends.
    headroom_mm:
        Free height that a person needs above the floor (default 2000 mm).
    step_mm:
        Highest step up or down that is not a fault (default 260 mm).
    width_mm:
        Free width along the lines in *walks* (default 500 mm). Not used for stairs.
    ignore_tags:
        Tags that are not there for the walk: doors that stand closed, curtains, people. The
        reply names these tags under ``ignored``, with the number of objects, the faults that
        they cause when they are there, and the stairs that were not walked.
    max_results:
        Most stairs or walks returned, those with faults first (default 50).

    ``status`` is ``ok`` only when something was walked and nothing was found or left out.
    Otherwise it is ``issues_found``, ``issues_ignored`` (the only faults come from ignored
    tags), ``partly_checked`` (no fault, but hidden objects were left out) or
    ``nothing_checked``.
    """
    try:
        for label, value, low, high in (
            ("headroom_mm", headroom_mm, 100, 10000),
            ("step_mm", step_mm, 1, 1000),
            ("width_mm", width_mm, 0, 5000),
            ("max_results", max_results, 1, 10000),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{label} must be a number")
            if not low <= value <= high:
                raise ValueError(f"{label} must be from {low} to {high}")
        if walks is not None and not isinstance(walks, (list, tuple)):
            raise ValueError("walks must be a list")
        lines = [_check_walk(w, f"walks[{i}]") for i, w in enumerate(walks or [])]
    except ValueError as exc:
        return {"error": str(exc)}
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or model is None:
        return err or {"error": f"Failed to parse {path}"}
    hidden: set[str] = set()
    objects = _collect_objects(model, hidden)
    ignored, tags, tag_notes = _ignored_objects(model, objects, ignore_tags)

    def walk_all(surfaces: Surfaces) -> tuple[list[dict[str, Any]], list[Any]]:
        if not lines:
            walker = _Walker(surfaces, float(step_mm), float(headroom_mm), 0.0)
            stairs = find_stairs(surfaces)
            return [_walk_stair(walker, stair) for stair in stairs], stairs
        walker = _Walker(surfaces, float(step_mm), float(headroom_mm), float(width_mm))
        found = []
        for name, line, z in lines:
            result = walker.walk(line, z)
            found.append(
                {
                    "name": name,
                    "length_m": round(
                        float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum()) / 1000, 2
                    ),
                    "start_z": z,
                    "end_z": result["end_z"],
                    "least_headroom": result["least"],
                    "faults": result["faults"],
                }
            )
        return found, []

    found, stairs = walk_all(Surfaces(objects, {t.strip().lower() for t in tags}))
    left_out, not_walked = 0, []
    if tags:
        # Once more with everything there, so that the reply can say what it leaves out
        paths = {o.path for o, out in zip(objects, ignored, strict=True) if out}
        everything, all_stairs = walk_all(Surfaces(objects, set()))
        for n, item in enumerate(everything):
            if all_stairs and not any(_same_stair(all_stairs[n], s) for s in stairs):
                not_walked.append({"name": item["name"], "from": item["from"], "to": item["to"]})
                left_out += len(item["faults"])
            else:
                left_out += sum(f["object"] in paths for f in item["faults"])
    faulty = sum(bool(f["faults"]) for f in found)
    if faulty or left_out:
        status = "issues_found" if faulty else "issues_ignored"
    elif not found:
        status = "nothing_checked"
    else:
        status = "partly_checked" if hidden else "ok"
    out: dict[str, Any] = {
        "status": status,
        "path": str(resolved),
        "headroom_mm": float(headroom_mm),
        "checked": "walks" if lines else "stairs",
        "count": len(found),
        "with_faults": faulty,
        "walks" if lines else "stairs": sorted(found, key=lambda f: not f["faults"])[
            : int(max_results)
        ],
    }
    notes = []
    if tags:
        out["ignored"] = {
            "tags": tags,
            "objects": sum(ignored),
            "faults": left_out,
            "stairs_not_walked": not_walked,
        }
        text = (
            f"Ignored: {_count(sum(ignored), 'object')} with the {_tags(tags)}. "
            f"Left out of this result: {_count(left_out, 'fault')}"
        )
        if not_walked:
            text += f" and {_count(len(not_walked), 'stair')} that then could not be found"
        notes.append(text + ".")
    if hidden:
        notes.append(f"{_count(len(hidden), 'hidden object was', 'hidden objects were')} left out.")
    if not found and not not_walked:
        notes.append(
            "No stair was found: at least three steps of 90 to 260 mm, each beside the one "
            "before. Give the line yourself with walks."
        )
    notes += tag_notes
    if notes:
        out["notes"] = notes
    return out
