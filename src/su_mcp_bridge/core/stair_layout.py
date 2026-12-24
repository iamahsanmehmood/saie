"""Where the steps of a stair lie: flights, landings, tapered steps, and its railing lines.

Everything here is plan geometry plus step numbers. A stair of ``steps`` risers leads from one
floor to the next; the last riser is the edge of the upper floor, so a straight stair has one
tread less than it has steps. ``level`` is the number of risers climbed to stand on a piece.

Lengths are in the caller's units. Angles are in degrees, positive to the left.
"""

from __future__ import annotations

import dataclasses
import math

from shapely.geometry import Polygon
from shapely.ops import unary_union

Point2 = tuple[float, float]
Point3 = tuple[float, float, float]
LEFT, RIGHT = 1, -1
_FAN_STEP = math.radians(10)  # the underside of a tapered step is divided at least this finely


@dataclasses.dataclass(frozen=True)
class Turn:
    """What comes after step ``after``: a landing, or ``winders`` tapered steps."""

    after: int
    angle: float  # 0: a landing straight on
    winders: int = 1  # 1: a level landing
    length: float = 0.0  # of a landing straight on
    gap: float | None = None  # set: turn twice, with this distance between the two flights


@dataclasses.dataclass
class Piece:
    """One level surface to stand on. Its first edge is the one you step onto it over."""

    outline: list[Point2]
    level: int
    kind: str  # "tread", "landing", "winder" or "step"
    # A tapered step: points on its outer edge from front to back, seen from the pivot (its
    # first outline point), with the share of the step's angle at each
    fan: list[tuple[Point2, float]] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Flight:
    """A straight run. ``origin`` is the middle of its first riser."""

    origin: Point2
    heading: Point2
    risers: int
    level: int  # risers climbed before it
    before: str | None = None  # kind of the piece it starts from; None: the lower floor
    after: str | None = None
    landing: list[Point2] | None = None  # outline of the landing it ends at


@dataclasses.dataclass
class Layout:
    pieces: list[Piece] = dataclasses.field(default_factory=list)
    flights: list[Flight] = dataclasses.field(default_factory=list)
    # Railing lines by side, at the height of the step edges. Two points above each other
    # are a jump, where a post has to stand.
    rails: dict[int, list[Point3]] = dataclasses.field(default_factory=dict)
    # Good places for posts: the middle of the treads
    stands: dict[int, list[Point2]] = dataclasses.field(default_factory=dict)
    start: Point2 = (0.0, 0.0)
    end: Point2 = (0.0, 0.0)
    end_heading: Point2 = (1.0, 0.0)

    def footprint(self, tiny: float) -> Polygon:
        """The outline of the whole stair, without the seams between its pieces."""
        grown = [Polygon(p.outline).buffer(tiny, join_style="mitre") for p in self.pieces]
        return unary_union(grown).buffer(-tiny, join_style="mitre").simplify(tiny)

    def moved(self, dx: float, dy: float) -> Layout:
        def at(p: Point2) -> Point2:
            return (p[0] + dx, p[1] + dy)

        return Layout(
            [
                dataclasses.replace(
                    p, outline=[at(q) for q in p.outline], fan=[(at(q), t) for q, t in p.fan]
                )
                for p in self.pieces
            ],
            [
                dataclasses.replace(
                    f,
                    origin=at(f.origin),
                    landing=None if f.landing is None else [at(q) for q in f.landing],
                )
                for f in self.flights
            ],
            {s: [(x + dx, y + dy, z) for x, y, z in line] for s, line in self.rails.items()},
            {s: [at(p) for p in points] for s, points in self.stands.items()},
            at(self.start),
            at(self.end),
            self.end_heading,
        )


def ahead(p: Point2, heading: Point2, along: float, left: float = 0.0) -> Point2:
    return (
        p[0] + heading[0] * along - heading[1] * left,
        p[1] + heading[1] * along + heading[0] * left,
    )


