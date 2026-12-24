"""The ``stair`` and ``railing`` parts of a ``file_build`` plan.

A stair is laid out by ``stair_layout`` and drawn here in one of three forms: a slab with a
sloping underside, solid down to the floor, or open treads between two stringers. Every flight,
landing, tread and stringer is a closed solid of its own. ``step_outlines`` takes the place of
the ready-made layouts for a stair of any other shape.

A railing follows a line of points, level or sloping. All its pieces are upright prisms with
flat, possibly sloping ends, so that they meet the handrail without a gap.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from shapely.geometry import LineString, Point, Polygon, box

from su_mcp_bridge.core.plan_shapes import (
    Point2,
    _finite_number,
    _parse_point2,
    _parse_point3,
    _pos_number,
)
from su_mcp_bridge.core.roof_surfaces import height_at
from su_mcp_bridge.core.stair_layout import (
    LEFT,
    RIGHT,
    Flight,
    Layout,
    Piece,
    Point3,
    Turn,
    ahead,
    flights_and_turns,
    spiral,
)

if TYPE_CHECKING:
    from su_mcp_bridge.core.plan_parts import _Floor, _PartExpander, _Roof, _Wall

STAIR_FORMS = ("slab", "solid", "open")
_STAIR_COMMON = frozenset(
    {"type", "name", "form", "rise", "up_to", "base", "steps", "thickness", "risers", "railing"}
    | {"material", "tread_material", "riser_material", "tag", "attributes"}
)
_WALKED = frozenset({"start", "end", "direction", "line", "width", "going", "turns"})
STAIR_KEYS: dict[str, frozenset[str]] = {
    "flights": _STAIR_COMMON | _WALKED | {"nosing", "stringers", "stringer_material"},
    "spiral": _STAIR_COMMON | {"spiral"},
    "step_outlines": _STAIR_COMMON | {"step_outlines"},
}
TURN_KEYS = frozenset({"after", "to", "winders", "length", "gap"})
SPIRAL_KEYS = frozenset({"center", "radius", "inner_radius", "start_deg", "turn_deg"})
_RAILING_LOOK = frozenset(
    {"height", "infill", "gap", "posts", "post_spacing", "post_component", "handrail"}
    | {"material", "handrail_material", "glass_material", "tag"}
)
RAILING_KEYS = _RAILING_LOOK | {"type", "name", "path", "closed", "base", "on", "attributes"}
STAIR_RAILING_KEYS = _RAILING_LOOK | {"sides", "inset"}
INFILLS = ("bars", "rails", "glass", "none")
TURN_WORDS = {"left": 90.0, "right": -90.0, "straight": 0.0, "back-left": 90.0, "back-right": -90.0}

# Drawing defaults in mm
DEFAULT_WIDTH_MM = 1000.0
DEFAULT_GOING_MM = 270.0
MOST_RISER_MM = 180.0  # the step count is chosen so that a step is no higher
DEFAULT_WAIST_MM = {"slab": 150.0, "open": 40.0}
DEFAULT_RAILING_MM = {"railing": 1000.0, "stair railing": 900.0}
DEFAULT_POST_SPACING_MM = 1200.0
DEFAULT_CLEAR_MM = 100.0

_HEAD_ROOM_MM = 2000.0
_BACK_GAP_MM = 100.0
_NOSING_MM = 20.0
_RISER_BOARD_MM = 18.0
_STRINGER_MM = (40.0, 250.0, 30.0)  # thickness, depth square to the slope, height over the nosings
_OPEN_LANDING_MM = 200.0
_SPIRAL_POLE_MM = 200.0  # a spiral with a hole up to this radius gets a pole in it
_INSET_MM = 50.0
_POST_MM = 40.0
_HANDRAIL_MM = (50.0, 40.0)
_BAR_MM = 14.0
_LOW_RAIL_MM = (30.0, 20.0, 80.0)  # width, height, distance above the line
_GLASS_MM = (12.0, 50.0, 10.0)  # thickness, distance above the line, distance from the posts
_CORNER_DEG = 25.0  # a railing gets a post where its path turns more than this
_FOLD_DEG = 150.0
_MOST_STEPS = 200
_SMOOTH_DEG = 25.0  # flatter corners of an outline belong to a curve
_CORE_MM = 100.0
_BANDS = 4  # rows of triangles below a tapered step

Plane = Callable[[Point2], float]


@dataclasses.dataclass
class _Stair:
    ctx: str
    raw: dict[str, Any]
    name: str
    kind: str  # key of STAIR_KEYS
    form: str
    layout: Layout
    base: float
    rise: float
    steps: int
    thickness: float
    width: float | None
    going: float | None
    inset: float
    floor: Any = None
    footprint: Polygon = dataclasses.field(default_factory=Polygon)

    @property
    def riser(self) -> float:
        return self.rise / self.steps


@dataclasses.dataclass
class _Railing:
    ctx: str
    raw: dict[str, Any]
    name: str
    points: list[Point3]
    closed: bool
    kind: str = "railing"
    # Where a post stands, from its place, half its width and the height of the line there.
    # None: on the line itself
    foot: Callable[[Point2, float, float], float] | None = None
    stands: list[Point2] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class _Look:
    """How a railing is drawn, in plan units."""

    height: float
    infill: str
    gap: float
    posts: bool
    spacing: float
    component: str | None
    handrail: bool
    material: str | None
    rail_material: str | None
    glass: str | None


@dataclasses.dataclass
class _Node:
    xy: Point2
    low: float  # height at which the line arrives
    high: float  # and leaves
    turn: float = 0.0
    post: bool = False
    cut: bool = False  # the handrail stops here on both sides


@dataclasses.dataclass
class _Run:
    """The straight part of a railing between two nodes."""

    heading: Point2
    length: float
    slope: float


def prism(
    outline: list[Point2],
    low: Plane,
    high: Plane,
    sides: str | None = None,
    top: str | None = None,
    front: str | None = None,
    smooth: bool = False,
) -> list[dict[str, Any]]:
    """Faces of an upright prism between two planes; ``front`` is the look of its first edge.

    ``smooth`` hides the lines between the sides of a curved outline.
    """
    ring = list(outline)
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True)) < 0:
        ring = [ring[1], ring[0], *reversed(ring[2:])]  # the first edge stays the first

    def at(p: Point2, plane: Plane) -> list[float]:
        return [p[0], p[1], plane(p)]

    faces = [
        _face([at(p, high) for p in ring], top or sides),
        _face([at(p, low) for p in reversed(ring)], sides),
    ]
    n = len(ring)
    bends = [_bend(ring[i - 1], ring[i], ring[(i + 1) % n]) if smooth else 180.0 for i in range(n)]
    curved = []
    for i, a in enumerate(ring):
        b = ring[(i + 1) % n]
        face = _face(
            [at(a, low), at(b, low), at(b, high), at(a, high)],
            (front or sides) if i == 0 else sides,
        )
        if min(bends[i], bends[(i + 1) % n]) < _SMOOTH_DEG:
            curved.append(face | {"soft_edges": True, "smooth_edges": True})
        else:
            faces.append(face)
    # An edge keeps the look of the face that draws it first, so sharp edges come first
    return faces + curved


def _bend(a: Point2, p: Point2, b: Point2) -> float:
    u, v = (p[0] - a[0], p[1] - a[1]), (b[0] - p[0], b[1] - p[1])
    return abs(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))


def fan_faces(
    piece: Piece,
    top: float,
    low: tuple[float, float],
    ground: float,
    core: float,
    looks: tuple[str | None, str | None, str | None],
) -> list[dict[str, Any]]:
    """A tapered step whose underside climbs from ``low[0]`` at its front to ``low[1]``.

    Along every ray from the pivot the underside is level, so it carries on the slope of the
    flight before it and hands it over to the next one. Within ``core`` of the pivot, where it
    is steepest, small upright triangles take up the rest.
    """
    body, tread, riser = looks
    pivot, *rest = piece.outline
    rim = [p for p, _ in piece.fan]
    z = [max(ground, low[0] + (low[1] - low[0]) * share) for _, share in piece.fan]
    last = len(rim) - 1
    # rows[k]: a line of points from front to back, from the core outwards to the rim
    rows = [
        [
            (
                pivot[0] + (p[0] - pivot[0]) * (core / math.dist(p, pivot)) ** (1 - k / _BANDS),
                pivot[1] + (p[1] - pivot[1]) * (core / math.dist(p, pivot)) ** (1 - k / _BANDS),
            )
            for p in rim
        ]
        for k in range(_BANDS)
    ]
    rows.append(rim)
    near = rows[0]
    # With a strip beside it, the outline goes on for two more points
    strip = [p for p in rest if p not in rim]

    def at(p: Point2, height: float) -> list[float]:
        return [p[0], p[1], height]

    centre = [at(pivot, h) for i, h in enumerate(z) if i == 0 or h > z[i - 1]]
    faces = [
        _face([at(p, top) for p in piece.outline], tread or body),
        _face(
            [*reversed(centre[1:]), centre[0], *(at(row[0], z[0]) for row in rows)]
            + [at(rim[0], top), at(pivot, top)],
            riser or body,
        ),
    ]
    corners = [i for i, p in enumerate(rim) if p in rest or i == last]
    for a, b in zip(corners, corners[1:], strict=False):
        under = [at(rim[i], z[i]) for i in range(a, b + 1)]
        end = rim[b]
        if strip and b == last:
            end = strip[0]
            under.append(at(end, z[last]))
        faces.append(_face([*under, at(end, top), at(rim[a], top)], body))
    if strip:
        far, back = strip
        faces += [
            _face([at(far, z[last]), at(back, z[last]), at(back, top), at(far, top)], body),
            _face([at(back, z[last]), at(pivot, z[last]), at(pivot, top), at(back, top)], body),
            _face(
                [
                    at(p, z[last])
                    for p in (back, far, *(row[last] for row in reversed(rows)), pivot)
                ],
                body,
            ),
        ]
    else:
        ring = [*(at(row[last], z[last]) for row in reversed(rows)), at(pivot, z[last])]
        faces.append(_face([*ring, at(pivot, top), at(rim[last], top)], body))
    for i in range(last):
        a, b = z[i], z[i + 1]
        curved = [[at(pivot, a), at(near[i + 1], b), at(near[i], a)]]
        for inner, outer in zip(rows, rows[1:], strict=False):
            curved += [
                [at(inner[i], a), at(outer[i + 1], b), at(outer[i], a)],
                [at(inner[i], a), at(inner[i + 1], b), at(outer[i + 1], b)],
            ]
        if b > a:
            curved.append([at(pivot, a), at(pivot, b), at(near[i + 1], b)])
        faces += [_face(t, body) | {"soft_edges": True, "smooth_edges": True} for t in curved]
    if not Polygon(piece.outline).exterior.is_ccw:
        for face in faces:
            face["points"].reverse()
    return faces


def _face(points: list[list[float]], material: str | None) -> dict[str, Any]:
    face: dict[str, Any] = {"points": points}
    if material is not None:
        face["material"] = material
    return face


def _level(z: float) -> Plane:
    return lambda _p: z


def _facing(heading: Point2) -> list[float]:
    """Matrix that turns the x axis to ``heading``."""
    return [heading[0], -heading[1], 0, heading[1], heading[0], 0, 0, 0, 1]


class StairBuilder:
    """Reads and draws stairs and railings for a ``_PartExpander``."""

    def __init__(self, parts: _PartExpander) -> None:
        self.x = parts
        self.mm = parts.mm
        self.errors = parts.errors

    # -- reading a stair ----------------------------------------------------

    def read_stair(
        self, raw: dict[str, Any], ctx: str, index: int, floors: list[_Floor]
    ) -> _Stair | None:
        x, mm = self.x, self.mm
        before = len(self.errors)
        name, ctx = x.named(raw, ctx, index, "Stair")
        kinds = [k for k in ("spiral", "step_outlines") if raw.get(k) is not None]
        if len(kinds) == 2:
            self.errors.append(f"{ctx}: give 'spiral' or 'step_outlines', not both")
            return None
        kind = kinds[0] if kinds else "flights"
        what = {"flights": "stair", "spiral": "spiral stair"}.get(kind, "stair of step_outlines")
        x.check_keys(raw, STAIR_KEYS[kind], what, ctx)
        forms = STAIR_FORMS if kind == "flights" else ("open", "slab", "solid")
        form = x.choice(raw, "form", forms, ctx)
        base = _finite_number(raw.get("base", 0.0), f"{ctx}.base", self.errors)
        floor = None
        if raw.get("up_to") is not None:
            if raw.get("rise") is not None:
                self.errors.append(f"{ctx}: give 'rise' or 'up_to', not both")
            floor = x.pick(floors, raw["up_to"], f"{ctx}.up_to", "floor")
            rise = None if floor is None or base is None else floor.top - base
            if rise is not None and rise <= mm:
                self.errors.append(
                    f"{ctx}.up_to: the top of {floor.name!r} is not above the stair's 'base' "
                    f"({x.size(base or 0.0)})"
                )
                rise = None
        else:
            rise = _pos_number(raw.get("rise"), f"{ctx}.rise", self.errors)
            if rise is None and "rise" not in raw:
                self.errors[-1] += " (floor to floor height, or 'up_to' with the name of a floor)"

        outlines: list[list[Point2]] = []
        if kind == "step_outlines":
            outlines = self.read_step_outlines(raw, ctx)
        steps = raw.get("steps")
        if steps is None:
            if outlines:
                steps = len(outlines) + 1
            elif rise is not None:
                steps = max(1, math.ceil(rise / (MOST_RISER_MM * mm) - 1e-6))
        elif isinstance(steps, bool) or not isinstance(steps, int) or steps < 1:
            self.errors.append(f"{ctx}.steps: expected a whole number, got {steps!r}")
            steps = None
        if steps is not None and steps > _MOST_STEPS:
            self.errors.append(f"{ctx}.steps: {steps} is more than {_MOST_STEPS}; check the units")
        if outlines and steps not in (None, len(outlines), len(outlines) + 1):
            self.errors.append(
                f"{ctx}.steps: {len(outlines)} step_outlines make {len(outlines) + 1} steps (the "
                f"last one up is the edge of the floor above), or {len(outlines)} when the last "
                f"outline is level with that floor; got {steps}"
            )

        thickness: float | None = 0.0
        if form == "solid":
            if raw.get("thickness") is not None:
                self.errors.append(f"{ctx}.thickness: not for form 'solid', which has no underside")
        else:
            usual = DEFAULT_WAIST_MM[form] * mm
            thickness = _pos_number(
                x.default(raw, "thickness", usual, f"{form} stair", x.size(usual)),
                f"{ctx}.thickness",
                self.errors,
            )
        if form != "open":
            for key in ("risers", "nosing", "stringers", "stringer_material"):
                if raw.get(key) is not None:
                    self.errors.append(f"{ctx}.{key}: only for form 'open'")
        inset = self.railing_inset(raw, ctx, form, kind)
        width = going = None
        layout: Layout | None = None
        if kind == "flights":
            # Read it in any case, to report everything that is wrong at once
            got = self.walk(raw, ctx, steps, rise, inset)
            if got is not None:
                layout, width, going = got
        elif len(self.errors) == before and steps is not None and rise is not None:
            if kind == "spiral":
                layout = self.wind(raw, ctx, steps, rise / steps, inset)
            else:
                layout = Layout([Piece(o, i + 1, "step") for i, o in enumerate(outlines)])
        if layout is not None and not layout.pieces:
            self.errors.append(
                f"{ctx}.steps: one step is only the edge of the upper floor, there is nothing to "
                "draw; use 2 or more"
            )
        if len(self.errors) > before or layout is None:
            return None
        assert base is not None and rise is not None and steps is not None
        assert thickness is not None
        if form == "open" and thickness >= rise / steps - mm:
            self.errors.append(
                f"{ctx}.thickness: treads of {x.size(thickness)} fill the whole step of "
                f"{x.size(rise / steps)}; use form 'slab'"
            )
            return None
        stair = _Stair(
            ctx, raw, name, kind, form, layout, base, rise, steps, thickness, width, going, inset
        )
        stair.floor = floor
        stair.footprint = layout.footprint(0.05 * mm)
        return stair

    def railing_inset(self, raw: dict[str, Any], ctx: str, form: str, kind: str) -> float:
        """Distance from the edge of the steps to the middle of the railing."""
        value = raw.get("railing")
        beside = form == "open" and kind == "flights" and raw.get("stringers") is not False
        usual = (_STRINGER_MM[0] + 30.0 if beside else _INSET_MM) * self.mm
        if value is None or value is False:
            return usual
        if value is not True and not isinstance(value, dict):
            self.errors.append(f"{ctx}.railing: expected true or an object")
            return usual
        if kind == "step_outlines":
            self.errors.append(
                f"{ctx}.railing: not for step_outlines; add a 'railing' part with \"on\": the "
                "name of this stair, and its path in [x, y] points"
            )
        if value is True or value.get("inset") is None:
            return usual
        return _pos_number(value["inset"], f"{ctx}.railing.inset", self.errors) or usual

    def read_step_outlines(self, raw: dict[str, Any], ctx: str) -> list[list[Point2]]:
        value = raw["step_outlines"]
        if not isinstance(value, list) or not value:
            self.errors.append(f"{ctx}.step_outlines: expected a list of outlines, lowest first")
            return []
        rings = [
            self.x.read_ring(item, f"{ctx}.step_outlines[{i}]") for i, item in enumerate(value)
        ]
        return [r for r in rings if r is not None]

    def walk(
        self, raw: dict[str, Any], ctx: str, steps: int | None, rise: float | None, inset: float
    ) -> tuple[Layout, float, float] | None:
        """Flights and turns from the plan's words."""
        x, mm = self.x, self.mm
        before = len(self.errors)
        sizes = []
        for key, usual in (("width", DEFAULT_WIDTH_MM), ("going", DEFAULT_GOING_MM)):
            value = x.default(raw, key, usual * mm, "stair", x.size(usual * mm))
            sizes.append(_pos_number(value, f"{ctx}.{key}", self.errors))
        width, going = sizes
        heading = x.read_direction(raw, ctx)
        if raw.get("direction") is None:
            self.errors.append(f"{ctx}.direction: needed, the way the first steps climb: [dx, dy]")
        anchors = [k for k in ("start", "end") if raw.get(k) is not None]
        if len(anchors) != 1:
            self.errors.append(
                f"{ctx}: give 'start' (foot of the first step) or 'end' (edge of the upper floor)"
                f"{', not both' if anchors else ''}, as a point [x, y]"
            )
            return None
        point = _parse_point2(raw[anchors[0]], f"{ctx}.{anchors[0]}", 1.0, self.errors)
        line = x.choice(raw, "line", ("center", "left", "right"), ctx)
        if width is None or going is None or heading is None or point is None:
            return None
        if steps is None or rise is None:
            return None
        if width < 4 * inset:
            self.errors.append(f"{ctx}.width: {x.size(width)} is too narrow")
        turns = self.read_turns(raw, ctx, steps, width)
        if len(self.errors) > before:
            return None
        layout = flights_and_turns(
            heading, width, going, rise / steps, steps, turns, inset, 0.01 * mm
        )
        side = {"center": 0.0, "left": -width / 2, "right": width / 2}[line]
        if anchors[0] == "start":
            at = ahead(point, heading, 0.0, side)
        else:
            corner = ahead(point, layout.end_heading, 0.0, side)
            at = (corner[0] - layout.end[0], corner[1] - layout.end[1])
        return layout.moved(*at), width, going

    def read_turns(self, raw: dict[str, Any], ctx: str, steps: int, width: float) -> list[Turn]:
        value = raw.get("turns", [])
        if not isinstance(value, list):
            self.errors.append(f"{ctx}.turns: expected a list")
            return []
        turns: list[Turn] = []
        level = 0
        for i, item in enumerate(value):
            where = f"{ctx}.turns[{i}]"
            if not isinstance(item, dict):
                self.errors.append(f"{where}: expected an object with 'after' and 'to'")
                continue
            self.x.check_keys(item, TURN_KEYS, "turn", where)
            to = item.get("to")
            back = isinstance(to, str) and to.startswith("back-")
            if isinstance(to, str) and to in TURN_WORDS:
                angle = TURN_WORDS[to]
            elif isinstance(to, (int, float)) and not isinstance(to, bool) and 1 <= abs(to) <= 135:
                angle = float(to)
            else:
                self.errors.append(
                    f"{where}.to: expected one of {', '.join(map(repr, TURN_WORDS))}, or degrees "
                    f"from 1 to 135 (minus: to the right), got {to!r}"
                )
                continue
            winders = item.get("winders", 1)
            if isinstance(winders, bool) or not isinstance(winders, int) or not 1 <= winders <= 20:
                self.errors.append(f"{where}.winders: expected a whole number, got {winders!r}")
                continue
            if winders > 1 and angle == 0:
                self.errors.append(f"{where}.winders: only where the stair turns")
            if winders % 2 and winders > 1 and back:
                self.errors.append(f"{where}.winders: a turn back needs an even number")
            length = item.get("length")
            if length is not None and angle != 0:
                self.errors.append(f"{where}.length: only for a landing straight on")
            gap = item.get("gap")
            if gap is not None and not back:
                self.errors.append(f"{where}.gap: only for 'back-left' and 'back-right'")
            long = _pos_number(width if length is None else length, f"{where}.length", self.errors)
            space = _pos_number(
                _BACK_GAP_MM * self.mm if gap is None else gap,
                f"{where}.gap",
                self.errors,
                allow_zero=True,
            )
            after = item.get("after")
            last = steps - winders
            if isinstance(after, bool) or not isinstance(after, int) or after <= level:
                self.errors.append(
                    f"{where}.after: expected the number of steps climbed before this turn, "
                    f"from {level + 1} to {last}, got {after!r}"
                    + ("; to turn back on one landing, use 'back-left' or 'back-right'")
                    * (after == level and i > 0)
                )
                continue
            if after > last:
                self.errors.append(
                    f"{where}.after: {after} is too many; the stair has {steps} steps"
                    + (f" and this turn takes {winders - 1} of them" if winders > 1 else "")
                    + ", and the last one leads to the floor above"
                )
                continue
            level = after + winders - 1
            turns.append(Turn(after, angle, winders, long or 0.0, space if back else None))
        return turns

    def wind(
        self, raw: dict[str, Any], ctx: str, steps: int, riser: float, inset: float
    ) -> Layout | None:
        value, where = raw["spiral"], f"{ctx}.spiral"
        if not isinstance(value, dict):
            self.errors.append(f"{where}: expected an object with 'center' and 'radius'")
            return None
        before = len(self.errors)
        mm = self.mm
        self.x.check_keys(value, SPIRAL_KEYS, "spiral", where)
        center = _parse_point2(value.get("center"), f"{where}.center", 1.0, self.errors)
        radius = _pos_number(value.get("radius"), f"{where}.radius", self.errors)
        inner = _pos_number(
            value.get("inner_radius", 50.0 * mm),
            f"{where}.inner_radius",
            self.errors,
            allow_zero=True,
        )
        start = _finite_number(value.get("start_deg", 0.0), f"{where}.start_deg", self.errors)
        turn = _finite_number(value.get("turn_deg", 360.0), f"{where}.turn_deg", self.errors)
        if steps < 3:
            self.errors.append(f"{ctx}.steps: a spiral needs at least 3 steps")
        elif turn is not None and not 1 <= abs(turn) / (steps - 1) <= 90:
            self.errors.append(
                f"{where}.turn_deg: {turn:g} degrees over {steps - 1} treads is "
                f"{abs(turn) / (steps - 1):.1f} for each; expected 1 to 90"
            )
        if radius is not None and inner is not None and radius - inner < 4 * inset:
            self.errors.append(f"{where}.radius: too close to the inner radius")
        if len(self.errors) > before or None in (center, radius, inner, start, turn):
            return None
        assert center is not None and radius is not None and inner is not None
        assert start is not None and turn is not None
        layout = spiral(radius, inner, start, turn, riser, steps, inset, 0.01 * mm)
        if inner <= _SPIRAL_POLE_MM * mm:  # the pole is there to hold on to
            layout.rails[LEFT if turn > 0 else RIGHT] = []
        return layout.moved(*center)

    # -- what stands in the way ---------------------------------------------

    def cut_floors(self, floors: list[_Floor], stairs: list[_Stair]) -> None:
        """Floor holes that are given as the name of a stair."""
        mm = self.mm
        for floor in floors:
            slab = Polygon(floor.outline, floor.holes)
            for ctx, name in floor.stairs:
                stair = self.x.pick(stairs, name, ctx, "stair")
                if stair is None:
                    continue
                if _common(slab, stair.footprint) < 100 * mm**2:
                    self.errors.append(f"{ctx}: {name!r} does not pass through this floor")
                    continue
                # Without the slivers that a stair close to an edge would leave
                thin = 5 * mm
                left = slab.difference(stair.footprint)
                clean = left.buffer(-thin, join_style="mitre").buffer(thin, join_style="mitre")
                slab = clean.simplify(0.05 * mm)
                if slab.geom_type != "Polygon" or slab.is_empty:
                    self.errors.append(
                        f"{ctx}: {name!r} cuts this floor into pieces. Move the stair, or give the "
                        "hole as points, or draw the pieces as separate floors"
                    )
                    break
            else:
                if floor.stairs:
                    floor.outline = list(slab.exterior.coords)[:-1]
                    floor.holes = [list(h.coords)[:-1] for h in slab.interiors]

    def check(
        self,
        stairs: list[_Stair],
        railings: list[_Railing],
        walls: list[_Wall],
        floors: list[_Floor],
        roofs: list[_Roof],
    ) -> None:
        for railing in railings:
            if railing.foot is None:
                self.check_railing(railing, stairs, floors)
        for stair in stairs:
            self.describe(stair)
            self.check_head_room(stair, floors, roofs)
            self.check_walls(stair, walls)
            if stair.floor is not None and stair.kind != "step_outlines":
                floor = stair.floor
                just_past = ahead(stair.layout.end, stair.layout.end_heading, 20 * self.mm)
                if not Polygon(floor.outline, floor.holes).covers(Point(just_past)):
                    self.x.out.warnings.append(
                        f'{stair.ctx} ends at {self.point(stair.layout.end)}, but "{floor.name}" '
                        "has no floor to step onto there. Move it with 'end', or give the floor "
                        f'"holes": ["{stair.name}"], which ends the hole at the last step.'
                    )

    def check_railing(self, railing: _Railing, stairs: list[_Stair], floors: list[_Floor]) -> None:
        """A railing that floats beside its floor, or stands in a stair."""
        x, mm = self.x, self.mm
        points = railing.points + railing.points[:1] * railing.closed
        tall = railing.raw.get("height")
        if isinstance(tall, bool) or not isinstance(tall, (int, float)):
            tall = DEFAULT_RAILING_MM["railing"] * mm
        for stair in stairs:
            for a, b in zip(points, points[1:], strict=False):
                line = LineString([a[:2], b[:2]])
                low, high = min(a[2], b[2]), max(a[2], b[2]) + tall + stair.riser
                if any(
                    low + mm < stair.base + p.level * stair.riser < high
                    and line.intersection(Polygon(p.outline)).length > 50 * mm
                    for p in stair.layout.pieces
                ):
                    x.out.warnings.append(
                        f'{railing.ctx} runs through the steps of "{stair.name}"; "on": the name '
                        "of its floor or stair puts it at the right height"
                    )
                    break
        slabs = [(f, Polygon(f.outline, f.holes)) for f in floors]
        for a, b in zip(points, points[1:], strict=False):
            if abs(a[2] - b[2]) > mm:
                continue
            middle = Point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if any(
                abs(f.top - a[2]) <= 100 * mm and slab.distance(middle) < 150 * mm
                for f, slab in slabs
            ):
                continue
            under = [f for f, slab in slabs if slab.covers(middle)]
            if under:
                best = min(under, key=lambda f: abs(f.top - a[2]))
                x.out.warnings.append(
                    f'{railing.ctx} stands at height {x.size(a[2])}, but "{best.name}" is at '
                    f'{x.size(best.top)} there; use "on": "{best.name}"'
                )
                break

    def point(self, p: Point2) -> str:
        # Adding 0.0 turns -0.0 into 0.0
        return f"[{', '.join(self.x.number_of(round(v, 4) + 0.0) for v in p)}]"

    def describe(self, stair: _Stair) -> None:
        x, lay = self.x, stair.layout
        size = f"{stair.steps} steps of {x.size(stair.riser)}"
        if stair.going is not None:
            size += f", going {x.size(stair.going)}"
        ends = ""
        if stair.kind != "step_outlines":
            ends = f", from {self.point(lay.start)} to {self.point(lay.end)} (middle of its edge)"
        x0, y0, x1, y1 = stair.footprint.bounds
        x.out.notes.append(
            f"{stair.ctx}: {size}{ends}; it covers {self.point((x0, y0))} to {self.point((x1, y1))}"
        )
        riser = stair.riser / self.mm
        if not 100 <= riser <= 220:
            x.out.warnings.append(
                f"{stair.ctx}: a step is {x.size(stair.riser)} high, which is unusual; "
                "check 'steps' and the height"
            )

    def check_head_room(self, stair: _Stair, floors: list[_Floor], roofs: list[_Roof]) -> None:
        x, mm = self.x, self.mm
        speck = 100 * mm**2
        worst: dict[str, tuple[float, int]] = {}

        def seen(above: str, room: float, level: int) -> None:
            if room < _HEAD_ROOM_MM * mm - mm and room < worst.get(above, (math.inf, 0))[0]:
                worst[above] = (room, level)

        slabs = [(f, Polygon(f.outline, f.holes)) for f in floors]
        areas = [(p, Polygon(p.outline)) for p in stair.layout.pieces]
        for piece, area in areas:
            z = stair.base + piece.level * stair.riser
            for floor, slab in slabs:
                if floor.top > z + mm and _common(area, slab) > speck:
                    seen(f'"{floor.name}"', floor.top - floor.thickness - z, piece.level)
            for roof in roofs:
                under = [
                    height_at(f.plane, c)
                    for f in roof.surface.over(area)
                    for c in f.area.exterior.coords
                ]
                if under:
                    seen(f'"{roof.name}"', min(under) - z, piece.level)
            for other, over in areas:
                up = (other.level - piece.level) * stair.riser
                if up > 0 and _common(area, over) > speck:
                    drop = {
                        "open": stair.thickness,
                        "slab": self.waist(stair) + stair.riser,
                        "solid": up,
                    }[stair.form]
                    seen("its own steps", up - drop, piece.level)
        for above, (room, level) in worst.items():
            what = "goes through" if room < 0 else f"has only {x.size(room)} of head room under"
            fix = ""
            if any(above == f'"{f.name}"' for f in floors):
                fix = f'; give that floor "holes": ["{stair.name}"]'
            x.out.warnings.append(f"{stair.ctx} {what} {above} at step {level}{fix}")

    def check_walls(self, stair: _Stair, walls: list[_Wall]) -> None:
        x, mm = self.x, self.mm
        speck = 100 * mm**2
        pieces = [
            (stair.base + p.level * stair.riser, Polygon(p.outline)) for p in stair.layout.pieces
        ]
        for wall in walls:
            low, high = wall.base - wall.cover, wall.base + wall.height
            area = wall.footprint()
            if any(
                low < z + _HEAD_ROOM_MM * mm - mm
                and high > z - stair.riser + mm
                and _common(area, p) > speck
                for z, p in pieces
            ):
                x.out.warnings.append(
                    f'{stair.ctx} runs into "{wall.name}": both fill the same space there'
                )
            for o in wall.openings:
                if o.kind == "window":
                    continue
                foot, head = wall.base + o.sill, wall.base + o.head
                reach = x.opening_area(wall, o, 5 * mm)
                if any(foot + mm < z < head and _common(reach, p) > speck for z, p in pieces):
                    x.out.warnings.append(f'{o.ctx}: the steps of "{stair.name}" stand in front')

    # -- drawing a stair ----------------------------------------------------

    def build_stair(self, stair: _Stair) -> dict[str, Any]:
        x, raw, ctx = self.x, stair.raw, stair.ctx
        body = x.material(raw, "material", None, ctx)
        tread = x.material(raw, "tread_material", None, ctx) or body
        riser = x.material(raw, "riser_material", None, ctx) or body
        first = stair.layout.pieces[0].outline[0] if stair.layout.pieces else stair.layout.start
        ox, oy = first
        lay = stair.layout.moved(-ox, -oy)
        looks = (body, tread, riser)
        items: list[dict[str, Any]] = []
        if stair.form == "open":
            items = self.open_steps(stair, lay, looks)
        else:
            for flight in lay.flights:
                items += self.flight_body(stair, flight, looks)
            for piece in lay.pieces:
                if piece.kind != "tread":
                    items.append(self.block(stair, piece, looks))
        if stair.kind == "spiral":
            items += self.pole(stair, body)
        railings = self.stair_railings(stair, lay)
        x.out.counts["stair"] = x.out.counts.get("stair", 0) + 1
        info: dict[str, Any] = {
            "type": "stair",
            "form": stair.form,
            "steps": stair.steps,
            "riser_mm": x.to_mm(stair.riser),
            "rise_mm": x.to_mm(stair.rise),
        }
        if stair.width is not None and stair.going is not None:
            info |= {"width_mm": x.to_mm(stair.width), "going_mm": x.to_mm(stair.going)}
        tag = x.tag(raw, "stair", ctx)
        extra = {PART_DICT: info, **raw.get("attributes", {})}
        place = {"name": stair.name, "translation": [ox, oy, stair.base]}
        if not railings:
            made = x.define(stair.name, ctx, is_group=True, instances=items, attributes=extra)
            return {"definition": made, "tag": tag, **place}
        steps = x.define(f"{stair.name} steps", ctx, is_group=True, instances=items)
        made = x.define(
            stair.name,
            ctx,
            is_group=True,
            instances=[
                {"definition": steps, "name": f"{stair.name} steps", "tag": tag},
                *railings,
            ],
            attributes=extra,
        )
        return {"definition": made, **place}

    def solid(
        self, name: str, ctx: str, faces: list[dict[str, Any]], **place: Any
    ) -> dict[str, Any]:
        made = self.x.define(name, ctx, is_group=True, faces=faces)
        return {"definition": made, "name": name, **place}

    def waist(self, stair: _Stair) -> float:
        """Thickness of the slab, measured straight up."""
        if stair.going is None:
            return stair.thickness
        return stair.thickness * math.hypot(1.0, stair.riser / stair.going)

    def flight_body(
        self, stair: _Stair, flight: Flight, looks: tuple[str | None, str | None, str | None]
    ) -> list[dict[str, Any]]:
        """One flight as a saw-toothed solid. The last riser belongs to what follows it."""
        n = flight.risers
        if n < 2 or stair.width is None or stair.going is None:
            return []
        g, r, half = stair.going, stair.riser, stair.width / 2
        ground = -flight.level * r
        run = (n - 1) * g
        body, tread, riser = looks
        top: list[Point2] = [(0.0, 0.0)]
        for k in range(n - 1):
            top += [(k * g, (k + 1) * r), ((k + 1) * g, (k + 1) * r)]
        waist = self.waist(stair)
        under: list[Point2] = []
        if stair.form == "solid":
            under = [(run, ground), (0.0, ground)]
        else:
            end, low = run, (n - 1) * r - waist
            if flight.after == "landing" and flight.landing is not None:
                # The slope runs on until it meets the underside of the landing
                foot = [
                    ahead(flight.origin, flight.heading, a, b)
                    for a, b in ((run, half), (run, -half), (run + g, -half), (run + g, half))
                ]
                room = Polygon(flight.landing).buffer(0.01 * self.mm, join_style="mitre")
                if room.covers(Polygon(foot)) and n * r - waist > ground:
                    under.append((run, n * r - waist))
                    end, low = run + g, n * r - waist
            if low <= ground:
                under += [(end, ground), (0.0, ground)]
            else:
                under.append((end, low))
                if -waist < ground:
                    under.append(((ground + waist) * g / r, ground))
                under.append((0.0, max(-waist, ground)))
        ring = _clean([*top, *under], 1e-6 * self.mm)

        def side(p: Point2, y: float) -> list[float]:
            return [p[0], y, p[1]]

        faces = [
            _face([side(p, half) for p in ring], body),
            _face([side(p, -half) for p in reversed(ring)], body),
        ]
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            look = body
            if b[0] > a[0] and abs(b[1] - a[1]) < 1e-9 * self.mm and a[0] < run - self.mm:
                look = tread
            elif abs(b[0] - a[0]) < 1e-9 * self.mm and b[1] > a[1] and a[0] < run - self.mm:
                look = riser
            faces.append(
                _face([side(a, -half), side(b, -half), side(b, half), side(a, half)], look)
            )
        return [
            self.solid(
                f"{stair.name} flight",
                stair.ctx,
                faces,
                translation=[*flight.origin, flight.level * r],
                matrix3x3=_facing(flight.heading),
            )
        ]

    def block(
        self,
        stair: _Stair,
        piece: Piece,
        looks: tuple[str | None, str | None, str | None],
    ) -> dict[str, Any]:
        """A landing or a single step."""
        body, tread, riser = looks
        r = stair.riser
        top = piece.level * r
        waist = self.waist(stair)
        depth = {"solid": top, "open": stair.thickness}.get(
            stair.form, waist if piece.kind == "landing" else waist + r
        )
        if stair.form == "open" and piece.kind == "landing":
            depth = max(_OPEN_LANDING_MM * self.mm, r)
        low = max(0.0, top - depth)
        if stair.form == "slab" and piece.fan:
            core = min(_CORE_MM * self.mm, (stair.width or 0.0) / 4)
            faces = fan_faces(piece, top, (top - depth, top - waist), 0.0, core, looks)
        else:
            faces = prism(
                piece.outline, _level(low), _level(top), body, tread, riser, piece.kind == "step"
            )
        return self.solid(f"{stair.name} {piece.kind}", stair.ctx, faces)

    def pole(self, stair: _Stair, body: str | None) -> list[dict[str, Any]]:
        value = stair.raw["spiral"]
        radius = value.get("inner_radius", 50.0 * self.mm)
        if not 0 < radius <= _SPIRAL_POLE_MM * self.mm:
            return []
        ox, oy = stair.layout.pieces[0].outline[0]
        cx, cy = value["center"]
        # The corners of the steps lie on the pole's own corners or outside it
        parts = 24
        inside = radius * math.cos(math.radians(5.0))
        ring = [
            (
                cx - ox + inside * math.cos(2 * math.pi * i / parts),
                cy - oy + inside * math.sin(2 * math.pi * i / parts),
            )
            for i in range(parts)
        ]
        top = stair.rise + DEFAULT_RAILING_MM["stair railing"] * self.mm
        faces = prism(ring, _level(0.0), _level(top), body, smooth=True)
        return [self.solid(f"{stair.name} pole", stair.ctx, faces)]

    def open_steps(
        self,
        stair: _Stair,
        lay: Layout,
        looks: tuple[str | None, str | None, str | None],
    ) -> list[dict[str, Any]]:
        """Boards on stringers, with or without boards between them."""
        x, raw, ctx, mm = self.x, stair.raw, stair.ctx, self.mm
        body, tread, riser = looks
        closed = x.choice(raw, "risers", (False, True), ctx)
        r, thick, board = stair.riser, stair.thickness, _RISER_BOARD_MM * mm
        items: list[dict[str, Any]] = []
        for piece in lay.pieces:
            if piece.kind == "tread":
                continue
            items.append(self.block(stair, piece, looks))
            if closed and piece.kind != "landing":
                a, b = piece.outline[:2]
                long = math.dist(a, b)
                along = ((b[0] - a[0]) / long, (b[1] - a[1]) / long)
                area = Polygon(piece.outline)
                inward = 1 if area.exterior.is_ccw else -1
                strip = Polygon(
                    [ahead(a, along, u, inward * v) for u, v in ((0, 0), (long, 0))]
                    + [ahead(a, along, u, inward * board) for u in (long, 0)]
                ).intersection(area)
                low = max(0.0, (piece.level - 1) * r - thick)
                if strip.geom_type == "Polygon" and strip.area > 100 * mm**2:
                    ring = _clean(list(strip.exterior.coords)[:-1], 0.01 * mm)
                    faces = prism(ring, _level(low), _level(piece.level * r - thick), riser)
                    items.append(self.solid(f"{stair.name} riser", ctx, faces))
        if stair.kind != "flights" or stair.width is None or stair.going is None:
            return items

        nosing = _pos_number(
            raw.get("nosing", _NOSING_MM * mm), f"{ctx}.nosing", self.errors, allow_zero=True
        )
        beams = x.choice(raw, "stringers", (True, False), ctx)
        plank = _STRINGER_MM[0] * mm if beams else 0.0
        half = stair.width / 2 - plank
        beam_look = x.material(raw, "stringer_material", None, ctx) or body
        g = stair.going
        if nosing is None:
            return items
        if nosing >= g:
            self.errors.append(f"{ctx}.nosing: must be less than the going, {x.size(g)}")
            return items

        def boards(name: str, deep: tuple[float, float], high: float, look: str | None) -> str:
            shape = x.box(deep, (-half, half), (0.0, high))
            if look is not None:
                shape["material"] = look
            return x.define(name, ctx, shapes=[shape])

        step = back = None
        for flight in lay.flights:
            turn = _facing(flight.heading)
            for k in range(flight.risers - 1):
                level = flight.level + k
                if step is None:
                    step = boards(f"{stair.name} tread", (-nosing, g), thick, tread)
                at = ahead(flight.origin, flight.heading, k * g)
                items.append(
                    {
                        "definition": step,
                        "name": f"Tread {level + 1}",
                        "translation": [*at, (level + 1) * r - thick],
                        "matrix3x3": turn,
                    }
                )
                if closed:
                    low = max(0.0, level * r - thick)
                    high = (level + 1) * r - thick - low
                    if level == 0:
                        made = boards(f"{stair.name} first riser", (0.0, board), high, riser)
                    else:
                        back = back or boards(f"{stair.name} riser", (0.0, board), high, riser)
                        made = back
                    items.append(
                        {
                            "definition": made,
                            "name": f"Riser {level + 1}",
                            "translation": [*at, low],
                            "matrix3x3": turn,
                        }
                    )
            if beams:
                items += self.stringers(stair, flight, half, plank, beam_look)
        return items

    def stringers(
        self, stair: _Stair, flight: Flight, half: float, plank: float, look: str | None
    ) -> list[dict[str, Any]]:
        if flight.risers < 2 or stair.going is None:
            return []
        mm, g, r = self.mm, stair.going, stair.riser
        run = (flight.risers - 1) * g
        over = r + _STRINGER_MM[2] * mm
        deep = _STRINGER_MM[1] * mm * math.hypot(1.0, r / g)
        band = Polygon(
            [
                (0.0, over),
                (0.0, over - deep),
                (run, run * r / g + over - deep),
                (run, run * r / g + over),
            ]
        )
        shape = band.intersection(box(-1.0, -flight.level * r, run + g, flight.risers * r))
        ring = list(shape.exterior.coords)[:-1]
        if not shape.exterior.is_ccw:
            ring.reverse()
        profile = _clean(ring, 1e-6 * mm)
        board: dict[str, Any] = {
            "type": "extrude",
            "points": [[a, 0.0, z] for a, z in profile],
            "vector": [0.0, plank, 0.0],
        }
        if look is not None:
            board["material"] = look
        made = self.x.define(f"{stair.name} stringer", stair.ctx, shapes=[board])
        turn = _facing(flight.heading)
        return [
            {
                "definition": made,
                "name": f"Stringer {word}",
                "translation": [
                    *ahead(flight.origin, flight.heading, 0.0, y),
                    flight.level * r,
                ],
                "matrix3x3": turn,
            }
            for word, y in (("left", half), ("right", -half - plank))
        ]

    def stair_railings(self, stair: _Stair, lay: Layout) -> list[dict[str, Any]]:
        value = stair.raw.get("railing")
        if value is None or value is False:
            return []
        look = {} if value is True else value
        ctx = f"{stair.ctx}.railing"
        self.x.check_keys(look, STAIR_RAILING_KEYS, "railing of a stair", ctx)
        both = {LEFT: "left", RIGHT: "right"}
        have = [s for s in both if lay.rails.get(s)]
        sides = self.x.choice(look, "sides", ("both", "left", "right"), ctx)
        wanted = [s for s in both if sides in ("both", both[s])]
        if sides != "both" and not set(wanted) & set(have):
            self.errors.append(f"{ctx}.sides: there is no room for a railing on the {sides}")
            return []
        foot = self.steps_below(stair, lay, 0.0)
        made = []
        for side in wanted:
            if side not in have:
                continue
            railing = _Railing(
                ctx,
                look,
                f"{stair.name} railing {both[side]}",
                lay.rails[side],
                False,
                "stair railing",
                foot,
                lay.stands.get(side, []),
            )
            group = self.build_railing(railing)
            if group is not None:
                made.append(group)
        return made

    def steps_below(
        self, stair: _Stair, lay: Layout, base: float
    ) -> Callable[[Point2, float, float], float]:
        pieces = [(Polygon(p.outline), base + p.level * stair.riser) for p in lay.pieces]

        def foot(p: Point2, half: float, line: float) -> float:
            """Top of the lowest step under a post, not counting the turns of a stair below."""
            spot = Point(p).buffer(half * 0.9, cap_style="square")
            deepest = line - 1.6 * stair.riser
            under = [z for area, z in pieces if z > deepest and area.intersects(spot)]
            return min(under, default=line)

        return foot

    # -- railings -----------------------------------------------------------

    def read_railing(
        self,
        raw: dict[str, Any],
        ctx: str,
        index: int,
        floors: list[_Floor],
        stairs: list[_Stair],
    ) -> _Railing | None:
        x = self.x
        before = len(self.errors)
        name, ctx = x.named(raw, ctx, index, "Railing")
        x.check_keys(raw, RAILING_KEYS, "railing", ctx)
        closed = x.choice(raw, "closed", (False, True), ctx)
        base = _finite_number(raw.get("base", 0.0), f"{ctx}.base", self.errors)
        stair: _Stair | None = None
        if raw.get("on") is not None:
            if raw.get("base") is not None:
                self.errors.append(f"{ctx}: give 'base' or 'on', not both")
            under = x.pick([*floors, *stairs], raw["on"], f"{ctx}.on", "floor or stair")
            if under is None:
                return None
            if isinstance(under, _Stair):
                stair = under
                if closed:
                    self.errors.append(f"{ctx}.closed: a railing on a stair has two ends")
            else:
                base = under.top
        path = raw.get("path")
        need = 3 if closed else 2
        if not isinstance(path, list) or len(path) < need:
            self.errors.append(
                f"{ctx}.path: expected a list of at least {need} points, [x, y] or [x, y, z]"
            )
            return None
        points: list[Point3] = []
        for i, item in enumerate(path):
            where = f"{ctx}.path[{i}]"
            if isinstance(item, list) and len(item) == 3 and stair is None:
                got = _parse_point3(item, where, 1.0, self.errors)
                if got is not None:
                    points.append((got[0], got[1], got[2] + (base or 0.0)))
            else:
                flat = _parse_point2(item, where, 1.0, self.errors)
                if flat is not None:
                    points.append((*flat, base or 0.0))
        if len(self.errors) > before:
            return None
        n = len(points)
        for i in range(n if closed else n - 1):
            if math.dist(points[i], points[(i + 1) % n]) < self.mm:
                self.errors.append(
                    f"{ctx}.path: points {i} and {(i + 1) % n} are the same"
                    + ("; 'closed' joins the ends" if i == n - 1 else "")
                )
                return None
        if stair is not None:
            return self.climb(raw, ctx, name, stair, [p[:2] for p in points])
        return _Railing(ctx, raw, name, points, closed)

    def climb(
        self, raw: dict[str, Any], ctx: str, name: str, stair: _Stair, path: list[Point2]
    ) -> _Railing | None:
        """A railing over the steps of any stair, straight from one step edge to the next."""
        mm, r = self.mm, stair.riser
        ends = [0.0]
        crossed: list[tuple[float, float, int]] = []
        for a, b in zip(path, path[1:], strict=False):
            long = math.dist(a, b)
            line = LineString([a, b])
            for piece in stair.layout.pieces:
                cut = line.intersection(Polygon(piece.outline))
                for part in getattr(cut, "geoms", [cut]):
                    if part.geom_type == "LineString" and part.length > mm:
                        near, far = sorted(math.dist(a, c) for c in part.coords)[
                            :: len(part.coords) - 1
                        ]
                        crossed.append((ends[-1] + near, ends[-1] + far, piece.level))
            ends.append(ends[-1] + long)
        crossed.sort()
        spans: list[tuple[float, float, int]] = []
        for s0, s1, level in crossed:
            if spans and s0 < spans[-1][1] - mm:
                self.errors.append(
                    f"{ctx}.path: runs along the edge between two steps, or over a step twice; "
                    "give it a 'base' and [x, y, z] points instead of 'on'"
                )
                return None
            if spans and spans[-1][2] == level:
                spans[-1] = (spans[-1][0], s1, level)
            else:
                spans.append((s0, s1, level))
        gap = next(
            (a[1] for a, b in zip(spans, spans[1:], strict=False) if b[0] - a[1] > 5 * mm), None
        )
        if not spans or spans[0][0] > 5 * mm or ends[-1] - spans[-1][1] > 5 * mm:
            self.errors.append(
                f"{ctx}.path: has to start and end on the steps of {stair.name!r}, which cover "
                + " to ".join(
                    self.point(p) for p in (stair.footprint.bounds[:2], stair.footprint.bounds[2:])
                )
            )
            return None
        if gap is not None:
            self.errors.append(f"{ctx}.path: leaves the steps {self.x.size(gap)} from its start")
            return None
        first, last = spans[0], spans[-1]
        marks = [(0.0, first[2] + (len(spans) > 1 and spans[1][2] < first[2]))]
        marks += [(b[0], max(a[2], b[2])) for a, b in zip(spans, spans[1:], strict=False)]
        marks.append((ends[-1], last[2] + (len(spans) > 1 and spans[-2][2] < last[2])))

        def height(s: float) -> float:
            for (s0, a), (s1, b) in zip(marks, marks[1:], strict=False):
                if s <= s1:
                    return stair.base + r * (a + (b - a) * (s - s0) / max(s1 - s0, mm))
            return stair.base + r * marks[-1][1]

        def at(s: float) -> Point2:
            k = next(i for i in range(len(path) - 1) if s <= ends[i + 1] or i == len(path) - 2)
            t = (s - ends[k]) / (ends[k + 1] - ends[k])
            a, b = path[k], path[k + 1]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

        points: list[Point3] = []
        for s in sorted({*ends, *(m[0] for m in marks)}):
            if not points or math.dist(points[-1][:2], at(s)) > mm:
                points.append((*at(s), height(s)))
        return _Railing(
            ctx,
            raw,
            name,
            points,
            False,
            "stair railing",
            self.steps_below(stair, stair.layout, stair.base),
            [at((a + b) / 2) for a, b, _ in spans],
        )

    def read_look(self, railing: _Railing) -> _Look | None:
        x, raw, ctx, mm = self.x, railing.raw, railing.ctx, self.mm
        before = len(self.errors)
        usual = DEFAULT_RAILING_MM[railing.kind] * mm
        height = _pos_number(
            x.default(raw, "height", usual, railing.kind, x.size(usual)),
            f"{ctx}.height",
            self.errors,
        )
        gap = _pos_number(raw.get("gap", DEFAULT_CLEAR_MM * mm), f"{ctx}.gap", self.errors)
        spacing = _pos_number(
            raw.get("post_spacing", DEFAULT_POST_SPACING_MM * mm),
            f"{ctx}.post_spacing",
            self.errors,
        )
        component = raw.get("post_component")
        if component is not None and (
            not isinstance(component, str) or component not in x.components
        ):
            self.errors.append(f"{ctx}.post_component: unknown definition {component!r}")
        infill = x.choice(raw, "infill", INFILLS, ctx)
        posts = x.choice(raw, "posts", (True, False), ctx)
        if component is not None and not posts:
            self.errors.append(f"{ctx}: 'post_component' needs posts")
        handrail = x.choice(raw, "handrail", (True, False), ctx)
        body = x.material(raw, "material", None, ctx)
        rail = x.material(raw, "handrail_material", None, ctx) or body
        glass = None
        if infill == "glass":
            glass = x.material(raw, "glass_material", "Glass", ctx)
        elif raw.get("glass_material") is not None:
            self.errors.append(f'{ctx}.glass_material: only with "infill": "glass"')
        if height is not None and height < 200 * mm:
            self.errors.append(f"{ctx}.height: {x.size(height)} is too low")
        if spacing is not None and spacing < 3 * _POST_MM * mm:
            self.errors.append(f"{ctx}.post_spacing: {x.size(spacing)} is too close")
        if gap is not None and gap < _BAR_MM * mm:
            self.errors.append(f"{ctx}.gap: {x.size(gap)} is too small")
        if len(self.errors) > before or height is None or gap is None or spacing is None:
            return None
        return _Look(height, infill, gap, posts, spacing, component, handrail, body, rail, glass)

    def build_railing(self, railing: _Railing) -> dict[str, Any] | None:
        x = self.x
        look = self.read_look(railing)
        tag = x.tag(railing.raw, "railing", railing.ctx)
        if look is None:
            return None
        origin = railing.points[0]
        drawing = _RailingDrawing(self, railing, look, origin)
        items = drawing.draw()
        if not items:
            self.errors.append(f"{railing.ctx}: nothing to draw; it is too short or all is off")
            return None
        x.out.counts["railing"] = x.out.counts.get("railing", 0) + 1
        info = {
            "type": "railing",
            "length_mm": x.to_mm(drawing.length),
            "height_mm": x.to_mm(look.height),
            "infill": look.infill,
            "posts": drawing.posts,
        }
        attributes = {PART_DICT: info}
        if railing.raw.get("type") == "railing":
            attributes |= railing.raw.get("attributes", {})
        made = x.define(
            railing.name, railing.ctx, is_group=True, instances=items, attributes=attributes
        )
        return {"definition": made, "name": railing.name, "tag": tag, "translation": [*origin]}


