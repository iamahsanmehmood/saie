"""tests/unit/test_drawing_read.py — Self-drawn PDF & DXF proof tests for drawing_read(path).

Programmatically generates two original construction drawing sets (an LGS wall panel
and a small single-room house, each in both multi-sheet vector PDF and DXF) with zero
external/private assets, then verifies that `drawing_read(path)` extracts the exact
expected dimensions, sheet lists, title blocks, scales, vector line geometry, DXF
layers, polylines, dimensions, blocks/attributes, and texts — directly, over MCP stdio,
and via `saie drawing read`.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import sys

import ezdxf
import pytest

from su_mcp_bridge.core.drawing_read import drawing_read

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MM_TO_PT = 72.0 / 25.4


# ---------------------------------------------------------------------------
# Minimal self-contained PDF 1.4 writer (vector paths + Helvetica text)
# ---------------------------------------------------------------------------


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _write_vector_pdf(
    out_path: pathlib.Path,
    pages_spec: list[dict],
    *,
    width_mm: float = 420.0,
    height_mm: float = 297.0,
) -> pathlib.Path:
    """Write a clean multi-page PDF 1.4 with vector lines/rects and Helvetica text."""
    w_pt = round(width_mm * MM_TO_PT, 2)
    h_pt = round(height_mm * MM_TO_PT, 2)

    objects: list[bytes] = []

    def _add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    # Reserve 1 = Catalog, 2 = Pages, 3 = Font
    _add_obj(b"")
    _add_obj(b"")
    font_id = _add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    assert font_id == 3

    page_ids: list[int] = []
    for spec in pages_spec:
        cmds: list[str] = []
        # Vector rectangles: (x_mm, y_mm, w_mm, h_mm)
        for rx, ry, rw, rh in spec.get("rects_mm", []):
            cmds.append(
                f"{rx * MM_TO_PT:.2f} {ry * MM_TO_PT:.2f} "
                f"{rw * MM_TO_PT:.2f} {rh * MM_TO_PT:.2f} re S"
            )
        # Vector line segments: ((x1, y1), (x2, y2)) in mm
        for (x1, y1), (x2, y2) in spec.get("lines_mm", []):
            cmds.append(
                f"{x1 * MM_TO_PT:.2f} {y1 * MM_TO_PT:.2f} m "
                f"{x2 * MM_TO_PT:.2f} {y2 * MM_TO_PT:.2f} l S"
            )
        # Text lines: (x_mm, y_mm, text, font_pt)
        for tx, ty, text, fpt in spec.get("texts_mm", []):
            cmds.append(
                f"BT /F1 {fpt} Tf {tx * MM_TO_PT:.2f} {ty * MM_TO_PT:.2f} Td "
                f"({_pdf_escape(text)}) Tj ET"
            )

        stream_bytes = ("\n".join(cmds) + "\n").encode("latin-1", errors="replace")
        content_id = _add_obj(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream"
        )
        page_id = _add_obj(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w_pt} {h_pt}] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    out_path.write_bytes(bytes(buf))
    return out_path


# ---------------------------------------------------------------------------
# Self-drawn fixtures: (1) Wall Panel & (2) Small House — PDF + DXF
# ---------------------------------------------------------------------------


def _draw_wall_panel_pdf(out_path: pathlib.Path) -> pathlib.Path:
    """Draw a 2-sheet A3 vector PDF for a 4800 x 2700 mm LGS wall panel."""
    # At 1:20 scale, 4800 mm = 240 mm on paper, 2700 mm = 135 mm on paper
    stud_lines = [((40.0 + i * 30.0, 80.0), (40.0 + i * 30.0, 215.0)) for i in range(9)]
    pages = [
        {
            "rects_mm": [
                (10.0, 10.0, 400.0, 277.0),  # A3 border
                (40.0, 80.0, 240.0, 135.0),  # 4800 x 2700 mm wall panel at 1:20
                (70.0, 80.0, 45.0, 105.0),  # D1 900 x 2100 mm door at 1:20
                (160.0, 125.0, 60.0, 60.0),  # W1 1200 x 1200 mm window at 1:20
                (295.0, 10.0, 115.0, 55.0),  # Title block box
            ],
            "lines_mm": stud_lines,
            "texts_mm": [
                (300.0, 56.0, "Project: Modular LGS Wall Panel", 10),
                (300.0, 44.0, "Sheet: S-101", 10),
                (300.0, 34.0, "Title: Wall Panel Framing Elevation", 10),
                (300.0, 24.0, "Scale: 1:20", 10),
                (300.0, 14.0, "Rev: A   Date: 2026-12-10", 9),
                (120.0, 225.0, "Overall Length: 4800 mm", 10),
                (15.0, 145.0, "Panel Height: 2700 mm", 10),
                (45.0, 65.0, "Studs 90 x 45 mm @ 600 mm o.c.", 9),
                (70.0, 55.0, "Door D1: 900 x 2100 mm   Window W1: 1200 x 1200 mm", 9),
                (45.0, 45.0, "FFL +0.000   TOW +2700", 9),
            ],
        },
        {
            "rects_mm": [
                (10.0, 10.0, 400.0, 277.0),
                (60.0, 100.0, 120.0, 80.0),  # Header detail at 1:10
                (295.0, 10.0, 115.0, 55.0),
            ],
            "lines_mm": [((60.0, 140.0), (180.0, 140.0))],
            "texts_mm": [
                (300.0, 56.0, "Project: Modular LGS Wall Panel", 10),
                (300.0, 44.0, "Sheet: S-102", 10),
                (300.0, 34.0, "Title: Opening Header and Sill Details", 10),
                (300.0, 24.0, "Scale: 1:10", 10),
                (300.0, 14.0, "Rev: A", 9),
                (65.0, 190.0, "Min Header Bearing: 38.1 mm   Box Header: 150 mm", 10),
            ],
        },
    ]
    return _write_vector_pdf(out_path, pages)


def _draw_wall_panel_dxf(out_path: pathlib.Path) -> pathlib.Path:
    """Draw a DXF for the same 4800 x 2700 mm LGS wall panel with real DXF entities."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # mm
    for lyr, color in (
        ("WALL_TRACKS", 1),
        ("WALL_STUDS", 3),
        ("OPENINGS", 5),
        ("DIMENSIONS", 2),
        ("ANNO", 7),
        ("TITLE_BLOCK", 4),
    ):
        doc.layers.add(lyr, color=color)

    msp = doc.modelspace()
    # Bottom and top tracks (4800 mm)
    msp.add_line((0, 0), (4800, 0), dxfattribs={"layer": "WALL_TRACKS"})
    msp.add_line((0, 2700), (4800, 2700), dxfattribs={"layer": "WALL_TRACKS"})
    # Vertical studs @ 600 mm o.c. (9 studs)
    for i in range(9):
        x = i * 600.0
        msp.add_line((x, 0), (x, 2700), dxfattribs={"layer": "WALL_STUDS"})

    # Door D1 (900 x 2100 mm) & Window W1 (1200 x 1200 mm) closed polylines
    msp.add_lwpolyline(
        [(600, 0), (1500, 0), (1500, 2100), (600, 2100)],
        close=True,
        dxfattribs={"layer": "OPENINGS"},
    )
    msp.add_lwpolyline(
        [(2400, 900), (3600, 900), (3600, 2100), (2400, 2100)],
        close=True,
        dxfattribs={"layer": "OPENINGS"},
    )

    # Real DXF DIMENSION entities
    dim_w = msp.add_linear_dim(
        base=(2400, -400),
        p1=(0, 0),
        p2=(4800, 0),
        dxfattribs={"layer": "DIMENSIONS"},
    )
    dim_w.render()
    dim_h = msp.add_linear_dim(
        base=(-400, 1350),
        p1=(0, 0),
        p2=(0, 2700),
        angle=90,
        dxfattribs={"layer": "DIMENSIONS"},
    )
    dim_h.render()

    # Title block with ATTRIBs
    tb = doc.blocks.new(name="TITLE_BLOCK_A3")
    tb.add_lwpolyline([(0, 0), (1200, 0), (1200, 600), (0, 600)], close=True)
    tb.add_attdef("SHEET_NO", (50, 450), dxfattribs={"height": 60})
    tb.add_attdef("SHEET_TITLE", (50, 300), dxfattribs={"height": 60})
    tb.add_attdef("SCALE", (50, 150), dxfattribs={"height": 50})
    ins = msp.add_blockref("TITLE_BLOCK_A3", (5200, 0), dxfattribs={"layer": "TITLE_BLOCK"})
    ins.add_auto_attribs(
        {
            "SHEET_NO": "S-101",
            "SHEET_TITLE": "LGS Wall Panel Framing Elevation",
            "SCALE": "1:20",
        }
    )

    msp.add_text(
        "Studs 90 x 45 mm @ 600 mm o.c.",
        dxfattribs={"layer": "ANNO", "insert": (200, 2900), "height": 80},
    )
    msp.add_mtext(
        "Door D1: 900 x 2100 mm\\PWindow W1: 1200 x 1200 mm",
        dxfattribs={"layer": "ANNO", "insert": (200, 3200), "char_height": 70},
    )
    doc.saveas(str(out_path))
    return out_path


