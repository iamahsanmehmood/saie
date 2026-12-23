"""Standard structural sections by name (``"IPE 200"``, ``"W8x31"``, ``"600S162-54"``, ``"2x6"``).

``resolve_section(name)`` returns the exact cross-section outline in millimetres, so a plan can
say ``{"type": "member", "section": "IPE 200", ...}`` instead of listing profile points.

Coordinates: ``u`` runs right and ``v`` runs up when looking along the member from its start to
its end; the origin is the centre of the bounding box. Channels and studs have the web on the
left and open to the right; angles have the corner at the bottom left.

Rolled sections come from dimension tables (EN 10365, DIN 1026-1, EN 10056-1, AISC); hollow
sections, US angles, cold-formed studs and plain rectangles are worked out from their own name.
``tests/unit/test_sections.py`` checks every table row against its published mass per metre.
These are sizes for modelling and quantities, not a statement that a member is strong enough.
"""

from __future__ import annotations

import difflib
import functools
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

Point2 = tuple[float, float]
_Corner = tuple[float, float, float]  # u, v, corner radius

MM_PER_INCH = 25.4
KG_PER_M_PER_LB_PER_FT = 0.45359237 / 0.3048
_STEEL_KG_PER_MM2_M = 7850.0e-6
_ARC_STEP_DEG = 22.5
_ROUND_TUBE_SEGMENTS = 32


@dataclass(frozen=True)
class Section:
    """One named cross-section. Lengths in millimetres; ``kg_per_m`` is ``None`` for timber."""

    name: str
    standard: str
    outline: tuple[Point2, ...]
    holes: tuple[tuple[Point2, ...], ...]
    width_mm: float
    depth_mm: float
    kg_per_m: float | None


# ---------------------------------------------------------------------------
# Dimension tables
# ---------------------------------------------------------------------------