def turned(heading: Point2, degrees: float) -> Point2:
    quarter = degrees / 90
    if quarter == int(quarter):  # keep right angles exact
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(quarter) % 4]
    else:
        c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return (heading[0] * c - heading[1] * s, heading[0] * s + heading[1] * c)


class _RailLine:
    """Collects points; a height of None is filled in between its neighbours."""

    def __init__(self) -> None:
        self.points: list[tuple[Point2, float | None]] = []

    def add(self, p: Point2, z: float | None) -> None:
        self.points.append((p, z))

    def finish(self, tiny: float) -> list[Point3]:
        pts = self.points
        out: list[Point3] = []
        for i, (p, z) in enumerate(pts):
            if z is None:
                before = next(k for k in range(i - 1, -1, -1) if pts[k][1] is not None)
                after = next(k for k in range(i + 1, len(pts)) if pts[k][1] is not None)
                run = [math.dist(pts[k][0], pts[k + 1][0]) for k in range(before, after)]
                z0, z1 = pts[before][1], pts[after][1]
                assert z0 is not None and z1 is not None
                z = z0 + (z1 - z0) * sum(run[: i - before]) / max(sum(run), tiny)
            if out and math.dist(out[-1][:2], p) < tiny:
                if abs(out[-1][2] - z) < tiny:
                    continue
                if len(out) > 1 and math.dist(out[-2][:2], p) < tiny:
                    out.pop()  # only the first and the last height of a jump count
            out.append((*p, z))
        while len(out) > 1 and math.dist(out[0][:2], out[1][:2]) < tiny:
            out.pop(0)
        while len(out) > 1 and math.dist(out[-1][:2], out[-2][:2]) < tiny:
            out.pop()
        return out if len(out) > 1 else []


def flights_and_turns(
    heading: Point2,
    width: float,
    going: float,
    riser: float,
    steps: int,
    turns: list[Turn],
    inset: float,
    tiny: float,
) -> Layout:
    """A stair that starts at (0, 0) and climbs along ``heading``."""
    out = Layout()
    half = width / 2
    lines = {LEFT: _RailLine(), RIGHT: _RailLine()}
    stands: dict[int, list[Point2]] = {LEFT: [], RIGHT: []}
    off = half - inset
    here, level = (0.0, 0.0), 0
    came_from: str | None = None

    for turn in [*turns, None]:
        risers = (steps if turn is None else turn.after) - level
        flight = Flight(here, heading, risers, level, came_from)
        run = (risers - 1) * going
        out.flights.append(flight)
        for k in range(risers - 1):
            a, b = k * going, (k + 1) * going
            ring = [(a, half), (a, -half), (b, -half), (b, half)]
            out.pieces.append(
                Piece([ahead(here, heading, x, y) for x, y in ring], level + k + 1, "tread")
            )
            for side in stands:
                stands[side].append(ahead(here, heading, (a + b) / 2, side * off))

        def pitch(along: float, start: int = level) -> float:
            return (start + 1) * riser + along * riser / going

        if came_from is None and run > 2 * inset:
            for side, line in lines.items():
                line.add(ahead(here, heading, inset, side * off), pitch(inset))
        level += risers
        here = ahead(here, heading, run)
        if turn is None:
            if run > 2 * inset:
                for side, line in lines.items():
                    line.add(ahead(here, heading, -inset, side * off), pitch(run - inset))
            break

        kind = "landing" if turn.winders == 1 else "winder"
        flight.after = came_from = kind
        flat = level * riser
        if turn.angle == 0:
            ring = [(0.0, half), (0.0, -half), (turn.length, -half), (turn.length, half)]
            outline = [ahead(here, heading, x, y) for x, y in ring]
            out.pieces.append(Piece(outline, level, kind))
            flight.landing = outline
            for side, line in lines.items():
                line.add(ahead(here, heading, 0.0, side * off), flat)
            here = ahead(here, heading, turn.length)
            for side, line in lines.items():
                # Climb from one going before the flight, so that the line has one pitch
                if turn.length >= going:
                    line.add(ahead(here, heading, -going, side * off), flat)
                elif turn.length < going / 2:
                    line.add(ahead(here, heading, 0.0, side * off), flat)
                line.add(ahead(here, heading, 0.0, side * off), flat + riser)
            continue

        here, heading, level = _corner(
            out, lines, flight, turn, here, heading, level, width, going, riser, inset, pitch(run)
        )

    out.end, out.end_heading = here, heading
    out.stands = stands
    out.rails = {side: line.finish(tiny) for side, line in lines.items()}
    return out


