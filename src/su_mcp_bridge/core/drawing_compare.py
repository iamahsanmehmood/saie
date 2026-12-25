"""core/drawing_compare.py — Lay a model over a drawing sheet and measure how well it fits.

The edges of the model, seen as the drawing shows them (a floor plan or section is a cut, an
elevation shows the visible edges), are placed on the sheet with a calibration. For every piece of
an edge the nearest drawn line in the same direction is searched. This needs no text or vectors, so
scans work as well as CAD sheets.

A sheet full of hatching has a line near everything. So the same measurement is repeated with the
edges moved to wrong places: ``by_chance_percent`` says how much would match there. A result means
something only as far as it is above that.

A drawing is not more exact than its lines are thick: a pen line of 0.35 mm on a sheet at 1:100 is
35 mm of building. ``drawn_line_mm`` gives this thickness, and ``on_a_line_percent`` how much of the
model lies on a drawn line, within its thickness.

All this says nothing about what the model leaves out: a house without its stairs fits as well as
one with them. So the other way round, straight lines of the drawing inside the outline of the model
are searched for an edge along them, and what has none is listed under ``not_in_model``.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from su_mcp_bridge.core.drawing_view import (
    Calibration,
    Sheet,
    _draw_grid,
    _font,
    check_region,
    find_lines,
    png_bytes,
    save_png,
)
from su_mcp_bridge.core.file_check import _Body, _outline
from su_mcp_bridge.core.file_mode import (
    _build_unique_child_paths,
    _effective_tag,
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
    _rasterize_opaque,
    _resolve_view,
    _transform_points_mm,
)

_VIEWS = ("top", "bottom", "front", "back", "left", "right")
_LIMITS = (5, 10, 20, 50, 100)
_PIECE_MM = 1000.0
# Openings in the outer wall up to this width are bridged to tell inside from outside
_OPENING_MM = 5000.0
# A plan is cut about 1.2 m above the floor and shows what stands on it
_PLAN_DEPTH_MM = 1700.0
_MAX_DPI = 400.0
# Grey values below this are ink. CAD sheets draw what lies behind in pale grey, which is only
# looked at where no dark line is found: hatching is pale too.
_INK, _PALE_INK = 140, 200
# Pieces measured in wrong places, enough for a share that is right to about one percent
_CHANCE_PIECES = 2500


class _Part:
    """The triangles and hard edges of one placed definition, in view coordinates."""

    __slots__ = ("tag", "path", "tris", "edges", "closed")

    def __init__(
        self, tag: str, path: str, tris: np.ndarray, edges: np.ndarray, closed: bool
    ) -> None:
        self.tag, self.path, self.tris, self.edges, self.closed = tag, path, tris, edges, closed


def _collect(
    model: Any, basis: np.ndarray, only: set[str] | None, hide: set[str]
) -> tuple[list[_Part], set[str]]:
    meshes: dict[int, tuple[np.ndarray, np.ndarray, bool]] = {}
    parts: list[_Part] = []
    seen: set[str] = set()

    def local(defn: Any) -> tuple[np.ndarray, np.ndarray, bool]:
        if id(defn) not in meshes:
            mesh = _LocalDefMesh(defn)
            faces = ~np.asarray(mesh.face_hidden, dtype=bool)
            hard = ~np.asarray(mesh.edge_hidden, dtype=bool)
            tris, edges = np.empty((0, 3, 3)), np.empty((0, 2, 3))
            if len(mesh.face_tri_v0):
                corners = (mesh.face_tri_v0, mesh.face_tri_v1, mesh.face_tri_v2)
                tris = np.stack([np.asarray(c)[faces] for c in corners], axis=1)
            if len(mesh.edge_p0):
                ends = (mesh.edge_p0, mesh.edge_p1)
                edges = np.stack([np.asarray(e)[hard] for e in ends], axis=1)
            closed = len(tris) > 0 and bool(faces.all()) and _is_manifold_solid(defn)
            meshes[id(defn)] = (tris, edges, closed)
        return meshes[id(defn)]

    def place(points: np.ndarray, matrix: tuple[float, ...]) -> np.ndarray:
        if not len(points):
            return points
        world = np.asarray(_transform_points_mm(points.reshape(-1, 3), matrix), dtype=np.float64)
        return (world @ basis.T).reshape(points.shape)

    def walk(defn: Any, matrix: tuple[float, ...], tag: str, path: str) -> None:
        tris, edges, closed = local(defn)
        if len(tris) or len(edges):
            seen.add(tag.lower())
            if tag.lower() not in hide and (only is None or tag.lower() in only):
                name = path or "(loose geometry)"
                parts.append(_Part(tag, name, place(tris, matrix), place(edges, matrix), closed))
        for inst, child, child_path in _build_unique_child_paths(defn.instances, model, path):
            if getattr(inst, "hidden", False):
                continue
            child_tag = _effective_tag(_entity_tag_str(inst), tag)
            child_matrix = _multiply_matrices(matrix, _normalize_matrix(inst.matrix))
            walk(child, child_matrix, child_tag, child_path)

    walk(model.root, _IDENTITY_MAT, DEFAULT_TAG, "")
    return parts, seen


def _cut_shape(part: _Part, at: float) -> Any:
    """The cross-section of a closed part, or None."""
    import shapely

    height = part.tris[:, :, 2]
    if not height.min() < at < height.max():
        return None
    outline = _outline(_Body(part.tris, True), at)
    if not len(outline):
        return None
    lines = shapely.union_all(shapely.linestrings(outline))
    shape = None
    # Rings in rings: what lies in an odd number of them is material
    for ring in shapely.get_parts(shapely.polygonize(shapely.get_parts(lines))):
        point = shapely.point_on_surface(ring)
        a, b = outline[:, 0], outline[:, 1]
        rows = (a[:, 1] > point.y) != (b[:, 1] > point.y)
        a, b = a[rows], b[rows]
        cross = a[:, 0] + (point.y - a[:, 1]) / (b[:, 1] - a[:, 1]) * (b[:, 0] - a[:, 0])
        if (cross > point.x).sum() % 2:
            shape = ring if shape is None else shape.union(ring)
    return shape


def _cut_edges(parts: list[_Part], at: float) -> tuple[dict[str, np.ndarray], dict[str, Any], int]:
    """Outlines of what a plane cuts, as segments per tag; and the shapes, for the picture."""
    import shapely

    shapes: dict[str, list[Any]] = {}
    left_out = 0
    for part in parts:
        if not len(part.tris):
            continue
        height = part.tris[:, :, 2]
        if not height.min() < at < height.max():
            continue
        if not part.closed:
            left_out += 1
            continue
        shape = _cut_shape(part, at)
        if shape is not None:
            shapes.setdefault(part.tag, []).append(shape)
    segments, merged = {}, {}
    for tag, found in shapes.items():
        # Walls that touch are drawn as one: no line between them
        whole = shapely.union_all([s.buffer(0.6, join_style="mitre") for s in found])
        whole = whole.buffer(-0.6, join_style="mitre").simplify(0.5)
        pieces = []
        for polygon in shapely.get_parts(whole):
            for ring in (polygon.exterior, *polygon.interiors):
                points = np.asarray(ring.coords)
                pieces.append(np.stack([points[:-1], points[1:]], axis=1))
        if pieces:
            segments[tag], merged[tag] = np.concatenate(pieces), whole
    return segments, merged, left_out


def _visible_edges(
    parts: list[_Part], pixel_mm: float, only: set[str] | None
) -> dict[str, np.ndarray]:
    """The hard edges that can be seen along the view, as 2D segments per tag.

    With *only*, the other parts still hide what lies behind them.
    """
    tris = [p.tris for p in parts if len(p.tris)]
    if not tris:
        return {}
    points = np.concatenate(tris)
    lo = points.reshape(-1, 3).min(0) - 2 * pixel_mm
    hi = points.reshape(-1, 3).max(0) + 2 * pixel_mm
    size = np.ceil((hi - lo)[:2] / pixel_mm).astype(int) + 1
    if size[0] * size[1] > 60_000_000:
        factor = math.sqrt(size[0] * size[1] / 60_000_000)
        pixel_mm *= factor
        size = np.ceil((hi - lo)[:2] / pixel_mm).astype(int) + 1
    depth = np.full((size[1], size[0]), -np.inf, dtype=np.float32)
    colour = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    p = points.astype(np.float64)
    p[:, :, :2] = (p[:, :, :2] - lo[:2]) / pixel_mm
    p[:, :, 2] -= lo[2]
    q = p.astype(np.float32)
    _rasterize_opaque(
        *(q[:, i, k] for i in range(3) for k in range(3)),
        np.zeros((len(q), 3), dtype=np.uint8),
        depth,
        colour,
    )
    # The nearest surface beside an edge may lie in front of it by its slope within a pixel
    lowest = depth.copy()
    for axis in (0, 1):
        ahead, back = np.roll(lowest, 1, axis), np.roll(lowest, -1, axis)
        lowest = np.minimum(lowest, np.minimum(ahead, back))
    found: list[np.ndarray] = []
    tags: list[str] = []
    near: list[float] = []
    for part in parts:
        for a, b in part.edges:
            flat = math.dist(a[:2], b[:2])
            if flat < 1:
                continue
            count = max(2, int(flat / pixel_mm) + 1)
            share = (np.arange(count) + 0.5) / count
            line = a + (b - a) * share[:, None]
            col = np.clip(((line[:, 0] - lo[0]) / pixel_mm).astype(int), 0, size[0] - 1)
            row = np.clip(((line[:, 1] - lo[1]) / pixel_mm).astype(int), 0, size[1] - 1)
            seen = line[:, 2] - lo[2] >= lowest[row, col] - 2.0
            if not seen.any():
                continue
            step = np.diff(np.concatenate([[0], seen.astype(np.int8), [0]]))
            runs = np.stack([np.flatnonzero(step == 1), np.flatnonzero(step == -1)], axis=1)
            for first, last in runs:
                if last - first < 2 and count > 4:
                    continue
                ends = a[:2] + (b[:2] - a[:2]) * np.array([[first / count], [last / count]])
                found.append(ends)
                tags.append(part.tag)
                near.append(float(a[2] + b[2]))
    lines = _nearest_only(np.array(found), tags, np.array(near)) if found else {}
    return {t: ends for t, ends in lines.items() if only is None or t.lower() in only}


def _nearest_only(segments: np.ndarray, tags: list[str], near: np.ndarray) -> dict[str, np.ndarray]:
    """Each line once, for the nearest part that has it: parts often end in the same plane."""
    step = segments[:, 1] - segments[:, 0]
    back = (step[:, 0] < -1e-6) | ((np.abs(step[:, 0]) <= 1e-6) & (step[:, 1] < 0))
    segments = np.where(back[:, None, None], segments[:, ::-1], segments)
    step = segments[:, 1] - segments[:, 0]
    turn = step / np.linalg.norm(step, axis=1)[:, None]
    normal = np.stack([-turn[:, 1], turn[:, 0]], axis=1)
    beside = (segments[:, 0] * normal).sum(1).round().astype(int)
    angle = (np.arctan2(turn[:, 1], turn[:, 0]) * 1000).round().astype(int)
    lines: dict[tuple[int, int], list[int]] = {}
    for i in np.argsort(-near, kind="stable").tolist():
        lines.setdefault((int(angle[i]), int(beside[i])), []).append(i)
    out: dict[str, list[list[np.ndarray]]] = {}
    for rows in lines.values():
        first, along = segments[rows[0], 0], turn[rows[0]]
        taken: list[tuple[float, float]] = []
        mine: dict[str, list[tuple[float, float]]] = {}
        for i in rows:
            a, b = sorted(((segments[i] - first) @ along).tolist())
            left = [(a, b)]
            for c, d in taken:
                left = [
                    part
                    for x, y in left
                    for part in ((x, min(y, c)), (max(x, d), y))
                    if part[1] - part[0] > 0.5
                ]
            taken.append((a, b))
            mine.setdefault(tags[i], []).extend(left)
        for tag, spans in mine.items():
            joined: list[list[float]] = []
            for a, b in sorted(spans):
                if joined and a <= joined[-1][1] + 0.6:
                    joined[-1][1] = max(b, joined[-1][1])
                else:
                    joined.append([a, b])
            out.setdefault(tag, []).extend(
                [first + along * a, first + along * b] for a, b in joined
            )
    return {tag: np.array(ends) for tag, ends in out.items() if ends}


def _pieces(segments: np.ndarray, least: float) -> np.ndarray:
    """Edges cut into pieces of up to a metre; the short ones are left out."""
    out = []
    for a, b in segments:
        length = math.dist(a, b)
        if length < least:
            continue
        count = max(1, math.ceil(length / _PIECE_MM))
        at = np.linspace(0, 1, count + 1)[:, None]
        points = a + (b - a) * at
        out.append(np.stack([points[:-1], points[1:]], axis=1))
    return np.concatenate(out) if out else np.empty((0, 2, 2))


def _square(ink: np.ndarray, size: int, all_of_it: bool) -> np.ndarray:
    """Pixels whose surrounding square of 2 x size + 1 holds only ink, or else any ink."""
    out, width = ink, 2 * size + 1
    for axis in (0, 1):
        rows = np.moveaxis(out, axis, 0)
        seen = np.zeros((len(rows) + 2 * size, *rows.shape[1:]), dtype=bool)
        seen[size : size + len(rows)] = rows
        # What one pixel sees, then 2, 4, 8 ... from there onwards
        reach = 1
        while reach < width:
            step = min(reach, width - reach)
            seen = seen[:-step] & seen[step:] if all_of_it else seen[:-step] | seen[step:]
            reach += step
        out = np.moveaxis(seen, 0, axis)
    return out


class _DrawnLines:
    """The ink of a sheet region, with solid areas reduced to their outline."""

    def __init__(self, sheet: Sheet, region: list[float]) -> None:
        self.dpi = min(sheet.dpi, _MAX_DPI)
        grey = sheet.pixels(region, self.dpi)
        self.inks = [self._lines(grey < _INK)]
        if ((grey >= _INK) & (grey < _PALE_INK)).mean() > 0.002:
            self.inks.append(self._lines(grey < _PALE_INK))
        self.per_mm = self.dpi / 25.4
        self.region = region

    def _lines(self, ink: np.ndarray) -> np.ndarray:
        thick = max(2, round(0.4 / 25.4 * self.dpi))
        fill = _square(_square(ink, thick, True), thick, False) & ink
        return (ink & ~fill) | (fill & ~_square(fill, 1, True))

    def distances(
        self, pieces: np.ndarray, calibration: Calibration, reach_mm: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """Signed distance of every piece to the middle of the nearest line along it, and the
        thickness of that line; both nan when there is none.

        In mm of the building, positive to the left of the piece.
        """
        result = np.full(len(pieces), np.nan)
        thickness = np.full(len(pieces), np.nan)
        for ink in self.inks:
            missing = np.flatnonzero(np.isnan(result))
            if len(missing):
                found = self._distances(ink, pieces[missing], calibration, reach_mm)
                result[missing], thickness[missing] = found
        return result, thickness

    def _distances(
        self, ink: np.ndarray, pieces: np.ndarray, calibration: Calibration, reach_mm: float
    ) -> tuple[np.ndarray, np.ndarray]:
        corner = np.array(self.region[:2])
        step = calibration.scale / self.per_mm  # one pixel, in mm of the building
        offsets = np.arange(-math.ceil(reach_mm / step), math.ceil(reach_mm / step) + 1) * step
        along = np.linspace(0.04, 0.96, 60)[:, None]
        rows, cols = ink.shape
        result = np.full(len(pieces), np.nan)
        thickness = np.full(len(pieces), np.nan)
        for start in range(0, len(pieces), 256):
            block = pieces[start : start + 256]
            direction = block[:, 1] - block[:, 0]
            direction /= np.linalg.norm(direction, axis=1)[:, None]
            normal = np.stack([-direction[:, 1], direction[:, 0]], axis=1)
            points = block[:, None, 0] + (block[:, None, 1] - block[:, None, 0]) * along
            places = points[:, None] + normal[:, None, None] * offsets[None, :, None, None]
            pixel = (calibration.to_sheet(places.reshape(-1, 2)) - corner) * self.per_mm
            col, row = np.floor(pixel).astype(int).T
            inside = (col >= 1) & (col < cols - 1) & (row >= 1) & (row < rows - 1)
            hit = np.zeros(len(col), dtype=bool)
            c, r = col[inside], row[inside]
            # A line drawn by hand wavers, so the pixels beside it count too
            hit[inside] = ink[r, c] | ink[r - 1, c] | ink[r + 1, c] | ink[r, c - 1] | ink[r, c + 1]
            share = hit.reshape(len(block), len(offsets), -1).mean(2)
            for i, line in enumerate(share >= 0.8):
                if not line.any():
                    continue
                edges = np.diff(np.concatenate([[0], line.astype(np.int8), [0]]))
                first, last = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1) - 1
                centre = (offsets[first] + offsets[last]) / 2
                nearest = np.abs(centre).argmin()
                result[start + i] = centre[nearest]
                # the neighbouring pixels that count too make every line two pixels thicker
                width = (last - first + 1)[nearest] * step - 2 * calibration.scale / self.per_mm
                # half a pixel to either side is as near as a pixel can tell
                thickness[start + i] = max(width, 2 * calibration.scale / self.per_mm)
        return result, thickness


def _edges_below(parts: list[_Part], at: float) -> np.ndarray:
    """What a plan shows below the cut: all that stands on the floor, seen or not (hidden edges
    are often dashed), and what can be seen deeper down, such as a stair in its opening."""
    found, lower = [], []
    for part in parts:
        height = part.edges[:, :, 2]
        if len(part.edges):
            keep = (height.min(1) < at) & (height.max(1) > at - _PLAN_DEPTH_MM)
            found.append(part.edges[keep][:, :, :2])
        under = part.tris[part.tris[:, :, 2].max(1) < at] if len(part.tris) else part.tris
        edges = part.edges[height.max(1) < at] if len(part.edges) else part.edges
        lower.append(_Part(part.tag, part.path, under, edges, False))
    found += list(_visible_edges(lower, 10.0, None).values())
    return np.concatenate(found) if found else np.empty((0, 2, 2))


def _outline_of(
    parts: list[_Part], shapes: dict[str, Any], area: list[float], fit: Calibration, step: float
) -> np.ndarray:
    """Which places of the sheet lie on the model or in its rooms, one per *step* mm of paper."""
    from PIL import Image, ImageDraw

    size = [max(1, math.ceil((area[i + 2] - area[i]) / step)) for i in (0, 1)]
    image = Image.new("L", size, 0)
    draw = ImageDraw.Draw(image)

    def pixels(points: np.ndarray) -> np.ndarray:
        return (fit.to_sheet(points) - area[:2]) / step

    if shapes:
        import shapely

        # Doors and glass leave holes in the wall, not in the building
        whole = shapely.buffer(shapely.union_all(list(shapes.values())), _OPENING_MM / 2)
        whole = shapely.union_all([shapely.Polygon(p.exterior) for p in shapely.get_parts(whole)])
        for polygon in shapely.get_parts(shapely.buffer(whole, 50 - _OPENING_MM / 2)):
            if not polygon.is_empty:
                corners = pixels(np.asarray(polygon.exterior.coords))
                draw.polygon([tuple(p) for p in corners], fill=1)
    else:
        for part in parts:
            if len(part.tris):
                corners = pixels(part.tris[:, :, :2].reshape(-1, 2)).reshape(-1, 6)
                for triangle in corners.tolist():
                    draw.polygon(triangle, fill=1, outline=1)
    return np.asarray(image, dtype=bool)


def _not_in_model(
    sheet: Sheet,
    area: list[float],
    fit: Calibration,
    inside: np.ndarray,
    step: float,
    segments: np.ndarray,
    near_mm: float,
    least_mm: float,
) -> tuple[float, np.ndarray]:
    """Lines of the drawing without an edge of the model along them.

    Returns the length of all lines inside the outline of the model, and the pieces that are not
    in the model as ``(n, 2, 2)`` view coordinates.
    """
    dpi = min(sheet.dpi, _MAX_DPI)
    per_mm = dpi / 25.4
    # Letters are shorter than 5 mm of paper
    least = max(5.0, least_mm / fit.scale) * per_mm
    lines = find_lines(sheet.pixels(area, dpi), max(12, round(least)))
    ends = fit.to_sheet(segments.reshape(-1, 2)).reshape(-1, 2, 2) - area[:2]
    reach = near_mm / fit.scale
    total, missing = 0.0, []
    for axis, name in ((0, "h"), (1, "v")):
        span = ends[:, 1] - ends[:, 0]
        long = np.linalg.norm(span, axis=1)
        along = ends[(np.abs(span[:, 1 - axis]) <= 0.12 * long) & (long > 0)]
        low, high = np.sort(along[:, :, axis], axis=1).T if len(along) else (np.empty(0),) * 2
        beside = along[:, :, 1 - axis]
        for line in lines:
            if line["direction"] != name:
                continue
            a, b = (np.array(p) / per_mm for p in line["ends"])
            count = max(2, math.ceil(math.dist(a, b) / 0.5))
            share = (np.arange(count) + 0.5) / count
            places = a + (b - a) * share[:, None]
            col, row = (places / step).astype(int).T
            ok = (row < inside.shape[0]) & (col < inside.shape[1])
            here = np.zeros(count, dtype=bool)
            here[ok] = inside[row[ok], col[ok]]
            if not here.any():
                continue
            wide = reach + line["thick"] / per_mm / 2
            level = places[:, 1 - axis].mean()
            near = (
                (np.abs(beside.mean(1) - level) <= wide + 0.12 * (high - low) / 2)
                if len(along)
                else np.zeros(0, dtype=bool)
            )
            known = np.zeros(count, dtype=bool)
            for k in np.flatnonzero(near):
                known |= (places[:, axis] >= low[k] - reach) & (places[:, axis] <= high[k] + reach)
            piece = math.dist(a, b) / count
            total += here.sum() * piece
            step_at = np.diff(np.concatenate([[0], (here & ~known).astype(np.int8), [0]]))
            for first, last in zip(
                np.flatnonzero(step_at == 1), np.flatnonzero(step_at == -1), strict=True
            ):
                if (last - first) * piece * per_mm >= least:
                    missing.append([a + (b - a) * first / count, a + (b - a) * last / count])
    found = np.array(missing).reshape(-1, 2, 2) + area[:2]
    return total * fit.scale / 1000, fit.to_view(found.reshape(-1, 2)).reshape(-1, 2, 2)


def _places_of(pieces: np.ndarray, apart: float) -> list[dict[str, Any]]:
    """Lines close to each other are one thing: a bath, a stair. The longest first."""
    import shapely

    if not len(pieces):
        return []
    lines = shapely.linestrings(pieces)
    groups = shapely.get_parts(shapely.union_all(shapely.buffer(lines, apart / 2)))
    owner = shapely.STRtree(groups).query(shapely.centroid(lines), predicate="intersects")
    length = shapely.length(lines)
    out = []
    for g in np.unique(owner[1]):
        mine = owner[0][owner[1] == g]
        box = pieces[mine].reshape(-1, 2)
        out.append(
            {
                "lines": len(mine),
                "length_m": round(float(length[mine].sum()) / 1000, 1),
                "box": [box.min(0), box.max(0)],
            }
        )
    return sorted(out, key=lambda o: -o["length_m"])


def _shares(distance: np.ndarray, length: np.ndarray, limits: tuple[int, ...]) -> dict[str, float]:
    total = length.sum()
    near = np.nan_to_num(np.abs(distance), nan=np.inf)
    return {f"{n}": round(float(length[near <= n].sum() / total * 100), 1) for n in limits}


def _on_line(distance: np.ndarray, thick: np.ndarray, length: np.ndarray) -> float:
    on = np.nan_to_num(np.abs(distance) - thick / 2, nan=np.inf) <= 0
    return round(float(length[on].sum() / length.sum() * 100), 1)


def _middle(values: np.ndarray, weights: np.ndarray) -> float | None:
    if not len(values):
        return None
    order = np.argsort(values)
    total = np.cumsum(weights[order])
    return round(float(values[order][np.searchsorted(total, total[-1] / 2)]), 1)


def _picture(
    sheet: Sheet,
    region: list[float],
    calibration: Calibration,
    shapes: dict[str, Any],
    pieces: np.ndarray,
    distance: np.ndarray,
    good: float,
    width: int,
    missing: np.ndarray,
) -> Any:
    from PIL import Image, ImageDraw

    dpi = width / (region[2] - region[0]) * 25.4
    grey = sheet.pixels(region, min(dpi, sheet.dpi))
    size = (width, round(width * (region[3] - region[1]) / (region[2] - region[0])))
    base = Image.fromarray(grey).resize(size, Image.Resampling.LANCZOS).convert("RGB")
    base = Image.blend(base, Image.new("RGB", size, "white"), 0.45)
    corner, per_mm = np.array(region[:2]), width / (region[2] - region[0])

    def to_pixel(points: np.ndarray) -> list[tuple[float, float]]:
        return [tuple(p) for p in (calibration.to_sheet(points) - corner) * per_mm]

    import shapely

    for shape in shapes.values():
        for polygon in shapely.get_parts(shape):
            mask = Image.new("L", size, 0)
            inside = ImageDraw.Draw(mask)
            inside.polygon(to_pixel(np.asarray(polygon.exterior.coords)), fill=45)
            for hole in polygon.interiors:
                inside.polygon(to_pixel(np.asarray(hole.coords)), fill=0)
            base.paste((60, 120, 220), mask=mask)
    draw = ImageDraw.Draw(base, "RGBA")
    for (a, b), d in zip(pieces, distance, strict=True):
        near = abs(d) if d == d else math.inf
        colour = (0, 150, 70) if near <= good else (240, 140, 0) if near < math.inf else (220, 0, 0)
        draw.line(to_pixel(np.array([a, b])), fill=(*colour, 255), width=max(2, width // 700))
    for a, b in missing:
        draw.line(to_pixel(np.array([a, b])), fill=(150, 0, 220, 255), width=max(2, width // 700))
    _draw_grid(base, region, calibration)
    text = f"green: a drawn line within {good:g} mm   orange: farther   red: none found"
    text += "   violet: drawn, not in the model" if len(missing) else ""
    font = _font(16)
    draw.rectangle((6, size[1] - 28, 22 + draw.textlength(text, font=font), size[1] - 4), "white")
    draw.text((14, size[1] - 26), text, font=font, fill=(30, 30, 30))
    return base


def drawing_compare(
    drawing: str,
    model: str,
    calibration: dict[str, Any],
    *,
    page: int = 1,
    view: str = "top",
    cut_mm: float | None = None,
    tags: list[str] | None = None,
    hide_tags: list[str] | None = None,
    region: list[float] | None = None,
    good_mm: float = 20.0,
    reach_mm: float = 150.0,
    min_edge_mm: float = 150.0,
    max_results: int = 30,
    width: int = 1600,
    out_path: str = "",
) -> dict[str, Any]:
    """Measure how far the edges of a ``.skp`` model are from the lines of a drawing.

    The model points of *calibration* are ``[x, y]`` for a plan, ``[x, z]`` for front and back,
    ``[y, z]`` for left and right. The picture is returned as ``png_bytes``.
    """
    try:
        name = _resolve_view(view) if isinstance(view, str) else None
        if name is None or name[0] not in _VIEWS:
            raise ValueError(f"view must be one of {', '.join(_VIEWS)}")
        for label, value, low, high in (
            ("good_mm", good_mm, 0.1, 1000),
            ("reach_mm", reach_mm, 1, 2000),
            ("min_edge_mm", min_edge_mm, 10, 10000),
            ("width", width, 400, 6000),
            ("max_results", max_results, 1, 10000),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{label} must be a number")
            if not low <= value <= high:
                raise ValueError(f"{label} must be from {low} to {high}")
        if cut_mm is not None and (
            isinstance(cut_mm, bool) or not isinstance(cut_mm, (int, float))
        ):
            raise ValueError("cut_mm must be a number")
        canon, right, up, toward, label = name
        sign = float(right.sum())
        fit = Calibration(calibration, sign)
        sheet = Sheet(drawing, page)
        only = {t.strip().lower() for t in tags} if tags else None
        hide = {t.strip().lower() for t in hide_tags or []}
        resolved, _skp, parsed, error = _open_and_parse(model)
        if error is not None or parsed is None:
            return error or {"error": "Unable to parse .skp file."}
        basis = np.stack([right, up, toward])
        parts, seen = _collect(parsed, basis, only if cut_mm is not None else None, hide)
        notes = list(sheet.notes)
        unknown = sorted(((only or set()) | hide) - seen)
        if unknown:
            notes.append(f"No such tag in the model: {', '.join(unknown)}")
        shapes: dict[str, Any] = {}
        if cut_mm is not None:
            plane = float(cut_mm) * float(toward.sum()) + 0.0137  # beside faces at a round height
            edges, shapes, left_out = _cut_edges(parts, plane)
            if left_out:
                notes.append(f"{left_out} bodies that are not closed solids were not cut.")
        else:
            edges = _visible_edges(parts, max(2.0, min(10.0, good_mm / 3)), only)
        all_edges = edges
        edges = {tag: _pieces(s, float(min_edge_mm)) for tag, s in edges.items()}
        edges = {tag: s for tag, s in edges.items() if len(s)}
        if not edges:
            raise ValueError("Nothing of the model is in this view; check cut_mm, tags and view")
        pieces = np.concatenate(list(edges.values()))
        owner = np.repeat(list(edges), [len(s) for s in edges.values()])
        area = check_region(region, sheet)
        places = fit.to_sheet(pieces.reshape(-1, 2)).reshape(-1, 2, 2)
        inside = ((places >= area[:2]) & (places <= area[2:])).all((1, 2))
        if not inside.any():
            raise ValueError("The model lies outside the sheet region; check the calibration")
        outside = int((~inside).sum())
        pieces, owner, places = pieces[inside], owner[inside], places[inside]
        if region is None:
            room = 12.0
            lo, hi = places.min((0, 1)) - room, places.max((0, 1)) + room
            area = check_region([*lo, *hi], sheet)
        elif outside:
            notes.append(f"{outside} edge pieces lie outside the region and were not compared.")
        reach_paper = reach_mm / fit.scale + 1000 / fit.scale + 1
        wide = [area[0] - reach_paper, area[1] - reach_paper]
        wide += [area[2] + reach_paper, area[3] + reach_paper]
        lines = _DrawnLines(sheet, check_region(wide, sheet))
        distance, thick = lines.distances(pieces, fit, reach_mm)
        length = np.linalg.norm(pieces[:, 1] - pieces[:, 0], axis=1)

        # The same edges in wrong places show how much matches by chance
        random = np.random.default_rng(1)
        turn = (pieces[:, 1] - pieces[:, 0]) / length[:, None]
        normal = np.stack([-turn[:, 1], turn[:, 0]], axis=1)
        some = random.permutation(np.resize(np.arange(len(pieces)), _CHANCE_PIECES))
        move = random.uniform(2.2, 6.0, len(some)) * reach_mm
        move *= random.choice([-1, 1], len(some))
        wrong = pieces[some] + (normal[some] * move[:, None])[:, None]
        off, off_thick = lines.distances(wrong, fit, reach_mm)
        limits = tuple(n for n in _LIMITS if n <= reach_mm) or (int(reach_mm),)
        found = ~np.isnan(distance)
        shift = normal * np.nan_to_num(distance)[:, None]
        result: dict[str, Any] = {
            "drawing": str(sheet.path.resolve()),
            "model": str(resolved),
            "view": label if cut_mm is None else f"{label}, cut at {cut_mm:g} mm",
            "calibration": fit.describe(),
            "pixel_mm": round(fit.scale / lines.per_mm, 1),
            "edge_length_m": round(float(length.sum()) / 1000, 1),
            "drawn_line_mm": _middle(thick[found], length[found]),
            "on_a_line_percent": _on_line(distance, thick, length),
            "within_mm_percent": _shares(distance, length, limits),
            "by_chance_percent": {
                "on_a_line": _on_line(off, off_thick, length[some]),
                **_shares(off, length[some], limits),
            },
            "no_line_percent": round(float(length[~found].sum() / length.sum() * 100), 1),
            "median_mm": _middle(np.abs(distance[found]), length[found]),
        }
        if result["by_chance_percent"]["50"] > 25:
            notes.append(
                "This sheet has lines nearly everywhere, for example brick courses, so the "
                "percentages prove little. Look at the picture, or compare parts with tags."
            )
        moves = {}
        for axis, key in ((0, "horizontal"), (1, "vertical")):
            rows = found & (np.abs(normal[:, axis]) > 0.99)
            moves[key] = _middle(shift[rows, axis], length[rows])
        result["typical_shift_mm"] = moves
        by_tag = []
        for tag in edges:
            rows = owner == tag
            if rows.any():
                entry = {"tag": tag, "edge_length_m": round(float(length[rows].sum()) / 1000, 1)}
                entry["on_a_line_percent"] = _on_line(distance[rows], thick[rows], length[rows])
                entry["within_mm_percent"] = _shares(distance[rows], length[rows], limits)
                by_tag.append(entry)
        result["by_tag"] = sorted(by_tag, key=lambda t: -t["edge_length_m"])
        size = np.nan_to_num(np.abs(distance), nan=np.inf)
        worst = [i for i in np.lexsort((-length, -size)) if size[i] > good_mm]
        result["off_count"] = len(worst)
        flip = np.array([sign, 1.0])
        result["off"] = [
            {
                "tag": str(owner[i]),
                "from": (pieces[i, 0] * flip).round(0).tolist(),
                "to": (pieces[i, 1] * flip).round(0).tolist(),
                "distance_mm": round(float(size[i]), 1) if found[i] else None,
                "move_mm": (shift[i] * flip).round(0).tolist() if found[i] else None,
            }
            for i in worst[: int(max_results)]
        ]
        if notes:
            result["notes"] = notes
        drawn, missing = 0.0, np.empty((0, 2, 2))
        if only is None:
            step = max(0.25, 20 / fit.scale)
            outline = _outline_of(parts, shapes, area, fit, step)
            every = np.concatenate(list(all_edges.values()))
            if cut_mm is not None:
                every = np.concatenate([every, _edges_below(parts, plane)])
            drawn, missing = _not_in_model(
                sheet, area, fit, outline, step, every, float(good_mm), float(min_edge_mm)
            )
            share = np.linalg.norm(missing[:, 1] - missing[:, 0], axis=1).sum() / 1000
            result["drawn_line_m"] = round(drawn, 1)
            result["not_in_model_percent"] = round(float(share) / drawn * 100, 1) if drawn else 0.0
            places = _places_of(missing, 300.0)
            result["not_in_model_count"] = len(places)
            result["not_in_model"] = [
                {
                    "lines": p["lines"],
                    "length_m": p["length_m"],
                    "from": np.minimum(*(c * flip for c in p["box"])).round(0).tolist(),
                    "to": np.maximum(*(c * flip for c in p["box"])).round(0).tolist(),
                }
                for p in places[: int(max_results)]
            ]
        picture = _picture(sheet, area, fit, shapes, pieces, distance, good_mm, int(width), missing)
        if out_path:
            result["out_path"] = save_png(picture, out_path)
        result["png_bytes"] = png_bytes(picture)
        return result
    except (ValueError, OSError) as exc:
        return {"error": str(exc)}