# European I and H sections, EN 10365: h, b, tw, tf, r (mm), kg/m
_EU_I: dict[str, dict[int, tuple[float, float, float, float, float, float]]] = {
    "IPE": {
        80: (80, 46, 3.8, 5.2, 5, 6.0),
        100: (100, 55, 4.1, 5.7, 7, 8.1),
        120: (120, 64, 4.4, 6.3, 7, 10.4),
        140: (140, 73, 4.7, 6.9, 7, 12.9),
        160: (160, 82, 5.0, 7.4, 9, 15.8),
        180: (180, 91, 5.3, 8.0, 9, 18.8),
        200: (200, 100, 5.6, 8.5, 12, 22.4),
        220: (220, 110, 5.9, 9.2, 12, 26.2),
        240: (240, 120, 6.2, 9.8, 15, 30.7),
        270: (270, 135, 6.6, 10.2, 15, 36.1),
        300: (300, 150, 7.1, 10.7, 15, 42.2),
        330: (330, 160, 7.5, 11.5, 18, 49.1),
        360: (360, 170, 8.0, 12.7, 18, 57.1),
        400: (400, 180, 8.6, 13.5, 21, 66.3),
        450: (450, 190, 9.4, 14.6, 21, 77.6),
        500: (500, 200, 10.2, 16.0, 21, 90.7),
        550: (550, 210, 11.1, 17.2, 24, 106),
        600: (600, 220, 12.0, 19.0, 24, 122),
    },
    "HEA": {
        100: (96, 100, 5, 8, 12, 16.7),
        120: (114, 120, 5, 8, 12, 19.9),
        140: (133, 140, 5.5, 8.5, 12, 24.7),
        160: (152, 160, 6, 9, 15, 30.4),
        180: (171, 180, 6, 9.5, 15, 35.5),
        200: (190, 200, 6.5, 10, 18, 42.3),
        220: (210, 220, 7, 11, 18, 50.5),
        240: (230, 240, 7.5, 12, 21, 60.3),
        260: (250, 260, 7.5, 12.5, 24, 68.2),
        280: (270, 280, 8, 13, 24, 76.4),
        300: (290, 300, 8.5, 14, 27, 88.3),
        320: (310, 300, 9, 15.5, 27, 97.6),
        340: (330, 300, 9.5, 16.5, 27, 105),
        360: (350, 300, 10, 17.5, 27, 112),
        400: (390, 300, 11, 19, 27, 125),
        450: (440, 300, 11.5, 21, 27, 140),
        500: (490, 300, 12, 23, 27, 155),
        550: (540, 300, 12.5, 24, 27, 166),
        600: (590, 300, 13, 25, 27, 178),
        650: (640, 300, 13.5, 26, 27, 190),
        700: (690, 300, 14.5, 27, 27, 204),
        800: (790, 300, 15, 28, 30, 224),
        900: (890, 300, 16, 30, 30, 252),
        1000: (990, 300, 16.5, 31, 30, 272),
    },
    "HEB": {
        100: (100, 100, 6, 10, 12, 20.4),
        120: (120, 120, 6.5, 11, 12, 26.7),
        140: (140, 140, 7, 12, 12, 33.7),
        160: (160, 160, 8, 13, 15, 42.6),
        180: (180, 180, 8.5, 14, 15, 51.2),
        200: (200, 200, 9, 15, 18, 61.3),
        220: (220, 220, 9.5, 16, 18, 71.5),
        240: (240, 240, 10, 17, 21, 83.2),
        260: (260, 260, 10, 17.5, 24, 93.0),
        280: (280, 280, 10.5, 18, 24, 103),
        300: (300, 300, 11, 19, 27, 117),
        320: (320, 300, 11.5, 20.5, 27, 127),
        340: (340, 300, 12, 21.5, 27, 134),
        360: (360, 300, 12.5, 22.5, 27, 142),
        400: (400, 300, 13.5, 24, 27, 155),
        450: (450, 300, 14, 26, 27, 171),
        500: (500, 300, 14.5, 28, 27, 187),
        550: (550, 300, 15, 29, 27, 199),
        600: (600, 300, 15.5, 30, 27, 212),
        650: (650, 300, 16, 31, 27, 225),
        700: (700, 300, 17, 32, 27, 241),
        800: (800, 300, 17.5, 33, 30, 262),
        900: (900, 300, 18.5, 35, 30, 291),
        1000: (1000, 300, 19, 36, 30, 314),
    },
    "HEM": {
        100: (120, 106, 12, 20, 12, 41.8),
        120: (140, 126, 12.5, 21, 12, 52.1),
        140: (160, 146, 13, 22, 12, 63.2),
        160: (180, 166, 14, 23, 15, 76.2),
        180: (200, 186, 14.5, 24, 15, 88.9),
        200: (220, 206, 15, 25, 18, 103),
        220: (240, 226, 15.5, 26, 18, 117),
        240: (270, 248, 18, 32, 21, 157),
        260: (290, 268, 18, 32.5, 24, 172),
        280: (310, 288, 18.5, 33, 24, 189),
        300: (340, 310, 21, 39, 27, 238),
        320: (359, 309, 21, 40, 27, 245),
        340: (377, 309, 21, 40, 27, 248),
        360: (395, 308, 21, 40, 27, 250),
        400: (432, 307, 21, 40, 27, 256),
        450: (478, 307, 21, 40, 27, 263),
        500: (524, 306, 21, 40, 27, 270),
        550: (572, 306, 21, 40, 27, 278),
        600: (620, 305, 21, 40, 27, 285),
    },
}

# Parallel-flange channels, EN 10365: h, b, tw, tf, r (mm), kg/m
_EU_UPE: dict[int, tuple[float, float, float, float, float, float]] = {
    80: (80, 50, 4, 7, 10, 7.90),
    100: (100, 55, 4.5, 7.5, 10, 9.82),
    120: (120, 60, 5, 8, 12, 12.1),
    140: (140, 65, 5, 9, 12, 14.5),
    160: (160, 70, 5.5, 9.5, 12, 17.0),
    180: (180, 75, 5.5, 10.5, 12, 19.7),
    200: (200, 80, 6, 11, 13, 22.8),
    220: (220, 85, 6.5, 12, 13, 26.6),
    240: (240, 90, 7, 12.5, 15, 30.2),
    270: (270, 95, 7.5, 13.5, 15, 35.2),
    300: (300, 100, 9.5, 15, 15, 44.4),
    330: (330, 105, 11, 16, 18, 53.2),
    360: (360, 110, 12, 17, 18, 61.2),
    400: (400, 115, 13.5, 18, 18, 72.2),
}

