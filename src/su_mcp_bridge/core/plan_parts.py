"""Ready-made building parts for ``file_build`` plans.

``parts`` entries describe a building element by its real sizes ("a wall along these
points with a door and two windows"). They are expanded here into ordinary plan
definitions and instances, which then pass through the same checks and the same writer as
hand-written ones.

A wall is **one closed solid** along its whole path: corners are mitred, and openings go
through it with real reveals. Doors and windows are shared components drawn in
the opening's own axes: x to the right and y into the wall, seen from the wall's front.

Parts are shortcuts, never the only way: an opening takes any outline and any component of
the plan, and free ``shapes`` and ``faces`` can stand beside every part.

Stairs and railings are read and drawn by ``stair_parts``.

A roof is a set of flat facets (see ``roof_surfaces``), ready-made or given by the plan, and
a wall can run up to the underside of any of them.

Default sizes are drawing defaults. Nothing here frames a wall, sizes a member or checks a
building code.
"""

from __future__ import annotations

import dataclasses
import difflib
import itertools
import math
from collections.abc import Callable, Iterable
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box
from shapely.validation import explain_validity

from su_mcp_bridge.core.plan_shapes import (
    Point2,
    _finite_number,
    _newell_normal,
    _parse_point2,
    _parse_point3,
    _pos_number,
)
from su_mcp_bridge.core.roof_surfaces import (
    Facet,
    Mesh,
    Surface,
    SurfaceError,
    height_at,
    make_surface,
)
from su_mcp_bridge.core.stair_parts import StairBuilder, _Railing, _Stair

MM_PER_INCH = 25.4

PART_TYPES = frozenset({"wall", "window", "door", "floor", "roof", "stair", "railing"})
FLOOR_KEYS = frozenset(
    {"type", "name", "outline", "edge", "holes", "top", "thickness", "material", "tag"}
    | {"underside_material", "attributes"}
)
ROOF_FORMS = ("flat", "shed", "gable", "hip", "free")
_ROOF_COMMON = frozenset(
    {"type", "name", "form", "thickness", "holes", "material", "underside_material", "tag"}
    | {"attributes"}
)
_ROOF_MADE = _ROOF_COMMON | {"outline", "edge", "base", "overhang"}
ROOF_KEYS: dict[str, frozenset[str]] = {
    "flat": _ROOF_MADE | {"parapet"},
    "shed": _ROOF_MADE | {"pitch_deg", "direction"},
    "gable": _ROOF_MADE | {"pitch_deg", "direction", "through"},
    "hip": _ROOF_MADE | {"pitch_deg"},
    "free": _ROOF_COMMON | {"facets"},
}
PARAPET_KEYS = frozenset({"height", "thickness", "material"})
WALL_KEYS = frozenset(
    {
        "type",
        "name",
        "path",
        "closed",
        "corner_radius",
        "line",
        "front",
        "thickness",
        "height",
        "up_to",
        "base",
        "cover_below",
        "material",
        "inside_material",
        "tag",
        "openings",
        "attributes",
    }
)
OPENING_KINDS = ("door", "window", "opening")
_OPENING_COMMON = frozenset(
    {"kind", "name", "segment", "at", "width", "height", "sill", "component", "tag"}
)
_FITTED = frozenset(
    {"material", "frame_material", "glass_material", "handle", "tag", "setback", "frame_width"}
)
OPENING_KEYS: dict[str, frozenset[str]] = {
    "opening": _OPENING_COMMON | {"outline", "to"},
    "window": _OPENING_COMMON | _FITTED | {"panes", "outline"},
    "door": _OPENING_COMMON | _FITTED | {"leaves", "leaf", "hinge", "swing", "open_deg"},
}
# A window or door that stands on its own, between two points instead of in a wall
_LOOSE = frozenset({"type", "name", "from", "to", "base", "height", "depth", "front"})
LOOSE_KEYS: dict[str, frozenset[str]] = {
    "window": _LOOSE | _FITTED - {"setback"} | {"panes"},
    "door": _LOOSE | _FITTED - {"setback"} | {"leaves", "leaf", "hinge", "swing", "open_deg"},
}
PART_ATTRIBUTE_DICT = "saie_part"

# Drawing defaults in mm: (width, height, sill)
DEFAULT_SIZES_MM = {"door": (900.0, 2100.0, 0.0), "window": (1200.0, 1200.0, 900.0)}
DEFAULT_THICKNESS_MM = {"floor": 200.0, "roof": 200.0}
DEFAULT_PITCH_DEG = 30.0
DEFAULT_TAGS = {
    "wall": "Walls",
    "door": "Doors",
    "window": "Windows",
    "floor": "Floors",
    "roof": "Roof",
    "stair": "Stairs",
    "railing": "Railings",
}
# Used only when a part needs them and the plan does not define a material of that name
DEFAULT_MATERIALS: dict[str, dict[str, Any]] = {
    "Window Frame": {"name": "Window Frame", "color": [238, 238, 235]},
    "Door Frame": {"name": "Door Frame", "color": [238, 238, 235]},
    "Door Leaf": {"name": "Door Leaf", "color": [160, 116, 76]},
    "Glass": {"name": "Glass", "color": [178, 210, 222], "opacity": 0.35},
    "Handle": {"name": "Handle", "color": [150, 154, 158]},
}

_FRAME_WIDTH_MM = 50.0
_WINDOW_FRAME_DEPTH_MM = 70.0
_DOOR_FRAME_DEPTH_MM = 100.0
_LEAF_THICKNESS_MM = 40.0
_LEAF_GAP_MM = 3.0
_LEAF_FLOOR_GAP_MM = 5.0
_GLASS_THICKNESS_MM = 24.0
_GLASS_DOOR_STILE_MM = 100.0
_MIN_PANE_MM = 100.0
_MIN_LEAF_MM = 300.0
_MIN_GAP_MM = 10.0  # least wall left between two openings, and beside a corner or an edge
_MIN_CORNER_DEG = 15.0
_ARC_STEP_DEG = 10.0  # a rounded corner is drawn in steps of at most this
_ONE_LEAF_MAX_MM = 1200.0
_ONE_PANE_MAX_MM = 1300.0


def _common_area(a: Any, b: Any) -> float:
    return float(a.intersection(b).area)


@dataclasses.dataclass
class ExpandedParts:
    """What a plan's ``parts`` turned into: raw plan objects plus messages for the reply."""

    definitions: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    contexts: dict[str, str] = dataclasses.field(default_factory=dict)
    materials: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    tags: list[str] = dataclasses.field(default_factory=list)
    counts: dict[str, int] = dataclasses.field(default_factory=dict)
    notes: list[str] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class _Opening:
    ctx: str
    kind: str
    raw: dict[str, Any]
    name: str
    segment: int
    at: float
    width: float
    height: float
    sill: float
    # The hole seen from the front, from its lower left corner: x to the right, z up
    outline: list[Point2]
    free_form: bool = False
    # Door leaves in the door's own x/y axes, as drawn and over their whole swing
    leaves: list[tuple[Polygon, Polygon]] = dataclasses.field(default_factory=list)

    @property
    def end(self) -> float:
        return self.at + self.width

    @property
    def head(self) -> float:
        return self.sill + self.height


@dataclasses.dataclass
class _Band:
    """An opening that runs along several segments, around the corners between them."""

    ctx: str
    start: tuple[int, float]  # segment and distance along it
    stop: tuple[int, float]
    sill: float
    height: float

    @property
    def head(self) -> float:
        return self.sill + self.height

    def segments(self, n: int) -> list[int]:
        """The segments it touches, in order; in a closed wall it may pass the first point."""
        count = (self.stop[0] - self.start[0]) % n
        return [(self.start[0] + k) % n for k in range(count + 1)]

    def reach(self, seg: int) -> tuple[float, float]:
        """Its two ends in one segment; an end beyond a corner is infinite."""
        return (
            self.start[1] if seg == self.start[0] else -math.inf,
            self.stop[1] if seg == self.stop[0] else math.inf,
        )


@dataclasses.dataclass
class _Wall:
    """A parsed wall. ``front``/``back`` hold one plan point per path corner."""

    ctx: str
    raw: dict[str, Any]
    name: str
    path: list[Point2]
    closed: bool
    front_sign: float  # +1: the front is on the right-hand side of the path, -1: on the left
    front_offset: float  # signed, to the right of the path
    back_offset: float
    thickness: float
    height: float
    base: float
    cover: float
    front: list[Point2]
    back: list[Point2]
    openings: list[_Opening] = dataclasses.field(default_factory=list)
    # A wall that runs up to a roof: ``height`` is then its highest point above the base
    roof: _Roof | None = None
    low_height: float = 0.0
    top: Mesh | None = None
    # With rounded corners the path has more points than the plan gave. For every segment of the
    # plan: its number here, how much of its start the rounding took, and its full length.
    given: list[tuple[int, float, float]] = dataclasses.field(default_factory=list)
    bands: list[_Band] = dataclasses.field(default_factory=list)

    @property
    def segments(self) -> int:
        return len(self.path) if self.closed else len(self.path) - 1

    def given_number(self, seg: int) -> int | None:
        """The segment's number in the plan, or None inside a rounded corner."""
        for i, (mine, _, _) in enumerate(self.given):
            if mine == seg:
                return i + 1
        return None

    def direction(self, seg: int) -> Point2:
        a, b = self.path[seg], self.path[(seg + 1) % len(self.path)]
        length = math.dist(a, b)
        return ((b[0] - a[0]) / length, (b[1] - a[1]) / length)

    def along(self, seg: int, point: Point2) -> float:
        d, origin = self.direction(seg), self.path[seg]
        return (point[0] - origin[0]) * d[0] + (point[1] - origin[1]) * d[1]

    def at(self, seg: int, distance: float, offset: float) -> Point2:
        d, origin = self.direction(seg), self.path[seg]
        return (
            origin[0] + d[0] * distance + d[1] * offset,
            origin[1] + d[1] * distance - d[0] * offset,
        )

    def hole(self, o: _Opening) -> list[Point2]:
        """The hole as (distance along the path, height), up its left side first.

        A hole that starts at the wall's foot begins and ends with its bottom edge.
        """
        loop = [(o.at + x if self.front_sign > 0 else o.end - x, o.sill + z) for x, z in o.outline]
        if Polygon(loop).exterior.is_ccw:
            loop.reverse()
        n = len(loop)
        for i in range(n):
            if loop[i][1] == loop[i - 1][1] == o.sill and loop[i][0] < loop[i - 1][0]:
                return [loop[(i + k) % n] for k in range(n)]
        return loop

    def clear_range(self, seg: int) -> tuple[float, float]:
        """Part of a segment where both wall faces run straight, measured along the path."""
        nxt = (seg + 1) % len(self.path)
        return (
            max(self.along(seg, self.front[seg]), self.along(seg, self.back[seg])),
            min(self.along(seg, self.front[nxt]), self.along(seg, self.back[nxt])),
        )

    def footprint(self) -> Polygon:
        if self.closed:
            loops = sorted((self.front, self.back), key=lambda p: Polygon(p).area)
            return Polygon(loops[1], [loops[0]])
        return Polygon([*self.front, *reversed(self.back)])


@dataclasses.dataclass
class _Floor:
    ctx: str
    raw: dict[str, Any]
    name: str
    outline: list[Point2]
    holes: list[list[Point2]]
    top: float
    thickness: float
    # Holes given as the name of a stair: (where in the plan, name)
    stairs: list[tuple[str, str]] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class _Roof:
    ctx: str
    raw: dict[str, Any]
    name: str
    form: str
    surface: Surface  # its underside
    rise: float  # thickness measured straight up
    thickness: float
    pitch: float | None
    outline: list[Point2]