def _draw_small_house_pdf(out_path: pathlib.Path) -> pathlib.Path:
    """Draw a 3-sheet A3 vector PDF for a 6000 x 4000 mm single-room house."""
    pages = [
        {
            "rects_mm": [(10.0, 10.0, 400.0, 277.0), (295.0, 10.0, 115.0, 55.0)],
            "lines_mm": [],
            "texts_mm": [
                (300.0, 56.0, "Project: Single Room House", 10),
                (300.0, 44.0, "Sheet: A-000", 10),
                (300.0, 34.0, "Title: Cover and Sheet Index", 10),
                (300.0, 24.0, "Scale: NTS", 10),
                (300.0, 14.0, "Rev: B", 9),
                (40.0, 230.0, "DRAWING LIST / SHEET INDEX", 12),
                (40.0, 210.0, "A-000 - Cover and Sheet Index", 10),
                (40.0, 195.0, "A-101 - Ground Floor Plan", 10),
                (40.0, 180.0, "A-201 - South and East Elevations", 10),
            ],
        },
        {
            "rects_mm": [
                (10.0, 10.0, 400.0, 277.0),
                (80.0, 100.0, 120.0, 80.0),  # 6000 x 4000 mm at 1:50
                (84.0, 104.0, 112.0, 72.0),  # 200 mm wall inner face at 1:50
                (295.0, 10.0, 115.0, 55.0),
            ],
            "lines_mm": [
                ((72.0, 92.0), (208.0, 92.0)),  # 400 mm overhang line
            ],
            "texts_mm": [
                (300.0, 56.0, "Project: Single Room House", 10),
                (300.0, 44.0, "Sheet: A-101", 10),
                (300.0, 34.0, "Title: Ground Floor Plan", 10),
                (300.0, 24.0, "Scale: 1:50", 10),
                (300.0, 14.0, "Rev: B", 9),
                (100.0, 195.0, "Overall Footprint: 6000 mm x 4000 mm", 10),
                (80.0, 75.0, "Exterior Walls: 200 mm   Overhang: 400 mm", 9),
                (80.0, 62.0, "D1: 900 x 2100 mm   W1: 1200 x 1200 mm", 9),
            ],
        },
        {
            "rects_mm": [
                (10.0, 10.0, 400.0, 277.0),
                (80.0, 100.0, 120.0, 54.0),  # 6000 x 2700 mm elevation wall at 1:50
                (295.0, 10.0, 115.0, 55.0),
            ],
            "lines_mm": [
                ((72.0, 154.0), (140.0, 177.0)),  # Gable left slope
                ((140.0, 177.0), (208.0, 154.0)),  # Gable right slope
            ],
            "texts_mm": [
                (300.0, 56.0, "Project: Single Room House", 10),
                (300.0, 44.0, "Sheet: A-201", 10),
                (300.0, 34.0, "Title: South and East Elevations", 10),
                (300.0, 24.0, "Scale: 1:50", 10),
                (300.0, 14.0, "Rev: B", 9),
                (80.0, 200.0, "Wall Height: 2700 mm   Gable Roof Pitch: 30 deg", 10),
                (80.0, 185.0, "FFL +0.000   CLG +2700   Overhang: 400 mm", 9),
            ],
        },
    ]
    return _write_vector_pdf(out_path, pages)