# Taper-flange channels, DIN 1026-1 (8 % slope, tf measured at b/2, root radius = tf):
# h, b, tw, tf, toe radius (mm), kg/m
_EU_UPN: dict[int, tuple[float, float, float, float, float, float]] = {
    80: (80, 45, 6, 8, 4, 8.64),
    100: (100, 50, 6, 8.5, 4.5, 10.6),
    120: (120, 55, 7, 9, 4.5, 13.4),
    140: (140, 60, 7, 10, 5, 16.0),
    160: (160, 65, 7.5, 10.5, 5.5, 18.8),
    180: (180, 70, 8, 11, 5.5, 22.0),
    200: (200, 75, 8.5, 11.5, 6, 25.3),
    220: (220, 80, 9, 12.5, 6.5, 29.4),
    240: (240, 85, 9.5, 13, 6.5, 33.2),
    260: (260, 90, 10, 14, 7, 37.9),
    280: (280, 95, 10, 15, 7.5, 41.8),
    300: (300, 100, 10, 16, 8, 46.2),
}

# Equal angles, EN 10056-1 (toe radius = half the root radius): (leg, t) -> root radius, kg/m
_EU_L: dict[tuple[float, float], tuple[float, float]] = {
    (40, 4): (6, 2.42),
    (50, 5): (7, 3.77),
    (60, 6): (8, 5.42),
    (70, 7): (9, 7.38),
    (80, 8): (10, 9.63),
    (90, 9): (11, 12.2),
    (100, 10): (12, 15.0),
    (120, 12): (13, 21.6),
    (150, 15): (16, 33.8),
    (200, 20): (18, 59.9),
}

# US wide-flange sections, AISC: d, bf, tw, tf, k(design) (inches). The name gives lb/ft.
_US_W: dict[str, tuple[float, float, float, float, float]] = {
    "W4x13": (4.16, 4.06, 0.280, 0.345, 0.595),
    "W5x19": (5.15, 5.03, 0.270, 0.430, 0.730),
    "W6x9": (5.90, 3.94, 0.170, 0.215, 0.465),
    "W6x15": (5.99, 5.99, 0.230, 0.260, 0.510),
    "W6x20": (6.20, 6.02, 0.260, 0.365, 0.615),
    "W6x25": (6.38, 6.08, 0.320, 0.455, 0.705),
    "W8x10": (7.89, 3.94, 0.170, 0.205, 0.505),
    "W8x18": (8.14, 5.25, 0.230, 0.330, 0.630),
    "W8x24": (7.93, 6.50, 0.245, 0.400, 0.794),
    "W8x31": (8.00, 8.00, 0.285, 0.435, 0.829),
    "W8x40": (8.25, 8.07, 0.360, 0.560, 0.954),
    "W10x12": (9.87, 3.96, 0.190, 0.210, 0.510),
    "W10x22": (10.2, 5.75, 0.240, 0.360, 0.660),
    "W10x33": (9.73, 7.96, 0.290, 0.435, 0.935),
    "W10x49": (10.0, 10.0, 0.340, 0.560, 1.06),
    "W12x14": (11.9, 3.97, 0.200, 0.225, 0.525),
    "W12x26": (12.2, 6.49, 0.230, 0.380, 0.680),
    "W12x40": (11.9, 8.01, 0.295, 0.515, 1.02),
    "W12x65": (12.1, 12.0, 0.390, 0.605, 1.20),
    "W14x22": (13.7, 5.00, 0.230, 0.335, 0.735),
    "W14x30": (13.8, 6.73, 0.270, 0.385, 0.785),
    "W14x90": (14.0, 14.5, 0.440, 0.710, 1.31),
    "W16x26": (15.7, 5.50, 0.250, 0.345, 0.747),
    "W16x31": (15.9, 5.53, 0.275, 0.440, 0.842),
    "W16x40": (16.0, 7.00, 0.305, 0.505, 0.907),
    "W18x35": (17.7, 6.00, 0.300, 0.425, 0.827),
    "W18x50": (18.0, 7.50, 0.355, 0.570, 0.972),
    "W21x44": (20.7, 6.50, 0.350, 0.450, 0.950),
    "W21x50": (20.8, 6.53, 0.380, 0.535, 1.04),
    "W24x55": (23.6, 7.01, 0.395, 0.505, 1.01),
    "W24x68": (23.7, 8.97, 0.415, 0.585, 1.09),
    "W24x76": (23.9, 8.99, 0.440, 0.680, 1.18),
    "W27x84": (26.7, 10.0, 0.460, 0.640, 1.24),
    "W30x90": (29.5, 10.4, 0.470, 0.610, 1.26),
    "W33x118": (32.9, 11.5, 0.550, 0.740, 1.44),
    "W36x135": (35.6, 12.0, 0.600, 0.790, 1.54),
    "W36x150": (35.9, 12.0, 0.625, 0.940, 1.69),
}