class _PartExpander:
    def __init__(
        self,
        unit_scale: float,
        units: str,
        taken_names: set[str],
        known_materials: set[str],
        known_tags: set[str],
        errors: list[str],
    ) -> None:
        self.mm = 1.0 / (unit_scale * MM_PER_INCH)  # plan units per mm
        self.units = units
        self.taken = set(taken_names)
        self.components = frozenset(taken_names)
        self.known_materials = known_materials
        self.known_tags = known_tags
        self.errors = errors
        self.out = ExpandedParts()
        self.shared: dict[tuple[Any, ...], str] = {}
        self.defaults_used: dict[tuple[str, str], int] = {}
        self.stairs = StairBuilder(self)

    # -- small helpers ------------------------------------------------------

    def size(self, value: float) -> str:
        """A length in plan units, for messages and names."""
        text = f"{value:.1f}" if self.units == "mm" else f"{value:.4f}"
        return f"{text.rstrip('0').rstrip('.')} {self.units}"

    def number_of(self, value: float) -> str:
        return self.size(value).split(" ")[0]

    def to_mm(self, value: float) -> float:
        return round(value / self.mm, 3)

    def to_m2(self, area: float) -> float:
        return round(area / self.mm**2 / 1e6, 4)

    def unique(self, name: str) -> str:
        candidate, n = name, 2
        while candidate in self.taken:
            candidate, n = f"{name} ({n})", n + 1
        self.taken.add(candidate)
        return candidate

    def define(self, name: str, ctx: str, **body: Any) -> str:
        name = self.unique(name)
        self.out.definitions.append({"name": name, **body})
        self.out.contexts[name] = ctx
        return name

    def share(self, key: tuple[Any, ...], make: Callable[[], str]) -> str:
        """One definition for equal parts."""
        if key not in self.shared:
            self.shared[key] = make()
        return self.shared[key]

    def material(self, raw: dict[str, Any], key: str, default: str | None, ctx: str) -> str | None:
        name = raw.get(key)
        if name is None:
            if default is not None and default not in self.known_materials:
                self.known_materials.add(default)
                self.out.materials.append(DEFAULT_MATERIALS[default])
            return default
        if not isinstance(name, str) or name not in self.known_materials:
            self.errors.append(f"{ctx}.{key}: unknown material {name!r}")
            return None
        return name

    def tag(self, raw: dict[str, Any], kind: str, ctx: str) -> str:
        name = raw.get("tag")
        if name is None:
            name = DEFAULT_TAGS[kind]
            if name not in self.known_tags:
                self.known_tags.add(name)
                self.out.tags.append(name)
        elif not isinstance(name, str) or name not in self.known_tags:
            self.errors.append(f"{ctx}.tag: unknown tag {name!r}")
        return str(name)

    def choice(self, raw: dict[str, Any], key: str, options: tuple[Any, ...], ctx: str) -> Any:
        """``options[0]`` is the default."""
        value = raw.get(key)
        if value is None:
            return options[0]
        if value not in options or isinstance(value, bool) != isinstance(options[0], bool):
            self.errors.append(
                f"{ctx}.{key}: expected one of {', '.join(repr(o) for o in options)}, got {value!r}"
            )
            return options[0]
        return value

    def check_keys(self, raw: dict[str, Any], allowed: frozenset[str], what: str, ctx: str) -> None:
        for key in sorted(set(raw) - allowed):
            close = difflib.get_close_matches(str(key), allowed, n=1)
            hint = f" (did you mean {close[0]!r}?)" if close else ""
            self.errors.append(f"{ctx}: unknown key {key!r} for {what}{hint}")

    # -- walls: reading -----------------------------------------------------

    def read_wall(self, raw: dict[str, Any], ctx: str, index: int) -> _Wall | None:
        before = len(self.errors)
        self.check_keys(raw, WALL_KEYS, "wall", ctx)
        name = raw.get("name", f"Wall {index + 1}")
        if not isinstance(name, str) or not name.strip():
            self.errors.append(f"{ctx}.name: expected a non-empty string")
            name = f"Wall {index + 1}"
        ctx = f'{ctx} "{name}"'
        closed = self.choice(raw, "closed", (False, True), ctx)

        path: list[Point2] = []
        raw_path = raw.get("path")
        need = 3 if closed else 2
        if not isinstance(raw_path, list) or len(raw_path) < need:
            self.errors.append(
                f"{ctx}.path: expected a list of at least {need} [x, y] points"
                + (" for a closed wall" if closed else "")
            )
        else:
            for i, p in enumerate(raw_path):
                pt = _parse_point2(p, f"{ctx}.path[{i}]", 1.0, self.errors)
                if pt is not None:
                    path.append(pt)

        radii = self.read_radii(raw, ctx, len(path), closed)
        thickness = _pos_number(raw.get("thickness"), f"{ctx}.thickness", self.errors)
        up_to = raw.get("up_to")
        if up_to is not None:
            if raw.get("height") is not None:
                self.errors.append(f"{ctx}: give 'height' or 'up_to', not both")
            if not isinstance(up_to, str):
                self.errors.append(f"{ctx}.up_to: expected the name of a roof")
            height: float | None = 1.0  # measured from the roof later
        else:
            height = _pos_number(raw.get("height"), f"{ctx}.height", self.errors)
            if height is None and "height" not in raw:
                self.errors[-1] += " (or 'up_to' with the name of a roof)"
        base = _finite_number(raw.get("base", 0.0), f"{ctx}.base", self.errors)
        cover = _pos_number(
            raw.get("cover_below", 0.0), f"{ctx}.cover_below", self.errors, allow_zero=True
        )
        raw_openings = raw.get("openings", [])
        if not isinstance(raw_openings, list):
            self.errors.append(f"{ctx}.openings: expected a list")
        if "attributes" in raw and not isinstance(raw["attributes"], dict):
            self.errors.append(f"{ctx}.attributes: expected an object")

        if closed and "front" in raw:
            self.errors.append(
                f"{ctx}.front: only for an open wall; a closed wall's front is outside"
            )
        front = self.choice(raw, "front", ("right", "left"), ctx)
        sides = ("center", "outside", "inside") if closed else ("center", "left", "right")
        line = self.choice(raw, "line", sides, ctx)
        if len(self.errors) > before or thickness is None or height is None:
            return None
        assert base is not None and cover is not None

        n = len(path)
        raw_path_points = list(path)
        if closed and math.dist(path[0], path[-1]) < 1e-9:
            self.errors.append(
                f"{ctx}.path: do not repeat the first point; 'closed' joins the ends"
            )
            return None
        for i in range(n if closed else n - 1):
            if math.dist(path[i], path[(i + 1) % n]) < self.mm:
                self.errors.append(f"{ctx}.path: points {i} and {(i + 1) % n} are the same")
                return None

        # Offsets are measured to the right of the path
        if closed:
            area = sum(
                path[i][0] * path[(i + 1) % n][1] - path[(i + 1) % n][0] * path[i][1]
                for i in range(n)
            )
            sign = 1.0 if area > 0 else -1.0
            if line == "center":
                offsets = (sign * thickness / 2, -sign * thickness / 2)
            elif line == "outside":
                offsets = (0.0, -sign * thickness)
            else:
                offsets = (sign * thickness, 0.0)
        else:
            sign = 1.0 if front == "right" else -1.0
            right = {"center": thickness / 2, "left": thickness, "right": 0.0}[line]
            offsets = (right, right - thickness) if sign > 0 else (right - thickness, right)

        rounded = self.round_corners(path, radii, closed, ctx)
        if rounded is None:
            return None
        path, given, corner_of = rounded
        sharp, n = raw_path_points, len(path)
        wall = _Wall(
            ctx, raw, name, path, closed, sign, *offsets, thickness, height, base, cover, [], []
        )
        wall.low_height = height
        wall.given = given
        for i in range(n):
            if closed or 0 < i < n - 1:
                d1 = wall.direction((i - 1) % n)
                d2 = wall.direction(i)
                turn = 180.0 - math.degrees(
                    math.acos(max(-1.0, min(1.0, d1[0] * d2[0] + d1[1] * d2[1])))
                )
                if turn < _MIN_CORNER_DEG:
                    self.errors.append(
                        f"{ctx}.path: the corner at point {i} is {turn:.1f} degrees; "
                        f"walls need at least {_MIN_CORNER_DEG:g}"
                    )
                    return None
            else:
                d1 = d2 = wall.direction(0 if i == 0 else n - 2)
            k = 1.0 + d1[0] * d2[0] + d1[1] * d2[1]
            mitre = ((d1[1] + d2[1]) / k, -(d1[0] + d2[0]) / k)
            for loop, offset in ((wall.front, offsets[0]), (wall.back, offsets[1])):
                loop.append((path[i][0] + mitre[0] * offset, path[i][1] + mitre[1] * offset))
        self.sharpen_inner(wall, sharp, radii, corner_of, offsets)

        for seg in range(wall.segments):
            if wall.given_number(seg) is None:
                continue
            lo, hi = wall.clear_range(seg)
            if hi - lo < self.mm:
                self.errors.append(
                    f"{ctx}.path: segment {wall.given_number(seg)} is too short for a wall "
                    f"{self.size(thickness)} thick at its corners"
                )
        if len(self.errors) == before and not wall.footprint().is_valid:
            self.errors.append(f"{ctx}.path: the wall crosses or touches itself; split it in two")
        if len(self.errors) > before:
            return None

        for i, item in enumerate(raw_openings):
            if isinstance(item, dict) and item.get("kind") == "opening" and "to" in item:
                band = self.read_band(item, f"{ctx}.openings[{i}]", wall)
                if band is not None:
                    wall.bands.append(band)
                continue
            opening = self.read_opening(item, f"{ctx}.openings[{i}]", wall)
            if opening is not None:
                wall.openings.append(opening)
        return wall

    def read_radii(self, raw: dict[str, Any], ctx: str, n: int, closed: bool) -> list[float]:
        """``corner_radius``: one number for every corner of the path, or one for each point."""
        value = raw.get("corner_radius")
        if value is None or not n:
            return [0.0] * n
        if isinstance(value, list) and len(value) != n:
            self.errors.append(
                f"{ctx}.corner_radius: expected one number, or a list of {n}, one for each point "
                f"of the path (0 for a sharp corner); got {len(value)}"
            )
            return [0.0] * n
        values = value if isinstance(value, list) else [value] * n
        radii = [
            _pos_number(v, f"{ctx}.corner_radius", self.errors, allow_zero=True) or 0.0
            for v in values
        ]
        if not closed:
            radii[0] = radii[-1] = 0.0
        return radii

    def round_corners(
        self, path: list[Point2], radii: list[float], closed: bool, ctx: str
    ) -> tuple[list[Point2], list[tuple[int, float, float]], list[int | None]] | None:
        """The path with arcs for corners, where its segments went, and the corner of each point."""
        n = len(path)
        out: list[Point2] = []
        corner_of: list[int | None] = []
        cut = [0.0] * n
        first = [0] * n  # the last new point of every corner: its segment starts there
        for i, p in enumerate(path):
            r = radii[i]
            if r > 0:
                (ax, ay), (bx, by) = path[i - 1], path[(i + 1) % n]
                la, lb = math.dist(p, (ax, ay)), math.dist(p, (bx, by))
                d1 = ((p[0] - ax) / la, (p[1] - ay) / la)
                d2 = ((bx - p[0]) / lb, (by - p[1]) / lb)
                turn = math.atan2(d1[0] * d2[1] - d1[1] * d2[0], d1[0] * d2[0] + d1[1] * d2[1])
                if 1e-6 < abs(turn) < math.pi - math.radians(_MIN_CORNER_DEG):
                    cut[i] = r * math.tan(abs(turn) / 2)
                    side = math.copysign(1.0, turn)  # +1: the centre is on the left
                    start = (p[0] - d1[0] * cut[i], p[1] - d1[1] * cut[i])
                    centre = (start[0] - d1[1] * side * r, start[1] + d1[0] * side * r)
                    steps = max(2, math.ceil(abs(math.degrees(turn)) / _ARC_STEP_DEG - 1e-9))
                    for k in range(steps + 1):
                        c, sn = math.cos(turn * k / steps), math.sin(turn * k / steps)
                        x, y = start[0] - centre[0], start[1] - centre[1]
                        out.append((centre[0] + x * c - y * sn, centre[1] + x * sn + y * c))
                        corner_of.append(i)
                    first[i] = len(out) - 1
                    continue
            out.append(p)
            corner_of.append(None)
            first[i] = len(out) - 1
        given: list[tuple[int, float, float]] = []
        for i in range(n if closed else n - 1):
            nxt = (i + 1) % n
            length = math.dist(path[i], path[nxt])
            if cut[i] + cut[nxt] > length - self.mm:
                self.errors.append(
                    f"{ctx}.corner_radius: too large for segment {i + 1}, which is "
                    f"{self.size(length)} long; the corners at its ends take "
                    f"{self.size(cut[i] + cut[nxt])}"
                )
                return None
            given.append((first[i], cut[i], length))
        return out, given, corner_of

    def sharpen_inner(
        self,
        wall: _Wall,
        path: list[Point2],
        radii: list[float],
        corner_of: list[int | None],
        offsets: tuple[float, float],
    ) -> None:
        """A radius smaller than the wall is thick leaves a sharp corner on its inner side."""
        n = len(path)
        for i in {c for c in corner_of if c is not None}:
            p, a, b = path[i], path[i - 1], path[(i + 1) % n]
            la, lb = math.dist(p, a), math.dist(p, b)
            d1 = ((p[0] - a[0]) / la, (p[1] - a[1]) / la)
            d2 = ((b[0] - p[0]) / lb, (b[1] - p[1]) / lb)
            to_right = d1[0] * d2[1] - d1[1] * d2[0] < 0
            k = 1.0 + d1[0] * d2[0] + d1[1] * d2[1]
            mitre = ((d1[1] + d2[1]) / k, -(d1[0] + d2[0]) / k)
            for loop, offset in ((wall.front, offsets[0]), (wall.back, offsets[1])):
                inner = offset if to_right else -offset
                if inner > 0 and radii[i] - inner < self.mm:
                    corner = (p[0] + mitre[0] * offset, p[1] + mitre[1] * offset)
                    for j, c in enumerate(corner_of):
                        if c == i:
                            loop[j] = corner

    def read_loose(self, raw: dict[str, Any], ctx: str, index: int) -> _Wall | None:
        """A window or door without a wall: ``from`` one end ``to`` the other, along its front."""
        before = len(self.errors)
        kind = raw["type"]
        self.check_keys(raw, LOOSE_KEYS[kind], kind, ctx)
        name, ctx = self.named(raw, ctx, index, kind.capitalize())
        ends = [_parse_point2(raw.get(k), f"{ctx}.{k}", 1.0, self.errors) for k in ("from", "to")]
        height = _pos_number(raw.get("height"), f"{ctx}.height", self.errors)
        base = _finite_number(raw.get("base", 0.0), f"{ctx}.base", self.errors)
        most = _WINDOW_FRAME_DEPTH_MM if kind == "window" else _DOOR_FRAME_DEPTH_MM
        depth = _pos_number(raw.get("depth", most * self.mm), f"{ctx}.depth", self.errors)
        front = self.choice(raw, "front", ("right", "left"), ctx)
        a, b = ends
        if a is None or b is None or height is None or base is None or depth is None:
            return None
        width = math.dist(a, b)
        if width < self.mm:
            self.errors.append(f"{ctx}: 'from' and 'to' are the same point")
        if len(self.errors) > before:
            return None
        sign = 1.0 if front == "right" else -1.0
        offsets = (0.0, -sign * depth)
        wall = _Wall(
            ctx, raw, name, [a, b], False, sign, *offsets, depth, height, base, 0.0, [], []
        )
        wall.given = [(0, 0.0, width)]
        outline = [(0.0, 0.0), (0.0, height), (width, height), (width, 0.0)]
        wall.openings.append(_Opening(ctx, kind, raw, name, 0, 0.0, width, height, 0.0, outline))
        return wall

    def build_loose(self, wall: _Wall) -> dict[str, Any] | None:
        placed = self.place_opening(wall, wall.openings[0])
        if placed is not None:
            x, y, z = placed["translation"]
            placed["translation"] = [wall.path[0][0] + x, wall.path[0][1] + y, wall.base + z]
        return placed

    def read_opening(self, raw: Any, ctx: str, wall: _Wall) -> _Opening | None:
        before = len(self.errors)
        if not isinstance(raw, dict):
            self.errors.append(f"{ctx}: expected an object, got {type(raw).__name__}")
            return None
        kind = raw.get("kind")
        if kind not in OPENING_KINDS:
            self.errors.append(
                f"{ctx}.kind: expected one of {', '.join(map(repr, OPENING_KINDS))}, got {kind!r}"
            )
            return None
        self.check_keys(raw, OPENING_KEYS[kind], kind, ctx)
        component = raw.get("component")
        if component is not None:
            if not isinstance(component, str) or component not in self.components:
                self.errors.append(f"{ctx}.component: unknown definition {component!r}")
            unused = sorted(set(raw) & OPENING_KEYS[kind] - _OPENING_COMMON - {"outline"})
            if unused:
                self.errors.append(
                    f"{ctx}: {', '.join(map(repr, unused))} only for a built-in {kind}; "
                    "'component' takes its place"
                )

        at = raw.get("at")
        point: Point2 | None = None
        if isinstance(at, list):
            point = _parse_point2(at, f"{ctx}.at", 1.0, self.errors)
            if point is None:
                return None
        segment = raw.get("segment")
        if segment is None and len(wall.given) == 1:
            segment = 1
        if (segment is not None or point is None) and (
            isinstance(segment, bool)
            or not isinstance(segment, int)
            or not 1 <= segment <= len(wall.given)
        ):
            self.errors.append(
                f"{ctx}.segment: expected a number from 1 to {len(wall.given)} "
                f"(1 runs from path point 0 to 1), or 'at' as a point [x, y]; got {segment!r}"
            )
            return None

        outline = None
        if raw.get("outline") is not None:
            outline = self.read_outline(raw, ctx)
            if outline is None:
                return None
            raw = {
                **raw,
                "width": max(x for x, _ in outline),
                "height": max(z for _, z in outline),
            }

        defaults = DEFAULT_SIZES_MM.get(kind)
        sizes: list[float | None] = []
        for i, key in enumerate(("width", "height", "sill")):
            value = raw.get(key)
            if value is None and key == "sill" and kind == "opening":
                value = 0.0
            if value is None and defaults is not None:
                value = defaults[i] * self.mm
                if value > 0:
                    use = (kind, f"{key} {self.size(value)}")
                    self.defaults_used[use] = self.defaults_used.get(use, 0) + 1
            sizes.append(_pos_number(value, f"{ctx}.{key}", self.errors, allow_zero=key == "sill"))
        width, height, sill = sizes
        name = raw.get("name")
        if name is not None and (not isinstance(name, str) or not name.strip()):
            self.errors.append(f"{ctx}.name: expected a non-empty string")
        if width is None or height is None or sill is None:
            return None

        if point is not None:
            found = self.locate(wall, point, segment)
            if isinstance(found, str):
                self.errors.append(f"{ctx}.at: {found}")
                return None
            segment, middle = found
            at = middle - width / 2
        assert isinstance(segment, int)
        mine, cut, seg_length = wall.given[segment - 1]
        if at == "center":
            distance: float | None = (seg_length - width) / 2
        else:
            distance = _finite_number(at, f"{ctx}.at", self.errors)
            if distance is None:
                self.errors[-1] += (
                    " (distance from the start of the segment, 'center', or a point [x, y])"
                )
        if len(self.errors) > before or distance is None:
            return None
        distance -= cut
        if not name:
            number = 1 + sum(o.kind == kind for o in wall.openings)
            name = f"{kind.capitalize()} {number}"
        rectangle = [(0.0, 0.0), (0.0, height), (width, height), (width, 0.0)]
        o = _Opening(
            ctx, kind, raw, name, mine, distance, width, height, sill, outline or rectangle
        )
        o.free_form = outline is not None
        if raw.get("setback") is not None and component is None:
            self.check_setback(raw["setback"], ctx, wall, o)
        if sill <= -wall.cover + 1e-9:
            low = [i for i, (_, z) in enumerate(o.outline) if z == 0.0]
            n = len(o.outline)
            if len(low) != 2 or (low[1] - low[0]) not in (1, n - 1):
                self.errors.append(
                    f"{ctx}.outline: at the foot of the wall it needs one straight bottom edge; "
                    f"or raise it with a 'sill' of at least {self.size(_MIN_GAP_MM * self.mm)}"
                )
                return None
        return o

    def read_band(self, raw: dict[str, Any], ctx: str, wall: _Wall) -> _Band | None:
        """``at`` and ``to``: both ends of an opening as points on the wall, in path order."""
        before = len(self.errors)
        self.check_keys(
            raw, frozenset({"kind", "name", "at", "to", "height", "sill"}), "opening with 'to'", ctx
        )
        ends: list[tuple[int, float]] = []
        for key in ("at", "to"):
            point = _parse_point2(raw.get(key), f"{ctx}.{key}", 1.0, self.errors)
            if point is None:
                continue
            found = self.locate(wall, point, None)
            if isinstance(found, str):
                self.errors.append(f"{ctx}.{key}: {found}")
                continue
            mine, cut, _ = wall.given[found[0] - 1]
            ends.append((mine, found[1] - cut))
        height = _pos_number(raw.get("height"), f"{ctx}.height", self.errors)
        sill = _finite_number(raw.get("sill", 0.0), f"{ctx}.sill", self.errors)
        if wall.raw.get("up_to") is not None:
            self.errors.append(f"{ctx}: around a corner only in a wall with a 'height'")
        if len(self.errors) > before or height is None or sill is None:
            return None
        band = _Band(ctx, ends[0], ends[1], sill, height)
        gap = _MIN_GAP_MM * self.mm
        if band.start[0] == band.stop[0] or (not wall.closed and band.stop[0] < band.start[0]):
            self.errors.append(
                f"{ctx}: 'to' has to lie past a corner after 'at', following the path; for an "
                "opening within one segment give 'at' and 'width'"
            )
            return None
        if sill < gap - wall.cover or band.head > wall.height - gap + 1e-9:
            self.errors.append(
                f"{ctx}: an opening around a corner needs wall below and above it; "
                "end the wall at a full-height gap"
            )
        for (seg, u), side in ((band.start, 1), (band.stop, 0)):
            lo, hi = wall.clear_range(seg)
            if not lo + gap * (1 - side) - 1e-9 <= u <= hi - gap * side + 1e-9:
                self.errors.append(
                    f"{ctx}: its end is too close to a corner of the wall; leave at least "
                    f"{self.size(gap)}"
                )
        for other in wall.bands:
            shared = set(band.segments(wall.segments)) & set(other.segments(wall.segments))
            if any(
                max(band.reach(g)[0], other.reach(g)[0]) < min(band.reach(g)[1], other.reach(g)[1])
                for g in shared
            ) and max(sill, other.sill) < min(band.head, other.head):
                self.errors.append(f"{ctx}: overlaps another opening around a corner")
        return band if len(self.errors) == before else None

    def check_bands(self, wall: _Wall) -> None:
        gap = _MIN_GAP_MM * self.mm
        for band in wall.bands:
            for o in wall.openings:
                if o.segment not in band.segments(wall.segments):
                    continue
                lo, hi = band.reach(o.segment)
                if (
                    o.at < hi + gap - 1e-9
                    and lo < o.end + gap - 1e-9
                    and o.sill < band.head + gap - 1e-9
                    and band.sill < o.head + gap - 1e-9
                ):
                    self.errors.append(
                        f"{o.ctx}: overlaps the opening around a corner ({band.ctx})"
                    )

    def check_setback(self, value: Any, ctx: str, wall: _Wall, o: _Opening) -> None:
        setback = _pos_number(value, f"{ctx}.setback", self.errors, allow_zero=True)
        most = wall.thickness - self.frame_depth(wall, o)[0]
        if setback is not None and setback > most + 1e-9:
            self.errors.append(
                f"{ctx}.setback: the frame can stand at most {self.size(most)} behind the front "
                f"of a wall {self.size(wall.thickness)} thick"
            )

    def read_outline(self, raw: dict[str, Any], ctx: str) -> list[Point2] | None:
        """A free hole shape, moved so that its lower left corner is at (0, 0)."""
        for key in ("width", "height"):
            if raw.get(key) is not None:
                self.errors.append(f"{ctx}.{key}: not together with 'outline', which has its own")
                return None
        value = raw["outline"]
        if not isinstance(value, list) or len(value) < 3:
            self.errors.append(f"{ctx}.outline: expected a list of at least 3 [x, z] points")
            return None
        points: list[Point2] = []
        for i, p in enumerate(value):
            pt = _parse_point2(p, f"{ctx}.outline[{i}]", 1.0, self.errors)
            if pt is None:
                return None
            points.append(pt)
        n = len(points)
        if any(math.dist(points[i], points[i - 1]) < 0.1 * self.mm for i in range(n)):
            self.errors.append(f"{ctx}.outline: two points in a row are the same")
            return None
        shape = Polygon(points)
        if not shape.is_valid or shape.area < 100 * self.mm**2:
            why = explain_validity(shape) if not shape.is_valid else "it has no area"
            self.errors.append(f"{ctx}.outline: not a simple shape ({why})")
            return None
        x0, z0 = min(p[0] for p in points), min(p[1] for p in points)
        return [(x - x0, z - z0) for x, z in points]

    def locate(self, wall: _Wall, point: Point2, segment: int | None) -> tuple[int, float] | str:
        """The segment a plan point lies in and its distance along it, or what is wrong."""
        low, high = sorted((wall.front_offset, wall.back_offset))
        best: tuple[float, int, float] | None = None
        for number, (seg, cut, _) in enumerate(wall.given, 1):
            if segment is not None and number != segment:
                continue
            d, origin = wall.direction(seg), wall.path[seg]
            along = wall.along(seg, point)
            right = (point[0] - origin[0]) * d[1] - (point[1] - origin[1]) * d[0]
            length = math.dist(origin, wall.path[(seg + 1) % len(wall.path)])
            off = math.hypot(max(low - right, right - high, 0.0), max(-along, along - length, 0.0))
            if best is None or off < best[0]:
                best = (off, number, along + cut)
        assert best is not None
        if best[0] > self.mm:
            return (
                f"the point is {self.size(best[0])} away from "
                f"{'segment ' + str(segment) if segment is not None else 'the wall'}; "
                "give a point on the wall, at the middle of the opening"
            )
        return best[1], best[2]

    # -- floors and roofs: reading ------------------------------------------

    def named(self, raw: dict[str, Any], ctx: str, index: int, what: str) -> tuple[str, str]:
        name = raw.get("name", f"{what} {index + 1}")
        if not isinstance(name, str) or not name.strip():
            self.errors.append(f"{ctx}.name: expected a non-empty string")
            name = f"{what} {index + 1}"
        if "attributes" in raw and not isinstance(raw["attributes"], dict):
            self.errors.append(f"{ctx}.attributes: expected an object")
        return name, f'{ctx} "{name}"'

    def pick(self, items: list[Any], name: Any, ctx: str, what: str) -> Any:
        """The one part of that name."""
        found = [i for i in items if i.name == name]
        if len(found) == 1:
            return found[0]
        have = ", ".join(repr(i.name) for i in items) or "none"
        self.errors.append(
            f"{ctx}: there {'are several' if found else 'is no'} {what} named {name!r} in this "
            f"list of parts (it has: {have})"
        )
        return None

    def read_ring(self, value: Any, ctx: str) -> list[Point2] | None:
        if not isinstance(value, list) or len(value) < 3:
            self.errors.append(f"{ctx}: expected a list of at least 3 [x, y] points")
            return None
        points = [_parse_point2(p, f"{ctx}[{i}]", 1.0, self.errors) for i, p in enumerate(value)]
        ring = [p for p in points if p is not None]
        if len(ring) != len(value):
            return None
        shape = Polygon(ring)
        if not shape.is_valid or shape.area < 100 * self.mm**2:
            why = explain_validity(shape) if not shape.is_valid else "it has no area"
            self.errors.append(f"{ctx}: not a simple outline ({why})")
            return None
        return ring

    def read_outline_of(
        self, raw: dict[str, Any], ctx: str, walls: list[_Wall], edge: str
    ) -> tuple[list[Point2], _Wall | None] | None:
        """Points, or the name of a closed wall and which of its faces to follow."""
        value = raw.get("outline")
        if not isinstance(value, str):
            if raw.get("edge") is not None:
                self.errors.append(f"{ctx}.edge: only when 'outline' is the name of a wall")
            ring = self.read_ring(value, f"{ctx}.outline")
            if ring is None and value is None:
                self.errors[-1] += " or the name of a closed wall"
            return None if ring is None else (ring, None)
        options = ("inside", "outside") if edge == "inside" else ("outside", "inside")
        side = self.choice(raw, "edge", options, ctx)
        wall = self.pick(walls, value, f"{ctx}.outline", "wall")
        if wall is None:
            return None
        if not wall.closed:
            self.errors.append(f'{ctx}.outline: "{value}" is not a closed wall; give points')
            return None
        loops = sorted((wall.front, wall.back), key=lambda p: Polygon(p).area)
        return loops[0 if side == "inside" else 1], wall

    def read_holes(
        self, raw: dict[str, Any], ctx: str, area: Any, names: bool = False
    ) -> list[list[Point2]]:
        """The outlines among ``holes``; with ``names``, leaves out the names of stairs."""
        value = raw.get("holes", [])
        if not isinstance(value, list):
            self.errors.append(f"{ctx}.holes: expected a list of outlines")
            return []
        holes: list[list[Point2]] = []
        for i, item in enumerate(value):
            if names and isinstance(item, str):
                continue
            ring = self.read_ring(item, f"{ctx}.holes[{i}]")
            if ring is None:
                continue
            shape = Polygon(ring)
            if not area.buffer(-self.mm).covers(shape):
                self.errors.append(f"{ctx}.holes[{i}]: reaches the edge or lies outside")
            elif any(shape.distance(Polygon(h)) < self.mm for h in holes):
                self.errors.append(f"{ctx}.holes[{i}]: touches another hole")
            else:
                holes.append(ring)
        return holes

    def default(self, raw: dict[str, Any], key: str, value: float, kind: str, text: str) -> Any:
        if raw.get(key) is not None:
            return raw[key]
        use = (kind, f"{key} {text}")
        self.defaults_used[use] = self.defaults_used.get(use, 0) + 1
        return value

    def read_floor(
        self, raw: dict[str, Any], ctx: str, index: int, walls: list[_Wall]
    ) -> _Floor | None:
        before = len(self.errors)
        self.check_keys(raw, FLOOR_KEYS, "floor", ctx)
        name, ctx = self.named(raw, ctx, index, "Floor")
        usual = DEFAULT_THICKNESS_MM["floor"] * self.mm
        thickness = _pos_number(
            self.default(raw, "thickness", usual, "floor", self.size(usual)),
            f"{ctx}.thickness",
            self.errors,
        )
        got = self.read_outline_of(raw, ctx, walls, "inside")
        top = raw.get("top")
        if top is None:
            top = got[1].base if got is not None and got[1] is not None else 0.0
        level = _finite_number(top, f"{ctx}.top", self.errors)
        if got is None or thickness is None or level is None:
            return None
        stairs: list[tuple[str, str]] = []
        if isinstance(raw.get("holes"), list):
            stairs = [
                (f"{ctx}.holes[{i}]", h) for i, h in enumerate(raw["holes"]) if isinstance(h, str)
            ]
        holes = self.read_holes(raw, ctx, Polygon(got[0]), names=True)
        if len(self.errors) > before:
            return None
        return _Floor(ctx, raw, name, got[0], holes, level, thickness, stairs)

    def read_direction(self, raw: dict[str, Any], ctx: str) -> Point2 | None:
        if raw.get("direction") is None:
            return None
        d = _parse_point2(raw["direction"], f"{ctx}.direction", 1.0, self.errors)
        if d is None:
            return None
        length = math.hypot(*d)
        if length < 1e-9:
            self.errors.append(f"{ctx}.direction: must not be [0, 0]")
            return None
        return (d[0] / length, d[1] / length)

    def read_roof(
        self, raw: dict[str, Any], ctx: str, index: int, walls: list[_Wall]
    ) -> _Roof | None:
        before = len(self.errors)
        form = raw.get("form")
        name, ctx = self.named(raw, ctx, index, "Roof")
        if form not in ROOF_FORMS:
            self.errors.append(
                f"{ctx}.form: expected one of {', '.join(map(repr, ROOF_FORMS))}, got {form!r}"
            )
            return None
        self.check_keys(raw, ROOF_KEYS[form], f"{form} roof", ctx)
        usual = DEFAULT_THICKNESS_MM["roof"] * self.mm
        thickness = _pos_number(
            self.default(raw, "thickness", usual, "roof", self.size(usual)),
            f"{ctx}.thickness",
            self.errors,
        )
        grid = 1e-4 * self.mm
        pitch: float | None = None
        slope = 0.0
        surface: Surface | None = None
        outline: list[Point2] = []
        if form == "free":
            surface = self.read_facets(raw, ctx, grid)
        else:
            got = self.read_outline_of(raw, ctx, walls, "outside")
            base = raw.get("base")
            if base is None and got is not None and got[1] is not None:
                wall = got[1]
                if wall.raw.get("up_to") is not None:
                    self.errors.append(
                        f'{ctx}.base: needed, because "{wall.name}" runs up to a roof and has no '
                        "height of its own"
                    )
                    return None
                base = wall.base + wall.height
            level = _finite_number(base, f"{ctx}.base", self.errors)
            if level is None and base is None:
                self.errors[-1] += " (height of the underside at the outline)"
            overhang = _pos_number(
                raw.get("overhang", 0.0), f"{ctx}.overhang", self.errors, allow_zero=True
            )
            if form != "flat":
                given = self.default(
                    raw, "pitch_deg", DEFAULT_PITCH_DEG, "roof", f"{DEFAULT_PITCH_DEG:g}"
                )
                pitch = _pos_number(given, f"{ctx}.pitch_deg", self.errors)
                if pitch is not None and not 0.1 <= pitch <= 80:
                    self.errors.append(f"{ctx}.pitch_deg: expected 0.1 to 80, got {pitch:g}")
                elif pitch is not None:
                    slope = math.tan(math.radians(pitch))
            direction = self.read_direction(raw, ctx)
            through = None
            if raw.get("through") is not None:
                through = _parse_point2(raw["through"], f"{ctx}.through", 1.0, self.errors)
            if got is None or level is None or overhang is None or len(self.errors) > before:
                return None
            outline = got[0]
            try:
                surface = make_surface(
                    form, outline, slope, level, overhang, direction, through, grid
                )
                surface.mesh()
            except SurfaceError as exc:
                self.errors.append(
                    f'{ctx}: {exc}. Or give the roof surfaces yourself with "form": "free", or '
                    "combine several roofs"
                )
                return None
        if surface is None or thickness is None or len(self.errors) > before:
            return None
        holes = self.read_holes(raw, ctx, surface.area)
        if len(self.errors) > before:
            return None
        if holes:
            surface = surface.without([Polygon(h) for h in holes])
            try:
                surface.mesh()
            except SurfaceError as exc:
                self.errors.append(f"{ctx}.holes: {exc}")
                return None
        rise = thickness * math.hypot(1.0, slope)
        return _Roof(ctx, raw, name, form, surface, rise, thickness, pitch, outline)

    def read_facets(self, raw: dict[str, Any], ctx: str, grid: float) -> Surface | None:
        """Any faceted roof: its underside as flat 3D polygons that share their edges."""
        value = raw.get("facets")
        if not isinstance(value, list) or not value:
            self.errors.append(
                f"{ctx}.facets: expected a list of flat polygons [[x, y, z], ...], the underside"
            )
            return None
        before = len(self.errors)
        facets: list[Facet] = []
        for i, item in enumerate(value):
            where = f"{ctx}.facets[{i}]"
            if not isinstance(item, list) or len(item) < 3:
                self.errors.append(f"{where}: expected at least 3 [x, y, z] points")
                continue
            points = [
                _parse_point3(p, f"{where}[{k}]", 1.0, self.errors) for k, p in enumerate(item)
            ]
            ring = [p for p in points if p is not None]
            if len(ring) != len(item):
                continue
            area = Polygon([p[:2] for p in ring])
            if not area.is_valid or area.area < 100 * self.mm**2:
                self.errors.append(
                    f"{where}: seen from above it is not a simple shape with an area"
                )
                continue
            nx, ny, nz = _newell_normal(ring)
            middle = [sum(p[k] for p in ring) / len(ring) for k in range(3)]
            a, b = -nx / nz, -ny / nz
            plane = (a, b, middle[2] - a * middle[0] - b * middle[1])
            off = max(abs(height_at(plane, p) - p[2]) for p in ring)
            if off > 0.05 * self.mm:
                self.errors.append(
                    f"{where}: not flat, a corner is {self.size(off)} off; split it into triangles"
                )
                continue
            if any(_common_area(area, f.area) > 100 * self.mm**2 for f in facets):
                self.errors.append(f"{where}: lies over another facet")
                continue
            facets.append(Facet(area, plane))
        if len(self.errors) > before:
            return None
        surface = Surface(facets, grid)
        if surface.area.geom_type != "Polygon":
            self.errors.append(f"{ctx}.facets: the facets are not one connected roof")
            return None
        try:
            surface.mesh()
        except SurfaceError as exc:
            self.errors.append(f"{ctx}.facets: {exc}")
            return None
        return surface

    def roof_over(self, wall: _Wall, roof: _Roof, corners: Iterable[Point2] = ()) -> Mesh | None:
        """The part of the roof above a wall."""
        try:
            return roof.surface.mesh(wall.footprint(), corners)
        except SurfaceError as exc:
            self.errors.append(f'{wall.ctx}.up_to: does not fit under "{roof.name}": {exc}')
            return None

    def raise_walls(self, walls: list[_Wall], roofs: list[_Roof]) -> None:
        """Heights of the walls that run up to a roof."""
        for wall in walls:
            up_to = wall.raw.get("up_to")
            if up_to is None:
                continue
            roof = self.pick(roofs, up_to, f"{wall.ctx}.up_to", "roof")
            if roof is None:
                continue
            area = wall.footprint()
            outside = area.difference(roof.surface.area.buffer(self.mm))
            if outside.area > 100 * self.mm**2:
                x, y = outside.representative_point().coords[0]
                self.errors.append(
                    f'{wall.ctx}.up_to: "{roof.name}" does not cover the whole wall, for example '
                    f"not at ({self.number_of(x)}, {self.number_of(y)})"
                )
                continue
            mesh = self.roof_over(wall, roof)
            if mesh is None:
                continue
            heights = [z - wall.base for z in mesh.heights]
            wall.height, wall.low_height, wall.roof = max(heights), min(heights), roof
            foot = -wall.cover
            speck = 0.01 * self.mm
            if wall.low_height < foot - speck or wall.height < foot + self.mm:
                self.errors.append(
                    f'{wall.ctx}.up_to: "{roof.name}" comes down below the foot of the wall, by up '
                    f"to {self.size(max(foot - wall.low_height, 0.0))}"
                )
                continue
            # The wall may taper to nothing at an eave, but not across its middle
            low = {c for c in mesh.nodes if mesh.height(c) - wall.base < foot + speck}
            sides = {frozenset(e) for e in mesh.boundary()}
            inner = {
                frozenset(e)
                for f in mesh.faces
                for ring in (f.outer, *f.holes)
                for e in zip(ring, [*ring[1:], ring[0]], strict=True)
            } - sides
            if any(e <= low for e in inner):
                self.errors.append(
                    f'{wall.ctx}.up_to: "{roof.name}" touches the foot of the wall part of the '
                    "way; split the wall there"
                )

    # -- walls: meeting each other ------------------------------------------

    def trim_ends(self, walls: list[_Wall]) -> None:
        """Stop an open wall's end at the face of the wall it runs into."""

        def covers(other: _Wall, wall: _Wall) -> bool:
            tol = self.mm
            same_roof = wall.roof is not None and wall.roof is other.roof
            return other.base - other.cover <= wall.base - wall.cover + tol and (
                same_roof or other.base + other.low_height >= wall.base + wall.height - tol
            )

        def ends_inside(wall: _Wall, area: Polygon) -> list[int]:
            grown = area.buffer(self.mm * 0.01)
            return [
                end
                for end in (0, -1)
                if not wall.closed
                and all(grown.covers(Point(side[end])) for side in (wall.front, wall.back))
                and area.intersection(LineString([wall.front[end], wall.back[end]])).length
                > self.mm
            ]

        def stack(i: int, end: int) -> list[_Wall]:
            """Walls standing on each other that together hide the end of a higher wall."""
            wall = walls[i]
            tol = self.mm
            around = [
                w
                for k, w in enumerate(walls)
                if k != i
                and end in ends_inside(wall, w.footprint())
                and not ends_inside(w, wall.footprint())
            ]
            level, used = wall.base - wall.cover, []
            while level < wall.base + wall.height - tol:
                for w in around:
                    same_roof = wall.roof is not None and wall.roof is w.roof
                    reach = math.inf if same_roof else w.base + w.low_height
                    if w.base - w.cover <= level + tol and reach > level + tol:
                        used.append(w)
                        level = reach
                        break
                else:
                    return []
            return used

        for i, wall in enumerate(walls):
            if wall.closed:
                continue
            done = set()
            for j, other in enumerate(walls):
                if i == j or not covers(other, wall):
                    continue
                area = other.footprint()
                for end in ends_inside(wall, area):
                    # Two ends meeting: the wall that comes later in the plan gives way
                    if j > i and covers(wall, other) and ends_inside(other, wall.footprint()):
                        continue
                    self.shorten(wall, end, area, other.name)
                    done.add(end)
            for end in {0, -1} - done:
                used = stack(i, end)
                if used:
                    area = used[0].footprint()
                    for w in used[1:]:
                        area = area.intersection(w.footprint())
                    self.shorten(wall, end, area, '" and "'.join(w.name for w in used))

    def shorten(self, wall: _Wall, end: int, area: Polygon, other: str) -> None:
        """Move an end (0 or -1) that lies in ``area`` back to where the wall enters it."""
        seg, inner = (0, 1) if end == 0 else (wall.segments - 1, -2)
        core = area.buffer(-self.mm * 0.01)
        hits: list[Point2] = []
        for side in (wall.front, wall.back):
            cut = LineString([side[inner], side[end]]).intersection(area)
            # A side that only runs along the other wall's face does not enter it
            pieces = [g for g in getattr(cut, "geoms", [cut]) if core.intersects(g)]
            if pieces:
                # The stretch that lies inside the other wall begins at its face
                piece = min(pieces, key=Point(side[end]).distance)
                hits.append(max(piece.coords, key=lambda p, t=side[end]: math.dist(p, t)))
        if len(hits) != 2 or core.intersects(LineString(hits)):
            return
        moved = max(math.dist(hits[0], wall.front[end]), math.dist(hits[1], wall.back[end]))
        if moved < self.mm * 0.01:
            return
        wall.front[end], wall.back[end] = hits
        where = "start" if end == 0 else "end"
        self.out.notes.append(
            f'{wall.ctx}: its {where} is shortened by {self.size(moved)} to meet "{other}"'
        )
        lo, hi = wall.clear_range(seg)
        if hi - lo < self.mm:
            self.errors.append(f'{wall.ctx}: lies completely inside "{other}"')

    def check_openings(self, wall: _Wall) -> None:
        gap = _MIN_GAP_MM * self.mm
        for o in wall.openings:
            lo, hi = wall.clear_range(o.segment)
            if o.at < lo + gap - 1e-9 or o.end > hi - gap + 1e-9:
                free = hi - lo - 2 * gap
                cut = next((c for mine, c, _ in wall.given if mine == o.segment), 0.0)
                where = (
                    f"'at' can be {self.size(lo + cut + gap)} to "
                    f"{self.size(hi + cut - gap - o.width)}"
                    if free >= o.width
                    else f"the widest that fits is {self.size(max(free, 0.0))}"
                )
                self.errors.append(
                    f"{o.ctx}: {self.size(o.width)} wide at {self.size(o.at + cut)} does not fit in "
                    f"segment {wall.given_number(o.segment)}, which is {self.size(hi - lo)} long between its "
                    f"corners; {where}"
                )
            if wall.top is None:
                if o.head > wall.height - gap + 1e-9:
                    self.errors.append(
                        f"{o.ctx}: its top is at {self.size(o.head)} (sill + height), but the wall "
                        f"is {self.size(wall.height)} high; end the wall at a full-height opening"
                    )
            else:
                room = self.room_above(wall, o)
                if room < gap - 1e-9:
                    self.errors.append(
                        f'{o.ctx}: reaches {self.size(gap - room)} too high for the roof "'
                        f'{wall.roof.name if wall.roof else ""}" above it'
                    )
            low = o.sill + wall.cover
            if 0 < low < gap - 1e-9:
                self.errors.append(f"{o.ctx}.sill: use 0 or at least {self.size(gap)}")
        for i, a in enumerate(wall.openings):
            for b in wall.openings[i + 1 :]:
                if (
                    a.segment == b.segment
                    and a.at < b.end + gap - 1e-9
                    and b.at < a.end + gap - 1e-9
                    and a.sill < b.head + gap - 1e-9
                    and b.sill < a.head + gap - 1e-9
                ):
                    self.errors.append(
                        f'{b.ctx}: overlaps "{a.name}" ({a.ctx.rsplit(".", 1)[-1]}) or leaves '
                        f"less than {self.size(gap)} of wall between them"
                    )

    def room_above(self, wall: _Wall, o: _Opening) -> float:
        """Least height of wall left between a hole and the roof."""
        assert wall.roof is not None
        surface = wall.roof.surface
        ring = wall.hole(o)
        least = math.inf
        for offset in (wall.front_offset, wall.back_offset):
            for (u0, z0), (u1, z1) in zip(ring, [*ring[1:], ring[0]], strict=True):
                p, q = (wall.at(o.segment, u, offset) for u in (u0, u1))
                for f in surface.facets:
                    for x, y in self.stretch(p, q, f.area):
                        t = math.dist(p, (x, y)) / max(math.dist(p, q), 1e-12)
                        roof = height_at(f.plane, (x, y)) - wall.base
                        least = min(least, roof - (z0 + (z1 - z0) * t if t <= 1 else max(z0, z1)))
        return least

    def stretch(self, p: Point2, q: Point2, area: Polygon) -> list[Point2]:
        """End points of the part of a line that lies in an area."""
        near = area.buffer(0.01 * self.mm)
        line = LineString([p, q]) if math.dist(p, q) > 1e-9 else Point(p)
        part = line.intersection(near)
        pieces = [g for g in getattr(part, "geoms", [part]) if not g.is_empty]
        return [c for g in pieces for c in (g.coords[0], g.coords[-1])]

    def warn_floors_and_roofs(
        self, walls: list[_Wall], floors: list[_Floor], roofs: list[_Roof]
    ) -> None:
        speck = 100 * self.mm**2
        for wall in walls:
            area = wall.footprint()
            low, high = wall.base - wall.cover, wall.base + wall.height
            for floor in floors:
                level = min(high, floor.top) - max(low, floor.top - floor.thickness)
                slab = Polygon(floor.outline, floor.holes)
                if level > self.mm and _common_area(area, slab) > speck:
                    self.out.warnings.append(
                        f'{floor.ctx} runs into "{wall.name}": end it at the wall\'s inside face, '
                        'for example with "outline": the name of the outside wall.'
                    )
            for roof in roofs:
                if wall.roof is roof:
                    continue
                facets = roof.surface.over(area)
                under = [height_at(f.plane, c) for f in facets for c in f.area.exterior.coords]
                if under and high > min(under) + self.mm and low < max(under):
                    self.out.warnings.append(
                        f'{wall.ctx} goes through "{roof.name}"; "up_to": "{roof.name}" ends it at '
                        "the underside."
                    )

    def warn_overlaps(self, walls: list[_Wall]) -> None:
        for i, a in enumerate(walls):
            for b in walls[i + 1 :]:
                low = max(a.base - a.cover, b.base - b.cover)
                high = min(a.base + a.height, b.base + b.height)
                if high - low > self.mm and (
                    a.footprint().intersection(b.footprint()).area > 100 * self.mm**2
                ):
                    self.out.warnings.append(
                        f'{b.ctx} overlaps "{a.name}": both fill the same space there. '
                        "Draw walls that meet at a corner as one wall with a longer path, and end "
                        "a wall that is higher than the other at its face."
                    )

    def opening_area(self, wall: _Wall, o: _Opening, beyond: float) -> Polygon:
        """Plan rectangle of an opening, reaching ``beyond`` both faces of the wall."""
        low, high = sorted((wall.front_offset, wall.back_offset))
        ends = ((o.at, low), (o.end, low), (o.end, high), (o.at, high))
        return Polygon(
            [wall.at(o.segment, d, r - beyond if r == low else r + beyond) for d, r in ends]
        )

    def check_clashes(self, walls: list[_Wall]) -> None:
        """Doors that stand in each other or in a wall, and walls that end at an opening."""
        mm = self.mm
        speck = 100 * mm**2

        def levels(wall: _Wall, o: _Opening) -> tuple[float, float]:
            return wall.base + o.sill, wall.base + o.head

        def share_height(a: tuple[float, float], b: tuple[float, float]) -> bool:
            return min(a[1], b[1]) - max(a[0], b[0]) > mm

        solids = []
        for w in walls:
            span = (w.base - w.cover, w.base + w.height)
            solids.append((w, span, w.footprint()))
        doors: list[tuple[_Wall, _Opening, list[Polygon], list[Polygon]]] = []
        for wall, _span, _area in solids:
            for o in wall.openings:
                place = self.placement(wall, o)
                if o.leaves:
                    drawn, swept = (
                        [Polygon([place(p) for p in leaf[k].exterior.coords]) for leaf in o.leaves]
                        for k in (0, 1)
                    )
                    doors.append((wall, o, drawn, swept))
                reach = self.opening_area(wall, o, 5 * mm)
                for other, span, area in solids:
                    if (
                        other is not wall
                        and share_height(span, levels(wall, o))
                        and reach.intersection(area).area > 5 * mm * mm
                    ):
                        self.out.warnings.append(
                            f'{o.ctx} "{o.name}": "{other.name}" runs into it.'
                        )

        for i, (wall, o, drawn, swept) in enumerate(doors):
            for other, span, area in solids:
                if not share_height(span, levels(wall, o)):
                    continue
                for hole in other.openings:
                    if share_height(levels(other, hole), levels(wall, o)):
                        area = area.difference(self.opening_area(other, hole, mm))
                if any(leaf.intersection(area).area > speck for leaf in drawn):
                    self.out.warnings.append(
                        f'{o.ctx} "{o.name}": its open leaf stands in "{other.name}"; '
                        "change open_deg, hinge or swing."
                    )
            for wall2, o2, drawn2, swept2 in doors[i + 1 :]:
                if not share_height(levels(wall, o), levels(wall2, o2)):
                    continue
                if any(a.intersection(b).area > speck for a in drawn for b in drawn2):
                    self.out.warnings.append(f'{o2.ctx} "{o2.name}": its leaf hits "{o.name}".')
                elif any(a.intersection(b).area > speck for a in swept for b in swept2):
                    self.out.notes.append(
                        f'{o2.ctx} "{o2.name}" and "{o.name}" can hit each other when both open'
                    )

    # -- walls: geometry ----------------------------------------------------

    def wall_faces(
        self, wall: _Wall, material: str | None, inside: str | None
    ) -> list[dict[str, Any]]:
        """One closed solid, relative to the first path point at the wall's base."""
        ox, oy = wall.path[0]
        z0, z1 = -wall.cover, wall.height
        flip = wall.front_sign < 0
        top = wall.top

        def under_roof(p: Point2) -> list[float]:
            assert top is not None
            z = top.height(p) - wall.base
            return p3(p, z0 if abs(z - z0) < 0.01 * self.mm else z)

        def runs(p: Point2, q: Point2) -> list[list[list[float]]]:
            """The wall's top edge from p to q, in parts that leave out where it has no height."""
            if top is None:
                return [[p3(p, z1), p3(q, z1)]]
            line = [under_roof(c) for c in (p, *top.between(p, q), q)]
            parts: list[list[list[float]]] = []
            for a, b in itertools.pairwise(line):
                if a[2] == b[2] == z0:
                    continue
                if parts and parts[-1][-1] is a and a[2] != z0:
                    parts[-1].append(b)
                else:
                    parts.append([a, b])
            return parts

        def with_low_corners(loop: list[Point2]) -> list[Point2]:
            """The foot of the wall, with a corner wherever the roof comes down to it."""
            if top is None:
                return loop
            out: list[Point2] = []
            for p, q in zip(loop, [*loop[1:], loop[0]], strict=True):
                out += [p, *(c for c in top.between(p, q) if under_roof(c)[2] == z0)]
            return out

        faces: list[dict[str, Any]] = []

        def p3(p: Point2, z: float) -> list[float]:
            return [p[0] - ox, p[1] - oy, z]

        curved: list[dict[str, Any]] = []

        def add(
            loop: list[list[float]],
            mat: str | None,
            holes: list[list[list[float]]] | None = None,
            curve: bool = False,
        ) -> None:
            # A side that tapers to nothing at an eave loses its height there
            loop = [p for i, p in enumerate(loop) if p != loop[i - 1]]
            if len(loop) < 3:
                return
            # Loops are written for a front on the right of the path; the other case is mirrored
            face: dict[str, Any] = {"points": loop[::-1] if flip else loop}
            if holes:
                # The sharp inner side of a rounded corner has the same point several times
                rings = [[p for i, p in enumerate(h) if p != h[i - 1]] for h in holes]
                face["holes"] = [h[::-1] if flip else h for h in rings]
            if mat is not None:
                face["material"] = mat
            if curve:
                # Written after the flat faces, so that only the seams of the curve go soft
                curved.append({**face, "soft_edges": True, "smooth_edges": True})
            else:
                faces.append(face)

        n = len(wall.path)
        # Doors cut out of the bottom: segment, and both jambs from the front to the back
        gaps: list[tuple[int, list[Point2], list[Point2]]] = []
        for seg in range(wall.segments):
            nxt = (seg + 1) % n
            arc = wall.given_number(seg) is None
            openings = sorted((o for o in wall.openings if o.segment == seg), key=lambda o: o.at)
            for loop, offset, is_front in (
                (wall.front, wall.front_offset, True),
                (wall.back, wall.back_offset, False),
            ):
                bands = [b for b in wall.bands if seg in b.segments(wall.segments)]
                if bands:
                    # What is left of this side once the openings are cut out, piece by piece
                    u0, u1 = (wall.along(seg, loop[k]) for k in (seg, nxt))
                    if u1 - u0 < 1e-9:
                        continue
                    side = box(u0, z0, u1, z1)
                    for b in bands:
                        a, e = b.reach(seg)
                        side = side.difference(
                            box(max(a, u0 - 1.0), b.sill, min(e, u1 + 1.0), b.head)
                        )
                    for o in openings:
                        side = side.difference(Polygon(wall.hole(o)))
                    for piece in getattr(side, "geoms", [side]):
                        rings = [
                            [
                                p3(
                                    loop[seg]
                                    if u == u0
                                    else loop[nxt]
                                    if u == u1
                                    else wall.at(seg, u, offset),
                                    z,
                                )
                                for u, z in list(ring.coords)[:-1]
                            ]
                            for ring in (piece.exterior, *piece.interiors)
                        ]
                        # Counter-clockwise as (along, up) is outward for the front, and holes run against it
                        rings = [
                            pts if ring.is_ccw == (k == 0) else pts[::-1]
                            for k, (pts, ring) in enumerate(
                                zip(rings, (piece.exterior, *piece.interiors), strict=True)
                            )
                        ]
                        if is_front:
                            add(rings[0], material, rings[1:], arc)
                        else:
                            add(rings[0][::-1], inside, [h[::-1] for h in rings[1:]], arc)
                    continue
                for run in runs(loop[seg], loop[nxt]):
                    outline = [[*run[0][:2], z0]]
                    holes = []
                    for o in openings:
                        ring = [p3(wall.at(seg, u, offset), z) for u, z in wall.hole(o)]
                        if math.dist(run[0][:2], ring[0][:2]) > math.dist(
                            run[0][:2], run[-1][:2]
                        ) or math.dist(run[-1][:2], ring[0][:2]) > math.dist(
                            run[0][:2], run[-1][:2]
                        ):
                            continue  # in another part of this side
                        if o.sill <= z0 + 1e-9:
                            outline += ring
                        else:
                            holes.append(ring)
                    outline += [[*run[-1][:2], z0], *reversed(run)]
                    if is_front:
                        add(outline, material, holes, arc)
                    else:
                        add(outline[::-1], inside, [h[::-1] for h in holes], arc)
            for o in openings:
                notch = o.sill <= z0 + 1e-9
                hole = wall.hole(o)
                offsets, mats = [wall.front_offset, wall.back_offset], [material]
                built_in = o.raw.get("component") is None
                if inside != material and o.kind == "window" and built_in:
                    # The reveal changes colour behind the frame
                    offsets.insert(1, (wall.front_offset + wall.back_offset) / 2)
                    mats.append(inside)
                elif o.kind == "door" and o.raw.get("swing") == "out" and built_in:
                    mats = [inside]  # the frame is flush with the front
                for (off_f, off_b), mat in zip(itertools.pairwise(offsets), mats, strict=True):
                    for i, (p, q) in enumerate(zip(hole, [*hole[1:], hole[0]], strict=True)):
                        if notch and i == len(hole) - 1:
                            continue  # its bottom edge is the opening itself
                        (fp, bp), (fq, bq) = (
                            [p3(wall.at(seg, u, off), z) for off in (off_f, off_b)]
                            for u, z in (p, q)
                        )
                        add([fp, bp, bq, fq], mat)
                if notch:
                    jamb_a, jamb_b = (
                        [wall.at(seg, u, offset) for offset in offsets]
                        for u in (hole[0][0], hole[-1][0])
                    )
                    gaps.append((seg, jamb_a, jamb_b))

        for b in wall.bands:
            for seg in b.segments(wall.segments):
                nxt = (seg + 1) % n
                a, e = b.reach(seg)
                fa, ba = (
                    loop[seg] if math.isinf(a) else wall.at(seg, a, off)
                    for loop, off in (
                        (wall.front, wall.front_offset),
                        (wall.back, wall.back_offset),
                    )
                )
                fe, be = (
                    loop[nxt] if math.isinf(e) else wall.at(seg, e, off)
                    for loop, off in (
                        (wall.front, wall.front_offset),
                        (wall.back, wall.back_offset),
                    )
                )
                lo, hi = b.sill, b.head
                add([p3(fa, lo), p3(fe, lo), p3(be, lo), p3(ba, lo)], material)
                add([p3(ba, hi), p3(be, hi), p3(fe, hi), p3(fa, hi)], material)
                if not math.isinf(a):
                    add([p3(fa, lo), p3(ba, lo), p3(ba, hi), p3(fa, hi)], material)
                if not math.isinf(e):
                    add([p3(fe, hi), p3(be, hi), p3(be, lo), p3(fe, lo)], material)

        front, back = wall.front, wall.back
        if top is not None:
            # Pieces of the roof's own facets, already the right way round
            for piece in top.faces:
                rings = [[under_roof(c) for c in r] for r in (piece.outer, *piece.holes)]
                face: dict[str, Any] = {"points": rings[0], "holes": rings[1:]}
                if material is not None:
                    face["material"] = material
                faces.append(face)
        elif wall.closed:
            add([p3(p, z1) for p in front], material, [[p3(p, z1) for p in reversed(back)]])
        else:
            add([p3(p, z1) for p in (*front, *reversed(back))], material)
        if not wall.closed:
            for f, b, start in ((front[0], back[0], True), (front[-1], back[-1], False)):
                for run in runs(f, b):
                    cap = [[*run[0][:2], z0], *run, [*run[-1][:2], z0]]
                    add(cap if start else cap[::-1], material)

        if wall.closed and not gaps:
            rings = [with_low_corners(r) for r in (front[::-1], back)]
            add([p3(p, z0) for p in rings[0]], material, [[p3(p, z0) for p in rings[1]]])
            return faces + curved
        # The bottom is one strip from each door to the next
        starts: list[tuple[int, list[Point2]] | None] = [(g[0], g[2]) for g in gaps]
        ends: list[tuple[int, list[Point2]] | None] = [(g[0], g[1]) for g in gaps]
        if wall.closed:
            ends = [*ends[1:], ends[0]]
        else:
            starts, ends = [None, *starts], [*ends, None]
        for i, (start, end) in enumerate(zip(starts, ends, strict=True)):
            corner = 0 if start is None else start[0] + 1
            last = n - 1 if end is None else end[0]
            if wall.closed and i == len(ends) - 1:
                last += n  # past the first path point, back to the first door
            corners = [k % n for k in range(corner, last + 1)]
            strip = [
                *(start[1] if start else []),
                *(back[k] for k in corners),
                *(reversed(end[1]) if end else []),
                *(front[k] for k in reversed(corners)),
            ]
            add([p3(p, z0) for p in with_low_corners(strip)], material)
        return faces + curved

    # -- doors and windows --------------------------------------------------

    def box(
        self, x: tuple[float, float], y: tuple[float, float], z: tuple[float, float]
    ) -> dict[str, Any]:
        return {"type": "box", "min": [x[0], y[0], z[0]], "max": [x[1], y[1], z[1]]}

    def panel(
        self,
        outline: list[list[float]],
        holes: list[list[Any]],
        y0: float,
        depth: float,
    ) -> dict[str, Any]:
        """An upright board: ``outline`` and ``holes`` as [x, z] points."""
        return {
            "type": "extrude",
            "points": [[x, y0, z] for x, z in outline],
            "holes": [[[x, y0, z] for x, z in hole] for hole in holes],
            "vector": [0.0, depth, 0.0],
        }

    def handle(self, material: str, ctx: str) -> str:
        """Lever handle: plate on the y = 0 plane, lever towards -y and -x."""
        s = self.mm

        def make() -> str:
            shapes = [
                self.box((-20 * s, 20 * s), (-8 * s, 0.0), (-100 * s, 100 * s)),
                self.box((-10 * s, 10 * s), (-60 * s, -8 * s), (-10 * s, 10 * s)),
            ]
            parts = [
                self.define(n, ctx, is_group=True, shapes=[{**shape, "material": material}])
                for n, shape in zip(("Handle plate", "Handle stem"), shapes, strict=True)
            ]
            lever = self.box((-130 * s, 10 * s), (-72 * s, -60 * s), (-10 * s, 10 * s))
            parts.append(
                self.define(
                    "Handle lever", ctx, is_group=True, shapes=[{**lever, "material": material}]
                )
            )
            return self.define("Lever handle", ctx, instances=[{"definition": p} for p in parts])

        return self.share(("handle", material), make)

    def frame_width(self, o: _Opening) -> float | None:
        """How wide the frame is seen from the front, on every side of the opening."""
        usual = _FRAME_WIDTH_MM * self.mm
        return _pos_number(o.raw.get("frame_width", usual), f"{o.ctx}.frame_width", self.errors)

    def window(self, o: _Opening, depth: float) -> str | None:
        ctx, raw, s = o.ctx, o.raw, self.mm
        w, h, fw = o.width, o.height, self.frame_width(o)
        if fw is None:
            return None
        frame = self.material(raw, "frame_material", None, ctx) or self.material(
            raw, "material", "Window Frame", ctx
        )
        glass = self.material(raw, "glass_material", "Glass", ctx)
        handle = self.choice(raw, "handle", (True, False), ctx)
        panes = raw.get("panes")
        light: list[Point2] = []
        if o.free_form:
            if panes not in (None, 1):
                self.errors.append(f"{ctx}.panes: a window with an 'outline' has one pane")
                return None
            panes = 1
            inner = Polygon(o.outline).buffer(-fw, join_style="mitre")
            if inner.geom_type != "Polygon" or inner.area < (_MIN_PANE_MM * s) ** 2 / 4:
                self.errors.append(
                    f"{ctx}.outline: too narrow for a {self.size(fw)} frame all around; "
                    "use kind 'opening', with your own 'component' if you like"
                )
                return None
            light = list(inner.exterior.coords)[:-1]
        if panes is None:
            panes = max(1, math.ceil(w / (_ONE_PANE_MAX_MM * s) - 1e-9))
        if isinstance(panes, bool) or not isinstance(panes, int) or not 1 <= panes <= 50:
            self.errors.append(f"{ctx}.panes: expected a whole number from 1 to 50, got {panes!r}")
            return None
        pane_w = (w - fw * (panes + 1)) / panes
        if not o.free_form and min(pane_w, h - 2 * fw) < _MIN_PANE_MM * s:
            self.errors.append(
                f"{ctx}: too small for {panes} pane(s) in a {self.size(fw)} frame; "
                f"each pane needs {self.size(_MIN_PANE_MM * s)}"
            )
            return None
        if frame is None or glass is None:
            return None

        def make() -> str:
            title = f"{self.number_of(w)}x{self.size(h)}".replace(" mm", "")
            starts = [fw + i * (pane_w + fw) for i in range(panes)]
            lights = [
                [(x, fw), (x + pane_w, fw), (x + pane_w, h - fw), (x, h - fw)] for x in starts
            ]
            ring = self.panel(o.outline, [light] if light else lights, 0.0, depth)
            items = [
                {
                    "definition": self.define(
                        "Window frame", ctx, is_group=True, shapes=[{**ring, "material": frame}]
                    )
                }
            ]
            g = min(_GLASS_THICKNESS_MM * s, depth / 2)
            pane = (
                self.panel(light, [], 0.0, g)
                if light
                else self.box((0.0, pane_w), (0.0, g), (0.0, h - 2 * fw))
            )
            pane_def = self.define("Window glass", ctx, shapes=[{**pane, "material": glass}])
            items += [
                {"definition": pane_def, "translation": [x, (depth - g) / 2, zb]}
                for x, zb in ([(0.0, 0.0)] if light else [(x, fw) for x in starts])
            ]
            if handle and not light:
                metal = self.material({}, "", "Handle", ctx)
                assert metal is not None
                items.append(
                    {
                        "definition": self.handle(metal, ctx),
                        "translation": [w - fw / 2, depth, h / 2],
                        "scale": [1, -1, 1],
                    }
                )
            return self.define(
                f"Window {title}",
                ctx,
                instances=items,
                attributes={
                    PART_ATTRIBUTE_DICT: {
                        "type": "window",
                        "width_mm": self.to_mm(w),
                        "height_mm": self.to_mm(h),
                        "panes": panes,
                    }
                },
            )

        return self.share(
            (
                "window",
                *(round(v / s, 3) for v in (w, h, depth, fw)),
                tuple((round(x / s, 3), round(z / s, 3)) for x, z in light),
                panes,
                frame,
                glass,
                handle,
            ),
            make,
        )

    def door(self, o: _Opening, depth: float) -> str | None:
        ctx, raw, s = o.ctx, o.raw, self.mm
        w, h, fw = o.width, o.height, self.frame_width(o)
        if fw is None:
            return None
        frame = self.material(raw, "frame_material", "Door Frame", ctx)
        style = self.choice(raw, "leaf", ("solid", "glass"), ctx)
        leaf_mat = self.material(raw, "material", "Door Leaf", ctx)
        glass = self.material(raw, "glass_material", "Glass", ctx) if style == "glass" else None
        if style == "solid" and raw.get("glass_material") is not None:
            self.errors.append(f'{ctx}.glass_material: only for a door with "leaf": "glass"')
        handle = self.choice(raw, "handle", (True, False), ctx)
        swing = self.choice(raw, "swing", ("in", "out"), ctx)
        leaves = self.choice(
            raw, "leaves", (1, 2) if w <= _ONE_LEAF_MAX_MM * s + 1e-9 else (2, 1), ctx
        )
        hinge = self.choice(raw, "hinge", ("left", "right"), ctx)
        if leaves == 2 and raw.get("hinge") is not None:
            self.errors.append(f"{ctx}.hinge: a door with 2 leaves has hinges on both sides")
        open_deg = _finite_number(raw.get("open_deg", 0.0), f"{ctx}.open_deg", self.errors)
        if open_deg is not None and not 0 <= open_deg <= 170:
            self.errors.append(f"{ctx}.open_deg: expected 0 (closed) to 170, got {open_deg:g}")
            return None
        gap, floor = _LEAF_GAP_MM * s, _LEAF_FLOOR_GAP_MM * s
        leaf_w = (w - 2 * fw - (leaves + 1) * gap) / leaves
        leaf_h = h - fw - gap - floor
        if leaf_w < _MIN_LEAF_MM * s or leaf_h < 2 * _MIN_LEAF_MM * s:
            self.errors.append(
                f"{ctx}: {self.size(w)} x {self.size(h)} is too small for a door with "
                f"{leaves} leaf/leaves; use kind 'opening' or 'window'"
            )
            return None
        if frame is None or leaf_mat is None or open_deg is None:
            return None
        if style == "glass" and glass is None:
            return None
        thick = min(_LEAF_THICKNESS_MM * s, depth)

        # The leaf is drawn for a left hinge opening towards +y; other cases are mirrored
        hung: list[tuple[str, float, float, int, int]] = []
        for side in ["left", "right"] if leaves == 2 else [hinge]:
            hx = fw + gap if side == "left" else w - fw - gap
            hy = depth if swing == "in" else 0.0
            mx, my = (1 if side == "left" else -1), (1 if swing == "in" else -1)
            hung.append((side, hx, hy, mx, my))

            def turned(
                x: float, y: float, deg: float, at: tuple[float, float, int, int] = (hx, hy, mx, my)
            ) -> Point2:
                c, sn = math.cos(math.radians(deg)), math.sin(math.radians(deg))
                return (at[0] + at[2] * (x * c - y * sn), at[1] + at[3] * (x * sn + y * c))

            corners = ((0, 0), (leaf_w, 0), (leaf_w, -thick), (0, -thick))
            widest = max(90.0, open_deg)
            arc = [turned(leaf_w, 0, widest * k / 12) for k in range(13)]
            o.leaves.append(
                (Polygon([turned(x, y, open_deg) for x, y in corners]), Polygon([(hx, hy), *arc]))
            )

        def make_leaf() -> str:
            """Hinge edge at x = 0, the face it opens towards at y = 0, thickness towards -y."""
            box = [[0, floor], [leaf_w, floor], [leaf_w, floor + leaf_h], [0, floor + leaf_h]]
            stile = min(_GLASS_DOOR_STILE_MM * s, leaf_w / 4)
            light = (stile, floor + stile, leaf_w - stile, floor + leaf_h - stile)
            x0, z0, x1, z1 = light
            cut = [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]
            board = self.panel(box, [cut] if glass else [], -thick, thick)
            items = [
                {
                    "definition": self.define(
                        "Door leaf panel",
                        ctx,
                        is_group=True,
                        shapes=[{**board, "material": leaf_mat}],
                    )
                }
            ]
            if glass:
                g = min(_GLASS_THICKNESS_MM * s, thick / 2)
                mid = -thick / 2
                pane = self.box(
                    (light[0], light[2]), (mid - g / 2, mid + g / 2), (light[1], light[3])
                )
                items.append(
                    {
                        "definition": self.define(
                            "Door glass", ctx, is_group=True, shapes=[{**pane, "material": glass}]
                        )
                    }
                )
            if handle:
                metal = self.material({}, "", "Handle", ctx)
                assert metal is not None
                lever = self.handle(metal, ctx)
                at = [leaf_w - 50 * s, floor + min(1045 * s, leaf_h / 2)]
                items += [
                    {"definition": lever, "translation": [at[0], -thick, at[1]]},
                    {"definition": lever, "translation": [at[0], 0.0, at[1]], "scale": [1, -1, 1]},
                ]
            return self.define("Door leaf", ctx, instances=items)

        dims = tuple(round(v / s, 3) for v in (w, h, depth, fw))
        look = (style, frame, leaf_mat, glass, handle, leaves)

        def make() -> str:
            u_frame = [[0, 0], [fw, 0], [fw, h - fw], [w - fw, h - fw], [w - fw, 0], [w, 0]]
            jambs = self.panel([*u_frame, [w, h], [0, h]], [], 0.0, depth)
            leaf = self.share(("leaf", *dims, *look), make_leaf)
            items: list[dict[str, Any]] = [
                {
                    "definition": self.define(
                        "Door frame", ctx, is_group=True, shapes=[{**jambs, "material": frame}]
                    )
                }
            ]
            c, sn = math.cos(math.radians(open_deg)), math.sin(math.radians(open_deg))
            for side, hx, hy, mx, my in hung:
                items.append(
                    {
                        "definition": leaf,
                        "name": f"Leaf {side}" if leaves == 2 else "Leaf",
                        "translation": [hx, hy, 0.0],
                        "matrix3x3": [mx * c, -mx * sn, 0, my * sn, my * c, 0, 0, 0, 1],
                    }
                )
            title = f"{self.number_of(w)}x{self.size(h)}".replace(" mm", "")
            info: dict[str, Any] = {
                "type": "door",
                "width_mm": self.to_mm(w),
                "height_mm": self.to_mm(h),
                "leaves": leaves,
                "leaf": style,
                "swing": swing,
            }
            if leaves == 1:
                info["hinge"] = hinge
            return self.define(
                f"Door {title}", ctx, instances=items, attributes={PART_ATTRIBUTE_DICT: info}
            )

        return self.share(("door", *dims, *look, hinge, swing, round(open_deg, 6)), make)

    # -- putting a wall together --------------------------------------------

    def frame_depth(self, wall: _Wall, o: _Opening) -> tuple[float, float]:
        """Depth of the frame and how far it stands behind the wall's front."""
        most = _WINDOW_FRAME_DEPTH_MM if o.kind == "window" else _DOOR_FRAME_DEPTH_MM
        depth = min(most * self.mm, wall.thickness)
        if o.raw.get("component") is not None:
            return depth, 0.0
        if wall.raw["type"] != "wall":  # a loose window or door is its own frame
            return wall.thickness, 0.0
        if isinstance(o.raw.get("setback"), (int, float)):
            return depth, float(o.raw["setback"])
        if o.kind == "window":
            return depth, (wall.thickness - depth) / 2
        # Flush with the side the leaf opens to, so that it can open fully
        return depth, 0.0 if o.raw.get("swing") == "out" else wall.thickness - depth

    def placement(self, wall: _Wall, o: _Opening) -> Callable[[Any], Point2]:
        """From the opening's own axes (x to the right seen from the front, y into the wall)."""
        d, sign = wall.direction(o.segment), wall.front_sign
        x0, y0 = wall.at(
            o.segment,
            o.at if sign > 0 else o.end,
            wall.front_offset - sign * self.frame_depth(wall, o)[1],
        )
        return lambda p: (
            x0 + sign * (p[0] * d[0] - p[1] * d[1]),
            y0 + sign * (p[0] * d[1] + p[1] * d[0]),
        )

    def place_opening(self, wall: _Wall, o: _Opening) -> dict[str, Any] | None:
        component = o.raw.get("component")
        if o.kind == "opening" and component is None:
            if o.raw.get("tag") is not None:
                self.errors.append(f"{o.ctx}.tag: a plain hole has nothing to tag")
            return None
        named = o.kind != "opening" or o.raw.get("tag") is not None
        tag = self.tag(o.raw, o.kind, o.ctx) if named else None
        depth, _ = self.frame_depth(wall, o)
        if component is not None:
            made: str | None = component
        else:
            made = self.window(o, depth) if o.kind == "window" else self.door(o, depth)
        if made is None:
            return None
        self.out.counts[o.kind] = self.out.counts.get(o.kind, 0) + 1
        d = wall.direction(o.segment)
        sign = wall.front_sign
        corner = self.placement(wall, o)((0.0, 0.0))
        ox, oy = wall.path[0]
        return {
            "definition": made,
            "name": o.name,
            "tag": tag,
            "translation": [corner[0] - ox, corner[1] - oy, o.sill],
            "matrix3x3": [sign * d[0], -sign * d[1], 0, sign * d[1], sign * d[0], 0, 0, 0, 1],
        }

    def build_wall(self, wall: _Wall) -> dict[str, Any]:
        raw, ctx = wall.raw, wall.ctx
        material = self.material(raw, "material", None, ctx)
        inside = self.material(raw, "inside_material", None, ctx) or material
        tag = self.tag(raw, "wall", ctx)
        fitted = [i for i in (self.place_opening(wall, o) for o in wall.openings) if i is not None]
        length = sum(
            math.dist(wall.path[i], wall.path[(i + 1) % len(wall.path)])
            for i in range(wall.segments)
        )
        attributes = {
            PART_ATTRIBUTE_DICT: {
                "type": "wall",
                "path_length_mm": self.to_mm(length),
                "thickness_mm": self.to_mm(wall.thickness),
                "height_mm": self.to_mm(wall.height),
                **({"lowest_height_mm": self.to_mm(wall.low_height)} if wall.roof else {}),
                "openings": len(wall.openings) + len(wall.bands),
            },
            **raw.get("attributes", {}),
        }
        place = {"name": wall.name, "translation": [*wall.path[0], wall.base]}
        body = {
            "is_group": True,
            "faces": self.wall_faces(wall, material, inside),
            "attributes": attributes,
        }
        self.out.counts["wall"] = self.out.counts.get("wall", 0) + 1
        if not fitted:
            return {"definition": self.define(wall.name, ctx, **body), "tag": tag, **place}
        solid = self.define(f"{wall.name} body", ctx, **body)
        group = self.define(
            wall.name,
            ctx,
            is_group=True,
            instances=[{"definition": solid, "name": f"{wall.name} body", "tag": tag}, *fitted],
        )
        return {"definition": group, **place}

    # -- putting floors and roofs together ----------------------------------

    def build_floor(self, floor: _Floor) -> dict[str, Any]:
        raw, ctx = floor.raw, floor.ctx
        x0, y0 = floor.outline[0]

        material = self.material(raw, "material", None, ctx)
        under = self.material(raw, "underside_material", None, ctx) or material
        rings = [floor.outline, *floor.holes]
        for i, points in enumerate(rings):
            if Polygon(points).exterior.is_ccw != (i == 0):  # holes run the other way
                rings[i] = points[::-1]

        def at(p: Point2, z: float) -> list[float]:
            return [p[0] - x0, p[1] - y0, z]

        faces: list[dict[str, Any]] = [
            {"points": loops[0], "holes": loops[1:], **({"material": look} if look else {})}
            for loops, look in (
                ([[at(p, 0.0) for p in r] for r in rings], material),
                ([[at(p, -floor.thickness) for p in reversed(r)] for r in rings], under),
            )
        ]
        for points in rings:
            for p, q in zip(points, points[1:] + points[:1], strict=True):
                side = [at(p, -floor.thickness), at(q, -floor.thickness), at(q, 0.0), at(p, 0.0)]
                faces.append({"points": side, **({"material": material} if material else {})})
        self.out.counts["floor"] = self.out.counts.get("floor", 0) + 1
        area = Polygon(floor.outline, floor.holes).area
        info = {
            "type": "floor",
            "thickness_mm": self.to_mm(floor.thickness),
            "area_m2": self.to_m2(area),
        }
        made = self.define(
            floor.name,
            ctx,
            is_group=True,
            faces=faces,
            attributes={PART_ATTRIBUTE_DICT: info, **raw.get("attributes", {})},
        )
        return {
            "definition": made,
            "name": floor.name,
            "tag": self.tag(raw, "floor", ctx),
            "translation": [x0, y0, floor.top],
        }

    def build_roof(self, roof: _Roof) -> dict[str, Any]:
        raw, ctx = roof.raw, roof.ctx
        material = self.material(raw, "material", None, ctx)
        under = self.material(raw, "underside_material", None, ctx) or material
        mesh = roof.surface.mesh()
        x0, y0 = mesh.faces[0].outer[0]
        z0 = min(mesh.heights)

        def at(p: Point2, up: float) -> list[float]:
            return [p[0] - x0, p[1] - y0, mesh.height(p) - z0 + up]

        faces: list[dict[str, Any]] = []

        def add(rings: list[list[list[float]]], mat: str | None) -> None:
            face: dict[str, Any] = {"points": rings[0], "holes": rings[1:]}
            if mat is not None:
                face["material"] = mat
            faces.append(face)

        for f in mesh.faces:
            rings = [f.outer, *f.holes]
            add([[at(p, roof.rise) for p in r] for r in rings], material)
            add([[at(p, 0.0) for p in reversed(r)] for r in rings], under)
        for p, q in mesh.boundary():
            add([[at(p, 0.0), at(q, 0.0), at(q, roof.rise), at(p, roof.rise)]], material)

        self.out.counts["roof"] = self.out.counts.get("roof", 0) + 1
        sloped = sum(f.area.area * math.hypot(1.0, *f.plane[:2]) for f in roof.surface.facets)
        info: dict[str, Any] = {
            "type": "roof",
            "form": roof.form,
            "thickness_mm": self.to_mm(roof.thickness),
            "area_m2": self.to_m2(sloped),
        }
        if roof.pitch is not None:
            info["pitch_deg"] = round(roof.pitch, 6)
        made = self.define(
            roof.name,
            ctx,
            is_group=True,
            faces=faces,
            attributes={PART_ATTRIBUTE_DICT: info, **raw.get("attributes", {})},
        )
        return {
            "definition": made,
            "name": roof.name,
            "tag": self.tag(raw, "roof", ctx),
            "translation": [x0, y0, z0],
        }

    def read_parapet(self, roof: _Roof) -> _Wall | None:
        """The upstand around a flat roof is a wall on top of its edge."""
        raw = roof.raw.get("parapet")
        if raw is None:
            return None
        ctx = f"{roof.ctx}.parapet"
        if not isinstance(raw, dict):
            self.errors.append(f"{ctx}: expected an object with 'height' and 'thickness'")
            return None
        self.check_keys(raw, PARAPET_KEYS, "parapet", ctx)
        ring = [list(p) for p in list(roof.surface.area.exterior.coords)[:-1]]
        wall: dict[str, Any] = {
            "type": "wall",
            "name": f"{roof.name} parapet",
            "path": ring,
            "closed": True,
            "line": "outside",
            "thickness": raw.get("thickness"),
            "height": raw.get("height"),
            "base": height_at(roof.surface.facets[0].plane, (0.0, 0.0)) + roof.rise,
            "tag": self.tag(roof.raw, "roof", roof.ctx),
        }
        for key, value in (("material", raw.get("material", roof.raw.get("material"))),):
            if value is not None:
                wall[key] = value
        return self.read_wall(wall, ctx, 0)

    # -- one list of parts --------------------------------------------------

    def expand(self, raw_parts: Any, ctx: str) -> list[dict[str, Any]]:
        if not isinstance(raw_parts, list):
            self.errors.append(f"{ctx}: expected a list")
            return []
        walls: list[_Wall] = []
        loose: list[_Wall] = []
        others: list[tuple[int, str, dict[str, Any]]] = []
        for i, raw in enumerate(raw_parts):
            part_ctx = f"{ctx}[{i}]"
            if not isinstance(raw, dict):
                self.errors.append(f"{part_ctx}: expected an object, got {type(raw).__name__}")
                continue
            if raw.get("type") not in PART_TYPES:
                self.errors.append(
                    f"{part_ctx}.type: expected one of "
                    f"{', '.join(repr(t) for t in sorted(PART_TYPES))}, got {raw.get('type')!r}"
                )
                continue
            if raw["type"] in LOOSE_KEYS:
                one = self.read_loose(raw, part_ctx, i)
                loose += [one] if one is not None else []
                continue
            if raw["type"] != "wall":
                others.append((i, part_ctx, raw))
                continue
            wall = self.read_wall(raw, part_ctx, i)
            if wall is not None:
                walls.append(wall)
        # Floors and roofs may follow a wall, wherever it stands in the list
        floors: list[_Floor] = []
        roofs: list[_Roof] = []
        for i, part_ctx, raw in others:
            if raw["type"] == "floor":
                floor = self.read_floor(raw, part_ctx, i, walls)
                floors += [floor] if floor is not None else []
            elif raw["type"] == "roof":
                roof = self.read_roof(raw, part_ctx, i, walls)
                roofs += [roof] if roof is not None else []
        # Stairs may lead up to a floor, and that floor may be open above them
        stairs: list[_Stair] = []
        railings: list[_Railing] = []
        for i, part_ctx, raw in others:
            if raw["type"] == "stair":
                stair = self.stairs.read_stair(raw, part_ctx, i, floors)
                stairs += [stair] if stair is not None else []
        if len(stairs) == sum(raw["type"] == "stair" for _, _, raw in others):
            self.stairs.cut_floors(floors, stairs)
            for i, part_ctx, raw in others:
                if raw["type"] == "railing":
                    railing = self.stairs.read_railing(raw, part_ctx, i, floors, stairs)
                    railings += [railing] if railing is not None else []
        if len(roofs) == sum(raw["type"] == "roof" for _, _, raw in others):
            self.raise_walls(walls, roofs)
        walls = [w for w in walls if w.raw.get("up_to") is None or w.roof is not None]
        self.trim_ends(walls)
        for wall in walls:
            if wall.roof is not None:
                wall.top = self.roof_over(wall, wall.roof, (*wall.front, *wall.back))
        if any(w.roof is not None and w.top is None for w in walls):
            return []
        parapets = [p for p in map(self.read_parapet, roofs) if p is not None]
        for wall in walls:
            self.check_openings(wall)
            self.check_bands(wall)
        self.warn_overlaps(walls)
        self.warn_floors_and_roofs(walls, floors, roofs)
        self.stairs.check(stairs, railings, walls, floors, roofs)
        placed = [self.build_wall(w) for w in (*walls, *parapets)]
        self.check_clashes(walls)
        placed += [p for p in map(self.build_loose, loose) if p is not None]
        placed += [self.build_floor(f) for f in floors]
        placed += [self.build_roof(r) for r in roofs]
        placed += [self.stairs.build_stair(s) for s in stairs]
        placed += [p for p in map(self.stairs.build_railing, railings) if p is not None]
        return placed


