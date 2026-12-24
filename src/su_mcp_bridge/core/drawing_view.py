"""core/drawing_view.py — Look at a drawing sheet, scan or CAD, and measure on it.

``drawing_read`` returns the text and lines that a file contains. A scan contains neither, and even
in a CAD file the meaning of a dimension is easier to see than to compute. So this module shows any
part of a sheet as a picture with a measured grid, and finds the straight lines in it.

Positions on a sheet are millimetres of paper from its top left corner. With a *calibration* (points
whose place in the building is known) they become millimetres of the building.
"""

from __future__ import annotations

import io
import math
import pathlib
from typing import Any

import numpy as np

_IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
_DEFAULT_DPI = 300.0
_MAX_PIXELS = 160_000_000


class Sheet:
    """One page of a drawing: its size on paper, and pixels of any part of it."""

    def __init__(self, path: str, page: int = 1) -> None:
        from PIL import Image

        self.path = pathlib.Path(path).expanduser()
        if not self.path.is_file():
            raise ValueError(f"File not found: {self.path}")
        kind = self.path.suffix.lower()
        self.page, self.notes = page, []
        self._pdf: Any = None
        if kind == ".pdf":
            try:
                import pypdfium2
            except ImportError as exc:
                raise ValueError(
                    "Showing a PDF page needs pypdfium2: pip install pypdfium2"
                ) from exc
            document = pypdfium2.PdfDocument(str(self.path))
            self._check_page(len(document))
            self._pdf = document[page - 1]
            self.width_mm, self.height_mm = (v / 72 * 25.4 for v in self._pdf.get_size())
            self.dpi = 400.0
        elif kind in _IMAGE_TYPES:
            limit, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, None
            try:
                image = Image.open(self.path)
                self._check_page(getattr(image, "n_frames", 1))
                image.seek(page - 1)
                if image.width * image.height > _MAX_PIXELS:
                    raise ValueError(f"The picture is too large: {image.width} x {image.height}")
                dpi = float(image.info.get("dpi", (0, 0))[0] or 0)
                self._image = image.convert("L")
            finally:
                Image.MAX_IMAGE_PIXELS = limit
            if dpi < 50:
                dpi = _DEFAULT_DPI
                self.notes.append(f"The file does not say its resolution; {dpi:g} dpi is assumed.")
            self.dpi = dpi
            self.width_mm = self._image.width / dpi * 25.4
            self.height_mm = self._image.height / dpi * 25.4
        else:
            raise ValueError(f"Not a PDF or picture: {self.path.name}")

    def _check_page(self, count: int) -> None:
        if not 1 <= self.page <= count:
            raise ValueError(f"page {self.page} does not exist; the file has {count}")

    def pixels(self, region: list[float] | None = None, dpi: float | None = None) -> np.ndarray:
        """Grey values of a region ``[left, top, right, bottom]`` in mm of paper."""
        from PIL import Image

        left, top, right, bottom = region or (0, 0, self.width_mm, self.height_mm)
        dpi = min(dpi or self.dpi, self.dpi) if self._pdf is None else dpi or self.dpi
        size = (
            max(1, round((right - left) / 25.4 * dpi)),
            max(1, round((bottom - top) / 25.4 * dpi)),
        )
        if size[0] * size[1] > _MAX_PIXELS:
            raise ValueError("The region is too large at this resolution")
        if self._pdf is not None:
            crop = (left, self.height_mm - bottom, self.width_mm - right, top)
            bitmap = self._pdf.render(
                scale=dpi / 72, crop=tuple(v / 25.4 * 72 for v in crop), grayscale=True
            )
            image = bitmap.to_pil().convert("L").resize(size)
        else:
            box = tuple(v / 25.4 * self.dpi for v in (left, top, right, bottom))
            full = min(box[0], box[1]) >= 0
            full = full and box[2] <= self._image.width and box[3] <= self._image.height
            if full:
                sample = Image.Resampling.BOX if dpi < self.dpi else Image.Resampling.NEAREST
                image = self._image.resize(size, sample, box=box)
            else:
                image = self._image.transform(
                    size, Image.Transform.EXTENT, box, Image.Resampling.BILINEAR, fillcolor=255
                )
        return np.asarray(image, dtype=np.uint8)