# US softwood lumber, PS 20: nominal inches -> dressed (dry) inches
_US_LUMBER_THICKNESS = {1: 0.75, 2: 1.5, 4: 3.5, 6: 5.5}
_US_LUMBER_WIDTH = {2: 1.5, 3: 2.5, 4: 3.5, 6: 5.5, 8: 7.25, 10: 9.25, 12: 11.25}

# Cold-formed studs and tracks (SSMA names): mils -> design thickness, inside bend radius (inches)
_CFS_THICKNESS: dict[int, tuple[float, float]] = {
    18: (0.0188, 0.0843),
    27: (0.0283, 0.0796),
    30: (0.0312, 0.0781),
    33: (0.0346, 0.0764),
    43: (0.0451, 0.0712),
    54: (0.0566, 0.0849),
    68: (0.0713, 0.1069),
    97: (0.1017, 0.1525),
    118: (0.1242, 0.1863),
}
# Stud flange code -> lip length (inches)
_CFS_LIP = {125: 0.1875, 137: 0.375, 162: 0.5, 200: 0.625, 250: 0.625, 300: 0.625, 350: 1.0}

_NAME_HELP = (
    "Known names: IPE 80-600, HEA/HEB 100-1000, HEM 100-600, UPE 80-400, UPN 80-300, "
    "'L 100x100x10' (mm) or 'L4x4x1/4' (in), 'SHS 100x5', 'RHS 200x100x8', 'CHS 114.3x5' (mm), "
    "'HSS6x6x1/4' or round 'HSS6.625x0.280' (in), common W shapes such as 'W8x31', "
    "studs '600S162-54' and tracks '600T125-54', a lipped channel 'C 150x50x15x1.5' (mm), "
    "US lumber '2x6', and 'RECT 45x195' (width x depth, mm). "
    "For any other section use an 'extrude' or 'sweep' shape with your own profile."
)


# ---------------------------------------------------------------------------
# Outlines
# ---------------------------------------------------------------------------


def _rounded(corners: list[_Corner]) -> list[Point2]:
    """Counter-clockwise outline of *corners* with each corner rounded to its own radius."""
    n = len(corners)
    lengths = [math.dist(corners[i][:2], corners[(i + 1) % n][:2]) for i in range(n)]
    tangent = [0.0] * n
    for i, (u, v, r) in enumerate(corners):
        if r <= 0.0:
            continue
        a, b = corners[i - 1], corners[(i + 1) % n]
        d1 = ((a[0] - u) / lengths[i - 1], (a[1] - v) / lengths[i - 1])
        d2 = ((b[0] - u) / lengths[i], (b[1] - v) / lengths[i])
        angle = math.acos(max(-1.0, min(1.0, d1[0] * d2[0] + d1[1] * d2[1])))
        tangent[i] = r / math.tan(angle / 2.0)
    for i in range(n):
        if tangent[i] + tangent[(i + 1) % n] > lengths[i] + 1e-9:
            raise ValueError("the walls are too thick for these outside sizes")

    out: list[Point2] = []
    for i, (u, v, r) in enumerate(corners):
        if r <= 0.0:
            out.append((u, v))
            continue
        a, b = corners[i - 1], corners[(i + 1) % n]
        t = tangent[i]
        p1 = (u + (a[0] - u) / lengths[i - 1] * t, v + (a[1] - v) / lengths[i - 1] * t)
        p2 = (u + (b[0] - u) / lengths[i] * t, v + (b[1] - v) / lengths[i] * t)
        mid = ((p1[0] + p2[0]) / 2.0 - u, (p1[1] + p2[1]) / 2.0 - v)
        k = math.hypot(r, t) / math.hypot(*mid)
        cu, cv = u + mid[0] * k, v + mid[1] * k
        start = math.atan2(p1[1] - cv, p1[0] - cu)
        turn = math.atan2(p2[1] - cv, p2[0] - cu) - start
        turn = (turn + math.pi) % (2.0 * math.pi) - math.pi
        steps = max(1, math.ceil(abs(math.degrees(turn)) / _ARC_STEP_DEG - 1e-9))
        for s in range(steps + 1):
            ang = start + turn * s / steps
            out.append((cu + r * math.cos(ang), cv + r * math.sin(ang)))
    return [p for i, p in enumerate(out) if math.dist(p, out[i - 1]) > 1e-6]


