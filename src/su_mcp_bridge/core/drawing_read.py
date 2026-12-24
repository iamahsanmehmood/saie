"""core/drawing_read.py — Offline architectural & structural drawing reader (PDF & DXF).

Reads construction drawing files directly from disk without running SketchUp:
- **PDF** (via ``pypdf``): per-page text, extracted dimension strings, scale notes,
  title-block fields, sheet index / drawing list entries, and PDF vector line segments
  (from ``m``/``l``/``re``/``h`` + ``q``/``Q``/``cm`` graphics-state operators) when
  the PDF contains vector CAD geometry.
- **DXF** (via ``ezdxf``): modelspace layers, lines, polylines (``LWPOLYLINE`` /
  ``POLYLINE``), ``DIMENSION`` entities (overrides + actual measurements), block
  definitions & placed ``INSERT`` references (with ``ATTRIB`` values), ``TEXT`` /
  ``MTEXT`` annotations, layout tab names, extents, title-block fields, scale notes,
  and dimension strings.

Scope boundary:
    Read-only extraction only. Never modifies input files, never generates framing or
    sizes structural members.
"""

from __future__ import annotations

import contextlib
import math
import pathlib
import re
from typing import Any

# 1 PDF user-space point = 1/72 inch = 25.4/72 mm
_PT_TO_MM = 25.4 / 72.0

_INSUNITS_MAP: dict[int, str] = {
    0: "unitless",
    1: "in",
    2: "ft",
    3: "mi",
    4: "mm",
    5: "cm",
    6: "m",
    7: "km",
    8: "uin",
    9: "mil",
    10: "yd",
    14: "dm",
}

_STANDARD_PAPER_SIZES_MM: tuple[tuple[str, float, float], ...] = (
    ("A0", 841.0, 1189.0),
    ("A1", 594.0, 841.0),
    ("A2", 420.0, 594.0),
    ("A3", 297.0, 420.0),
    ("A4", 210.0, 297.0),
    ("Letter", 215.9, 279.4),
    ("Legal", 215.9, 355.6),
    ("Tabloid", 279.4, 431.8),
    ("ARCH C", 457.2, 609.6),
    ("ARCH D", 609.6, 914.4),
    ("ARCH E", 914.4, 1219.2),
)

# ---------------------------------------------------------------------------
# Shared text/title-block/scale/dimension extraction helpers
# ---------------------------------------------------------------------------

_METRIC_SCALES = frozenset(
    (1, 2, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 750)
    + (1000, 1250, 1500, 2000, 2500, 5000, 10000)
)
# Work limit per page for pypdf. Its default of 2 million refuses large CAD sheets.
_MAX_PAGE_TOKENS = 30_000_000
# Letters higher than this on paper are not the number in a title block
_MAX_SHEET_NUMBER_HEIGHT_MM = 15.0
_RATIO_RE = re.compile(r"(?i)\b1\s*:\s*(\d{1,5})[A-Z]?\b")

_SCALE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Imperial architectural scale e.g. 1/4" = 1'-0", 3/16" = 1'-0"
    re.compile(r'(?i)\b\d+(?:/\d+)?\s*"\s*=\s*1\s*\'\s*-?\s*0\s*"'),
    # Explicit NTS / Not To Scale / As Shown when preceded by Scale
    re.compile(r"(?i)\bscale\s*[:=]?\s*(?:n\.?t\.?s\.?|not\s+to\s+scale|as\s+shown)\b"),
    re.compile(r"(?i)\bnot\s+to\s+scale\b"),
)

_NUM_RE = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"

_DIMENSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Paired dimensions e.g. 1200 x 1200 mm, 90 x 45 mm, 6000 x 4000
    (
        "pair",
        re.compile(
            rf"(?i)\b{_NUM_RE}\s*[x×]\s*{_NUM_RE}"
            r"(?:\s*(?:mm|cm|m|in|ft)\b)?"
        ),
    ),
    # Feet-inches e.g. 12'-6", 8'-0", 10'-3 1/2"
    (
        "imperial_ft_in",
        re.compile(r'\b\d+\s*\'\s*-?\s*\d+(?:\s+\d+/\d+)?\s*"'),
    ),
    # On-center / spacing e.g. 600 mm o.c., @ 400 mm, @ 600 mm o.c., 16" o.c., 600 c/c
    (
        "spacing",
        re.compile(
            r'(?i)(?:@\s*\d+(?:\.\d+)?\s*(?:mm|cm|m|in|")(?:\s*(?:o\.?c\.?|c/c|crs\b|centers?\b))?'
            r'|\b\d+(?:\.\d+)?\s*(?:mm|cm|m|in|")\s*(?:o\.?c\.?|c/c|crs\b|centers?\b))'
        ),
    ),
    # Explicit linear metric / inch values e.g. 4800 mm, 4,800 mm, 2.70 m, 150 cm, 3-1/2"
    (
        "linear",
        re.compile(
            rf"(?i)\b{_NUM_RE}\s*(?:mm|cm|m)\b"
            r'|\b\d+(?:-\d+/\d+)?\s*"'
        ),
    ),
    # Datum / elevation levels e.g. FFL +0.000, CLG +2700, TOS 0.000, RL 102.50
    (
        "level",
        re.compile(
            r"(?i)\b(?:FFL|SSL|TOS|TOW|CLG|RL|EL\.?)\s*[=:]?\s*[+-]?\d+(?:\.\d+)?(?:\s*(?:mm|m))?\b"
        ),
    ),
    # Pitch / slope e.g. 30°, 22.5 deg, 6:12 pitch
    (
        "pitch",
        re.compile(r"(?i)\b\d+(?:\.\d+)?\s*(?:°|deg(?:rees?)?)\b|\b\d{1,2}\s*:\s*12\b"),
    ),
)

