"""tests/unit/test_library.py — Offline .skp component library index & search tests.

Covers:
  - `library_index(folder)` metadata extraction via OpenSKP (name, file path,
    bounds_mm, face count, definitions, tags, materials, origin_relative_to_bounds,
    and embedded VFF preview thumbnail extraction/resizing).
  - Cache key `(path, size_bytes, mtime_ns)` incremental behavior: second run
    re-reads 0 unchanged files; modifying one file and deleting another re-reads
    only the single modified file.
  - `library_search(query, folder=...)` matching words in names, definitions, tags,
    and materials plus width/depth/height size-range filters and error validation.
  - Strict no-default-folder policy (both tools refuse empty folder/index_path).
  - Offline MCP tool calls (direct & stdio with no WebSocket bridge) and `saie library` CLI.
  - Optional SketchUp 2025 `SketchUpAPI.dll` ctypes open check on generated `.skp` files.
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import math
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import zipfile
from typing import Any

import pytest
from PIL import Image

from su_mcp_bridge.core import library as library_mod
from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.library import INDEX_FILENAME, library_index, library_search
from su_mcp_bridge.mcp_server import server as mcp_server_mod

SKETCHUP_API_DLL = pathlib.Path(r"C:\Program Files\SketchUp\SketchUp 2025\SketchUp\SketchUpAPI.dll")


def _box_faces(x0: float, y0: float, z0: float, dx: float, dy: float, dz: float) -> list[dict]:
    x1, y1, z1 = x0 + dx, y0 + dy, z0 + dz
    return [
        {"points": [[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]]},
        {"points": [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]]},
        {"points": [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]]},
        {"points": [[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]]},
        {"points": [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]]},
        {"points": [[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]]},
    ]


def _build_sample_library(root: pathlib.Path) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    sub = root / "furniture"
    sub.mkdir(parents=True, exist_ok=True)

    # 1. Oak dining chair (450 x 450 x 850 mm, origin at bottom_center)
    chair_skp = root / "Oak_Dining_Chair.skp"
    r1 = file_build(
        {
            "units": "mm",
            "format": "vff",
            "materials": [{"name": "Oak_Wood", "color": [180, 130, 80]}],
            "tags": ["Seating"],
            "definitions": [
                {
                    "name": "Chair_Oak",
                    "faces": _box_faces(-225, -225, 0, 450, 450, 850),
                }
            ],
            "instances": [
                {
                    "definition": "Chair_Oak",
                    "name": "Chair_Instance",
                    "material": "Oak_Wood",
                    "tag": "Seating",
                }
            ],
        },
        str(chair_skp),
    )
    assert "error" not in r1, r1

    # 2. Timber door (900 x 45 x 2100 mm, origin at bottom_min_corner, no thumbnail)
    door_skp = root / "Timber_Door_900x2100.skp"
    r2 = file_build(
        {
            "units": "mm",
            "format": "vff",
            "materials": [{"name": "Walnut_Timber", "color": [110, 75, 50]}],
            "tags": ["Doors"],
            "definitions": [
                {
                    "name": "Door_Leaf_900",
                    "faces": _box_faces(0, 0, 0, 900, 45, 2100),
                }
            ],
            "instances": [
                {
                    "definition": "Door_Leaf_900",
                    "name": "Door_1",
                    "material": "Walnut_Timber",
                    "tag": "Doors",
                }
            ],
        },
        str(door_skp),
    )
    assert "error" not in r2, r2

    # 3. Steel & Oak table in subfolder (1800 x 900 x 750 mm, origin at bottom_center)
    table_skp = sub / "Steel_Table_1800.skp"
    r3 = file_build(
        {
            "units": "mm",
            "format": "vff",
            "materials": [
                {"name": "Brushed_Steel", "color": [165, 172, 180]},
                {"name": "Oak_Wood", "color": [180, 130, 80]},
            ],
            "tags": ["Tables"],
            "definitions": [
                {
                    "name": "Table_Top",
                    "faces": _box_faces(-900, -450, 710, 1800, 900, 40),
                },
                {
                    "name": "Table_Base",
                    "faces": _box_faces(-850, -400, 0, 1700, 800, 710),
                },
            ],
            "instances": [
                {"definition": "Table_Top", "material": "Oak_Wood", "tag": "Tables"},
                {"definition": "Table_Base", "material": "Brushed_Steel", "tag": "Tables"},
            ],
        },
        str(table_skp),
    )
    assert "error" not in r3, r3

    # 4. Classic v17 window (1200 x 120 x 1200 mm, origin at bottom_min_corner)
    win_skp = root / "Classic_Window_1200.skp"
    r4 = file_build(
        {
            "units": "mm",
            "format": "classic",
            "materials": [{"name": "Clear_Glass", "color": [160, 210, 235], "opacity": 0.4}],
            "tags": ["Windows"],
            "definitions": [
                {
                    "name": "Window_Unit",
                    "faces": _box_faces(0, 0, 0, 1200, 120, 1200),
                }
            ],
            "instances": [
                {
                    "definition": "Window_Unit",
                    "material": "Clear_Glass",
                    "tag": "Windows",
                }
            ],
        },
        str(win_skp),
    )
    assert "error" not in r4, r4

    # 5. Corrupted .skp file (should record error cleanly without aborting index)
    (root / "corrupt_asset.skp").write_bytes(b"NOT_A_VALID_SKP_FILE")

    return root


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ---------------------------------------------------------------------------
# 1. library_index: full metadata, origin analysis, thumbnails, incremental cache
# ---------------------------------------------------------------------------


def test_library_index_metadata_thumbnails_and_incremental_cache(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    lib_dir = _build_sample_library(tmp_path / "lib")

    # First index parses all 5 files (4 valid + 1 corrupt)
    res1 = library_index(str(lib_dir))
    assert "error" not in res1, res1
    assert res1["status"] == "indexed"
    assert res1["total_files"] == 5
    assert res1["indexed_count"] == 5
    assert res1["cached_count"] == 0
    assert res1["removed_count"] == 0
    assert res1["error_count"] == 1
    idx_file = pathlib.Path(res1["index_path"])
    assert idx_file == (lib_dir / INDEX_FILENAME).resolve()
    assert idx_file.is_file()

    by_rel = {e["rel_path"]: e for e in res1["entries"]}

    # Chair metadata + bottom_center origin (1x1 OpenSKP placeholder skipped -> thumbnail None)
    chair = by_rel["Oak_Dining_Chair.skp"]
    assert chair["error"] is None
    assert chair["face_count"] == 6
    assert chair["definitions"] == ["Chair_Oak"]
    assert "Seating" in chair["tags"]
    assert chair["materials"] == ["Oak_Wood"]
    assert math.isclose(chair["bounds_mm"]["size"][0], 450.0, abs_tol=0.1)
    assert math.isclose(chair["bounds_mm"]["size"][2], 850.0, abs_tol=0.1)
    assert chair["origin_relative_to_bounds"]["summary"] == "bottom_center"
    assert chair["thumbnail"] is None

    # Door metadata + bottom_min_corner origin + no thumbnail
    door = by_rel["Timber_Door_900x2100.skp"]
    assert door["error"] is None
    assert door["origin_relative_to_bounds"]["summary"] == "bottom_min_corner"
    assert door["thumbnail"] is None

    # Subfolder table metadata
    table = by_rel["furniture/Steel_Table_1800.skp"]
    assert table["face_count"] == 12
    assert set(table["materials"]) == {"Brushed_Steel", "Oak_Wood"}
    assert table["origin_relative_to_bounds"]["summary"] == "bottom_center"

    # Classic v17 window metadata
    win = by_rel["Classic_Window_1200.skp"]
    assert win["format"] == "classic"
    assert win["origin_relative_to_bounds"]["summary"] == "bottom_min_corner"

    # Corrupt file recorded cleanly with error string
    assert by_rel["corrupt_asset.skp"]["error"]

    # Second run: spy on _index_single_file — MUST NOT re-parse any unchanged file!
    parsed_calls: list[str] = []
    orig_index_single = library_mod._index_single_file

    def _spy_index_single(skp_path: pathlib.Path, rel_path: str, *args: Any, **kwargs: Any):
        parsed_calls.append(rel_path)
        return orig_index_single(skp_path, rel_path, *args, **kwargs)

    monkeypatch.setattr(library_mod, "_index_single_file", _spy_index_single)

    res2 = library_index(str(lib_dir))
    assert res2["indexed_count"] == 0
    assert res2["cached_count"] == 5
    assert res2["removed_count"] == 0
    assert parsed_calls == []

    # Modify ONE file (door width 900 -> 1000 mm) and delete corrupt_asset.skp
    door_path = lib_dir / "Timber_Door_900x2100.skp"
    r_mod = file_build(
        {
            "units": "mm",
            "format": "vff",
            "materials": [{"name": "Walnut_Timber", "color": [110, 75, 50]}],
            "tags": ["Doors"],
            "definitions": [
                {"name": "Door_Leaf_1000", "faces": _box_faces(0, 0, 0, 1000, 45, 2100)}
            ],
            "instances": [
                {"definition": "Door_Leaf_1000", "material": "Walnut_Timber", "tag": "Doors"}
            ],
        },
        str(door_path),
        overwrite=True,
    )
    assert "error" not in r_mod
    # Bump mtime explicitly in case filesystem timestamp resolution is coarse
    st = door_path.stat()
    os.utime(door_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    (lib_dir / "corrupt_asset.skp").unlink()

    res3 = library_index(str(lib_dir))
    assert parsed_calls == ["Timber_Door_900x2100.skp"]
    assert res3["indexed_count"] == 1
    assert res3["cached_count"] == 3
    assert res3["removed_count"] == 1
    assert res3["error_count"] == 0
    by_rel3 = {e["rel_path"]: e for e in res3["entries"]}
    assert math.isclose(
        by_rel3["Timber_Door_900x2100.skp"]["bounds_mm"]["size"][0], 1000.0, abs_tol=0.1
    )


# ---------------------------------------------------------------------------
# 2. library_search: keywords (names, tags, materials) + size ranges + guards
# ---------------------------------------------------------------------------


def test_library_search_keywords_size_filters_and_validation(tmp_path: pathlib.Path):
    lib_dir = _build_sample_library(tmp_path / "lib")

    # Never indexes or searches a default directory
    assert "error" in library_index("")
    assert "error" in library_index(str(tmp_path / "does_not_exist"))
    assert "error" in library_search(query="chair", folder="")

    # Searching before indexing returns clear error pointing to library_index
    err_no_idx = library_search(query="chair", folder=str(lib_dir))
    assert "error" in err_no_idx and "library_index" in err_no_idx["error"]

    # Index first
    assert "error" not in library_index(str(lib_dir))

    # Match by name
    r_chair = library_search(query="chair", folder=str(lib_dir))
    assert [m["rel_path"] for m in r_chair["matches"]] == ["Oak_Dining_Chair.skp"]

    # Match by tag ("seating")
    r_tag = library_search(query="seating", folder=str(lib_dir))
    assert [m["rel_path"] for m in r_tag["matches"]] == ["Oak_Dining_Chair.skp"]

    # Match by material ("oak" matches both Chair and Table; Chair ranks first via name match)
    r_oak = library_search(query="oak", folder=str(lib_dir))
    assert [m["rel_path"] for m in r_oak["matches"]] == [
        "Oak_Dining_Chair.skp",
        "furniture/Steel_Table_1800.skp",
    ]

    # Multi-word query ("oak table") narrows to Steel_Table_1800 only
    r_multi = library_search(query="oak table", folder=str(lib_dir))
    assert [m["rel_path"] for m in r_multi["matches"]] == ["furniture/Steel_Table_1800.skp"]

    # Size range filters
    r_tall = library_search(folder=str(lib_dir), min_height_mm=2000)
    assert [m["rel_path"] for m in r_tall["matches"]] == ["Timber_Door_900x2100.skp"]

    r_wide = library_search(folder=str(lib_dir), min_width_mm=1000, max_width_mm=2000)
    assert {m["rel_path"] for m in r_wide["matches"]} == {
        "Classic_Window_1200.skp",
        "furniture/Steel_Table_1800.skp",
    }

    r_chair_sz = library_search(
        folder=str(lib_dir), max_width_mm=500, min_height_mm=800, max_height_mm=900
    )
    assert [m["rel_path"] for m in r_chair_sz["matches"]] == ["Oak_Dining_Chair.skp"]

    r_deep = library_search(folder=str(lib_dir), min_depth_mm=800, max_depth_mm=1000)
    assert [m["rel_path"] for m in r_deep["matches"]] == ["furniture/Steel_Table_1800.skp"]

    # Explicit tag & material filters
    r_mat = library_search(folder=str(lib_dir), material="glass")
    assert [m["rel_path"] for m in r_mat["matches"]] == ["Classic_Window_1200.skp"]
    r_tag_f = library_search(folder=str(lib_dir), tag="doors")
    assert [m["rel_path"] for m in r_tag_f["matches"]] == ["Timber_Door_900x2100.skp"]

    # Validation errors on inverted / negative ranges / bad limit
    assert "error" in library_search(folder=str(lib_dir), min_width_mm=1000, max_width_mm=500)
    assert "error" in library_search(folder=str(lib_dir), min_height_mm=-10)
    assert "error" in library_search(folder=str(lib_dir), limit=0)


# ---------------------------------------------------------------------------
# 3. Offline MCP tools (direct + stdio) and `saie library` CLI
# ---------------------------------------------------------------------------


def test_library_mcp_tools_never_touch_bridge_and_cli_works(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    lib_dir = _build_sample_library(tmp_path / "lib")

    # Direct MCP calls must never touch the WebSocket bridge
    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Offline library_* tool attempted to touch WebSocket bridge!")

    monkeypatch.setattr(mcp_server_mod, "_get_client", _forbid)
    monkeypatch.setattr(mcp_server_mod, "_call", _forbid)

    idx_res = json.loads(mcp_server_mod.library_index(str(lib_dir)))
    assert "error" not in idx_res and idx_res["total_files"] == 5

    srch_res = json.loads(
        mcp_server_mod.library_search(query="steel", folder=str(lib_dir), min_width_mm=1500)
    )
    assert "error" not in srch_res
    assert [m["rel_path"] for m in srch_res["matches"]] == ["furniture/Steel_Table_1800.skp"]

    # CLI `saie library index` and `saie library search` with dead port
    dead_port = _unused_local_port()
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(dead_port)

    r_idx = subprocess.run(
        [sys.executable, "-m", "su_mcp_bridge.cli.sb", "library", "index", str(lib_dir), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert r_idx.returncode == 0, r_idx.stderr
    assert json.loads(r_idx.stdout)["cached_count"] == 5

    r_srch = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "library",
            "search",
            "chair",
            "--folder",
            str(lib_dir),
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert r_srch.returncode == 0, r_srch.stderr
    assert len(json.loads(r_srch.stdout)["matches"]) == 1

    # Human-readable CLI output
    r_hr = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "library",
            "search",
            "door",
            "--folder",
            str(lib_dir),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert r_hr.returncode == 0 and "Timber_Door_900x2100" in r_hr.stdout


def test_library_mcp_stdio_offline(tmp_path: pathlib.Path):
    """Spawn real MCP server over stdio with nothing listening on SKETCHUP_PORT."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    lib_dir = _build_sample_library(tmp_path / "lib")
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env | {"SAIE_MCP_TOOLS": "all"},
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            assert "library_index" in names and "library_search" in names

            res_idx = await session.call_tool("library_index", {"folder": str(lib_dir)})
            idx_data = json.loads(res_idx.content[0].text)
            assert idx_data["status"] == "indexed"

            res_srch = await session.call_tool(
                "library_search",
                {"query": "window", "folder": str(lib_dir), "min_width_mm": 1000},
            )
            srch_data = json.loads(res_srch.content[0].text)
            assert [m["rel_path"] for m in srch_data["matches"]] == ["Classic_Window_1200.skp"]

    asyncio.run(_run())