class _RailingDrawing:
    """Places posts, handrail and infill along one railing."""

    def __init__(
        self, builder: StairBuilder, railing: _Railing, look: _Look, origin: Point3
    ) -> None:
        self.b, self.x, self.mm = builder, builder.x, builder.mm
        self.railing, self.look, self.origin = railing, look, origin
        self.items: list[dict[str, Any]] = []
        self.half = _POST_MM * self.mm / 2 if look.posts else 0.0
        self.length = 0.0
        self.posts = 0
        self.nodes: list[_Node] = []
        self.runs: list[_Run] = []

    def draw(self) -> list[dict[str, Any]]:
        self.trace()
        if not self.runs:
            return []
        if self.look.handrail:
            self.handrails()
        stops = [i for i, n in enumerate(self.nodes) if n.post or n.cut]
        for a, b in zip(stops, stops[1:], strict=False):
            self.bay(a, b)
        if self.look.posts:
            last = len(self.nodes) - 1
            for i in stops:
                if not (self.railing.closed and i == last):
                    self.corner_post(i)
        return self.items

    # -- the line -----------------------------------------------------------

    def trace(self) -> None:
        """Nodes and straight runs; a closed line starts and ends at the same post."""
        near = 0.01 * self.mm
        nodes: list[_Node] = []
        for px, py, z in self.railing.points:
            if nodes and math.dist(nodes[-1].xy, (px, py)) < near:
                nodes[-1].high = z
            else:
                nodes.append(_Node((px, py), z, z))
        closed = self.railing.closed
        if closed and len(nodes) > 1 and math.dist(nodes[0].xy, nodes[-1].xy) < near:
            nodes[0].low = nodes.pop().low
        if len(nodes) < 2:
            return
        n = len(nodes)

        def run(a: _Node, b: _Node) -> _Run:
            long = math.dist(a.xy, b.xy)
            heading = ((b.xy[0] - a.xy[0]) / long, (b.xy[1] - a.xy[1]) / long)
            return _Run(heading, long, (b.low - a.high) / long)

        runs = [run(nodes[i], nodes[(i + 1) % n]) for i in range(n if closed else n - 1)]
        for i, node in enumerate(nodes):
            if not closed and i in (0, n - 1):
                node.post = node.cut = True
                continue
            a, b = runs[i - 1], runs[i]
            cross = a.heading[0] * b.heading[1] - a.heading[1] * b.heading[0]
            dot = a.heading[0] * b.heading[0] + a.heading[1] * b.heading[1]
            node.turn = math.atan2(cross, dot)
            sharp = abs(math.degrees(node.turn))
            sloped = max(abs(a.slope), abs(b.slope)) > 1e-6
            jump = abs(node.high - node.low) > 0.5 * self.mm
            node.post = jump or sharp > _CORNER_DEG
            node.cut = jump or sharp > _FOLD_DEG or (sloped and sharp > _CORNER_DEG)
        if closed:
            first = next((i for i, node in enumerate(nodes) if node.post), 0)
            nodes = nodes[first:] + nodes[:first]
            runs = runs[first:] + runs[:first]
            nodes[0].post = True
            nodes.append(dataclasses.replace(nodes[0]))
        self.nodes, self.runs = nodes, runs
        self.length = sum(math.hypot(r.length, r.length * r.slope) for r in runs)

    def at(self, run: int, along: float) -> Point2:
        return ahead(self.nodes[run].xy, self.runs[run].heading, along)

    def z(self, run: int, along: float) -> float:
        return self.nodes[run].high + along * self.runs[run].slope

    # -- one straight piece -------------------------------------------------

    def strip(
        self,
        name: str,
        run: int,
        along: tuple[float, float],
        half: float,
        low: float,
        high: float,
        material: str | None,
        mitres: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """A bar along a run, ``low`` to ``high`` above the line, with cut ends.

        ``mitres`` are the sideways slants of its two ends, as shift per distance to the left.
        """
        a, b = along
        long = b - a
        if long < self.mm or high - low < 0.1 * self.mm:
            return
        slope = self.runs[run].slope
        s, e = mitres
        if min(long - (s - e) * half, long + (s - e) * half) < 0.1 * self.mm:
            return
        ring = [
            (-s * half, -half),
            (long - e * half, -half),
            (long + e * half, half),
            (s * half, half),
        ]
        key = (
            "rail piece",
            name,
            material,
            *(round(v / self.mm, 2) for v in (long, half, low, high)),
            *(round(v, 5) for v in (slope, s, e)),
        )
        made = self.x.share(
            key,
            lambda: self.x.define(
                name,
                self.railing.ctx,
                faces=prism(
                    ring,
                    lambda p: p[0] * slope,
                    lambda p: p[0] * slope + high - low,
                    material,
                ),
            ),
        )
        self.place(made, name, self.at(run, a), self.z(run, a) + low, self.runs[run].heading)

    def place(self, made: str, name: str, at: Point2, z: float, heading: Point2) -> None:
        ox, oy, oz = self.origin
        item: dict[str, Any] = {
            "definition": made,
            "name": name,
            "translation": [at[0] - ox, at[1] - oy, z - oz],
        }
        if heading != (1.0, 0.0):
            item["matrix3x3"] = _facing(heading)
        self.items.append(item)

    def slant(self, node: int) -> float:
        """Mitre at a node that the line passes without a stop."""
        return math.tan(self.nodes[node].turn / 2)

    def mitres(self, run: int, from_node: bool, to_node: bool) -> tuple[float, float]:
        """Slants for a piece that starts and ends at the run's own nodes."""
        return (
            self.slant(run) if from_node and not self.nodes[run].cut else 0.0,
            -self.slant(run + 1) if to_node and not self.nodes[run + 1].cut else 0.0,
        )

    def clear(self, node: int, leaving: bool) -> float:
        """Half a post, measured along the run that leaves or arrives at its corner."""
        if not leaving:
            return self.half
        turn = self.nodes[node].turn
        return self.half / max(abs(math.cos(turn)), abs(math.sin(turn)))

    # -- pieces of a railing ------------------------------------------------

    @property
    def under_rail(self) -> float:
        rail = _HANDRAIL_MM[1] * self.mm if self.look.handrail else 0.0
        return self.look.height - rail

    def handrails(self) -> None:
        last = len(self.nodes) - 1
        half = _HANDRAIL_MM[0] * self.mm / 2
        for i, run in enumerate(self.runs):
            a, b = 0.0, run.length
            free = not self.railing.closed
            if self.nodes[i].cut:
                a = -self.half if free and i == 0 else self.clear(i, True)
            if self.nodes[i + 1].cut:
                b += self.half if free and i + 1 == last else -self.half
            self.strip(
                "Handrail",
                i,
                (a, b),
                half,
                self.under_rail,
                self.look.height,
                self.look.rail_material,
                self.mitres(i, True, True),
            )

    def bay(self, first: int, last: int) -> None:
        """From one fixed post to the next: posts between them and the infill."""
        runs = range(first, last)
        ends = [0.0]
        for i in runs:
            ends.append(ends[-1] + self.runs[i].length)
        total = ends[-1]

        def find(d: float) -> tuple[int, float]:
            for k, i in enumerate(runs):
                if d <= ends[k + 1] or i == last - 1:
                    return i, d - ends[k]
            raise AssertionError

        between: list[float] = []
        if self.look.posts:
            count = max(1, math.ceil(total / self.look.spacing - 1e-6))
            between = [total * k / count for k in range(1, count)]
            between = self.on_treads(between, runs, ends)
        for d in between:
            self.middle_post(*find(d))
        starts = [self.clear(first, True), *(d + self.half for d in between)]
        stops = [*(d - self.half for d in between), total - self.half]
        for a, b in zip(starts, stops, strict=True):
            if b - a > self.mm:
                self.fill(a, b, runs, ends)

    def on_treads(self, wanted: list[float], runs: range, ends: list[float]) -> list[float]:
        """Move posts to the middle of the nearest tread."""
        places = []
        for k, i in enumerate(runs):
            for p in self.railing.stands:
                dx, dy = p[0] - self.nodes[i].xy[0], p[1] - self.nodes[i].xy[1]
                h = self.runs[i].heading
                along, off = dx * h[0] + dy * h[1], dy * h[0] - dx * h[1]
                # A curved line passes a little inside the middle of its treads
                if abs(off) < 10 * self.mm and 0 <= along <= self.runs[i].length:
                    places.append(ends[k] + along)
        if not places:
            return wanted
        out: list[float] = []
        for d in wanted:
            best = min(places, key=lambda p: abs(p - d))
            if abs(best - d) > self.look.spacing / 2:
                best = d
            if all(abs(best - o) > 4 * self.half for o in out):
                out.append(best)
        return sorted(out)

    def fill(self, a: float, b: float, runs: range, ends: list[float]) -> None:
        look, mm = self.look, self.mm
        if look.infill == "none":
            return

        def along(
            name: str, half: float, low: float, high: float, material: str | None, inset: float
        ) -> None:
            for k, i in enumerate(runs):
                s = max(a + inset, ends[k]) - ends[k]
                e = min(b - inset, ends[k + 1]) - ends[k]
                if e - s < mm:
                    continue
                tidy = self.mitres(i, s == 0.0, e == self.runs[i].length)
                self.strip(name, i, (s, e), half, low, high, material, tidy)

        top = self.under_rail
        if look.infill == "glass":
            thick, low, inset = (v * mm for v in _GLASS_MM)
            along("Glass panel", thick / 2, low, top, look.glass, inset if look.posts else 0.0)
            return
        bar = _BAR_MM * mm
        if look.infill == "rails":
            count = max(1, math.ceil((top - look.gap) / (look.gap + bar) - 1e-6))
            space = (top - count * bar) / (count + 1)
            for k in range(count):
                low = space + k * (space + bar)
                along("Rail", bar / 2, low, low + bar, look.material, 0.0)
            return
        width, high, low = (v * mm for v in _LOW_RAIL_MM)
        low = min(low, look.gap)
        along("Bottom rail", width / 2, low, low + high, look.material, 0.0)
        count = max(0, math.ceil((b - a - look.gap) / (look.gap + bar) - 1e-6))
        space = (b - a - count * bar) / (count + 1)
        for j in range(count):
            d = a + space + bar / 2 + j * (space + bar)
            for k, i in enumerate(runs):
                if d <= ends[k + 1] or i == runs[-1]:
                    s = d - ends[k]
                    self.strip(
                        "Baluster",
                        i,
                        (s - bar / 2, s + bar / 2),
                        bar / 2,
                        low + high,
                        top,
                        look.material,
                    )
                    break

    # -- posts --------------------------------------------------------------

    def post(
        self, at: Point2, heading: Point2, line: float, slope: float, top: float | None
    ) -> None:
        """``top`` is a level top; without it the post ends at the underside of the handrail."""
        self.posts += 1
        look, half = self.look, self.half
        foot = self.railing.foot
        low = line if foot is None else foot(at, half, line)
        lean = slope if foot is None and top is None else 0.0
        if look.component is not None:
            self.place(look.component, "Post", at, low, heading)
            return
        level = top is not None
        high = (line + self.under_rail if top is None else top) - low
        if not look.handrail:
            level, slope_top = True, 0.0
        else:
            slope_top = 0.0 if level else slope
        ring = [(-half, -half), (half, -half), (half, half), (-half, half)]
        key = (
            "post",
            look.material,
            round(high / self.mm, 2),
            round(slope_top, 5),
            round(lean, 5),
        )
        made = self.x.share(
            key,
            lambda: self.x.define(
                "Post",
                self.railing.ctx,
                faces=prism(
                    ring,
                    lambda p: p[0] * lean,
                    lambda p: high + p[0] * slope_top,
                    look.material,
                ),
            ),
        )
        self.place(made, "Post", at, low, heading)

    def middle_post(self, run: int, along: float) -> None:
        r = self.runs[run]
        self.post(self.at(run, along), r.heading, self.z(run, along), r.slope, None)

    def corner_post(self, node: int) -> None:
        n, last = self.nodes[node], len(self.nodes) - 1
        end = not self.railing.closed and node in (0, last)
        before = self.runs[(node or len(self.runs)) - 1]
        if end:
            run = self.runs[0 if node == 0 else -1]
            line = n.high if node == 0 else n.low
            self.post(n.xy, run.heading, line, run.slope, None)
        elif n.cut:
            top = max(n.low, n.high) + self.look.height
            self.post(n.xy, before.heading, min(n.low, n.high), 0.0, top)
        else:
            self.post(n.xy, before.heading, n.low, 0.0, None)


PART_DICT = "saie_part"


def _common(a: Any, b: Any) -> float:
    return float(a.intersection(b).area)


def _clean(ring: list[Point2], tiny: float) -> list[Point2]:
    """Without repeated points and points in the middle of a straight side."""
    out = list(ring)
    i = 0
    while i < len(out) and len(out) > 3:
        a, p, b = out[i - 1], out[i], out[(i + 1) % len(out)]
        cross = (p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0])
        if math.dist(a, p) < tiny or abs(cross) <= tiny * max(math.dist(a, b), tiny):
            out.pop(i)
            i = max(0, i - 1)
        else:
            i += 1
    return out