_SHEET_ID_RE = re.compile(r"[A-Z]{1,2}[-.]?\d{2,4}[A-Z]?")
_SHEET_INDEX_LINE_RE = re.compile(
    r"^\s*([A-Z]{1,2}[-.]?\d{2,4}[A-Z]?)\s*(?:[-–—:|]|\s{2,})\s*([A-Za-z][^\n]{2,90})$"
)


def _guess_paper_size(w_mm: float, h_mm: float, tol_mm: float = 8.0) -> str | None:
    lo, hi = min(w_mm, h_mm), max(w_mm, h_mm)
    for name, sw, sh in _STANDARD_PAPER_SIZES_MM:
        if abs(lo - sw) <= tol_mm and abs(hi - sh) <= tol_mm:
            orient = "landscape" if w_mm >= h_mm else "portrait"
            return f"{name} ({orient})"
    return None


def _metric_scale(match: re.Match[str]) -> str | None:
    """The scale in a ratio such as ``1:50``.

    Many PDFs print the scale right beside the number of the drawing, and the text then reads
    ``1:1001`` for drawing 1 at 1:100, or ``1:10G`` for drawing G at 1:10.
    """
    digits = match.group(1)
    if int(digits) in _METRIC_SCALES:
        return f"1:{digits}"
    # Three digits or more, so that a ramp of 1:12 stays a slope
    for label_length in (1, 2):
        scale = digits[:-label_length]
        if len(scale) > 1 and int(scale) in _METRIC_SCALES:
            return f"1:{scale}"
    return None