def _rect(b: float, h: float, r: float = 0.0, inset: float = 0.0) -> list[Point2]:
    x0, y0, x1, y1 = inset, inset, b - inset, h - inset
    if x1 <= x0 or y1 <= y0:
        raise ValueError("the walls are too thick for these outside sizes")
    return _rounded([(x0, y0, r), (x1, y0, r), (x1, y1, r), (x0, y1, r)])


def _i_section(h: float, b: float, tw: float, tf: float, r: float) -> list[Point2]:
    wl, wr = (b - tw) / 2.0, (b + tw) / 2.0
    return _rounded(
        [
            (0, 0, 0),
            (b, 0, 0),
            (b, tf, 0),
            (wr, tf, r),
            (wr, h - tf, r),
            (b, h - tf, 0),
            (b, h, 0),
            (0, h, 0),
            (0, h - tf, 0),
            (wl, h - tf, r),
            (wl, tf, r),
            (0, tf, 0),
        ]
    )


def _channel(
    h: float, b: float, tw: float, tf: float, r: float, toe: float = 0.0, slope: float = 0.0
) -> list[Point2]:
    root = tf + slope * (b / 2.0 - tw)
    tip = tf - slope * b / 2.0
    return _rounded(
        [
            (0, 0, 0),
            (b, 0, 0),
            (b, tip, toe),
            (tw, root, r),
            (tw, h - root, r),
            (b, h - tip, toe),
            (b, h, 0),
            (0, h, 0),
        ]
    )


def _angle(a: float, b: float, t: float, r: float = 0.0, toe: float = 0.0) -> list[Point2]:
    if t >= min(a, b):
        raise ValueError("the walls are too thick for these outside sizes")
    return _rounded([(0, 0, 0), (b, 0, 0), (b, t, toe), (t, t, r), (t, a, toe), (0, a, 0)])


def _cold_formed(h: float, b: float, lip: float, t: float, r: float) -> list[Point2]:
    """Cold-formed channel of constant thickness; ``lip=0`` gives a plain track."""
    ro = r + t
    if lip <= 0.0:
        return _rounded(
            [
                (0, 0, ro),
                (b, 0, 0),
                (b, t, 0),
                (t, t, r),
                (t, h - t, r),
                (b, h - t, 0),
                (b, h, 0),
                (0, h, ro),
            ]
        )
    if 2.0 * lip >= h:
        raise ValueError("the lips meet: lip must be less than half the depth")
    return _rounded(
        [
            (0, 0, ro),
            (b, 0, ro),
            (b, lip, 0),
            (b - t, lip, 0),
            (b - t, t, r),
            (t, t, r),
            (t, h - t, r),
            (b - t, h - t, r),
            (b - t, h - lip, 0),
            (b, h - lip, 0),
            (b, h, ro),
            (0, h, ro),
        ]
    )


def _circle(d: float, centre: float) -> list[Point2]:
    n = _ROUND_TUBE_SEGMENTS
    return [
        (
            centre + d / 2.0 * math.cos(2.0 * math.pi * i / n),
            centre + d / 2.0 * math.sin(2.0 * math.pi * i / n),
        )
        for i in range(n)
    ]


def _area(loop: list[Point2] | tuple[Point2, ...]) -> float:
    return 0.5 * sum(
        loop[i - 1][0] * loop[i][1] - loop[i][0] * loop[i - 1][1] for i in range(len(loop))
    )


def _make(
    name: str,
    standard: str,
    outline: list[Point2],
    b: float,
    h: float,
    *,
    holes: list[list[Point2]] | None = None,
    kg_per_m: float | None = None,
    scale: float = 1.0,
) -> Section:
    """Centre the outline on its ``b`` x ``h`` box and convert it to millimetres."""

    def place(loop: list[Point2]) -> tuple[Point2, ...]:
        return tuple(((u - b / 2.0) * scale, (v - h / 2.0) * scale) for u, v in loop)

    return Section(
        name=name,
        standard=standard,
        outline=place(outline),
        holes=tuple(place(hole) for hole in holes or []),
        width_mm=b * scale,
        depth_mm=h * scale,
        kg_per_m=kg_per_m,
    )