def expand_plan_parts(
    plan: dict[str, Any],
    units: str,
    unit_scale: float,
    known_materials: set[str],
    known_tags: set[str],
    errors: list[str],
) -> tuple[ExpandedParts, dict[int | None, list[dict[str, Any]]]]:
    """Expand ``plan["parts"]`` and every definition's ``parts``.

    Returns the generated definitions, materials and tags, and the instances to add: under
    ``None`` for the model itself and under the definition's list index otherwise.
    """
    raw_defs = plan.get("definitions")
    raw_defs = raw_defs if isinstance(raw_defs, list) else []
    taken = {d["name"] for d in raw_defs if isinstance(d, dict) and isinstance(d.get("name"), str)}
    expander = _PartExpander(
        unit_scale, units, taken, set(known_materials), set(known_tags), errors
    )
    placed: dict[int | None, list[dict[str, Any]]] = {}
    for i, d in enumerate(raw_defs):
        if isinstance(d, dict) and d.get("parts") is not None:
            placed[i] = expander.expand(d["parts"], f'definitions[{i}] "{d.get("name")}".parts')
    if plan.get("parts") is not None:
        placed[None] = expander.expand(plan["parts"], "parts")
    if expander.defaults_used:
        used = ", ".join(
            f"{kind} {what} ({n}x)" for (kind, what), n in sorted(expander.defaults_used.items())
        )
        expander.out.notes.append(f"Default sizes used where the plan gives none: {used}")
    return expander.out, placed