def _extract_scale_notes(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for m in _RATIO_RE.finditer(text):
        ratio = _metric_scale(m)
        if ratio is not None and ratio not in seen:
            seen.add(ratio)
            found.append(ratio)
    for pat in _SCALE_PATTERNS:
        for m in pat.finditer(text):
            val = " ".join(m.group(0).split())
            key = val.lower()
            if key not in seen:
                seen.add(key)
                found.append(val)
    return found


def _extract_dimension_strings(text: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for kind, pat in _DIMENSION_PATTERNS:
        for m in pat.finditer(text):
            raw = " ".join(m.group(0).split())
            # Ignore stray tiny matches like "0 m" inside unrelated tokens
            key = raw.lower()
            if key in seen:
                continue
            seen.add(key)
            entry: dict[str, Any] = {"raw": raw, "kind": kind}
            # Parse simple single metric linear values into mm for convenience
            if kind == "linear":
                mm_match = re.match(rf"(?i)^({_NUM_RE})\s*(mm|cm|m)$", raw)
                if mm_match:
                    num = float(mm_match.group(1).replace(",", ""))
                    unit = mm_match.group(2).lower()
                    mult = {"mm": 1.0, "cm": 10.0, "m": 1000.0}[unit]
                    entry["value_mm"] = round(num * mult, 3)
            results.append(entry)
    return results


def _sheet_number_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        i
        for i in items
        if i["height_mm"] <= _MAX_SHEET_NUMBER_HEIGHT_MM and _SHEET_ID_RE.fullmatch(i["text"])
    ]


def _sheet_numbers_by_place(
    candidates: dict[int, list[dict[str, Any]]], tol_mm: float = 3.0
) -> dict[int, str]:
    """Sheet numbers from the one place that holds a different number on every sheet.

    The title block sits at the same place on every sheet of a set. Needs three sheets or more.
    """
    best: dict[int, str] = {}
    places = [i for ids in candidates.values() for i in ids]
    for place in places if len(candidates) > 2 else []:
        found: dict[int, str] = {}
        for page, ids in candidates.items():
            here = [
                i["text"]
                for i in ids
                if abs(i["x"] - place["x"]) <= tol_mm
                and abs(i["y"] - place["y"]) <= tol_mm
                and abs(i["height_mm"] - place["height_mm"]) <= 0.1
            ]
            if len(set(here)) == 1:
                found[page] = here[0]
        if len(found) > len(best) and len(set(found.values())) == len(found):
            best = found
    return best if len(best) > 2 and len(best) > len(candidates) / 2 else {}


def _large_pages_allowed() -> Any:
    """Let pypdf read sheets above its default work limit, for this call only."""
    try:
        from pypdf import apply_configuration, get_configuration
    except ImportError:  # older pypdf without this setting
        return contextlib.nullcontext()
    if not hasattr(get_configuration(), "stream_parsing_work_maximum_count"):
        return contextlib.nullcontext()
    return apply_configuration(stream_parsing_work_maximum_count=_MAX_PAGE_TOKENS)


def _extract_title_block(
    lines: list[str], full_text: str, items: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Extract common architectural/structural title block fields from text lines.

    ``items`` (texts with position and size) finds a sheet number that has no label beside it.
    """
    tb: dict[str, Any] = {}

    # Explicit labelled patterns first
    label_specs: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("project", re.compile(r"(?i)^\s*project\s*[:\-]\s*(.+)$")),
        (
            "sheet_number",
            re.compile(
                r"(?i)^\s*(?:sheet(?:\s*no\.?|\s*number)?|dwg(?:\s*no\.?)?)\s*[:\-]\s*([A-Z]{1,2}[-.]?\d{2,4}[A-Z]?)\b"
            ),
        ),
        (
            "sheet_title",
            re.compile(r"(?i)^\s*(?:sheet\s*title|drawing\s*title|title)\s*[:\-]\s*(.+)$"),
        ),
        ("scale", re.compile(r"(?i)^\s*scale\s*[:\-]\s*(.+)$")),
        ("revision", re.compile(r"(?i)^\s*(?:rev(?:ision)?)\s*[:\-]\s*([A-Za-z0-9._-]+)")),
        ("date", re.compile(r"(?i)^\s*date\s*[:\-]\s*([0-9A-Za-z/\-., ]{4,25})")),
    )

    for line in lines:
        s = line.strip()
        if not s:
            continue
        # Handle combined header line like "SHEET A-101 — GROUND FLOOR PLAN"
        m_hdr = re.match(
            r"(?i)^\s*sheet\s+([A-Z]{1,2}[-.]?\d{2,4}[A-Z]?)\s*[-–—:|]\s*(.+)$",
            s,
        )
        if m_hdr:
            tb.setdefault("sheet_number", m_hdr.group(1).upper())
            tb.setdefault("sheet_title", m_hdr.group(2).strip())
            continue

        for field, pat in label_specs:
            if field in tb:
                continue
            m = pat.search(s)
            if m:
                val = m.group(1).strip()
                # Strip trailing sibling field if multiple fields share one PDF line
                val = re.split(r"\s{2,}(?:scale|rev|date|sheet|project)\s*[:\-]", val, flags=re.I)[
                    0
                ].strip()
                if field == "scale":
                    ratio = _RATIO_RE.search(val)
                    if ratio is not None:
                        val = _metric_scale(ratio) or val
                if val:
                    tb[field] = val

    # Fallback inline search inside full_text for fields sharing a single line
    if "sheet_number" not in tb:
        m = re.search(
            r"(?i)\b(?:sheet(?:\s*no\.?)?|dwg(?:\s*no\.?)?)\s*[:#\-]?\s*([A-Z]{1,2}[-.]?\d{2,4}[A-Z]?)\b",
            full_text,
        )
        if m:
            tb["sheet_number"] = m.group(1).upper()
    if "sheet_number" not in tb and items:
        # A title block shows the number of the sheet larger than any reference to other sheets
        ids = _sheet_number_candidates(items)
        if ids:
            largest = max(i["height_mm"] for i in ids)
            names = {i["text"] for i in ids if i["height_mm"] > 0.95 * largest}
            if len(names) == 1:
                tb["sheet_number"] = names.pop()
    if "scale" not in tb:
        scales = _extract_scale_notes(full_text)
        if scales:
            tb["scale"] = scales[0]
    if "revision" not in tb:
        # On the same line, and never a word: headings such as "REVISION" stand above others
        m = re.search(
            r"(?<!\()\b(?i:rev(?:ision)?)\.?[ \t]*[:#\-]?[ \t]*([A-Z]{0,2}\d{1,3}|[A-Z])\b",
            full_text,
        )
        if m:
            tb["revision"] = m.group(1)

    return tb


def _extract_sheet_index_entries(lines: list[str]) -> list[dict[str, str]]:
    """Detect explicit drawing-list / sheet-index lines such as ``A-101 — Floor Plan``."""
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for line in lines:
        s = line.strip()
        m = _SHEET_INDEX_LINE_RE.match(s)
        if not m:
            continue
        code = m.group(1).upper()
        title = m.group(2).strip()
        # Exclude pure scale/dimension-like prefixes or duplicate entries
        if code in seen or len(title) < 3:
            continue
        # Require at least one architectural/engineering sheet prefix letter
        if not re.match(r"^[AGSCMEPFLTD][-.]?\d{2,4}[A-Z]?$", code):
            continue
        seen.add(code)
        entries.append({"sheet_number": code, "sheet_title": title})
    return entries


# ---------------------------------------------------------------------------
# PDF vector line extractor (pure pypdf ContentStream)
# ---------------------------------------------------------------------------


def _mat_mul(
    m1: tuple[float, float, float, float, float, float],
    m2: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    """Multiply two 2D PDF affine matrices [a, b, c, d, e, f] (row-vector convention)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def _apply_ctm(
    ctm: tuple[float, float, float, float, float, float], x: float, y: float
) -> tuple[float, float]:
    a, b, c, d, e, f = ctm
    return (a * x + c * y + e, b * x + d * y + f)


def _extract_pdf_page_vectors(
    page: Any,
    reader: Any,
    *,
    max_entities: int,
) -> tuple[list[dict[str, Any]], int, dict[str, Any] | None]:
    """Parse PDF path operators (``m``, ``l``, ``re``, ``h``) into line segments in mm."""
    from pypdf.generic import ContentStream

    contents = page.get_contents()
    if contents is None:
        return [], 0, None

    stream = ContentStream(contents, reader)
    ctm: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    stack: list[tuple[float, float, float, float, float, float]] = []

    sub_start: tuple[float, float] | None = None
    cur_pt: tuple[float, float] | None = None
    pending_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []

    all_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []

    paint_ops = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
    close_and_paint = {b"s", b"b", b"b*"}

    for operands, operator in stream.operations:
        op = operator if isinstance(operator, bytes) else str(operator).encode("ascii", "ignore")
        if op == b"q":
            stack.append(ctm)
        elif op == b"Q":
            if stack:
                ctm = stack.pop()
        elif op == b"cm" and len(operands) == 6:
            try:
                m = tuple(float(v) for v in operands)
                ctm = _mat_mul(m, ctm)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                pass
        elif op == b"m" and len(operands) >= 2:
            try:
                pt = _apply_ctm(ctm, float(operands[0]), float(operands[1]))
                sub_start = pt
                cur_pt = pt
            except (TypeError, ValueError):
                pass
        elif op == b"l" and len(operands) >= 2:
            try:
                pt = _apply_ctm(ctm, float(operands[0]), float(operands[1]))
                if cur_pt is not None:
                    pending_segs.append((cur_pt, pt))
                cur_pt = pt
            except (TypeError, ValueError):
                pass
        elif op == b"h":
            if cur_pt is not None and sub_start is not None and cur_pt != sub_start:
                pending_segs.append((cur_pt, sub_start))
                cur_pt = sub_start
        elif op == b"re" and len(operands) == 4:
            try:
                x0, y0, w, h = (float(v) for v in operands)
                p0 = _apply_ctm(ctm, x0, y0)
                p1 = _apply_ctm(ctm, x0 + w, y0)
                p2 = _apply_ctm(ctm, x0 + w, y0 + h)
                p3 = _apply_ctm(ctm, x0, y0 + h)
                pending_segs.extend([(p0, p1), (p1, p2), (p2, p3), (p3, p0)])
                sub_start = p0
                cur_pt = p0
            except (TypeError, ValueError):
                pass
        elif op in paint_ops:
            if (
                op in close_and_paint
                and cur_pt is not None
                and sub_start is not None
                and cur_pt != sub_start
            ):
                pending_segs.append((cur_pt, sub_start))
            all_segs.extend(pending_segs)
            pending_segs = []
            sub_start = None
            cur_pt = None
        elif op == b"n":
            pending_segs = []
            sub_start = None
            cur_pt = None

    if not all_segs:
        return [], 0, None

    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    valid_segs: list[dict[str, Any]] = []
    total_count = 0

    for (x1_pt, y1_pt), (x2_pt, y2_pt) in all_segs:
        x1, y1 = x1_pt * _PT_TO_MM, y1_pt * _PT_TO_MM
        x2, y2 = x2_pt * _PT_TO_MM, y2_pt * _PT_TO_MM
        length = math.hypot(x2 - x1, y2 - y1)
        if length < 1e-4:
            continue
        total_count += 1
        min_x = min(min_x, x1, x2)
        min_y = min(min_y, y1, y2)
        max_x = max(max_x, x1, x2)
        max_y = max(max_y, y1, y2)
        if len(valid_segs) < max_entities:
            valid_segs.append(
                {
                    "start_mm": [round(x1, 3), round(y1, 3)],
                    "end_mm": [round(x2, 3), round(y2, 3)],
                    "length_mm": round(length, 3),
                }
            )

    if total_count == 0:
        return [], 0, None

    bounds = {
        "min_mm": [round(min_x, 3), round(min_y, 3)],
        "max_mm": [round(max_x, 3), round(max_y, 3)],
        "size_mm": [round(max_x - min_x, 3), round(max_y - min_y, 3)],
    }
    return valid_segs, total_count, bounds


def _page_text(page: Any) -> tuple[str, list[dict[str, Any]]]:
    """The text of a page, and every piece of it with position and letter height in mm.

    Positions use the same origin as the vector lines, the lower left corner of the page.
    """
    items: list[dict[str, Any]] = []

    def visit(text: str, cm: Any, tm: Any, _font: Any, size: Any) -> None:
        value = " ".join(text.split())
        if not value:
            return
        a, b, c, d, e, f = _mat_mul(tuple(tm), tuple(cm))
        items.append(
            {
                "text": value,
                "x": round(e * _PT_TO_MM, 2),
                "y": round(f * _PT_TO_MM, 2),
                "height_mm": round(math.hypot(c, d) * float(size or 1) * _PT_TO_MM, 2),
                "angle_deg": round(math.degrees(math.atan2(b, a)), 1),
            }
        )

    text = page.extract_text(visitor_text=visit) or ""
    return text, items


def _read_pdf(
    pdf_path: pathlib.Path,
    *,
    pages: list[int] | None,
    include_vectors: bool,
    include_text_positions: bool,
    max_entities: int,
) -> dict[str, Any]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        return {"error": f"pypdf is required to read PDF drawings: {exc}"}

    try:
        reader = PdfReader(str(pdf_path))
    except Exception as exc:
        return {"error": f"Failed to open PDF {pdf_path}: {exc}"}

    total_pages = len(reader.pages)
    if pages is not None:
        selected: list[int] = []
        for p in pages:
            if not isinstance(p, int) or p < 1 or p > total_pages:
                return {
                    "error": (
                        f"Page number {p!r} out of range for {pdf_path.name} "
                        f"(valid pages: 1..{total_pages})."
                    )
                }
            if p not in selected:
                selected.append(p)
    else:
        selected = list(range(1, total_pages + 1))

    pages_out: list[dict[str, Any]] = []
    sheet_index_pages: list[dict[str, Any]] = []
    sheet_index_from_text: list[dict[str, str]] = []
    seen_index_codes: set[str] = set()
    all_scales: list[str] = []
    all_dims: list[dict[str, Any]] = []
    seen_scales: set[str] = set()
    seen_dims: set[str] = set()
    total_vectors = 0
    total_text_chars = 0

    unread: list[dict[str, Any]] = []
    candidates: dict[int, list[dict[str, Any]]] = {}

    for page_num in selected:
        page = reader.pages[page_num - 1]
        mb = page.mediabox
        w_pt = float(mb.width)
        h_pt = float(mb.height)
        w_mm = round(w_pt * _PT_TO_MM, 2)
        h_mm = round(h_pt * _PT_TO_MM, 2)

        try:
            text, items = _page_text(page)
        except Exception as exc:
            text, items = "", []
            unread.append({"page": page_num, "part": "text", "reason": str(exc)})
        candidates[page_num] = _sheet_number_candidates(items)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        total_text_chars += len(text.strip())

        scale_notes = _extract_scale_notes(text)
        dim_strings = _extract_dimension_strings(text)
        title_block = _extract_title_block(lines, text, items)
        idx_entries = _extract_sheet_index_entries(lines)

        for entry in idx_entries:
            code = entry["sheet_number"]
            if code not in seen_index_codes:
                seen_index_codes.add(code)
                sheet_index_from_text.append({**entry, "listed_on_page": page_num})

        for sc in scale_notes:
            if sc.lower() not in seen_scales:
                seen_scales.add(sc.lower())
                all_scales.append(sc)
        for dm in dim_strings:
            if dm["raw"].lower() not in seen_dims:
                seen_dims.add(dm["raw"].lower())
                all_dims.append({**dm, "page": page_num})

        vec_lines: list[dict[str, Any]] = []
        vec_count = 0
        vec_bounds: dict[str, Any] | None = None
        if include_vectors:
            try:
                vec_lines, vec_count, vec_bounds = _extract_pdf_page_vectors(
                    page, reader, max_entities=max_entities
                )
            except Exception as exc:
                unread.append({"page": page_num, "part": "lines", "reason": str(exc)})
            total_vectors += vec_count

        page_record: dict[str, Any] = {
            "page": page_num,
            "page_size_pt": [round(w_pt, 2), round(h_pt, 2)],
            "page_size_mm": [w_mm, h_mm],
            "paper_size": _guess_paper_size(w_mm, h_mm),
            "title_block": title_block,
            "sheet_number_has_label": "sheet_number" in _extract_title_block(lines, text),
            "scale_notes": scale_notes,
            "dimension_strings": dim_strings,
            "text_line_count": len(lines),
            "text_lines": lines,
            "text": text,
            "has_vectors": vec_count > 0,
            "vector_line_count": vec_count,
        }
        if include_text_positions:
            page_record["text_item_count"] = len(items)
            page_record["text_items"] = items[:max_entities]
        if include_vectors:
            page_record["vectors_truncated"] = vec_count > len(vec_lines)
            page_record["vector_bounds_mm"] = vec_bounds
            page_record["vector_lines"] = vec_lines
        pages_out.append(page_record)

        sheet_index_pages.append(
            {
                "page": page_num,
                "sheet_number": title_block.get("sheet_number"),
                "sheet_title": title_block.get("sheet_title"),
                "scale": title_block.get("scale") or (scale_notes[0] if scale_notes else None),
                "revision": title_block.get("revision"),
            }
        )

    for page_num, number in _sheet_numbers_by_place(candidates).items():
        record = pages_out[selected.index(page_num)]
        if not record["sheet_number_has_label"]:
            record["title_block"]["sheet_number"] = number
            sheet_index_pages[selected.index(page_num)]["sheet_number"] = number
    for record in pages_out:
        del record["sheet_number_has_label"]

    is_likely_scanned = (
        not unread and total_text_chars == 0 and (include_vectors and total_vectors == 0)
    )

    result: dict[str, Any] = {
        "status": "ok",
        "format": "pdf",
        "path": str(pdf_path.resolve()),
        "page_count": total_pages,
        "pages_read": len(pages_out),
        "sheet_index": sheet_index_pages,
        "sheet_index_from_text": sheet_index_from_text,
        "all_scale_notes": all_scales,
        "all_dimension_strings": all_dims,
        "total_vector_lines": total_vectors,
        "is_likely_scanned": is_likely_scanned,
        "pages": pages_out,
    }
    if unread:
        result["warnings"] = [
            f"Page {u['page']}: the {u['part']} could not be read ({u['reason']})" for u in unread
        ]
    if is_likely_scanned:
        result["scan_notice"] = (
            "PDF contains no extractable text or vector lines; it is likely a raster/scanned "
            "image PDF. Visual inspection or OCR is required."
        )
    return result


# ---------------------------------------------------------------------------
# DXF reader (pure ezdxf)
# ---------------------------------------------------------------------------


def _read_dxf(dxf_path: pathlib.Path, *, max_entities: int) -> dict[str, Any]:
    try:
        import ezdxf
        from ezdxf.tools.text import plain_mtext
    except ImportError as exc:
        return {"error": f"ezdxf is required to read DXF drawings: {exc}"}

    try:
        doc = ezdxf.readfile(str(dxf_path))
    except Exception as exc:
        return {"error": f"Failed to open DXF {dxf_path}: {exc}"}

    msp = doc.modelspace()
    insunits_code = int(doc.header.get("$INSUNITS", 0))
    units_name = _INSUNITS_MAP.get(insunits_code, "unitless")

    layer_counts: dict[str, int] = {}
    lines_out: list[dict[str, Any]] = []
    polylines_out: list[dict[str, Any]] = []
    dimensions_out: list[dict[str, Any]] = []
    inserts_out: list[dict[str, Any]] = []
    texts_out: list[dict[str, Any]] = []

    total_lines = 0
    total_polylines = 0
    total_dimensions = 0
    total_inserts = 0
    total_texts = 0
    other_entity_counts: dict[str, int] = {}

    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")

    def _track_pt(x: float, y: float, z: float = 0.0) -> None:
        nonlocal min_x, min_y, min_z, max_x, max_y, max_z
        min_x = min(min_x, x)
        min_y = min(min_y, y)
        min_z = min(min_z, z)
        max_x = max(max_x, x)
        max_y = max(max_y, y)
        max_z = max(max_z, z)

    all_text_strings: list[str] = []

    for ent in msp:
        dxftype = ent.dxftype()
        layer = str(ent.dxf.get("layer", "0"))
        layer_counts[layer] = layer_counts.get(layer, 0) + 1

        if dxftype == "LINE":
            total_lines += 1
            s = ent.dxf.start
            e = ent.dxf.end
            _track_pt(s.x, s.y, s.z)
            _track_pt(e.x, e.y, e.z)
            length = math.sqrt((e.x - s.x) ** 2 + (e.y - s.y) ** 2 + (e.z - s.z) ** 2)
            if len(lines_out) < max_entities:
                lines_out.append(
                    {
                        "layer": layer,
                        "start": [round(s.x, 3), round(s.y, 3), round(s.z, 3)],
                        "end": [round(e.x, 3), round(e.y, 3), round(e.z, 3)],
                        "length": round(length, 3),
                    }
                )

        elif dxftype == "LWPOLYLINE":
            total_polylines += 1
            pts = [(float(p[0]), float(p[1])) for p in ent.get_points("xy")]
            closed = bool(ent.closed)
            for x, y in pts:
                _track_pt(x, y, 0.0)
            perim = 0.0
            for i in range(len(pts) - 1):
                perim += math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            if closed and len(pts) >= 2:
                perim += math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
            if len(polylines_out) < max_entities:
                polylines_out.append(
                    {
                        "layer": layer,
                        "kind": "LWPOLYLINE",
                        "closed": closed,
                        "vertex_count": len(pts),
                        "vertices": [[round(x, 3), round(y, 3)] for x, y in pts],
                        "perimeter": round(perim, 3),
                    }
                )

        elif dxftype == "POLYLINE":
            total_polylines += 1
            pts3 = [
                (float(v.dxf.location.x), float(v.dxf.location.y), float(v.dxf.location.z))
                for v in ent.vertices
            ]
            closed = bool(ent.is_closed)
            for x, y, z in pts3:
                _track_pt(x, y, z)
            perim = 0.0
            for i in range(len(pts3) - 1):
                perim += math.sqrt(
                    (pts3[i + 1][0] - pts3[i][0]) ** 2
                    + (pts3[i + 1][1] - pts3[i][1]) ** 2
                    + (pts3[i + 1][2] - pts3[i][2]) ** 2
                )
            if closed and len(pts3) >= 2:
                perim += math.sqrt(
                    (pts3[0][0] - pts3[-1][0]) ** 2
                    + (pts3[0][1] - pts3[-1][1]) ** 2
                    + (pts3[0][2] - pts3[-1][2]) ** 2
                )
            if len(polylines_out) < max_entities:
                polylines_out.append(
                    {
                        "layer": layer,
                        "kind": "POLYLINE",
                        "closed": closed,
                        "vertex_count": len(pts3),
                        "vertices": [[round(x, 3), round(y, 3), round(z, 3)] for x, y, z in pts3],
                        "perimeter": round(perim, 3),
                    }
                )

        elif dxftype == "DIMENSION":
            total_dimensions += 1
            text_override = str(ent.dxf.get("text", "") or "").strip()
            actual_val: float | None = None
            try:
                meas = ent.get_measurement()
                if isinstance(meas, (int, float)) and math.isfinite(meas):
                    actual_val = round(float(meas), 3)
            except Exception:
                actual_val = None
            if actual_val is None and ent.dxf.hasattr("actual_measurement"):
                try:
                    raw_m = float(ent.dxf.actual_measurement)
                    if math.isfinite(raw_m) and raw_m > 0:
                        actual_val = round(raw_m, 3)
                except (TypeError, ValueError):
                    pass

            if text_override and text_override != "<>":
                display_val = text_override.replace("<>", str(actual_val or ""))
            elif actual_val is not None:
                display_val = (
                    f"{actual_val:g} {units_name}"
                    if units_name != "unitless"
                    else f"{actual_val:g}"
                )
            else:
                display_val = ""

            if display_val:
                all_text_strings.append(display_val)

            dim_rec: dict[str, Any] = {
                "layer": layer,
                "dimtype": int(ent.dxf.get("dimtype", 0)) & 0x0F,
                "text_override": text_override,
                "actual_measurement": actual_val,
                "display_value": display_val,
            }
            if ent.dxf.hasattr("defpoint"):
                dp = ent.dxf.defpoint
                dim_rec["defpoint"] = [round(dp.x, 3), round(dp.y, 3), round(dp.z, 3)]
            if ent.dxf.hasattr("text_midpoint"):
                tm = ent.dxf.text_midpoint
                dim_rec["text_midpoint"] = [round(tm.x, 3), round(tm.y, 3), round(tm.z, 3)]
            if len(dimensions_out) < max_entities:
                dimensions_out.append(dim_rec)

        elif dxftype == "INSERT":
            total_inserts += 1
            ins = ent.dxf.insert
            _track_pt(ins.x, ins.y, ins.z)
            attrs: dict[str, str] = {}
            for att in getattr(ent, "attribs", []):
                tag = str(att.dxf.get("tag", "")).strip()
                val = str(att.dxf.get("text", "")).strip()
                if tag:
                    attrs[tag] = val
                if val:
                    all_text_strings.append(f"{tag}: {val}" if tag else val)
            if len(inserts_out) < max_entities:
                inserts_out.append(
                    {
                        "block_name": str(ent.dxf.name),
                        "layer": layer,
                        "insert": [round(ins.x, 3), round(ins.y, 3), round(ins.z, 3)],
                        "scale": [
                            round(float(ent.dxf.get("xscale", 1.0)), 4),
                            round(float(ent.dxf.get("yscale", 1.0)), 4),
                            round(float(ent.dxf.get("zscale", 1.0)), 4),
                        ],
                        "rotation_deg": round(float(ent.dxf.get("rotation", 0.0)), 3),
                        "attributes": attrs,
                    }
                )

        elif dxftype in ("TEXT", "MTEXT"):
            total_texts += 1
            if dxftype == "MTEXT":
                try:
                    content = plain_mtext(ent.text).strip()
                except Exception:
                    content = str(ent.text).strip()
                ins = ent.dxf.insert
                height = float(ent.dxf.get("char_height", 0.0))
            else:
                content = str(ent.dxf.get("text", "")).strip()
                ins = ent.dxf.insert
                height = float(ent.dxf.get("height", 0.0))
            _track_pt(ins.x, ins.y, ins.z)
            if content:
                all_text_strings.append(content)
            if len(texts_out) < max_entities:
                texts_out.append(
                    {
                        "layer": layer,
                        "kind": dxftype,
                        "text": content,
                        "insert": [round(ins.x, 3), round(ins.y, 3), round(ins.z, 3)],
                        "height": round(height, 3),
                    }
                )

        else:
            other_entity_counts[dxftype] = other_entity_counts.get(dxftype, 0) + 1

    # Layer table summary
    layers_summary: list[dict[str, Any]] = []
    for lyr in doc.layers:
        name = str(lyr.dxf.name)
        layers_summary.append(
            {
                "name": name,
                "color": int(lyr.dxf.get("color", 7)),
                "linetype": str(lyr.dxf.get("linetype", "Continuous")),
                "is_on": bool(lyr.is_on()),
                "is_frozen": bool(lyr.is_frozen()),
                "entity_count": layer_counts.get(name, 0),
            }
        )

    # Named block definitions (excluding *Model_Space, *Paper_Space*, and *D* dim blocks)
    block_defs: list[dict[str, Any]] = []
    for blk in doc.blocks:
        bname = str(blk.name)
        if bname.startswith("*"):
            continue
        block_defs.append({"name": bname, "entity_count": len(blk)})

    # Layout tabs (Model + Paper Space sheets)
    layouts = [str(lyt.name) for lyt in doc.layouts]

    full_text = "\n".join(all_text_strings)
    flat_lines = [ln.strip() for ln in full_text.splitlines() if ln.strip()]
    title_block = _extract_title_block(flat_lines, full_text)
    scale_notes = _extract_scale_notes(full_text)
    dim_strings = _extract_dimension_strings(full_text)
    sheet_index_entries = _extract_sheet_index_entries(flat_lines)

    extents: dict[str, Any] | None = None
    if math.isfinite(min_x):
        extents = {
            "min": [round(min_x, 3), round(min_y, 3), round(min_z, 3)],
            "max": [round(max_x, 3), round(max_y, 3), round(max_z, 3)],
            "size": [
                round(max_x - min_x, 3),
                round(max_y - min_y, 3),
                round(max_z - min_z, 3),
            ],
        }

    return {
        "status": "ok",
        "format": "dxf",
        "path": str(dxf_path.resolve()),
        "dxf_version": str(doc.dxfversion),
        "units": units_name,
        "insunits_code": insunits_code,
        "layouts": layouts,
        "extents": extents,
        "title_block": title_block,
        "scale_notes": scale_notes,
        "dimension_strings": dim_strings,
        "sheet_index_from_text": sheet_index_entries,
        "counts": {
            "layers": len(layers_summary),
            "lines": total_lines,
            "polylines": total_polylines,
            "dimensions": total_dimensions,
            "block_definitions": len(block_defs),
            "block_inserts": total_inserts,
            "texts": total_texts,
            "other_entities": other_entity_counts,
        },
        "truncated": {
            "lines": total_lines > len(lines_out),
            "polylines": total_polylines > len(polylines_out),
            "dimensions": total_dimensions > len(dimensions_out),
            "block_inserts": total_inserts > len(inserts_out),
            "texts": total_texts > len(texts_out),
        },
        "layers": layers_summary,
        "lines": lines_out,
        "polylines": polylines_out,
        "dimensions": dimensions_out,
        "block_definitions": block_defs,
        "block_inserts": inserts_out,
        "texts": texts_out,
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def drawing_read(
    path: str,
    *,
    pages: list[int] | None = None,
    include_vectors: bool = True,
    include_text_positions: bool = False,
    max_entities: int = 500,
) -> dict[str, Any]:
    """Read a PDF or DXF architectural/structural drawing file offline.

    Parameters
    ----------
    path:
        Path to a ``.pdf`` or ``.dxf`` drawing file on disk.
    pages:
        Optional list of 1-based page numbers to read (PDF only; omit to read all pages).
    include_vectors:
        PDF only: extract vector line segments (in mm) when present (default ``True``).
    include_text_positions:
        PDF only: also return every piece of text with its position, letter height and angle
        (mm from the lower left corner, the same frame as the vector lines; default ``False``).
    max_entities:
        Cap on returned entity arrays (vector lines per PDF page, or lines/polylines/
        dimensions/inserts/texts in DXF; default ``500``). Total counts are always exact.
    """
    if not path or not str(path).strip():
        return {"error": "path is required (provide a path to a .pdf or .dxf drawing file)."}
    if not isinstance(max_entities, int) or max_entities < 1:
        return {"error": f"max_entities must be a positive integer, got {max_entities!r}"}

    p = pathlib.Path(path)
    if not p.exists():
        return {"error": f"Drawing file not found: {path}"}
    if not p.is_file():
        return {"error": f"Path is not a file: {path}"}

    ext = p.suffix.lower()
    if ext == ".pdf":
        with _large_pages_allowed():
            return _read_pdf(
                p,
                pages=pages,
                include_vectors=bool(include_vectors),
                include_text_positions=bool(include_text_positions),
                max_entities=max_entities,
            )
    if ext == ".dxf":
        return _read_dxf(p, max_entities=max_entities)
    if ext == ".dwg":
        return {
            "error": (
                "Native .dwg files are not read directly by drawing_read; "
                "export or convert the drawing to .dxf or vector .pdf first."
            )
        }
    return {
        "error": (
            f"Unsupported drawing format {ext!r}. drawing_read supports '.pdf' and '.dxf' files."
        )
    }