def _steel_mass(outline: list[Point2], holes: list[list[Point2]], scale: float = 1.0) -> float:
    net = abs(_area(outline)) - sum(abs(_area(hole)) for hole in holes)
    return net * scale * scale * _STEEL_KG_PER_MM2_M


# ---------------------------------------------------------------------------
# Name parsing
# ---------------------------------------------------------------------------

_NUM = r"(\d+(?:\.\d+)?(?:\+\d+/\d+)?|\d+/\d+|\.\d+)"


def _number(text: str) -> float:
    total = 0.0
    for part in text.split("+"):
        top, _, bottom = part.partition("/")
        if bottom and float(bottom) == 0.0:
            raise ValueError("a size has a zero denominator")
        total += float(top) / float(bottom) if bottom else float(top)
    if total <= 0.0:
        raise ValueError("every size must be greater than zero")
    return total


def _fmt(value: float) -> str:
    return f"{value:g}"


def _normalise(name: str) -> str:
    s = name.strip().upper().replace("×", "X").replace("*", "X")
    s = re.sub(r"(?<=\d)[ -]+(?=\d+/\d+)", "+", s)  # 3-1/2 and 3 1/2 -> 3+1/2
    s = re.sub(r"\s+", "", s).replace('"', "")
    return re.sub(r"^([A-Z]+)-(?=\d)", r"\1", s)  # IPE-200 -> IPE200


def _table_names() -> list[str]:
    names = [f"{family} {size}" for family, rows in _EU_I.items() for size in rows]
    names += [f"UPE {size}" for size in _EU_UPE] + [f"UPN {size}" for size in _EU_UPN]
    names += [f"L {_fmt(leg)}x{_fmt(leg)}x{_fmt(t)}" for leg, t in _EU_L]
    return names + list(_US_W)


def _nearest_sizes(size: int, sizes: dict[int, tuple[float, ...]], family: str) -> str:
    close = sorted(sorted(sizes, key=lambda s: abs(s - size))[:3])
    return ", ".join(f"{family} {s}" for s in close)


def _rolled(m: re.Match[str]) -> Section:
    if m.group("he"):
        family, size = "HE" + m.group("series"), int(m.group("he"))
    else:
        family, size = m.group("family"), int(m.group("size"))
    if family in _EU_I:
        rows = _EU_I[family]
        if size not in rows:
            raise ValueError(f"no such size; nearest are {_nearest_sizes(size, rows, family)}")
        h, b, tw, tf, r, mass = rows[size]
        outline, standard = _i_section(h, b, tw, tf, r), "EN 10365"
    elif family == "UPE":
        if size not in _EU_UPE:
            raise ValueError(f"no such size; nearest are {_nearest_sizes(size, _EU_UPE, family)}")
        h, b, tw, tf, r, mass = _EU_UPE[size]
        outline, standard = _channel(h, b, tw, tf, r), "EN 10365"
    else:
        if size not in _EU_UPN:
            raise ValueError(f"no such size; nearest are {_nearest_sizes(size, _EU_UPN, family)}")
        h, b, tw, tf, toe, mass = _EU_UPN[size]
        outline, standard = _channel(h, b, tw, tf, tf, toe, 0.08), "DIN 1026-1"
    return _make(f"{family} {size}", standard, outline, b, h, kg_per_m=float(mass))


def _wide_flange(m: re.Match[str]) -> Section:
    name = f"W{m.group(1)}x{m.group(2)}"
    if name not in _US_W:
        same_depth = [n for n in _US_W if n.startswith(f"W{m.group(1)}x")]
        if same_depth:
            raise ValueError(f"not in the table; W{m.group(1)} has {', '.join(same_depth)}")
        raise ValueError(f"not in the table; it has {', '.join(_US_W)}")
    d, bf, tw, tf, k = _US_W[name]
    mass = float(m.group(2)) * KG_PER_M_PER_LB_PER_FT
    outline = _i_section(d, bf, tw, tf, k - tf)
    return _make(name, "AISC", outline, bf, d, kg_per_m=mass, scale=MM_PER_INCH)