class Calibration:
    """Turns millimetres of paper into millimetres of the building, and back.

    ``points`` are pairs ``{"sheet": [x, y], "model": [u, v]}``. Two give scale, rotation and
    place. From three on (not in one line) each direction gets its own scale, which takes out the
    stretch of paper and scanner, and the remaining error is known. One point needs ``scale``.
    """

    def __init__(self, spec: dict[str, Any], sign: float = 1.0) -> None:
        if not isinstance(spec, dict) or not isinstance(spec.get("points"), list):
            raise ValueError('calibration needs {"points": [{"sheet": [x, y], "model": [u, v]}]}')
        try:
            sheet = np.array([p["sheet"] for p in spec["points"]], dtype=float).reshape(-1, 2)
            model = np.array([p["model"] for p in spec["points"]], dtype=float).reshape(-1, 2)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("every calibration point needs sheet [x, y] and model [u, v]") from exc
        if not (np.isfinite(sheet).all() and np.isfinite(model).all()):
            raise ValueError("calibration points must be finite numbers")
        sheet, model = sheet * (1, -1), model * (sign, 1)
        scale = spec.get("scale")
        if len(sheet) == 1:
            if isinstance(scale, bool) or not isinstance(scale, (int, float)) or scale <= 0:
                raise ValueError("one calibration point needs scale too, for example 48 for 1:48")
            linear = np.eye(2) * float(scale)
            offset = model[0] - linear @ sheet[0]
        elif len(sheet) >= 2:
            centre_s, centre_m = sheet.mean(0), model.mean(0)
            s, m = sheet - centre_s, model - centre_m
            spread = np.linalg.svd(s, compute_uv=False)
            if spread[0] < 1:
                raise ValueError("the calibration points lie on top of each other")
            if len(sheet) >= 3 and spread[1] > 0.05 * spread[0]:
                linear = np.linalg.lstsq(s, m, rcond=None)[0].T
            else:
                norm = (s**2).sum()
                a = (s * m).sum() / norm
                b = (s[:, 0] * m[:, 1] - s[:, 1] * m[:, 0]).sum() / norm
                linear = np.array([[a, -b], [b, a]])
            offset = centre_m - linear @ centre_s
        else:
            raise ValueError("calibration needs at least one point")
        if np.linalg.det(linear) <= 0:
            raise ValueError(
                "the calibration points do not fit together: they mirror the drawing. One of them "
                "is wrong, or sheet and model points are not in the same order"
            )
        self.linear, self.offset, self.sign = linear, offset, sign
        self.inverse = np.linalg.inv(linear)
        self.errors = np.linalg.norm(sheet @ linear.T + offset - model, axis=1)
        self.scale = float(np.sqrt(np.linalg.det(linear)))
        self.points = len(sheet)

    def to_view(self, sheet: np.ndarray) -> np.ndarray:
        return (np.asarray(sheet, dtype=float) * (1, -1)) @ self.linear.T + self.offset

    def to_sheet(self, view: np.ndarray) -> np.ndarray:
        return ((np.asarray(view, dtype=float) - self.offset) @ self.inverse.T) * (1, -1)

    def describe(self) -> dict[str, Any]:
        columns = np.linalg.norm(self.linear, axis=0)
        turn = math.degrees(math.atan2(self.linear[1, 0], self.linear[0, 0]))
        out = {
            "scale": round(self.scale, 3),
            "rotation_deg": round(turn, 3),
            "points": self.points,
        }
        if self.points >= 3:
            out["largest_point_error_mm"] = round(float(self.errors.max()), 1)
            out["point_errors_mm"] = [round(float(e), 1) for e in self.errors]
            out["stretch_percent"] = round(float(abs(columns[0] / columns[1] - 1) * 100), 2)
        return out


def _runs(ink: np.ndarray, gap: int, least: int) -> np.ndarray:
    """Runs of ink along the rows as (row, start, end); gaps up to *gap* pixels are closed."""
    padded = np.zeros((ink.shape[0], ink.shape[1] + 2), dtype=np.int8)
    padded[:, 1:-1] = ink
    step = np.diff(padded, axis=1)
    rows, starts = np.nonzero(step == 1)
    ends = np.nonzero(step == -1)[1]
    if not len(rows):
        return np.empty((0, 3), dtype=int)
    new = np.ones(len(rows), dtype=bool)
    new[1:] = (rows[1:] != rows[:-1]) | (starts[1:] - ends[:-1] > gap)
    first = np.flatnonzero(new)
    last = np.append(first[1:], len(rows)) - 1
    found = np.stack([rows[first], starts[first], ends[last]], axis=1)
    return found[found[:, 2] - found[:, 1] >= least]


