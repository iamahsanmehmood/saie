"""core/asset_fetch.py — CC0-only 3D asset & material search/fetch via public APIs.

Supports ONLY verified CC0 public REST APIs:
  - **Poly Haven** (``https://api.polyhaven.com``) — CC0 1.0 models, PBR textures, HDRIs.
  - **ambientCG** (``https://ambientcg.com/api/v2/full_json``) — CC0 1.0 materials, decals, terrains, HDRIs.

Strict policy:
  - Uses official public JSON APIs only (never scrapes HTML pages).
  - Refuses 3D Warehouse (prohibited by its terms) and any non-allowlisted source.
  - Refuses any asset whose metadata declares a non-CC0 licence before writing files.
  - Never uses a default download folder — callers must supply ``folder`` explicitly.
  - Records ``source_url``, ``author``, and ``licence`` both inside the generated ``.skp``
    component's ``saie_asset`` attribute dictionary and in ``manifest.json`` next to the files.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from typing import Any

import numpy as np
import openskp
from PIL import Image

from su_mcp_bridge.core.file_mode import INCHES_TO_MM
from su_mcp_bridge.core.mesh_import import file_import_mesh

USER_AGENT = "SAIE/1.0.0 (+https://github.com/iamahsanmehmood/saie)"

CC0_LICENCE = "CC0 1.0"
CC0_LICENCE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"

ALLOWED_SOURCES: tuple[str, ...] = ("polyhaven", "ambientcg")
SUPPORTED_ASSET_TYPES: tuple[str, ...] = ("all", "model", "material", "hdri")

POLYHAVEN_API_BASE = "https://api.polyhaven.com"
AMBIENTCG_API_V2 = "https://ambientcg.com/api/v2/full_json"

# Allowlisted HTTPS host suffixes per source (including official CDNs)
_ALLOWED_HOST_SUFFIXES: dict[str, tuple[str, ...]] = {
    "polyhaven": ("polyhaven.com", "polyhaven.org"),
    "ambientcg": ("ambientcg.com", "struffelproductions.com"),
}

_FORBIDDEN_WAREHOUSE_TOKENS = (
    "3dwarehouse",
    "3d_warehouse",
    "3d-warehouse",
    "warehouse",
    "sketchup",
)

_CC0_VALID_RE = re.compile(
    r"^(cc0(\s*[- ]\s*1\.0(\s+universal)?)?|public\s+domain\s*\(?cc0\)?|"
    r"https?://creativecommons\.org/publicdomain/zero/1\.0/?)$",
    re.IGNORECASE,
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


# ---------------------------------------------------------------------------
# Licence, source, and URL validation helpers
# ---------------------------------------------------------------------------


def verify_cc0_licence(licence: str | None) -> tuple[bool, str]:
    """Return ``(True, 'CC0 1.0')`` if *licence* explicitly denotes CC0, else ``(False, reason)``."""
    if licence is None:
        return False, "Licence is missing; only explicit CC0 assets are allowed."
    cleaned = str(licence).strip()
    if not cleaned:
        return False, "Licence is empty; only explicit CC0 assets are allowed."
    if _CC0_VALID_RE.match(cleaned):
        return True, CC0_LICENCE
    return False, f"Refusing non-CC0 licence {cleaned!r}; only CC0 1.0 assets are allowed."


def _check_metadata_licence(meta: dict[str, Any], source: str) -> tuple[bool, str]:
    """Inspect any licence fields in API metadata; refuse immediately if any non-CC0 value appears."""
    licence_keys = ("license", "licence", "licenseName", "license_name", "licenseUrl", "rights")
    found_values: list[str] = []
    for key in licence_keys:
        val = meta.get(key)
        if val is not None and str(val).strip():
            found_values.append(str(val).strip())

    if found_values:
        for val in found_values:
            ok, msg = verify_cc0_licence(val)
            if not ok:
                return False, msg
        return True, CC0_LICENCE

    # Official Poly Haven and ambientCG public APIs serve CC0-only catalogs and do not
    # include a per-asset license key unless overridden in a payload.
    if source in ALLOWED_SOURCES:
        return True, CC0_LICENCE
    return False, f"Cannot verify CC0 licence for unsupported source {source!r}."


def _validate_source(source: str, *, allow_all: bool = False) -> tuple[str | None, str | None]:
    norm = (source or "").strip().lower()
    if not norm:
        return None, (
            f"source is required. Supported CC0 sources: {', '.join(ALLOWED_SOURCES)}"
            + (" (or 'all')." if allow_all else ".")
        )
    if any(tok in norm for tok in _FORBIDDEN_WAREHOUSE_TOKENS):
        return None, (
            f"Refusing source {source!r}: 3D Warehouse is strictly forbidden by its terms of "
            f"service. Only CC0 public API sources are allowed: {', '.join(ALLOWED_SOURCES)}."
        )
    allowed = (*ALLOWED_SOURCES, "all") if allow_all else ALLOWED_SOURCES
    if norm not in allowed:
        return None, (
            f"Unsupported source {source!r}. Only CC0 public API sources are allowed: "
            f"{', '.join(allowed)}."
        )
    return norm, None


def _is_allowed_url(url: str, source: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    suffixes = _ALLOWED_HOST_SUFFIXES.get(source, ())
    return any(host == suf or host.endswith(f".{suf}") for suf in suffixes)


def _validate_asset_id(asset_id: str) -> tuple[str | None, str | None]:
    aid = (asset_id or "").strip()
    if not aid:
        return None, "asset_id is required."
    if not _SAFE_ID_RE.match(aid) or ".." in aid:
        return None, f"Invalid asset_id {asset_id!r}: only alphanumeric, '.', '_', '-' allowed."
    return aid, None


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Ensure HTTP redirects stay on HTTPS and within the source's allowlisted hosts."""

    def __init__(self, source: str) -> None:
        super().__init__()
        self._source = source

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        if not _is_allowed_url(resolved, self._source):
            raise ValueError(
                f"Refusing redirect to disallowed URL {resolved!r} for source {self._source!r}."
            )
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _http_get_bytes(url: str, *, source: str, timeout: float = 30.0) -> bytes:
    """Fetch raw bytes over HTTPS from an allowlisted host with SAIE User-Agent."""
    if not _is_allowed_url(url, source):
        raise ValueError(f"Refusing disallowed URL {url!r} for source {source!r}.")
    opener = urllib.request.build_opener(_AllowlistedRedirectHandler(source))
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, */*",
        },
    )
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url and not _is_allowed_url(final_url, source):
            raise ValueError(
                f"Refusing response from disallowed URL {final_url!r} for source {source!r}."
            )
        return resp.read()


def _http_get_json(url: str, *, source: str, timeout: float = 20.0) -> Any:
    raw = _http_get_bytes(url, source=source, timeout=timeout)
    return json.loads(raw.decode("utf-8"))


# ---------------------------------------------------------------------------
# Safe filesystem helpers
# ---------------------------------------------------------------------------


def _safe_rel_target(base_dir: pathlib.Path, rel_path: str) -> pathlib.Path:
    """Resolve *rel_path* under *base_dir*, strictly rejecting path traversal."""
    cleaned = rel_path.replace("\\", "/").lstrip("/")
    if not cleaned:
        raise ValueError("Empty relative download path")
    parts = pathlib.PurePosixPath(cleaned).parts
    if any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        raise ValueError(f"Refusing unsafe relative path: {rel_path!r}")
    base_resolved = base_dir.resolve()
    target = (base_resolved / pathlib.Path(*parts)).resolve()
    if not target.is_relative_to(base_resolved):
        raise ValueError(f"Refusing path outside destination folder: {rel_path!r}")
    return target


def _write_bytes_atomic(target: pathlib.Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".saie_dl_", dir=str(target.parent))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(str(tmp_path), str(target))
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _write_json_atomic(target: pathlib.Path, payload: dict[str, Any]) -> None:
    raw = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _write_bytes_atomic(target, raw)


# ---------------------------------------------------------------------------
# Poly Haven helpers
# ---------------------------------------------------------------------------

_PH_TYPE_INT_TO_KIND: dict[int, str] = {
    0: "hdri",
    1: "material",
    2: "model",
}

_KIND_TO_PH_QUERY_TYPE: dict[str, str] = {
    "model": "models",
    "material": "textures",
    "hdri": "hdris",
}


def _ph_author_string(authors: Any) -> str:
    if isinstance(authors, dict) and authors:
        return ", ".join(str(k).strip() for k in authors if str(k).strip())
    if isinstance(authors, list) and authors:
        return ", ".join(str(k).strip() for k in authors if str(k).strip())
    if isinstance(authors, str) and authors.strip():
        return authors.strip()
    return "Poly Haven"


def _search_polyhaven(
    query: str,
    *,
    asset_type: str,
    limit: int,
    timeout: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    url = f"{POLYHAVEN_API_BASE}/assets"
    if asset_type in _KIND_TO_PH_QUERY_TYPE:
        url = f"{url}?t={_KIND_TO_PH_QUERY_TYPE[asset_type]}"
    payload = _http_get_json(url, source="polyhaven", timeout=timeout)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected Poly Haven /assets response shape (expected JSON object)")

    tokens = [t.lower() for t in query.split() if t.strip()]
    warnings: list[str] = []
    scored: list[tuple[int, int, str, dict[str, Any]]] = []

    for aid, meta in payload.items():
        if not isinstance(meta, dict):
            continue
        ok_lic, _lic_msg = _check_metadata_licence(meta, "polyhaven")
        if not ok_lic:
            warnings.append(f"Skipped Poly Haven asset {aid!r} with non-CC0 licence.")
            continue

        kind = _PH_TYPE_INT_TO_KIND.get(meta.get("type"), "other")
        if asset_type != "all" and kind != asset_type:
            continue

        name = str(meta.get("name") or aid)
        cats = [str(c) for c in (meta.get("categories") or [])]
        tags = [str(t) for t in (meta.get("tags") or [])]
        desc = str(meta.get("description") or "")
        author = _ph_author_string(meta.get("authors"))

        hay_name = f"{aid} {name}".lower()
        hay_all = " ".join([aid, name, *cats, *tags, desc, author]).lower()

        if tokens and not all(tok in hay_all for tok in tokens):
            continue

        score = 0
        for tok in tokens:
            if tok == aid.lower() or tok == name.lower():
                score += 10
            elif tok in hay_name:
                score += 5
            elif any(tok in c.lower() for c in cats):
                score += 3
            elif any(tok in t.lower() for t in tags):
                score += 2
            else:
                score += 1

        downloads = int(meta.get("download_count") or 0)
        dims = meta.get("dimensions")
        dims_mm = (
            [round(float(v), 2) for v in dims]
            if isinstance(dims, list) and len(dims) == 3
            else None
        )
        item: dict[str, Any] = {
            "source": "polyhaven",
            "asset_id": aid,
            "name": name,
            "asset_type": kind,
            "author": author,
            "licence": CC0_LICENCE,
            "licence_url": CC0_LICENCE_URL,
            "source_url": f"https://polyhaven.com/a/{aid}",
            "api_url": f"{POLYHAVEN_API_BASE}/info/{aid}",
            "categories": cats,
            "tags": tags,
            "polycount": meta.get("polycount"),
            "dimensions_mm": dims_mm,
            "thumbnail_url": meta.get("thumbnail_url"),
        }
        scored.append((score, downloads, aid, item))

    scored.sort(key=lambda r: (-r[0], -r[1], r[2]))
    return [r[3] for r in scored[:limit]], warnings


# ---------------------------------------------------------------------------
# ambientCG helpers
# ---------------------------------------------------------------------------

_ACG_DATATYPE_TO_KIND: dict[str, str] = {
    "3DModel": "model",
    "Terrain": "model",
    "Material": "material",
    "Decal": "material",
    "Atlas": "material",
    "PlainTexture": "material",
    "Brush": "material",
    "Substance": "material",
    "HDRI": "hdri",
}


def _acg_author_string(meta: dict[str, Any]) -> str:
    for key in ("author", "creator", "artist"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "ambientCG (Lennart Demes)"


def _search_ambientcg(
    query: str,
    *,
    asset_type: str,
    limit: int,
    timeout: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    params: dict[str, str] = {
        "include": "tagData,previewData,downloadData",
        "limit": str(max(1, min(limit * 2, 100))),
        "sort": "Popular",
    }
    if query.strip():
        params["q"] = query.strip()
    if asset_type == "material":
        params["type"] = "Material"
    elif asset_type == "hdri":
        params["type"] = "HDRI"
    elif asset_type == "model":
        # ambientCG API v2 accepts Terrain (OBJ) and 3DModel; client-side filter enforces kind
        params["type"] = "Terrain"

    url = f"{AMBIENTCG_API_V2}?{urllib.parse.urlencode(params)}"
    payload = _http_get_json(url, source="ambientcg", timeout=timeout)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected ambientCG API response shape (expected JSON object)")

    warnings: list[str] = []
    results: list[dict[str, Any]] = []

    for meta in payload.get("foundAssets") or []:
        if not isinstance(meta, dict):
            continue
        aid = str(meta.get("assetId") or "").strip()
        if not aid:
            continue
        ok_lic, _lic_msg = _check_metadata_licence(meta, "ambientcg")
        if not ok_lic:
            warnings.append(f"Skipped ambientCG asset {aid!r} with non-CC0 licence.")
            continue

        raw_dt = str(meta.get("dataType") or "")
        kind = _ACG_DATATYPE_TO_KIND.get(raw_dt, "other")
        if asset_type != "all" and kind != asset_type:
            continue

        preview_img = meta.get("previewImage")
        thumb_url = None
        if isinstance(preview_img, dict) and preview_img:
            thumb_url = (
                preview_img.get("256-PNG")
                or preview_img.get("128-PNG")
                or next(iter(preview_img.values()))
            )

        results.append(
            {
                "source": "ambientcg",
                "asset_id": aid,
                "name": str(meta.get("displayName") or aid),
                "asset_type": kind,
                "raw_data_type": raw_dt,
                "author": _acg_author_string(meta),
                "licence": CC0_LICENCE,
                "licence_url": CC0_LICENCE_URL,
                "source_url": str(meta.get("shortLink") or f"https://ambientcg.com/a/{aid}"),
                "api_url": f"{AMBIENTCG_API_V2}?id={urllib.parse.quote(aid)}&include=downloadData,tagData",
                "categories": [str(meta["displayCategory"])] if meta.get("displayCategory") else [],
                "tags": [str(t) for t in (meta.get("tags") or [])],
                "thumbnail_url": thumb_url,
            }
        )
        if len(results) >= limit:
            break

    return results, warnings


# ---------------------------------------------------------------------------
# Material swatch .skp builder (for CC0 PBR textures with no 3D mesh)
# ---------------------------------------------------------------------------


def _average_image_rgb(image_path: pathlib.Path | None) -> tuple[int, int, int]:
    if image_path is None or not image_path.is_file():
        return (180, 180, 180)
    try:
        with Image.open(image_path) as img:
            rgb = img.convert("RGB").resize((16, 16))
            arr = np.asarray(rgb, dtype=np.float64)
            if arr.size == 0:
                return (180, 180, 180)
            mean_rgb = arr.reshape(-1, 3).mean(axis=0)
            return (
                max(0, min(255, int(round(float(mean_rgb[0]))))),
                max(0, min(255, int(round(float(mean_rgb[1]))))),
                max(0, min(255, int(round(float(mean_rgb[2]))))),
            )
    except Exception:
        return (180, 180, 180)


def _write_material_swatch_skp(
    out_skp: pathlib.Path,
    *,
    component_name: str,
    diffuse_path: pathlib.Path | None,
    saie_attrs: dict[str, Any],
    skp_format: str = "vff",
) -> dict[str, Any]:
    """Write a 1000 x 1000 mm single-face CC0 material swatch component with provenance attributes."""
    rgb = _average_image_rgb(diffuse_path)
    half_in = 500.0 / INCHES_TO_MM
    attr_dicts = (("saie_asset", dict(saie_attrs)),)

    builder: Any = openskp.create() if skp_format == "classic" else openskp.create_vff()
    mat_id = builder.add_material(
        component_name,
        (rgb[0], rgb[1], rgb[2], 255),
        attribute_dicts=attr_dicts,
    )
    with builder.add_component_definition(component_name, attribute_dicts=attr_dicts) as d_ctx:
        d_ctx.add_face(
            [
                (-half_in, -half_in, 0.0),
                (half_in, -half_in, 0.0),
                (half_in, half_in, 0.0),
                (-half_in, half_in, 0.0),
            ],
            material=mat_id,
        )
    builder.add_instance(
        d_ctx,
        name=component_name,
        translation=(0.0, 0.0, 0.0),
        material=mat_id,
        attribute_dicts=attr_dicts,
    )

    out_skp.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".saie_mat_", suffix=".skp", dir=str(out_skp.parent))
    os.close(fd)
    tmp_path = pathlib.Path(tmp_name)
    try:
        builder.save(str(tmp_path))
        os.replace(str(tmp_path), str(out_skp))
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return {
        "status": "swatch_created",
        "output_path": str(out_skp),
        "component_name": component_name,
        "format": skp_format,
        "average_rgb": list(rgb),
        "bounds_mm": {
            "min": [-500.0, -500.0, 0.0],
            "max": [500.0, 500.0, 0.0],
            "size": [1000.0, 1000.0, 0.0],
        },
        "counts": {"output_faces": 1, "materials": 1},
    }


# ---------------------------------------------------------------------------
# Resolution & file selection helpers
# ---------------------------------------------------------------------------


def _pick_resolution_key(available: dict[str, Any], preferred: str) -> str | None:
    if not available:
        return None
    pref_l = preferred.strip().lower()
    for k in available:
        if k.lower() == pref_l:
            return k
    for fallback in ("1k", "2k", "4k", "8k"):
        for k in available:
            if k.lower() == fallback:
                return k
    return next(iter(available))


def _download_with_md5(
    url: str,
    target: pathlib.Path,
    *,
    source: str,
    expected_md5: str | None,
    timeout: float,
) -> int:
    data = _http_get_bytes(url, source=source, timeout=timeout)
    if expected_md5:
        actual = hashlib.md5(data).hexdigest().lower()
        if actual != expected_md5.strip().lower():
            raise ValueError(
                f"MD5 checksum mismatch for {url}: expected {expected_md5}, got {actual}."
            )
    _write_bytes_atomic(target, data)
    return len(data)


def _fetch_polyhaven_asset(
    asset_id: str,
    asset_dir: pathlib.Path,
    *,
    resolution: str,
    file_format: str,
    timeout: float,
) -> dict[str, Any]:
    info_url = f"{POLYHAVEN_API_BASE}/info/{urllib.parse.quote(asset_id)}"
    files_url = f"{POLYHAVEN_API_BASE}/files/{urllib.parse.quote(asset_id)}"

    info = _http_get_json(info_url, source="polyhaven", timeout=timeout)
    if not isinstance(info, dict) or not info:
        raise ValueError(f"Poly Haven asset {asset_id!r} not found.")

    ok_lic, lic_msg = _check_metadata_licence(info, "polyhaven")
    if not ok_lic:
        raise PermissionError(lic_msg)

    files_data = _http_get_json(files_url, source="polyhaven", timeout=timeout)
    if not isinstance(files_data, dict) or not files_data:
        raise ValueError(f"Poly Haven returned no file manifest for {asset_id!r}.")

    kind = _PH_TYPE_INT_TO_KIND.get(info.get("type"), "other")
    author = _ph_author_string(info.get("authors"))
    display_name = str(info.get("name") or asset_id)
    source_url = f"https://polyhaven.com/a/{asset_id}"

    downloaded: list[dict[str, Any]] = []
    primary_url = ""
    mesh_file: pathlib.Path | None = None
    diffuse_file: pathlib.Path | None = None

    if kind == "model":
        gltf_block = files_data.get("gltf")
        if not isinstance(gltf_block, dict) or not gltf_block:
            raise ValueError(
                f"Poly Haven model {asset_id!r} has no glTF download entry in /files/{asset_id}."
            )
        res_key = _pick_resolution_key(gltf_block, resolution)
        assert res_key is not None
        fmt_map = gltf_block[res_key]
        entry = fmt_map.get("gltf") or fmt_map.get("glb") or next(iter(fmt_map.values()))
        main_url = str(entry["url"])
        primary_url = main_url
        main_name = pathlib.PurePosixPath(urllib.parse.urlparse(main_url).path).name
        main_target = _safe_rel_target(asset_dir, main_name)
        nbytes = _download_with_md5(
            main_url,
            main_target,
            source="polyhaven",
            expected_md5=entry.get("md5"),
            timeout=timeout,
        )
        downloaded.append(
            {
                "rel_path": main_target.relative_to(asset_dir.resolve()).as_posix(),
                "url": main_url,
                "size_bytes": nbytes,
                "md5": entry.get("md5"),
            }
        )
        if main_target.suffix.lower() in (".gltf", ".glb", ".obj"):
            mesh_file = main_target

        includes = entry.get("include") or {}
        if isinstance(includes, dict):
            for rel_key, inc_spec in includes.items():
                if not isinstance(inc_spec, dict) or not inc_spec.get("url"):
                    continue
                inc_url = str(inc_spec["url"])
                inc_target = _safe_rel_target(asset_dir, str(rel_key))
                inc_bytes = _download_with_md5(
                    inc_url,
                    inc_target,
                    source="polyhaven",
                    expected_md5=inc_spec.get("md5"),
                    timeout=timeout,
                )
                downloaded.append(
                    {
                        "rel_path": inc_target.relative_to(asset_dir.resolve()).as_posix(),
                        "url": inc_url,
                        "size_bytes": inc_bytes,
                        "md5": inc_spec.get("md5"),
                    }
                )
    elif kind == "material":
        pref_fmt = "jpg" if file_format == "auto" else file_format.lower()
        for map_key in ("Diffuse", "nor_gl", "Rough", "AO", "Displacement"):
            map_block = files_data.get(map_key)
            if not isinstance(map_block, dict):
                continue
            res_key = _pick_resolution_key(map_block, resolution)
            if res_key is None or not isinstance(map_block[res_key], dict):
                continue
            fmt_choices = map_block[res_key]
            spec = fmt_choices.get(pref_fmt) or fmt_choices.get("jpg") or fmt_choices.get("png")
            if not isinstance(spec, dict) or not spec.get("url"):
                continue
            f_url = str(spec["url"])
            if not primary_url:
                primary_url = f_url
            fname = pathlib.PurePosixPath(urllib.parse.urlparse(f_url).path).name
            ftarget = _safe_rel_target(asset_dir, fname)
            nbytes = _download_with_md5(
                f_url,
                ftarget,
                source="polyhaven",
                expected_md5=spec.get("md5"),
                timeout=timeout,
            )
            downloaded.append(
                {
                    "rel_path": ftarget.relative_to(asset_dir.resolve()).as_posix(),
                    "map": map_key,
                    "url": f_url,
                    "size_bytes": nbytes,
                    "md5": spec.get("md5"),
                }
            )
            if map_key == "Diffuse" and diffuse_file is None:
                diffuse_file = ftarget
        if not downloaded:
            raise ValueError(f"Poly Haven texture {asset_id!r} had no downloadable image maps.")
    else:
        # HDRI or other
        hdri_block = files_data.get("hdri")
        if not isinstance(hdri_block, dict) or not hdri_block:
            raise ValueError(f"Poly Haven asset {asset_id!r} had no downloadable files.")
        res_key = _pick_resolution_key(hdri_block, resolution)
        assert res_key is not None
        fmt_choices = hdri_block[res_key]
        pref_fmt = "hdr" if file_format == "auto" else file_format.lower()
        spec = (
            fmt_choices.get(pref_fmt) or fmt_choices.get("hdr") or next(iter(fmt_choices.values()))
        )
        f_url = str(spec["url"])
        primary_url = f_url
        fname = pathlib.PurePosixPath(urllib.parse.urlparse(f_url).path).name
        ftarget = _safe_rel_target(asset_dir, fname)
        nbytes = _download_with_md5(
            f_url,
            ftarget,
            source="polyhaven",
            expected_md5=spec.get("md5"),
            timeout=timeout,
        )
        downloaded.append(
            {
                "rel_path": ftarget.relative_to(asset_dir.resolve()).as_posix(),
                "url": f_url,
                "size_bytes": nbytes,
                "md5": spec.get("md5"),
            }
        )

    return {
        "asset_id": asset_id,
        "name": display_name,
        "asset_type": kind,
        "author": author,
        "source_url": source_url,
        "api_url": info_url,
        "primary_download_url": primary_url,
        "downloaded": downloaded,
        "mesh_file": mesh_file,
        "diffuse_file": diffuse_file,
    }


def _select_acg_download(
    download_folders: dict[str, Any],
    *,
    resolution: str,
    file_format: str,
    kind: str,
) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    for folder_obj in download_folders.values():
        if not isinstance(folder_obj, dict):
            continue
        cats = folder_obj.get("downloadFiletypeCategories") or {}
        if not isinstance(cats, dict):
            continue
        for cat_obj in cats.values():
            if not isinstance(cat_obj, dict):
                continue
            for dl in cat_obj.get("downloads") or []:
                if isinstance(dl, dict) and (dl.get("downloadLink") or dl.get("fullDownloadPath")):
                    candidates.append(dl)

    if not candidates:
        return None

    res_u = resolution.strip().upper()
    fmt_l = file_format.strip().lower()

    def _score(dl: dict[str, Any]) -> tuple[int, int]:
        attr = str(dl.get("attribute") or "").upper()
        ftype = str(dl.get("filetype") or "").lower()
        fname = str(dl.get("fileName") or "").lower()
        s = 0
        if res_u and res_u in attr:
            s += 20
        elif "1K" in attr:
            s += 10
        elif "2K" in attr:
            s += 5

        if fmt_l != "auto":
            if fmt_l in (ftype, attr.lower()) or fname.endswith(f".{fmt_l}"):
                s += 15
        else:
            if kind == "model":
                if ftype in ("glb", "gltf", "obj") or fname.endswith((".glb", ".gltf", ".obj")):
                    s += 15
                elif ftype == "zip":
                    s += 8
            elif kind == "material":
                if ftype == "zip" and "JPG" in attr:
                    s += 15
                elif ftype == "zip":
                    s += 10
            elif kind == "hdri":
                if "HDR" in attr or ftype == "hdr":
                    s += 15
                elif "EXR" in attr or ftype == "exr":
                    s += 10

        size = int(dl.get("size") or 0)
        return (s, -size)

    candidates.sort(key=_score, reverse=True)
    return candidates[0]


def _extract_zip_safely(zip_path: pathlib.Path, dest_dir: pathlib.Path) -> list[pathlib.Path]:
    extracted: list[pathlib.Path] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            target = _safe_rel_target(dest_dir, info.filename)
            _write_bytes_atomic(target, zf.read(info))
            extracted.append(target)
    return extracted


def _fetch_ambientcg_asset(
    asset_id: str,
    asset_dir: pathlib.Path,
    *,
    resolution: str,
    file_format: str,
    timeout: float,
) -> dict[str, Any]:
    api_url = f"{AMBIENTCG_API_V2}?id={urllib.parse.quote(asset_id)}&include=downloadData,tagData"
    payload = _http_get_json(api_url, source="ambientcg", timeout=timeout)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected ambientCG API response shape.")

    found = payload.get("foundAssets") or []
    asset_meta = None
    for item in found:
        if isinstance(item, dict) and str(item.get("assetId") or "").lower() == asset_id.lower():
            asset_meta = item
            break
    if asset_meta is None:
        raise ValueError(f"ambientCG asset {asset_id!r} not found.")

    ok_lic, lic_msg = _check_metadata_licence(asset_meta, "ambientcg")
    if not ok_lic:
        raise PermissionError(lic_msg)

    raw_dt = str(asset_meta.get("dataType") or "")
    kind = _ACG_DATATYPE_TO_KIND.get(raw_dt, "other")
    author = _acg_author_string(asset_meta)
    display_name = str(asset_meta.get("displayName") or asset_id)
    source_url = str(asset_meta.get("shortLink") or f"https://ambientcg.com/a/{asset_id}")

    dl_spec = _select_acg_download(
        asset_meta.get("downloadFolders") or {},
        resolution=resolution,
        file_format=file_format,
        kind=kind,
    )
    if dl_spec is None:
        raise ValueError(f"ambientCG asset {asset_id!r} has no downloadable files.")

    dl_url = str(dl_spec.get("downloadLink") or dl_spec.get("fullDownloadPath"))
    fname = str(dl_spec.get("fileName") or "").strip()
    if not fname:
        fname = pathlib.PurePosixPath(urllib.parse.urlparse(dl_url).path).name or f"{asset_id}.bin"
    target = _safe_rel_target(asset_dir, fname)
    nbytes = _download_with_md5(
        dl_url, target, source="ambientcg", expected_md5=None, timeout=timeout
    )

    downloaded: list[dict[str, Any]] = [
        {
            "rel_path": target.relative_to(asset_dir.resolve()).as_posix(),
            "url": dl_url,
            "size_bytes": nbytes,
            "attribute": dl_spec.get("attribute"),
        }
    ]
    mesh_file: pathlib.Path | None = None
    diffuse_file: pathlib.Path | None = None

    if target.suffix.lower() == ".zip":
        extracted = _extract_zip_safely(target, asset_dir)
        for ex in extracted:
            rel = ex.relative_to(asset_dir.resolve()).as_posix()
            downloaded.append(
                {"rel_path": rel, "extracted_from": fname, "size_bytes": ex.stat().st_size}
            )
            low = ex.name.lower()
            if ex.suffix.lower() in (".glb", ".gltf", ".obj") and mesh_file is None:
                mesh_file = ex
            if (
                diffuse_file is None
                and ex.suffix.lower() in (".jpg", ".jpeg", ".png")
                and any(tok in low for tok in ("color", "albedo", "diff", "basecolor"))
            ):
                diffuse_file = ex
    elif target.suffix.lower() in (".glb", ".gltf", ".obj"):
        mesh_file = target

    return {
        "asset_id": str(asset_meta.get("assetId") or asset_id),
        "name": display_name,
        "asset_type": kind,
        "author": author,
        "source_url": source_url,
        "api_url": api_url,
        "primary_download_url": dl_url,
        "downloaded": downloaded,
        "mesh_file": mesh_file,
        "diffuse_file": diffuse_file,
    }


# ---------------------------------------------------------------------------
# Public API: asset_search & asset_fetch
# ---------------------------------------------------------------------------


def asset_search(
    query: str = "",
    *,
    source: str = "all",
    asset_type: str = "all",
    limit: int = 20,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Search CC0 public asset libraries (Poly Haven and ambientCG) via their official JSON APIs.

    Never scrapes HTML and strictly refuses 3D Warehouse or any non-CC0 source.
    """
    src, src_err = _validate_source(source, allow_all=True)
    if src_err is not None or src is None:
        return {"error": src_err or "Invalid source."}

    atype = (asset_type or "all").strip().lower()
    if atype not in SUPPORTED_ASSET_TYPES:
        return {
            "error": (
                f"Invalid asset_type {asset_type!r}. "
                f"Expected one of: {', '.join(SUPPORTED_ASSET_TYPES)}."
            )
        }
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 100:
        return {"error": f"limit must be an integer between 1 and 100, got {limit!r}."}

    sources_to_query = ALLOWED_SOURCES if src == "all" else (src,)
    per_source_limit = limit if len(sources_to_query) == 1 else max(1, (limit + 1) // 2)

    all_results: list[dict[str, Any]] = []
    warnings: list[str] = []
    errors_by_source: dict[str, str] = {}

    for s in sources_to_query:
        try:
            if s == "polyhaven":
                items, w = _search_polyhaven(
                    query, asset_type=atype, limit=per_source_limit, timeout=timeout
                )
            else:
                items, w = _search_ambientcg(
                    query, asset_type=atype, limit=per_source_limit, timeout=timeout
                )
            all_results.extend(items)
            warnings.extend(w)
        except Exception as exc:
            errors_by_source[s] = str(exc)

    if errors_by_source and not all_results:
        return {
            "error": f"Asset search failed across requested source(s): {errors_by_source}",
            "source_errors": errors_by_source,
        }
    for s, msg in errors_by_source.items():
        warnings.append(f"Source {s!r} search failed: {msg}")

    attributions: list[str] = []
    if "polyhaven" in sources_to_query:
        attributions.append("Powered by Poly Haven (https://polyhaven.com)")
    if "ambientcg" in sources_to_query:
        attributions.append("Assets from ambientCG (https://ambientcg.com)")

    return {
        "status": "ok",
        "query": query,
        "source": src,
        "asset_type": atype,
        "licence_policy": "CC0 1.0 only",
        "returned": len(all_results[:limit]),
        "results": all_results[:limit],
        "attributions": attributions,
        "warnings": warnings,
    }


def asset_fetch(
    asset_id: str,
    source: str,
    folder: str,
    *,
    resolution: str = "1k",
    file_format: str = "auto",
    convert_to_skp: bool = True,
    soften_angle_deg: float = 20.0,
    skp_format: str = "vff",
    overwrite: bool = False,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Download a CC0 asset from Poly Haven or ambientCG into a user-given folder.

    Refuses 3D Warehouse, non-allowlisted sources, non-CC0 licences, empty destination
    folders, and overwriting existing downloads unless ``overwrite=True``.

    When ``convert_to_skp=True``, converts downloaded 3D meshes (``.glb``/``.gltf``/``.obj``)
    via ``file_import_mesh`` (or creates a 1000×1000 mm swatch component for PBR materials)
    with ``source_url``, ``author``, and ``licence`` stored in the component's ``saie_asset``
    attribute dictionary, and writes ``manifest.json`` next to the files (plus updates
    ``<folder>/manifest.json``).
    """
    aid, aid_err = _validate_asset_id(asset_id)
    if aid_err is not None or aid is None:
        return {"error": aid_err or "Invalid asset_id."}

    src, src_err = _validate_source(source, allow_all=False)
    if src_err is not None or src is None:
        return {"error": src_err or "Invalid source."}

    folder_str = (folder or "").strip()
    if not folder_str:
        return {
            "error": (
                "folder is required (SAIE never downloads assets into a default directory). "
                "Provide an explicit destination folder path."
            )
        }
    if skp_format not in ("vff", "classic"):
        return {"error": f"skp_format must be 'vff' or 'classic', got {skp_format!r}."}

    try:
        root_dir = pathlib.Path(folder_str).expanduser().resolve()
    except OSError as exc:
        return {"error": f"Invalid folder path: {exc}"}
    if root_dir.exists() and not root_dir.is_dir():
        return {"error": f"folder is not a directory: {root_dir}"}

    asset_dir = (root_dir / aid).resolve()
    if not asset_dir.is_relative_to(root_dir):
        return {"error": f"Refusing unsafe asset destination path for {aid!r}."}

    asset_manifest_path = asset_dir / "manifest.json"
    if asset_manifest_path.exists() and not overwrite:
        return {
            "error": (
                f"Asset {aid!r} already exists in {asset_dir} "
                "(pass overwrite=True to re-download and replace it)."
            ),
            "asset_dir": str(asset_dir),
            "manifest_path": str(asset_manifest_path),
        }

    # Fetch from verified CC0 public API
    try:
        if src == "polyhaven":
            fetched = _fetch_polyhaven_asset(
                aid,
                asset_dir,
                resolution=resolution,
                file_format=file_format,
                timeout=timeout,
            )
        else:
            fetched = _fetch_ambientcg_asset(
                aid,
                asset_dir,
                resolution=resolution,
                file_format=file_format,
                timeout=timeout,
            )
    except PermissionError as exc:
        return {"error": str(exc), "asset_id": aid, "source": src}
    except Exception as exc:
        return {"error": f"Failed to fetch {src}:{aid}: {exc}", "asset_id": aid, "source": src}

    fetched_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    canonical_id = fetched["asset_id"]
    saie_attrs: dict[str, Any] = {
        "source": src,
        "asset_id": canonical_id,
        "name": fetched["name"],
        "asset_type": fetched["asset_type"],
        "source_url": fetched["source_url"],
        "download_url": fetched["primary_download_url"],
        "author": fetched["author"],
        "licence": CC0_LICENCE,
        "licence_url": CC0_LICENCE_URL,
        "fetched_at": fetched_at,
    }

    warnings: list[str] = []
    skp_path: pathlib.Path | None = None
    skp_info: dict[str, Any] | None = None

    if convert_to_skp:
        target_skp = asset_dir / f"{canonical_id}.skp"
        if fetched["mesh_file"] is not None:
            imp = file_import_mesh(
                str(fetched["mesh_file"]),
                str(target_skp),
                component_name=canonical_id,
                soften_angle_deg=soften_angle_deg,
                format=skp_format,
                overwrite=overwrite,
                attributes={"saie_asset": saie_attrs},
            )
            if "error" in imp:
                warnings.append(f"Mesh downloaded, but .skp conversion failed: {imp['error']}")
            else:
                skp_path = target_skp
                skp_info = imp
                warnings.extend(imp.get("warnings") or [])
        elif fetched["asset_type"] == "material":
            if fetched["diffuse_file"] is not None:
                saie_attrs["diffuse_map"] = (
                    fetched["diffuse_file"].relative_to(asset_dir.resolve()).as_posix()
                )
            skp_info = _write_material_swatch_skp(
                target_skp,
                component_name=canonical_id,
                diffuse_path=fetched["diffuse_file"],
                saie_attrs=saie_attrs,
                skp_format=skp_format,
            )
            skp_path = target_skp

    # Write per-asset manifest.json right next to the downloaded files
    skp_rel = skp_path.relative_to(asset_dir.resolve()).as_posix() if skp_path else None
    asset_manifest: dict[str, Any] = {
        "schema_version": 1,
        "source": src,
        "asset_id": canonical_id,
        "name": fetched["name"],
        "asset_type": fetched["asset_type"],
        "source_url": fetched["source_url"],
        "api_url": fetched["api_url"],
        "download_url": fetched["primary_download_url"],
        "author": fetched["author"],
        "licence": CC0_LICENCE,
        "licence_url": CC0_LICENCE_URL,
        "fetched_at": fetched_at,
        "skp_file": skp_rel,
        "files": fetched["downloaded"],
    }
    _write_json_atomic(asset_manifest_path, asset_manifest)

    # Also update folder-level manifest.json so multi-asset libraries have a single root manifest
    root_manifest_path = root_dir / "manifest.json"
    root_manifest: dict[str, Any] = {
        "schema_version": 1,
        "licence_policy": "CC0 1.0 only",
        "assets": {},
    }
    if root_manifest_path.is_file():
        try:
            existing = json.loads(root_manifest_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("assets"), dict):
                root_manifest = existing
        except (OSError, json.JSONDecodeError):
            pass

    root_manifest["assets"][f"{src}:{canonical_id}"] = {
        "source": src,
        "asset_id": canonical_id,
        "name": fetched["name"],
        "asset_type": fetched["asset_type"],
        "source_url": fetched["source_url"],
        "author": fetched["author"],
        "licence": CC0_LICENCE,
        "licence_url": CC0_LICENCE_URL,
        "fetched_at": fetched_at,
        "folder": aid,
        "manifest": f"{aid}/manifest.json",
        "skp_file": f"{aid}/{skp_rel}" if skp_rel else None,
    }
    _write_json_atomic(root_manifest_path, root_manifest)

    return {
        "status": "fetched",
        "source": src,
        "asset_id": canonical_id,
        "name": fetched["name"],
        "asset_type": fetched["asset_type"],
        "source_url": fetched["source_url"],
        "author": fetched["author"],
        "licence": CC0_LICENCE,
        "licence_url": CC0_LICENCE_URL,
        "asset_dir": str(asset_dir),
        "manifest_path": str(asset_manifest_path),
        "folder_manifest_path": str(root_manifest_path),
        "skp_path": str(skp_path) if skp_path else None,
        "skp_import": skp_info,
        "files": fetched["downloaded"],
        "warnings": warnings,
    }