def _angle_section(m: re.Match[str]) -> Section:
    a, b, t = (_number(g) for g in m.groups())
    label = "x".join(g.replace("+", "-") for g in m.groups())
    if max(a, b) <= 12.0:  # US angles stop at 12 in; metric ones start at 20 mm
        outline = _angle(a, b, t)
        mass = _steel_mass(outline, [], MM_PER_INCH)
        return _make(f"L{label}", "AISC", outline, b, a, kg_per_m=mass, scale=MM_PER_INCH)
    row = _EU_L.get((a, t)) if a == b else None
    if row is not None:
        outline = _angle(a, b, t, row[0], row[0] / 2.0)
        return _make(f"L {label}", "EN 10056-1", outline, b, a, kg_per_m=row[1])
    outline = _angle(a, b, t)
    return _make(f"L {label}", "sharp corners", outline, b, a, kg_per_m=_steel_mass(outline, []))


def _tube(name: str, b: float, h: float, t: float) -> Section:
    # EN 10210-2 gives outside radius 1.5 t and inside radius 1.0 t for section properties
    outline, hole = _rect(b, h, 1.5 * t), _rect(b, h, t, t)
    mass = _steel_mass(outline, [hole])
    return _make(name, "EN 10210-2", outline, b, h, holes=[hole], kg_per_m=mass)


def _square_tube(m: re.Match[str]) -> Section:
    a, t = _number(m.group(1)), _number(m.group(3))
    if m.group(2) and _number(m.group(2)) != a:
        raise ValueError("SHS is square; use RHS for two different sides")
    return _tube(f"SHS {_fmt(a)}x{_fmt(a)}x{_fmt(t)}", a, a, t)


def _rect_tube(m: re.Match[str]) -> Section:
    h, b, t = (_number(g) for g in m.groups())
    return _tube(f"RHS {_fmt(h)}x{_fmt(b)}x{_fmt(t)}", b, h, t)


def _pipe(name: str, standard: str, d: float, wall: float, t: float, scale: float) -> Section:
    if 2.0 * t >= d:
        raise ValueError("the walls are too thick for these outside sizes")
    mass = math.pi * (d - wall) * wall * scale * scale * _STEEL_KG_PER_MM2_M
    holes = [_circle(d - 2.0 * t, d / 2.0)]
    outline = _circle(d, d / 2.0)
    return _make(name, standard, outline, d, d, holes=holes, kg_per_m=mass, scale=scale)


def _round_tube(m: re.Match[str]) -> Section:
    d, t = (_number(g) for g in m.groups())
    return _pipe(f"CHS {_fmt(d)}x{_fmt(t)}", "EN 10210-2", d, t, t, 1.0)


def _hss_round(m: re.Match[str]) -> Section:
    d, wall = (_number(g) for g in m.groups())
    label = "x".join(g.replace("+", "-") for g in m.groups())
    return _pipe(f"HSS{label}", "AISC", d, wall, 0.93 * wall, MM_PER_INCH)


def _hss_rect(m: re.Match[str]) -> Section:
    h, b, wall = (_number(g) for g in m.groups())
    label = "x".join(g.replace("+", "-") for g in m.groups())
    # AISC draws HSS with 0.93 of the nominal wall, but gives the weight of the nominal wall
    t = 0.93 * wall
    outline, hole = _rect(b, h, 2.0 * t), _rect(b, h, t, t)
    mass = _steel_mass(_rect(b, h, 2.0 * wall), [_rect(b, h, wall, wall)], MM_PER_INCH)
    return _make(
        f"HSS{label}", "AISC", outline, b, h, holes=[hole], kg_per_m=mass, scale=MM_PER_INCH
    )


def _ssma_inches(code: str) -> float:
    """SSMA codes cut eighths to hundredths: 362 is 3 5/8 in, 162 is 1 5/8 in."""
    value = int(code)
    eighths = math.ceil(value * 8 / 100)
    return eighths / 8.0 if eighths * 100 // 8 == value else value / 100.0