def _corner(
    out: Layout,
    lines: dict[int, _RailLine],
    flight: Flight,
    turn: Turn,
    here: Point2,
    heading: Point2,
    level: int,
    width: float,
    going: float,
    riser: float,
    inset: float,
    arriving: float,
) -> tuple[Point2, Point2, int]:
    """One turn, or two with a gap between them. Returns where the next flight starts."""
    half = width / 2
    inner = LEFT if turn.angle > 0 else RIGHT
    tau = math.radians(abs(turn.angle))
    reach = inset * math.tan(tau / 2)  # the inner railing passes the corner by this much
    wide = width - inset
    slope = riser / going
    twice = turn.gap is not None
    gap = turn.gap or 0.0
    corners = 2 if twice else 1
    per_corner = turn.winders // corners if turn.winders > 1 else 1
    ring_of_landing: list[Point2] = []
    outer, inside = lines[-inner], lines[inner]
    between = 0.0  # height of the strip between the two corners

    for c in range(corners):
        after = turned(heading, turn.angle)
        pivot = ahead(here, heading, 0.0, inner * half)
        entry = ahead(here, heading, 0.0, -inner * half)
        leaving = ahead(pivot, after, 0.0, -inner * width)
        mitre = ahead(entry, heading, width * math.tan(tau / 2))

        def on_edge(
            phi: float,
            far: float,
            pivot: Point2 = pivot,
            before: Point2 = heading,
            after: Point2 = after,
        ) -> Point2:
            """Where the ray at angle ``phi`` meets the line ``far`` from the pivot."""
            if phi <= tau / 2:
                return ahead(pivot, before, far * math.tan(phi), -inner * far)
            return ahead(pivot, after, -far * math.tan(tau - phi), -inner * far)

        strip = gap if c == 0 and twice else 0.0
        if turn.winders == 1:
            if c == 0:
                ring_of_landing = [pivot, entry, mitre]
            else:
                ring_of_landing += [mitre]
            if c == corners - 1:
                ring_of_landing += [leaving] + ([pivot] if gap > 0 else [])
        else:
            for j in range(per_corner):
                a, b = tau * j / per_corner, tau * (j + 1) / per_corner
                ring = [pivot, on_edge(a, width)]
                if a < tau / 2 - 1e-9 and b > tau / 2 + 1e-9:
                    ring.append(mitre)
                if j == per_corner - 1 and strip > 0:
                    ring += [ahead(leaving, after, strip), ahead(pivot, after, strip)]
                else:
                    ring.append(on_edge(b, width))
                parts = max(1, math.ceil((b - a) / _FAN_STEP - 1e-9))
                shares = [i / parts for i in range(parts + 1)]
                if len(ring) > 2 and ring[2] == mitre:
                    corner = (tau / 2 - a) / (b - a)
                    shares = sorted([s for s in shares if abs(s - corner) > 1e-6] + [corner])
                fan = []
                for share in shares:
                    phi = {0.0: a, 1.0: b}.get(share, a + share * (b - a))
                    at_corner = abs(phi - tau / 2) < 1e-9 and mitre in ring
                    fan.append((mitre if at_corner else on_edge(phi, width), share))
                out.pieces.append(Piece(ring, level + j, "winder", fan))

        # The inner railing turns at one post
        bend = ahead(here, heading, reach, inner * (half - inset))
        if c == 0:
            inside.add(bend, arriving + reach * slope)
        if twice:
            if c == 0:
                between = (level + per_corner - 1) * riser
            inside.add(bend, between)
        # The outer one goes around the outside
        outer.add(on_edge(0.0, wide), level * riser)
        around = on_edge(tau / 2, wide)
        placed = False
        for j in range(1, per_corner):
            phi = tau * j / per_corner
            if not placed and phi >= tau / 2 - 1e-9:
                placed = True
                if phi > tau / 2 + 1e-9:
                    outer.add(around, None)
            outer.add(on_edge(phi, wide), (level + j) * riser)
        if not placed:
            outer.add(around, level * riser if per_corner == 1 else None)

        level += per_corner - 1
        here = ahead(ahead(pivot, after, 0.0, -inner * half), after, strip)
        heading = after
        if twice and c == 0 and turn.winders > 1:
            level += 1

    if turn.winders == 1:
        out.pieces.append(Piece(ring_of_landing, level, "landing"))
        flight.landing = ring_of_landing
    start = ahead(here, heading, -reach, inner * (half - inset))
    inside.add(start, (level + 1) * riser - reach * slope)
    if turn.winders == 1:
        room = wide * math.tan(tau / 2)
        if room >= going:
            outer.add(ahead(here, heading, -going, -inner * (half - inset)), level * riser)
        elif room < going / 2:
            outer.add(ahead(here, heading, 0.0, -inner * (half - inset)), level * riser)
    outer.add(ahead(here, heading, 0.0, -inner * (half - inset)), (level + 1) * riser)
    return here, heading, level