def _draw_small_house_dxf(out_path: pathlib.Path) -> pathlib.Path:
    """Draw a DXF for the 6000 x 4000 mm small house with layers, polylines, dims, and blocks."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # mm
    for lyr in ("A-WALL", "A-DOOR", "A-WIND", "A-ROOF", "A-DIMS", "A-ANNO", "TITLE_BLOCK"):
        doc.layers.add(lyr)

    msp = doc.modelspace()
    # Outer & inner wall footprint polylines (6000 x 4000 mm, 200 mm thick walls)
    msp.add_lwpolyline(
        [(0, 0), (6000, 0), (6000, 4000), (0, 4000)],
        close=True,
        dxfattribs={"layer": "A-WALL"},
    )
    msp.add_lwpolyline(
        [(200, 200), (5800, 200), (5800, 3800), (200, 3800)],
        close=True,
        dxfattribs={"layer": "A-WALL"},
    )
    # Roof ridge line + eave perimeter line (400 mm overhang)
    msp.add_line((-400, 2000), (6400, 2000), dxfattribs={"layer": "A-ROOF"})
    msp.add_lwpolyline(
        [(-400, -400), (6400, -400), (6400, 4400), (-400, 4400)],
        close=True,
        dxfattribs={"layer": "A-ROOF"},
    )

    # Dimensions (6000 mm x 4000 mm)
    d1 = msp.add_linear_dim(
        base=(3000, -900), p1=(0, 0), p2=(6000, 0), dxfattribs={"layer": "A-DIMS"}
    )
    d1.render()
    d2 = msp.add_linear_dim(
        base=(-900, 2000), p1=(0, 0), p2=(0, 4000), angle=90, dxfattribs={"layer": "A-DIMS"}
    )
    d2.render()

    # Opening blocks + title block
    door_blk = doc.blocks.new(name="DOOR_TAG")
    door_blk.add_circle((0, 0), radius=150)
    door_blk.add_attdef("TAG", (-50, 0), dxfattribs={"height": 80})
    door_blk.add_attdef("SIZE", (-50, -120), dxfattribs={"height": 60})
    d_ref = msp.add_blockref("DOOR_TAG", (2550, 0), dxfattribs={"layer": "A-DOOR"})
    d_ref.add_auto_attribs({"TAG": "D1", "SIZE": "900 x 2100 mm"})

    win_blk = doc.blocks.new(name="WINDOW_TAG")
    win_blk.add_circle((0, 0), radius=150)
    win_blk.add_attdef("TAG", (-50, 0), dxfattribs={"height": 80})
    win_blk.add_attdef("SIZE", (-50, -120), dxfattribs={"height": 60})
    w_ref = msp.add_blockref("WINDOW_TAG", (6000, 2000), dxfattribs={"layer": "A-WIND"})
    w_ref.add_auto_attribs({"TAG": "W1", "SIZE": "1200 x 1200 mm"})

    msp.add_text(
        "Sheet: A-101   Title: Ground Floor Plan   Scale: 1:50",
        dxfattribs={"layer": "TITLE_BLOCK", "insert": (0, -1500), "height": 120},
    )
    msp.add_mtext(
        "Wall Height: 2700 mm\\PRoof Pitch: 30 deg\\POverhang: 400 mm",
        dxfattribs={"layer": "A-ANNO", "insert": (0, 4800), "char_height": 100},
    )
    doc.saveas(str(out_path))
    return out_path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_wall_panel_pdf_and_dxf_read_back_expected_dimensions_and_sheets(
    tmp_path: pathlib.Path,
):
    pdf_path = _draw_wall_panel_pdf(tmp_path / "wall_panel.pdf")
    res_pdf = drawing_read(str(pdf_path))
    assert res_pdf["status"] == "ok"
    assert res_pdf["format"] == "pdf"
    assert res_pdf["page_count"] == 2
    assert res_pdf["is_likely_scanned"] is False
    assert [s["sheet_number"] for s in res_pdf["sheet_index"]] == ["S-101", "S-102"]
    assert res_pdf["pages"][0]["paper_size"] == "A3 (landscape)"
    assert res_pdf["pages"][0]["title_block"]["scale"] == "1:20"
    assert res_pdf["pages"][1]["title_block"]["scale"] == "1:10"
    assert res_pdf["pages"][0]["has_vectors"] is True
    # Verify vector geometry includes the 240 mm (= 4800 mm @ 1:20) and 135 mm (= 2700 mm @ 1:20) edges
    lengths = [seg["length_mm"] for seg in res_pdf["pages"][0]["vector_lines"]]
    assert any(abs(ln - 240.0) < 0.5 for ln in lengths)
    assert any(abs(ln - 135.0) < 0.5 for ln in lengths)

    dim_raws = " ".join(d["raw"] for d in res_pdf["all_dimension_strings"])
    for expected in (
        "4800 mm",
        "2700 mm",
        "900 x 2100 mm",
        "1200 x 1200 mm",
        "600 mm o.c.",
        "38.1 mm",
    ):
        assert expected in dim_raws, f"Missing {expected!r} in {dim_raws!r}"

    # DXF wall panel
    dxf_path = _draw_wall_panel_dxf(tmp_path / "wall_panel.dxf")
    res_dxf = drawing_read(str(dxf_path))
    assert res_dxf["status"] == "ok"
    assert res_dxf["format"] == "dxf"
    assert res_dxf["units"] == "mm"
    layer_names = {lyr["name"] for lyr in res_dxf["layers"]}
    assert {"WALL_TRACKS", "WALL_STUDS", "OPENINGS", "DIMENSIONS", "TITLE_BLOCK"}.issubset(
        layer_names
    )
    assert res_dxf["counts"]["lines"] == 11  # 2 tracks + 9 studs
    assert res_dxf["counts"]["polylines"] == 2  # D1 + W1
    assert res_dxf["counts"]["dimensions"] == 2
    meas = sorted(d["actual_measurement"] for d in res_dxf["dimensions"])
    assert meas == [pytest.approx(2700.0, abs=0.5), pytest.approx(4800.0, abs=0.5)]
    assert res_dxf["block_inserts"][0]["block_name"] == "TITLE_BLOCK_A3"
    assert res_dxf["block_inserts"][0]["attributes"]["SHEET_NO"] == "S-101"
    assert "1:20" in res_dxf["scale_notes"]


def test_small_house_pdf_and_dxf_read_back_expected_dimensions_and_sheet_index(
    tmp_path: pathlib.Path,
):
    pdf_path = _draw_small_house_pdf(tmp_path / "small_house.pdf")
    res_pdf = drawing_read(str(pdf_path))
    assert res_pdf["status"] == "ok"
    assert res_pdf["page_count"] == 3
    assert [s["sheet_number"] for s in res_pdf["sheet_index"]] == ["A-000", "A-101", "A-201"]
    idx_codes = [e["sheet_number"] for e in res_pdf["sheet_index_from_text"]]
    assert idx_codes == ["A-000", "A-101", "A-201"]
    assert "1:50" in res_pdf["all_scale_notes"]

    dim_raws = " ".join(d["raw"] for d in res_pdf["all_dimension_strings"])
    for expected in ("6000 mm", "4000 mm", "200 mm", "2700 mm", "30 deg", "400 mm"):
        assert expected in dim_raws, f"Missing {expected!r} in {dim_raws!r}"

    # Verify page filter & include_vectors=False
    res_p2 = drawing_read(str(pdf_path), pages=[2], include_vectors=False)
    assert res_p2["pages_read"] == 1
    assert res_p2["pages"][0]["page"] == 2
    assert "vector_lines" not in res_p2["pages"][0]

    # DXF small house
    dxf_path = _draw_small_house_dxf(tmp_path / "small_house.dxf")
    res_dxf = drawing_read(str(dxf_path))
    assert res_dxf["status"] == "ok"
    assert res_dxf["units"] == "mm"
    assert res_dxf["counts"]["polylines"] == 3  # outer wall, inner wall, eave perimeter
    assert res_dxf["counts"]["block_inserts"] == 2  # DOOR_TAG + WINDOW_TAG
    meas = sorted(d["actual_measurement"] for d in res_dxf["dimensions"])
    assert meas == [pytest.approx(4000.0, abs=0.5), pytest.approx(6000.0, abs=0.5)]
    assert res_dxf["title_block"]["sheet_number"] == "A-101"
    assert "1:50" in res_dxf["scale_notes"]
    block_tags = {
        b["attributes"].get("TAG"): b["attributes"].get("SIZE") for b in res_dxf["block_inserts"]
    }
    assert block_tags == {"D1": "900 x 2100 mm", "W1": "1200 x 1200 mm"}


def test_drawing_read_scanned_pdf_and_error_cases(tmp_path: pathlib.Path):
    # Blank/raster-like PDF with zero text and zero vectors -> is_likely_scanned = True
    blank_pdf = _write_vector_pdf(
        tmp_path / "blank_scan.pdf", [{"rects_mm": [], "lines_mm": [], "texts_mm": []}]
    )
    res_blank = drawing_read(str(blank_pdf))
    assert res_blank["status"] == "ok"
    assert res_blank["is_likely_scanned"] is True
    assert "scan_notice" in res_blank

    # Out-of-range page filter
    assert "error" in drawing_read(str(blank_pdf), pages=[5])

    # Missing file, .dwg refusal, unsupported extension, corrupt files
    assert "error" in drawing_read(str(tmp_path / "does_not_exist.pdf"))
    dwg = tmp_path / "plan.dwg"
    dwg.write_bytes(b"AC1032")
    err_dwg = drawing_read(str(dwg))
    assert "error" in err_dwg and ".dxf" in err_dwg["error"].lower()

    txt = tmp_path / "notes.txt"
    txt.write_text("hello", encoding="utf-8")
    assert "error" in drawing_read(str(txt))

    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"not a pdf")
    assert "error" in drawing_read(str(bad_pdf))

    bad_dxf = tmp_path / "corrupt.dxf"
    bad_dxf.write_text("not a dxf", encoding="utf-8")
    assert "error" in drawing_read(str(bad_dxf))


def test_drawing_read_mcp_stdio_and_cli_offline(tmp_path: pathlib.Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    pdf_path = _draw_small_house_pdf(tmp_path / "house_mcp.pdf")
    dxf_path = _draw_wall_panel_dxf(tmp_path / "panel_mcp.dxf")

    async def _run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "saie"])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert "drawing_read" in {t.name for t in tools.tools}

            r_pdf = await session.call_tool("drawing_read", {"path": str(pdf_path)})
            d_pdf = json.loads(r_pdf.content[0].text)
            assert d_pdf["status"] == "ok"
            assert [s["sheet_number"] for s in d_pdf["sheet_index"]] == ["A-000", "A-101", "A-201"]

            r_dxf = await session.call_tool("drawing_read", {"path": str(dxf_path)})
            d_dxf = json.loads(r_dxf.content[0].text)
            assert d_dxf["status"] == "ok"
            assert d_dxf["counts"]["lines"] == 11

    asyncio.run(_run())

    cli_pdf = subprocess.run(
        [sys.executable, "-m", "su_mcp_bridge.cli.sb", "drawing", "read", str(pdf_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(REPO_ROOT),
    )
    assert json.loads(cli_pdf.stdout)["page_count"] == 3

    cli_dxf = subprocess.run(
        [sys.executable, "-m", "su_mcp_bridge.cli.sb", "drawing", "read", str(dxf_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(REPO_ROOT),
    )
    assert json.loads(cli_dxf.stdout)["units"] == "mm"