def _straight_lines(ink: np.ndarray, least: int, gap: int) -> list[tuple[float, ...]]:
    """Nearly horizontal lines as (row at start, row at end, start, end, thickness), in pixels."""
    # A line that leans crosses the rows in short runs, so two rows are looked at together
    both = ink.copy()
    both[1:] |= ink[:-1]
    runs = _runs(both, gap, max(8, least // 6))
    if not len(runs):
        return []
    parent = np.arange(len(runs))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return int(i)

    begin = np.searchsorted(runs[:, 0], np.arange(ink.shape[0] + 2))
    for row in range(ink.shape[0] - 1):
        a0, a1, b1 = begin[row], begin[row + 1], begin[row + 2]
        if a0 == a1 or a1 == b1:
            continue
        here, below = runs[a0:a1], runs[a1:b1]
        near = (here[:, None, 1] <= below[None, :, 2] + gap) & (
            below[None, :, 1] <= here[:, None, 2] + gap
        )
        for i, j in np.argwhere(near):
            parent[root(a0 + i)] = root(a1 + j)
    roots = np.array([root(i) for i in range(len(runs))])
    lines = []
    for r in np.unique(roots):
        part = runs[roots == r]
        x0, x1 = part[:, 1].min(), part[:, 2].max()
        length = x1 - x0
        if length < least:
            continue
        weight = part[:, 2] - part[:, 1]
        thick = weight.sum() / length - 1  # one row was added above
        if thick > max(14, 0.12 * length):
            continue
        middle = (part[:, 1] + part[:, 2]) / 2
        level = part[:, 0] - 0.5
        spread = np.average((middle - np.average(middle, weights=weight)) ** 2, weights=weight)
        slope = 0.0
        if spread > (0.05 * length) ** 2:
            mean_x = np.average(middle, weights=weight)
            mean_y = np.average(level, weights=weight)
            slope = float(np.average((middle - mean_x) * (level - mean_y), weights=weight) / spread)
        at = np.average(level, weights=weight)
        centre = np.average(middle, weights=weight)
        if abs(slope) > 0.03:
            continue
        y0, y1 = at + slope * (x0 - centre), at + slope * (x1 - centre)
        lines.append((y0 + 0.5, y1 + 0.5, float(x0), float(x1), max(1.0, float(thick))))
    return lines


def find_lines(grey: np.ndarray, least: int, gap: int = 4) -> list[dict[str, Any]]:
    """Straight lines along the sheet in a picture, longest first, in pixels."""
    ink = grey < 128
    found = []
    for y0, y1, x0, x1, t in _straight_lines(ink, least, gap):
        found.append({"direction": "h", "ends": [[x0, y0], [x1, y1]], "thick": t})
    for x0, x1, y0, y1, t in _straight_lines(ink.T, least, gap):
        found.append({"direction": "v", "ends": [[x0, y0], [x1, y1]], "thick": t})
    found.sort(key=lambda f: -math.dist(*f["ends"]))
    return found


def _nice_step(span: float) -> float:
    step = 10 ** math.floor(math.log10(max(span, 1e-6) / 5))
    return next(step * f for f in (1, 2, 5, 10) if span / (step * f) <= 12)


def _font(size: int) -> Any:
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before 10.1
        return ImageFont.load_default()


def _draw_grid(image: Any, region: list[float], calibration: Calibration | None) -> float:
    """A labelled grid, in mm of the building when calibrated, else in mm of paper."""
    from PIL import ImageDraw

    draw, font = ImageDraw.Draw(image, "RGBA"), _font(15)
    left, top, right, bottom = region
    per_mm = image.width / (right - left)
    corners = np.array([[left, top], [right, top], [right, bottom], [left, bottom]])
    places = corners if calibration is None else calibration.to_view(corners)
    lo, hi = places.min(0), places.max(0)
    step = _nice_step(float((hi - lo).max()))

    def pixel(point: tuple[float, float]) -> tuple[float, float]:
        x, y = calibration.to_sheet(np.array([point]))[0] if calibration else point
        return (x - left) * per_mm, (y - top) * per_mm

    sign = calibration.sign if calibration else 1.0
    for axis in (0, 1):
        for n in range(math.ceil(lo[axis] / step), math.floor(hi[axis] / step) + 1):
            at = n * step
            a = (at, lo[1]) if axis == 0 else (lo[0], at)
            b = (at, hi[1]) if axis == 0 else (hi[0], at)
            p, q = pixel(a), pixel(b)
            strong = n == 0 and calibration is not None
            draw.line([p, q], fill=(220, 0, 120, 210 if strong else 90), width=2 if strong else 1)
            text = f"{at * (sign if axis == 0 else 1):g}"
            width = draw.textlength(text, font=font)
            x = (p[0] + q[0]) / 2 - width / 2 if axis == 0 else 3
            y = 2 if axis == 0 else (p[1] + q[1]) / 2 - 9
            draw.rectangle((x - 2, y, x + width + 2, y + 17), fill=(255, 255, 255, 220))
            draw.text((x, y), text, font=font, fill=(200, 0, 100, 255))
    return step


def check_region(region: Any, sheet: Sheet) -> list[float]:
    if region is None:
        return [0.0, 0.0, sheet.width_mm, sheet.height_mm]
    ok = isinstance(region, (list, tuple)) and len(region) == 4
    ok = ok and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in region)
    if not ok or not all(math.isfinite(v) for v in region):
        raise ValueError("region must be [left, top, right, bottom] in mm of paper")
    left, top, right, bottom = (float(v) for v in region)
    left, top = max(0.0, left), max(0.0, top)
    right, bottom = min(sheet.width_mm, right), min(sheet.height_mm, bottom)
    if right - left < 1 or bottom - top < 1:
        size = f"{sheet.width_mm:.0f} x {sheet.height_mm:.0f} mm"
        raise ValueError(f"region is empty or outside the sheet ({size})")
    return [left, top, right, bottom]


def save_png(image: Any, out_path: str) -> str:
    out = pathlib.Path(out_path).expanduser()
    if out.suffix.lower() != ".png":
        raise ValueError("out_path must end in .png")
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return str(out.resolve())


def png_bytes(image: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def drawing_view(
    path: str,
    *,
    page: int = 1,
    region: list[float] | None = None,
    calibration: dict[str, Any] | None = None,
    width: int = 1400,
    grid: bool = True,
    lines: bool = False,
    min_line_mm: float = 5.0,
    max_lines: int = 200,
    out_path: str = "",
) -> dict[str, Any]:
    """Show a part of a drawing sheet with a measured grid, and find its straight lines.

    The picture is returned as ``png_bytes``. See the module text for the units.
    """
    from PIL import Image

    try:
        if isinstance(width, bool) or not isinstance(width, int) or not 200 <= width <= 4000:
            raise ValueError("width must be a whole number from 200 to 4000")
        if isinstance(page, bool) or not isinstance(page, int):
            raise ValueError("page must be a whole number")
        if not isinstance(min_line_mm, (int, float)) or not min_line_mm >= 1:
            raise ValueError("min_line_mm must be 1 or more")
        fit = Calibration(calibration) if calibration is not None else None
        sheet = Sheet(path, page)
        area = check_region(region, sheet)
        dpi = width / (area[2] - area[0]) * 25.4
        if sheet._pdf is None and dpi > sheet.dpi:
            image = Image.fromarray(sheet.pixels(area))
            image = image.resize(
                (width, round(image.height * width / image.width)), Image.Resampling.LANCZOS
            )
        else:
            image = Image.fromarray(sheet.pixels(area, dpi))
        image = image.convert("RGB")
        result: dict[str, Any] = {
            "path": str(sheet.path.resolve()),
            "page": page,
            "sheet_mm": [round(sheet.width_mm, 1), round(sheet.height_mm, 1)],
            "resolution_dpi": round(sheet.dpi),
            "region": [round(v, 2) for v in area],
        }
        if grid:
            step = _draw_grid(image, area, fit)
            unit = "mm of the building" if fit else "mm of paper from the top left corner"
            result["grid"] = {"step": step, "unit": unit}
        if fit is not None:
            result["calibration"] = fit.describe()
        if lines:
            fine = min(sheet.dpi, 400.0)
            per_mm = fine / 25.4
            found = find_lines(sheet.pixels(area, fine), max(12, round(min_line_mm * per_mm)))
            result["line_count"] = len(found)
            result["lines"] = []
            for item in found[:max_lines]:
                ends = np.array(item["ends"]) / per_mm + area[:2]
                entry = {
                    "direction": item["direction"],
                    "from": ends[0].round(2).tolist(),
                    "to": ends[1].round(2).tolist(),
                    "thick_mm": round(item["thick"] / per_mm, 2),
                }
                if fit is not None:
                    real = (fit.to_view(ends) * (fit.sign, 1)).round(0)
                    entry["model_from"], entry["model_to"] = real[0].tolist(), real[1].tolist()
                result["lines"].append(entry)
        if sheet.notes:
            result["notes"] = sheet.notes
        if out_path:
            result["out_path"] = save_png(image, out_path)
        result["png_bytes"] = png_bytes(image)
        return result
    except (ValueError, OSError) as exc:
        return {"error": str(exc)}
