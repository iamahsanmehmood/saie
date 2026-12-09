"""tests/unit/test_asset_fetch.py — Mocked-HTTP unit tests for CC0 asset search & fetch.

Covers:
  - Poly Haven & ambientCG public API search (`asset_search`) with mocked HTTP (no network).
  - Poly Haven 3D model `.gltf` + `.bin` fetch (`asset_fetch`): MD5 check, automatic
    `file_import_mesh` conversion to `.skp`, `saie_asset` attributes (`source_url`, `author`,
    `licence="CC0 1.0"`) on component definition & instance, and `manifest.json` next to files.
  - ambientCG PBR material `.zip` fetch: safe extraction, Pillow mean RGB swatch `.skp` with
    `saie_asset` provenance attributes on material/definition/instance, and `manifest.json`.
  - ambientCG 3D OBJ `.zip` fetch: safe extraction + mesh import to `.skp`.
  - Strict CC0 enforcement: non-CC0 licences (`CC-BY-4.0`, `CC-BY-NC-4.0`, `All Rights Reserved`,
    `GPL-3.0`) filtered from search and refused before any file write on fetch.
  - Strict refusal of 3D Warehouse and any non-allowlisted source, empty folder, path traversal,
    zip-slip, disallowed URLs, MD5 mismatch, and overwrite without `overwrite=True`.
  - Offline MCP tool calls (direct & stdio) and `saie asset search|fetch` CLI.
  - Optional SketchUp 2025 `SketchUpAPI.dll` ctypes open verification on generated `.skp` files.
"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import zipfile
from typing import Any

import numpy as np
import pytest
from PIL import Image

from su_mcp_bridge.core import asset_fetch as af_mod
from su_mcp_bridge.core.asset_fetch import (
    CC0_LICENCE,
    CC0_LICENCE_URL,
    asset_fetch,
    asset_search,
    verify_cc0_licence,
)
from su_mcp_bridge.core.file_mode import file_inspect
from su_mcp_bridge.mcp_server import server as mcp_server_mod

SKETCHUP_API_DLL = pathlib.Path(r"C:\Program Files\SketchUp\SketchUp 2025\SketchUp\SketchUpAPI.dll")


def _make_cube_gltf_and_bin() -> tuple[bytes, bytes]:
    """Build a valid uncompressed glTF 2.0 JSON + external .bin payload for a 0.5 x 0.5 x 0.8 m box."""
    dx, dy, dz = 0.5, 0.5, 0.8
    # Z-up vertices converted to glTF Y-up (x, z, -y)
    verts_z = [
        (0, 0, 0),
        (dx, 0, 0),
        (dx, dy, 0),
        (0, dy, 0),
        (0, 0, dz),
        (dx, 0, dz),
        (dx, dy, dz),
        (0, dy, dz),
    ]
    verts_y = [(x, z, -y) for x, y, z in verts_z]
    quads = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (0, 4, 7, 3),
        (1, 2, 6, 5),
    ]
    tris = []
    for a, b, c, d in quads:
        tris.extend([a, b, c, a, c, d])

    pos = np.asarray(verts_y, dtype="<f4")
    idx = np.asarray(tris, dtype="<u4")
    pos_b = pos.tobytes()
    idx_b = idx.tobytes()
    bin_bytes = pos_b + idx_b
    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "name": "ChairMesh",
                "primitives": [
                    {"attributes": {"POSITION": 0}, "indices": 1, "mode": 4, "material": 0}
                ],
            }
        ],
        "materials": [
            {
                "name": "Oak_Timber",
                "pbrMetallicRoughness": {"baseColorFactor": [0.7, 0.5, 0.3, 1.0]},
            }
        ],
        "buffers": [{"byteLength": len(bin_bytes), "uri": "TestChair_01.bin"}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_b)},
            {"buffer": 0, "byteOffset": len(pos_b), "byteLength": len(idx_b)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3"},
            {"bufferView": 1, "componentType": 5125, "count": len(idx), "type": "SCALAR"},
        ],
    }
    return json.dumps(gltf).encode("utf-8"), bin_bytes


def _make_material_zip(rgb: tuple[int, int, int] = (160, 110, 70)) -> bytes:
    """Build an in-memory ambientCG-style PBR material zip with Color.png + NormalGL.png."""
    color_buf = io.BytesIO()
    Image.new("RGB", (32, 32), rgb).save(color_buf, format="PNG")
    norm_buf = io.BytesIO()
    Image.new("RGB", (32, 32), (128, 128, 255)).save(norm_buf, format="PNG")

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("OakWood001_1K-PNG_Color.png", color_buf.getvalue())
        zf.writestr("OakWood001_1K-PNG_NormalGL.png", norm_buf.getvalue())
    return zbuf.getvalue()


def _make_obj_zip() -> bytes:
    """Build an in-memory zip containing a 1m cube Wavefront OBJ."""
    obj_text = "\n".join(
        [
            "v 0 0 0",
            "v 1 0 0",
            "v 1 1 0",
            "v 0 1 0",
            "v 0 0 1",
            "v 1 0 1",
            "v 1 1 1",
            "v 0 1 1",
            "f 1 4 3 2",
            "f 5 6 7 8",
            "f 1 2 6 5",
            "f 3 4 8 7",
            "f 1 5 8 4",
            "f 2 3 7 6",
        ]
    )
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("RockMesh01.obj", obj_text.encode("utf-8"))
    return zbuf.getvalue()


def _install_mock_http(
    monkeypatch: pytest.MonkeyPatch,
    routes: dict[str, bytes],
) -> list[str]:
    """Replace `_http_get_bytes` with a deterministic in-memory router and return requested URLs."""
    calls: list[str] = []

    def _fake_get_bytes(url: str, *, source: str, timeout: float = 30.0) -> bytes:
        # Still run the real allowlist URL guard so tests verify host/HTTPS enforcement!
        if not af_mod._is_allowed_url(url, source):
            raise ValueError(f"Refusing disallowed URL {url!r} for source {source!r}.")
        calls.append(url)
        if url in routes:
            return routes[url]
        for prefix, payload in routes.items():
            if prefix.endswith("*") and url.startswith(prefix[:-1]):
                return payload
        raise KeyError(f"Unmocked HTTP URL: {url}")

    monkeypatch.setattr(af_mod, "_http_get_bytes", _fake_get_bytes)
    return calls


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ---------------------------------------------------------------------------
# 1. Licence validator & strict source/3D Warehouse guards
# ---------------------------------------------------------------------------


def test_licence_validator_and_refusal_of_warehouse_and_non_cc0(tmp_path: pathlib.Path):
    for good in ("CC0", "CC0 1.0", "cc0-1.0", "CC0 1.0 Universal", CC0_LICENCE_URL):
        ok, canon = verify_cc0_licence(good)
        assert ok is True and canon == CC0_LICENCE

    for bad in (None, "", "CC-BY-4.0", "CC-BY-NC-4.0", "MIT", "GPL-3.0", "All Rights Reserved"):
        ok, reason = verify_cc0_licence(bad)
        assert ok is False and reason

    # 3D Warehouse and unknown sources strictly refused on search and fetch
    for bad_src in ("3dwarehouse", "3D_Warehouse", "sketchup", "sketchfab", "cgtrader", ""):
        r_s = asset_search("chair", source=bad_src)
        assert "error" in r_s
        r_f = asset_fetch("chair_01", source=bad_src, folder=str(tmp_path))
        assert "error" in r_f
        if "warehouse" in bad_src.lower() or "sketchup" in bad_src.lower():
            assert "3d warehouse" in r_s["error"].lower()
            assert "3d warehouse" in r_f["error"].lower()

    # Empty destination folder refused (no default download directory)
    r_nofolder = asset_fetch("TestChair_01", source="polyhaven", folder="")
    assert "error" in r_nofolder and "folder" in r_nofolder["error"].lower()

    # Path traversal in asset_id refused
    r_trav = asset_fetch("../escape", source="polyhaven", folder=str(tmp_path))
    assert "error" in r_trav

    # Disallowed URLs refused by host/scheme allowlist
    assert af_mod._is_allowed_url("https://api.polyhaven.com/assets", "polyhaven") is True
    assert af_mod._is_allowed_url("https://dl.polyhaven.org/file/x.gltf", "polyhaven") is True
    assert af_mod._is_allowed_url("https://ambientcg.com/api/v2/full_json", "ambientcg") is True
    assert (
        af_mod._is_allowed_url("https://acg-download.struffelproductions.com/a.zip", "ambientcg")
        is True
    )
    assert af_mod._is_allowed_url("http://api.polyhaven.com/assets", "polyhaven") is False
    assert af_mod._is_allowed_url("https://3dwarehouse.sketchup.com/a", "polyhaven") is False
    assert af_mod._is_allowed_url("file:///etc/passwd", "ambientcg") is False


# ---------------------------------------------------------------------------
# 2. asset_search: Poly Haven + ambientCG mocked HTTP + non-CC0 filtering
# ---------------------------------------------------------------------------


def test_asset_search_polyhaven_and_ambientcg_filters_non_cc0(monkeypatch: pytest.MonkeyPatch):
    ph_assets = {
        "TestChair_01": {
            "name": "Test Chair 01",
            "type": 2,
            "categories": ["furniture", "seating"],
            "tags": ["wood", "chair"],
            "authors": {"Jane Doe": "All"},
            "dimensions": [500.0, 500.0, 800.0],
            "polycount": 1200,
            "download_count": 5000,
        },
        "BadLic_Chair": {
            "name": "Non CC0 Chair",
            "type": 2,
            "categories": ["furniture"],
            "tags": ["chair"],
            "authors": {"Someone": "All"},
            "license": "CC-BY-4.0",
        },
    }
    acg_resp = {
        "foundAssets": [
            {
                "assetId": "OakWood001",
                "displayName": "Oak Wood 001",
                "dataType": "Material",
                "displayCategory": "Wood",
                "tags": ["wood", "oak", "planks"],
                "shortLink": "https://ambientcg.com/a/OakWood001",
                "previewImage": {"256-PNG": "https://ambientcg.com/preview/OakWood001.png"},
            },
            {
                "assetId": "ProprietaryWood",
                "displayName": "Proprietary Wood",
                "dataType": "Material",
                "tags": ["wood"],
                "license": "All Rights Reserved",
            },
        ]
    }

    _install_mock_http(
        monkeypatch,
        {
            "https://api.polyhaven.com/assets*": json.dumps(ph_assets).encode("utf-8"),
            "https://ambientcg.com/api/v2/full_json*": json.dumps(acg_resp).encode("utf-8"),
        },
    )

    res = asset_search("wood", source="all", asset_type="all", limit=10)
    assert "error" not in res, res
    assert res["licence_policy"] == "CC0 1.0 only"
    assert res["returned"] == 2
    ids = {(r["source"], r["asset_id"]) for r in res["results"]}
    assert ids == {("polyhaven", "TestChair_01"), ("ambientcg", "OakWood001")}
    assert all(r["licence"] == CC0_LICENCE for r in res["results"])
    assert any("Powered by Poly Haven" in a for a in res["attributions"])
    # Non-CC0 entries were filtered out with warnings
    assert len(res["warnings"]) >= 1

    # Model-only search on Poly Haven returns TestChair_01 with dimensions_mm & author
    res_m = asset_search("chair", source="polyhaven", asset_type="model", limit=5)
    assert res_m["returned"] == 1
    item = res_m["results"][0]
    assert item["asset_id"] == "TestChair_01"
    assert item["author"] == "Jane Doe"
    assert item["source_url"] == "https://polyhaven.com/a/TestChair_01"
    assert item["dimensions_mm"] == [500.0, 500.0, 800.0]


# ---------------------------------------------------------------------------
# 3. asset_fetch: Poly Haven model + ambientCG material & OBJ + provenance
# ---------------------------------------------------------------------------


def test_asset_fetch_polyhaven_model_and_ambientcg_material(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    gltf_bytes, bin_bytes = _make_cube_gltf_and_bin()
    gltf_md5 = hashlib.md5(gltf_bytes).hexdigest()
    bin_md5 = hashlib.md5(bin_bytes).hexdigest()
    mat_zip = _make_material_zip((160, 110, 70))
    obj_zip = _make_obj_zip()

    routes = {
        "https://api.polyhaven.com/info/TestChair_01": json.dumps(
            {
                "name": "Test Chair 01",
                "type": 2,
                "authors": {"Jane Doe": "All"},
                "categories": ["furniture"],
            }
        ).encode("utf-8"),
        "https://api.polyhaven.com/files/TestChair_01": json.dumps(
            {
                "gltf": {
                    "1k": {
                        "gltf": {
                            "url": "https://dl.polyhaven.org/file/ph-assets/Models/gltf/1k/TestChair_01/TestChair_01_1k.gltf",
                            "md5": gltf_md5,
                            "size": len(gltf_bytes),
                            "include": {
                                "TestChair_01.bin": {
                                    "url": "https://dl.polyhaven.org/file/ph-assets/Models/gltf/4k/TestChair_01/TestChair_01.bin",
                                    "md5": bin_md5,
                                    "size": len(bin_bytes),
                                }
                            },
                        }
                    }
                }
            }
        ).encode("utf-8"),
        "https://dl.polyhaven.org/file/ph-assets/Models/gltf/1k/TestChair_01/TestChair_01_1k.gltf": gltf_bytes,
        "https://dl.polyhaven.org/file/ph-assets/Models/gltf/4k/TestChair_01/TestChair_01.bin": bin_bytes,
        # ambientCG Material
        "https://ambientcg.com/api/v2/full_json?id=OakWood001&include=downloadData,tagData": json.dumps(
            {
                "foundAssets": [
                    {
                        "assetId": "OakWood001",
                        "displayName": "Oak Wood 001",
                        "dataType": "Material",
                        "shortLink": "https://ambientcg.com/a/OakWood001",
                        "downloadFolders": {
                            "default": {
                                "downloadFiletypeCategories": {
                                    "zip": {
                                        "downloads": [
                                            {
                                                "downloadLink": "https://ambientcg.com/get?file=OakWood001_1K-PNG.zip",
                                                "fileName": "OakWood001_1K-PNG.zip",
                                                "filetype": "zip",
                                                "attribute": "1K-PNG",
                                                "size": len(mat_zip),
                                            }
                                        ]
                                    }
                                }
                            }
                        },
                    }
                ]
            }
        ).encode("utf-8"),
        "https://ambientcg.com/get?file=OakWood001_1K-PNG.zip": mat_zip,
        # ambientCG Terrain / OBJ
        "https://ambientcg.com/api/v2/full_json?id=RockMesh01&include=downloadData,tagData": json.dumps(
            {
                "foundAssets": [
                    {
                        "assetId": "RockMesh01",
                        "displayName": "Rock Mesh 01",
                        "dataType": "3DModel",
                        "shortLink": "https://ambientcg.com/a/RockMesh01",
                        "downloadFolders": {
                            "default": {
                                "downloadFiletypeCategories": {
                                    "zip": {
                                        "downloads": [
                                            {
                                                "downloadLink": "https://ambientcg.com/get?file=RockMesh01_1K.zip",
                                                "fileName": "RockMesh01_1K.zip",
                                                "filetype": "zip",
                                                "attribute": "1K",
                                                "size": len(obj_zip),
                                            }
                                        ]
                                    }
                                }
                            }
                        },
                    }
                ]
            }
        ).encode("utf-8"),
        "https://ambientcg.com/get?file=RockMesh01_1K.zip": obj_zip,
    }
    _install_mock_http(monkeypatch, routes)

    dest = tmp_path / "cc0_assets"

    # 1. Fetch Poly Haven model
    r_ph = asset_fetch("TestChair_01", "polyhaven", str(dest))
    assert "error" not in r_ph, r_ph
    assert r_ph["status"] == "fetched"
    assert r_ph["licence"] == CC0_LICENCE
    assert r_ph["author"] == "Jane Doe"
    assert r_ph["source_url"] == "https://polyhaven.com/a/TestChair_01"

    skp_ph = pathlib.Path(r_ph["skp_path"])
    assert skp_ph.is_file()
    insp_ph = file_inspect(str(skp_ph), target="TestChair_01")
    assert insp_ph["counts"]["faces"] == 6
    assert insp_ph["is_solid"] is True
    def_attrs = insp_ph["attribute_dictionaries"]["definition"]["saie_asset"]
    inst_attrs = insp_ph["attribute_dictionaries"]["instance"]["saie_asset"]
    for ad in (def_attrs, inst_attrs):
        assert ad["source"] == "polyhaven"
        assert ad["source_url"] == "https://polyhaven.com/a/TestChair_01"
        assert ad["author"] == "Jane Doe"
        assert ad["licence"] == CC0_LICENCE
        assert ad["licence_url"] == CC0_LICENCE_URL

    # Per-asset manifest.json right next to files
    m_ph = json.loads(pathlib.Path(r_ph["manifest_path"]).read_text(encoding="utf-8"))
    assert m_ph["source_url"] == "https://polyhaven.com/a/TestChair_01"
    assert m_ph["author"] == "Jane Doe"
    assert m_ph["licence"] == CC0_LICENCE
    assert m_ph["skp_file"] == "TestChair_01.skp"

    # Refuses overwrite without overwrite=True
    r_dup = asset_fetch("TestChair_01", "polyhaven", str(dest))
    assert "error" in r_dup and "overwrite" in r_dup["error"].lower()

    # 2. Fetch ambientCG material -> swatch .skp with sampled diffuse RGB + attributes + manifest
    r_acg = asset_fetch("OakWood001", "ambientcg", str(dest))
    assert "error" not in r_acg, r_acg
    skp_acg = pathlib.Path(r_acg["skp_path"])
    assert skp_acg.is_file()
    insp_acg = file_inspect(str(skp_acg), target="OakWood001")
    assert insp_acg["counts"]["faces"] == 1
    assert insp_acg["materials"][0]["rgb"] == [160, 110, 70]
    acg_def_attrs = insp_acg["attribute_dictionaries"]["definition"]["saie_asset"]
    assert acg_def_attrs["source_url"] == "https://ambientcg.com/a/OakWood001"
    assert acg_def_attrs["author"] == "ambientCG (Lennart Demes)"
    assert acg_def_attrs["licence"] == CC0_LICENCE
    assert acg_def_attrs["diffuse_map"] == "OakWood001_1K-PNG_Color.png"

    # 3. Fetch ambientCG OBJ zip -> mesh imported to .skp with 6 faces
    r_obj = asset_fetch("RockMesh01", "ambientcg", str(dest))
    assert "error" not in r_obj, r_obj
    insp_obj = file_inspect(r_obj["skp_path"], target="RockMesh01")
    assert insp_obj["counts"]["faces"] == 6
    assert insp_obj["attribute_dictionaries"]["definition"]["saie_asset"]["licence"] == CC0_LICENCE

    # Root folder manifest.json lists all 3 assets with relative paths
    root_m = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    assert set(root_m["assets"].keys()) == {
        "polyhaven:TestChair_01",
        "ambientcg:OakWood001",
        "ambientcg:RockMesh01",
    }


# ---------------------------------------------------------------------------
# 4. Refusal on non-CC0 fetch, bad MD5, and zip-slip / traversal
# ---------------------------------------------------------------------------


def test_asset_fetch_refuses_non_cc0_bad_md5_and_zip_slip(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. Non-CC0 asset refused before creating asset directory
    _install_mock_http(
        monkeypatch,
        {
            "https://api.polyhaven.com/info/NonFree_01": json.dumps(
                {"name": "NonFree", "type": 2, "license": "CC-BY-NC-4.0"}
            ).encode("utf-8"),
        },
    )
    r_nc = asset_fetch("NonFree_01", "polyhaven", str(tmp_path))
    assert "error" in r_nc and "cc0" in r_nc["error"].lower()
    assert not (tmp_path / "NonFree_01").exists()

    # 2. Bad MD5 refused
    _install_mock_http(
        monkeypatch,
        {
            "https://api.polyhaven.com/info/BadHash_01": json.dumps(
                {"name": "BadHash", "type": 2}
            ).encode("utf-8"),
            "https://api.polyhaven.com/files/BadHash_01": json.dumps(
                {
                    "gltf": {
                        "1k": {
                            "gltf": {
                                "url": "https://dl.polyhaven.org/file/x/BadHash_01.gltf",
                                "md5": "0" * 32,
                            }
                        }
                    }
                }
            ).encode("utf-8"),
            "https://dl.polyhaven.org/file/x/BadHash_01.gltf": b"{}",
        },
    )
    r_md5 = asset_fetch("BadHash_01", "polyhaven", str(tmp_path))
    assert "error" in r_md5 and "md5" in r_md5["error"].lower()

    # 3. Zip-slip entry inside ambientCG archive refused
    evil_zip = io.BytesIO()
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../pwned.txt", b"evil")
    _install_mock_http(
        monkeypatch,
        {
            "https://ambientcg.com/api/v2/full_json?id=EvilZip01&include=downloadData,tagData": json.dumps(
                {
                    "foundAssets": [
                        {
                            "assetId": "EvilZip01",
                            "dataType": "Material",
                            "downloadFolders": {
                                "default": {
                                    "downloadFiletypeCategories": {
                                        "zip": {
                                            "downloads": [
                                                {
                                                    "downloadLink": "https://ambientcg.com/get?file=EvilZip01.zip",
                                                    "fileName": "EvilZip01.zip",
                                                    "filetype": "zip",
                                                    "attribute": "1K-JPG",
                                                }
                                            ]
                                        }
                                    }
                                }
                            },
                        }
                    ]
                }
            ).encode("utf-8"),
            "https://ambientcg.com/get?file=EvilZip01.zip": evil_zip.getvalue(),
        },
    )
    r_slip = asset_fetch("EvilZip01", "ambientcg", str(tmp_path))
    assert "error" in r_slip and "unsafe" in r_slip["error"].lower()
    assert not (tmp_path.parent / "pwned.txt").exists()


# ---------------------------------------------------------------------------
# 5. Offline MCP (direct & stdio) and CLI `saie asset`
# ---------------------------------------------------------------------------


def test_asset_mcp_tools_never_touch_bridge_and_cli_refuses_warehouse(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("asset_* tool attempted to touch WebSocket bridge!")

    monkeypatch.setattr(mcp_server_mod, "_get_client", _forbid)
    monkeypatch.setattr(mcp_server_mod, "_call", _forbid)

    # Mocked MCP direct search
    _install_mock_http(
        monkeypatch,
        {
            "https://api.polyhaven.com/assets*": json.dumps(
                {"SimpleStool": {"name": "Simple Stool", "type": 2, "authors": {"Alex": "All"}}}
            ).encode("utf-8"),
        },
    )
    res_s = json.loads(mcp_server_mod.asset_search(query="stool", source="polyhaven"))
    assert res_s["returned"] == 1
    assert res_s["results"][0]["asset_id"] == "SimpleStool"

    # Direct MCP refusal of 3D Warehouse
    res_w = json.loads(
        mcp_server_mod.asset_fetch(asset_id="x", source="3dwarehouse", folder=str(tmp_path))
    )
    assert "error" in res_w and "3d warehouse" in res_w["error"].lower()

    # CLI refusal of 3D Warehouse exits non-zero without touching SketchUp bridge
    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "su_mcp_bridge.cli.sb",
            "asset",
            "search",
            "chair",
            "--source",
            "3dwarehouse",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc.returncode != 0
    assert "3d warehouse" in proc.stderr.lower()


def test_asset_mcp_stdio_registers_tools_and_enforces_cc0(tmp_path: pathlib.Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ)
    env["SKETCHUP_HOST"] = "127.0.0.1"
    env["SKETCHUP_PORT"] = str(_unused_local_port())

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "su_mcp_bridge.mcp_server.server"],
            env=env,
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            assert "asset_search" in names and "asset_fetch" in names

            # Refusal over stdio needs zero network
            res = await session.call_tool(
                "asset_fetch",
                {"asset_id": "abc", "source": "3dwarehouse", "folder": str(tmp_path)},
            )
            data = json.loads(res.content[0].text)
            assert "error" in data and "3d warehouse" in data["error"].lower()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 6. SketchUp 2025 SketchUpAPI.dll ctypes check on fetched .skp outputs
# ---------------------------------------------------------------------------


def test_fetched_asset_skps_open_in_sketchup_c_api_if_installed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    if sys.platform != "win32" or not SKETCHUP_API_DLL.is_file():
        pytest.skip("SketchUp 2025 SketchUpAPI.dll not installed on this runner")

    gltf_bytes, bin_bytes = _make_cube_gltf_and_bin()
    mat_zip = _make_material_zip((140, 95, 65))
    _install_mock_http(
        monkeypatch,
        {
            "https://api.polyhaven.com/info/TestChair_01": json.dumps(
                {"name": "Test Chair 01", "type": 2, "authors": {"Jane Doe": "All"}}
            ).encode("utf-8"),
            "https://api.polyhaven.com/files/TestChair_01": json.dumps(
                {
                    "gltf": {
                        "1k": {
                            "gltf": {
                                "url": "https://dl.polyhaven.org/file/ph/TestChair_01_1k.gltf",
                                "md5": hashlib.md5(gltf_bytes).hexdigest(),
                                "include": {
                                    "TestChair_01.bin": {
                                        "url": "https://dl.polyhaven.org/file/ph/TestChair_01.bin",
                                        "md5": hashlib.md5(bin_bytes).hexdigest(),
                                    }
                                },
                            }
                        }
                    }
                }
            ).encode("utf-8"),
            "https://dl.polyhaven.org/file/ph/TestChair_01_1k.gltf": gltf_bytes,
            "https://dl.polyhaven.org/file/ph/TestChair_01.bin": bin_bytes,
            "https://ambientcg.com/api/v2/full_json?id=OakWood001&include=downloadData,tagData": json.dumps(
                {
                    "foundAssets": [
                        {
                            "assetId": "OakWood001",
                            "displayName": "Oak Wood 001",
                            "dataType": "Material",
                            "shortLink": "https://ambientcg.com/a/OakWood001",
                            "downloadFolders": {
                                "default": {
                                    "downloadFiletypeCategories": {
                                        "zip": {
                                            "downloads": [
                                                {
                                                    "downloadLink": "https://ambientcg.com/get?file=OakWood001_1K-PNG.zip",
                                                    "fileName": "OakWood001_1K-PNG.zip",
                                                    "filetype": "zip",
                                                    "attribute": "1K-PNG",
                                                }
                                            ]
                                        }
                                    }
                                }
                            },
                        }
                    ]
                }
            ).encode("utf-8"),
            "https://ambientcg.com/get?file=OakWood001_1K-PNG.zip": mat_zip,
        },
    )

    dest = tmp_path / "assets"
    r1 = asset_fetch("TestChair_01", "polyhaven", str(dest))
    r2 = asset_fetch("OakWood001", "ambientcg", str(dest))
    assert "error" not in r1 and "error" not in r2

    su = ctypes.CDLL(str(SKETCHUP_API_DLL))

    class SURef(ctypes.Structure):
        _fields_ = [("ptr", ctypes.c_void_p)]

    su.SUInitialize.restype = None
    su.SUTerminate.restype = None
    su.SUModelCreateFromFileWithStatus.argtypes = [
        ctypes.POINTER(SURef),
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    su.SUModelCreateFromFileWithStatus.restype = ctypes.c_int
    su.SUModelGetNumComponentDefinitions.argtypes = [SURef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUModelGetNumComponentDefinitions.restype = ctypes.c_int
    su.SUModelGetComponentDefinitions.argtypes = [
        SURef,
        ctypes.c_size_t,
        ctypes.POINTER(SURef),
        ctypes.POINTER(ctypes.c_size_t),
    ]
    su.SUModelGetComponentDefinitions.restype = ctypes.c_int
    su.SUComponentDefinitionGetEntities.argtypes = [SURef, ctypes.POINTER(SURef)]
    su.SUComponentDefinitionGetEntities.restype = ctypes.c_int
    su.SUEntitiesGetNumFaces.argtypes = [SURef, ctypes.POINTER(ctypes.c_size_t)]
    su.SUEntitiesGetNumFaces.restype = ctypes.c_int
    su.SUModelRelease.argtypes = [ctypes.POINTER(SURef)]
    su.SUModelRelease.restype = ctypes.c_int

    su.SUInitialize()
    try:
        for skp_p, exp_faces in ((r1["skp_path"], 6), (r2["skp_path"], 1)):
            model = SURef()
            status = ctypes.c_int(-1)
            rc = su.SUModelCreateFromFileWithStatus(
                ctypes.byref(model),
                str(skp_p).encode("utf-8"),
                ctypes.byref(status),
            )
            assert rc == 0 and status.value == 0, f"{skp_p}: rc={rc}, status={status.value}"
            defs = (SURef * 1)()
            got = ctypes.c_size_t(0)
            assert su.SUModelGetComponentDefinitions(model, 1, defs, ctypes.byref(got)) == 0
            assert got.value == 1
            ents = SURef()
            assert su.SUComponentDefinitionGetEntities(defs[0], ctypes.byref(ents)) == 0
            nf = ctypes.c_size_t(0)
            assert su.SUEntitiesGetNumFaces(ents, ctypes.byref(nf)) == 0
            assert nf.value == exp_faces
            assert su.SUModelRelease(ctypes.byref(model)) == 0
    finally:
        su.SUTerminate()