def spiral(
    outer_radius: float,
    inner_radius: float,
    start_deg: float,
    turn_deg: float,
    riser: float,
    steps: int,
    inset: float,
    tiny: float,
) -> Layout:
    """A spiral stair around (0, 0); ``turn_deg`` is positive when it climbs to the left."""
    out = Layout()
    treads = steps - 1
    each = turn_deg / treads
    parts = max(1, math.ceil(abs(each) / 10 - 1e-9))

    def at(radius: float, degrees: float) -> Point2:
        a = math.radians(start_deg + degrees)
        return (radius * math.cos(a), radius * math.sin(a))

    for k in range(treads):
        angles = [each * (k + i / parts) for i in range(parts + 1)]
        far = [at(outer_radius, a) for a in angles]
        near = [at(inner_radius, a) for a in reversed(angles)] if inner_radius > 0 else [(0.0, 0.0)]
        # The first edge is the one at the front: from the inside to the outside
        out.pieces.append(Piece([near[-1], *far, *near[:-1]], k + 1, "step"))
    far_side = RIGHT if turn_deg > 0 else LEFT
    for side, radius in ((far_side, outer_radius - inset), (-far_side, inner_radius + inset)):
        if radius <= inset:
            out.rails[side], out.stands[side] = [], []
            continue
        trim = min(0.5, inset / (radius * math.radians(abs(each))))
        marks = [trim] + [i / parts for i in range(1, treads * parts) if i / parts > trim + 1e-6]
        marks = [m for m in marks if m < treads - trim - 1e-6] + [treads - trim]
        line = _RailLine()
        for m in marks:
            line.add(at(radius, each * m), (m + 1) * riser)
        out.rails[side] = line.finish(tiny)
        out.stands[side] = [at(radius, each * (k + 0.5)) for k in range(treads)]
    middle = (outer_radius + inner_radius) / 2
    out.start, out.end = at(middle, 0.0), at(middle, turn_deg)
    a = math.radians(start_deg + turn_deg)
    sign = 1 if turn_deg > 0 else -1
    out.end_heading = (-sign * math.sin(a), sign * math.cos(a))
    return out