def test_library_skp_fixtures_open_in_sketchup_c_api_if_installed(tmp_path: pathlib.Path):
    """When SketchUp 2025's SketchUpAPI.dll is available locally, verify all valid fixtures open with status 0."""
    if sys.platform != "win32" or not SKETCHUP_API_DLL.is_file():
        pytest.skip("SketchUp 2025 SketchUpAPI.dll not installed on this runner")

    lib_dir = _build_sample_library(tmp_path / "lib")
    su = ctypes.CDLL(str(SKETCHUP_API_DLL))

    class SUModelRef(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p)]

    su.SUInitialize.restype = None
    su.SUTerminate.restype = None
    su.SUModelCreateFromFileWithStatus.argtypes = [
        ctypes.POINTER(SUModelRef),
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    su.SUModelCreateFromFileWithStatus.restype = ctypes.c_int
    su.SUModelRelease.argtypes = [ctypes.POINTER(SUModelRef)]
    su.SUModelRelease.restype = ctypes.c_int

    su.SUInitialize()
    try:
        for rel in (
            "Oak_Dining_Chair.skp",
            "Timber_Door_900x2100.skp",
            "furniture/Steel_Table_1800.skp",
            "Classic_Window_1200.skp",
        ):
            model = SUModelRef()
            load_status = ctypes.c_int(-1)
            rc = su.SUModelCreateFromFileWithStatus(
                ctypes.byref(model),
                str(lib_dir / rel).encode("utf-8"),
                ctypes.byref(load_status),
            )
            assert rc == 0 and load_status.value == 0, f"{rel}: rc={rc}, status={load_status.value}"
            assert su.SUModelRelease(ctypes.byref(model)) == 0
    finally:
        su.SUTerminate()


def test_thumbnail_extraction_handles_real_vff_preview_and_skips_placeholder(
    tmp_path: pathlib.Path,
):
    """Real >1x1 VFF preview thumbnails are resized to <=128px; 1x1 placeholders return None."""
    thumb_dir = tmp_path / ".saie_library_thumbs"

    # 1. Standard OpenSKP VFF file has only a 1x1 placeholder -> returns None
    plain_skp = tmp_path / "plain.skp"
    assert "error" not in file_build(
        {"units": "mm", "faces": [{"points": [[0, 0, 0], [100, 0, 0], [100, 100, 0]]}]},
        str(plain_skp),
    )
    assert library_mod._extract_thumbnail(plain_skp, thumb_dir, "plain.skp") is None

    # 2. VFF zip containing a real 256x200 meta/preview_thumbnail.png -> extracted & resized <=128px
    preview_skp = tmp_path / "with_preview.skp"
    buf = io.BytesIO()
    Image.new("RGB", (256, 200), (120, 160, 200)).save(buf, format="PNG")
    with zipfile.ZipFile(preview_skp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta/preview_thumbnail.png", buf.getvalue())

    thumb = library_mod._extract_thumbnail(preview_skp, thumb_dir, "with_preview.skp")
    assert thumb is not None
    assert thumb["source"] == "meta/preview_thumbnail.png"
    assert thumb["width"] == 128
    assert thumb["height"] == 100
    assert not pathlib.Path(thumb["path"]).is_absolute()
    assert thumb["path"].startswith(".saie_library_thumbs/")
    assert (tmp_path / thumb["path"]).is_file()


def _embed_preview_thumbnail(skp_path: pathlib.Path, size: tuple[int, int] = (200, 160)) -> None:
    """Replace VFF's 1x1 preview placeholder with a real PNG while preserving the VFF header."""
    raw = skp_path.read_bytes()
    pk_off = raw.find(b"PK\x03\x04")
    assert pk_off >= 0, "Expected VFF ZIP archive inside .skp"
    vff_preamble = raw[:pk_off]

    buf = io.BytesIO()
    Image.new("RGB", size, (90, 140, 190)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    zip_out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw[pk_off:]), "r") as zin,
        zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        replaced = False
        for info in zin.infolist():
            if info.filename.lower() == "meta/preview_thumbnail.png":
                zout.writestr(info, png_bytes)
                replaced = True
            else:
                zout.writestr(info, zin.read(info.filename))
        if not replaced:
            zout.writestr("meta/preview_thumbnail.png", png_bytes)
    skp_path.write_bytes(vff_preamble + zip_out.getvalue())


def test_moved_library_folder_keeps_relative_thumbnail_paths_and_cache_valid(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """Moving an indexed library folder preserves thumbnail paths, search results, and cache hits."""
    orig_dir = _build_sample_library(tmp_path / "orig_lib")
    _embed_preview_thumbnail(orig_dir / "Oak_Dining_Chair.skp")

    res1 = library_index(str(orig_dir))
    assert "error" not in res1
    idx_path = orig_dir / INDEX_FILENAME
    raw_idx = json.loads(idx_path.read_text(encoding="utf-8"))
    chair_raw = next(e for e in raw_idx["entries"] if e["rel_path"] == "Oak_Dining_Chair.skp")
    assert chair_raw["thumbnail"] is not None
    rel_thumb = chair_raw["thumbnail"]["path"]
    assert not pathlib.Path(rel_thumb).is_absolute()
    assert rel_thumb.startswith(".saie_library_thumbs/")
    assert "abs_path" not in chair_raw["thumbnail"]
    assert (orig_dir / rel_thumb).is_file()

    # Returned library_index entry includes resolved abs_path that opens directly
    chair_res1 = next(e for e in res1["entries"] if e["rel_path"] == "Oak_Dining_Chair.skp")
    assert chair_res1["thumbnail"]["path"] == rel_thumb
    assert pathlib.Path(chair_res1["thumbnail"]["abs_path"]).resolve() == (
        orig_dir / rel_thumb
    ).resolve()
    with Image.open(chair_res1["thumbnail"]["abs_path"]) as img1:
        assert img1.size == (128, 102)

    # Move the entire library folder (including .saie_library_index.json and .saie_library_thumbs/)
    moved_dir = tmp_path / "relocated_lib"
    shutil.move(str(orig_dir), str(moved_dir))
    assert not orig_dir.exists()

    # Run from an unrelated working directory so opening relative thumbnail.path directly would fail
    other_cwd = tmp_path / "unrelated_cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    assert not pathlib.Path(rel_thumb).exists()

    # 1. Search immediately after moving (without re-indexing): abs_path opens directly & file_path stays valid
    srch = library_search(query="chair", folder=str(moved_dir))
    assert "error" not in srch
    assert len(srch["matches"]) == 1
    match = srch["matches"][0]
    assert match["thumbnail"]["path"] == rel_thumb
    assert not pathlib.Path(match["thumbnail"]["path"]).is_absolute()
    expected_moved_thumb = (moved_dir / rel_thumb).resolve()
    assert pathlib.Path(match["thumbnail"]["abs_path"]).is_absolute()
    assert pathlib.Path(match["thumbnail"]["abs_path"]).resolve() == expected_moved_thumb
    with Image.open(match["thumbnail"]["abs_path"]) as img_srch:
        assert img_srch.size == (128, 102)
    assert pathlib.Path(match["file_path"]).resolve() == (moved_dir / "Oak_Dining_Chair.skp").resolve()
    assert pathlib.Path(match["file_path"]).is_file()

    # 2. Re-indexing the moved folder gets a full cache hit (0 re-parses), keeps JSON relative, and returns valid abs_path
    parsed_calls: list[str] = []
    orig_index_single = library_mod._index_single_file

    def _spy(skp_path: pathlib.Path, rel_path: str, *args: Any, **kwargs: Any):
        parsed_calls.append(rel_path)
        return orig_index_single(skp_path, rel_path, *args, **kwargs)

    monkeypatch.setattr(library_mod, "_index_single_file", _spy)

    res2 = library_index(str(moved_dir))
    assert "error" not in res2
    assert parsed_calls == []
    assert res2["indexed_count"] == 0
    assert res2["cached_count"] == 5
    chair_after = next(e for e in res2["entries"] if e["rel_path"] == "Oak_Dining_Chair.skp")
    assert chair_after["thumbnail"]["path"] == rel_thumb
    assert pathlib.Path(chair_after["thumbnail"]["abs_path"]).resolve() == expected_moved_thumb
    with Image.open(chair_after["thumbnail"]["abs_path"]) as img_after:
        assert img_after.size == (128, 102)
    assert pathlib.Path(chair_after["file_path"]).resolve() == (
        moved_dir / "Oak_Dining_Chair.skp"
    ).resolve()

    # Persisted index JSON on disk still stores relative path only (no stale abs_path)
    raw_idx_after = json.loads((moved_dir / INDEX_FILENAME).read_text(encoding="utf-8"))
    chair_raw_after = next(
        e for e in raw_idx_after["entries"] if e["rel_path"] == "Oak_Dining_Chair.skp"
    )
    assert chair_raw_after["thumbnail"]["path"] == rel_thumb
    assert "abs_path" not in chair_raw_after["thumbnail"]