def _stud_or_track(m: re.Match[str]) -> Section:
    depth, kind, flange, mils = m.groups()
    if int(mils) not in _CFS_THICKNESS:
        raise ValueError(f"unknown thickness; use {', '.join(map(str, _CFS_THICKNESS))} mils")
    t, r = _CFS_THICKNESS[int(mils)]
    h, b, lip = _ssma_inches(depth), _ssma_inches(flange), 0.0
    if h <= 0.0 or b <= 0.0:
        raise ValueError("every size must be greater than zero")
    if kind == "S":
        if int(flange) not in _CFS_LIP:
            raise ValueError(f"unknown stud flange; use {', '.join(map(str, _CFS_LIP))}")
        lip = _CFS_LIP[int(flange)]
    else:
        h += 2.0 * t  # a track is named by its inside depth, so the stud fits into it
    outline = _cold_formed(h, b, lip, t, r)
    mass = _steel_mass(outline, [], MM_PER_INCH)
    name = f"{depth}{kind}{flange}-{int(mils)}"
    return _make(name, "SSMA", outline, b, h, kg_per_m=mass, scale=MM_PER_INCH)


def _metric_lipped(m: re.Match[str]) -> Section:
    h, b, lip, t = (_number(g) for g in m.groups())
    outline = _cold_formed(h, b, lip, t, t)
    name = "C " + "x".join(_fmt(v) for v in (h, b, lip, t))
    mass = _steel_mass(outline, [])
    return _make(name, "inside bend radius = t", outline, b, h, kg_per_m=mass)


def _lumber(m: re.Match[str]) -> Section:
    a, b = int(m.group(1)), int(m.group(2))
    if a not in _US_LUMBER_THICKNESS or b not in _US_LUMBER_WIDTH or b < a:
        raise ValueError(
            "not a US lumber size (1x, 2x, 4x or 6x, up to 12 wide); for millimetres use 'RECT 45x195'"
        )
    w, d = _US_LUMBER_THICKNESS[a], _US_LUMBER_WIDTH[b]
    return _make(f"{a}x{b}", "PS 20", _rect(w, d), w, d, scale=MM_PER_INCH)


def _rectangle(m: re.Match[str]) -> Section:
    b, h = (_number(g) for g in m.groups())
    return _make(f"RECT {_fmt(b)}x{_fmt(h)}", "plain rectangle", _rect(b, h), b, h)


_PARSERS: list[tuple[re.Pattern[str], Callable[[re.Match[str]], Section]]] = [
    (
        re.compile(
            r"(?:(?P<family>IPE|HEA|HEB|HEM|UPE|UPN)(?P<size>\d+)|HE(?P<he>\d+)(?P<series>[ABM]))"
        ),
        _rolled,
    ),
    (re.compile(r"W(\d+)X(\d+(?:\.\d+)?)"), _wide_flange),
    (re.compile(rf"L{_NUM}X{_NUM}X{_NUM}"), _angle_section),
    (re.compile(rf"SHS{_NUM}(?:X{_NUM})?X{_NUM}"), _square_tube),
    (re.compile(rf"RHS{_NUM}X{_NUM}X{_NUM}"), _rect_tube),
    (re.compile(rf"CHS{_NUM}X{_NUM}"), _round_tube),
    (re.compile(rf"HSS{_NUM}X{_NUM}X{_NUM}"), _hss_rect),
    (re.compile(rf"HSS{_NUM}X{_NUM}"), _hss_round),
    (re.compile(r"(\d{3,4})(S|T)(\d{3})-(\d{2,3})"), _stud_or_track),
    (re.compile(rf"C{_NUM}X{_NUM}X{_NUM}X{_NUM}"), _metric_lipped),
    (re.compile(r"(\d+)X(\d+)"), _lumber),
    (re.compile(rf"RECT{_NUM}X{_NUM}"), _rectangle),
]


@functools.lru_cache(maxsize=512)
def resolve_section(name: str) -> Section:
    """Return the section called *name*; raise ``ValueError`` with a usable hint if unknown."""
    key = _normalise(name)
    for pattern, parse in _PARSERS:
        match = pattern.fullmatch(key)
        if match:
            try:
                return parse(match)
            except ValueError as exc:
                raise ValueError(f"section {name!r}: {exc}") from None
    by_key = {_normalise(n): n for n in _table_names()}
    close = difflib.get_close_matches(key, by_key, n=3, cutoff=0.75)
    hint = f"Did you mean {', '.join(by_key[c] for c in close)}? " if close else ""
    raise ValueError(f"unknown section {name!r}. {hint}{_NAME_HELP}")
