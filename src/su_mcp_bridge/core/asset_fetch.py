"""core/asset_fetch.py — CC0-only 3D asset & material search/fetch via public APIs.

Supports ONLY verified CC0 public REST APIs:
  - **Poly Haven** (``https://api.polyhaven.com``) — CC0 1.0 models, PBR textures, HDRIs.
  - **ambientCG** (``https://ambientcg.com/api/v3/assets``) — CC0 1.0 materials, 3D models,
    terrains, decals, HDRIs (API v3; v2 no longer receives updates).

Strict policy:
  - Uses official public JSON APIs only (never scrapes HTML pages).
  - Refuses 3D Warehouse (prohibited by its terms) and any non-allowlisted source.
  - Refuses any asset whose metadata declares a non-CC0 licence before writing files.
  - Streams file downloads in chunks with a configurable ``max_mb`` cap (default 500 MB)
    checked against ``Content-Length``, running streamed bytes, and total uncompressed ZIP size.
  - Caps JSON API metadata responses at 50 MB.
  - Never uses a default download folder — callers must supply ``folder`` explicitly.
  - Records ``source_url``, ``author``, and ``licence`` both inside the generated ``.skp``
    component's ``saie_asset`` attribute dictionary and in ``manifest.json`` next to the files.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import pathlib
import re
import shutil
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
AMBIENTCG_API_V3 = "https://ambientcg.com/api/v3/assets"

DEFAULT_MAX_MB: float = 500.0
MAX_JSON_API_BYTES: int = 50 * 1024 * 1024  # 50 MB safety cap for JSON API responses
DOWNLOAD_CHUNK_BYTES: int = 64 * 1024  # 64 KiB streaming chunks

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


class DownloadSizeLimitError(ValueError):
    """Raised when a download or ZIP archive exceeds ``max_mb`` or the JSON response cap."""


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


def _fmt_mb(num_bytes: int | float) -> str:
    return f"{num_bytes / (1024.0 * 1024.0):.2f} MB"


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


def _http_open(url: str, *, source: str, timeout: float = 30.0) -> Any:
    """Open an HTTPS response from an allowlisted host with SAIE User-Agent."""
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
    resp = opener.open(req, timeout=timeout)
    final_url = resp.geturl() if hasattr(resp, "geturl") else url
    if final_url and not _is_allowed_url(final_url, source):
        resp.close()
        raise ValueError(
            f"Refusing response from disallowed URL {final_url!r} for source {source!r}."
        )
    return resp


def _parse_content_length(headers: Any) -> int | None:
    if headers is None:
        return None
    raw = headers.get("Content-Length") if hasattr(headers, "get") else None
    if raw is None:
        return None
    try:
        val = int(str(raw).strip())
        return val if val >= 0 else None
    except ValueError:
        return None


def _http_get_json(
    url: str,
    *,
    source: str,
    timeout: float = 20.0,
    max_bytes: int = MAX_JSON_API_BYTES,
) -> Any:
    """Fetch a JSON API response with a strict size cap (default 50 MB)."""
    with _http_open(url, source=source, timeout=timeout) as resp:
        cl = _parse_content_length(getattr(resp, "headers", None))
        if cl is not None and cl > max_bytes:
            raise DownloadSizeLimitError(
                f"JSON API response from {url} declares Content-Length {_fmt_mb(cl)} "
                f"({cl} bytes), exceeding the {_fmt_mb(max_bytes)} API response limit."
            )
        raw = resp.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise DownloadSizeLimitError(
                f"JSON API response from {url} exceeded the {_fmt_mb(max_bytes)} "
                f"({max_bytes} bytes) API response limit."
            )
    return json.loads(raw.decode("utf-8"))


# ---------------------------------------------------------------------------
# Safe filesystem & streaming download helpers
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


class _DownloadBudget:
    """Tracks cumulative downloaded bytes against ``max_mb`` across multi-file assets."""

    def __init__(self, max_mb: float) -> None:
        self.max_mb = float(max_mb)
        self.max_bytes = int(round(self.max_mb * 1024.0 * 1024.0))
        self.downloaded_bytes = 0


def _stream_download_file(
    url: str,
    target: pathlib.Path,
    *,
    source: str,
    budget: _DownloadBudget,
    expected_md5: str | None,
    timeout: float,
) -> int:
    """Stream *url* in chunks directly to a temporary file, enforcing *budget* and optional MD5.

    Checks ``Content-Length`` before creating any file and enforces the running byte total
    while streaming. On limit overflow, error, or MD5 mismatch, deletes the temporary file
    immediately so no partial files are left behind.
    """
    with _http_open(url, source=source, timeout=timeout) as resp:
        cl = _parse_content_length(getattr(resp, "headers", None))
        if cl is not None and (budget.downloaded_bytes + cl) > budget.max_bytes:
            total_decl = budget.downloaded_bytes + cl
            raise DownloadSizeLimitError(
                f"Download refused: {url} declares Content-Length {_fmt_mb(cl)} "
                f"(cumulative {_fmt_mb(total_decl)}), exceeding max_mb={budget.max_mb:g} "
                f"({_fmt_mb(budget.max_bytes)}). Raise max_mb or choose a lower resolution."
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".saie_dl_", dir=str(target.parent))
        tmp_path = pathlib.Path(tmp_name)
        hasher = hashlib.md5() if expected_md5 else None
        file_bytes = 0

        try:
            with os.fdopen(fd, "wb") as fh:
                while True:
                    chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    file_bytes += len(chunk)
                    if (budget.downloaded_bytes + file_bytes) > budget.max_bytes:
                        total_seen = budget.downloaded_bytes + file_bytes
                        raise DownloadSizeLimitError(
                            f"Download aborted: {url} reached {_fmt_mb(total_seen)} while "
                            f"streaming, exceeding max_mb={budget.max_mb:g} "
                            f"({_fmt_mb(budget.max_bytes)}). Raise max_mb or choose a lower resolution."
                        )
                    fh.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)

            if hasher is not None and expected_md5:
                actual = hasher.hexdigest().lower()
                if actual != expected_md5.strip().lower():
                    raise ValueError(
                        f"MD5 checksum mismatch for {url}: expected {expected_md5}, got {actual}."
                    )

            os.replace(str(tmp_path), str(target))
            budget.downloaded_bytes += file_bytes
            return file_bytes
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)


class _BoundedReader:
    """File-like stream wrapper that enforces an upper byte cap during ``shutil.copyfileobj``."""

    def __init__(self, inner: Any, remaining_limit: int, *, max_mb: float, label: str) -> None:
        self._inner = inner
        self._remaining_limit = remaining_limit
        self._max_mb = max_mb
        self._label = label
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        to_read = DOWNLOAD_CHUNK_BYTES if size is None or size < 0 else size
        data = self._inner.read(to_read)
        if not data:
            return data
        self.bytes_read += len(data)
        if self.bytes_read > self._remaining_limit:
            raise DownloadSizeLimitError(
                f"ZIP extraction aborted: {self._label} exceeded max_mb={self._max_mb:g} "
                f"while decompressing. Raise max_mb or choose a lower resolution."
            )
        return data


def _extract_zip_safely(
    zip_path: pathlib.Path,
    dest_dir: pathlib.Path,
    *,
    budget: _DownloadBudget,
) -> list[pathlib.Path]:
    """Safely extract *zip_path* into *dest_dir* with zip-slip and zip-bomb guards.

    Checks every member path AND the sum of declared ``file_size`` across all entries against
    ``budget.max_bytes`` before extracting anything, then streams each member via
    ``shutil.copyfileobj`` through a bounded reader instead of ``zf.read()`` into memory.
    """
    with zipfile.ZipFile(zip_path, "r") as zf:
        members: list[tuple[zipfile.ZipInfo, pathlib.Path]] = []
        total_uncompressed = 0
        for info in zf.infolist():
            if info.is_dir():
                continue
            target = _safe_rel_target(dest_dir, info.filename)
            total_uncompressed += max(0, int(info.file_size))
            members.append((info, target))

        if total_uncompressed > budget.max_bytes:
            raise DownloadSizeLimitError(
                f"ZIP archive {zip_path.name!r} declares {_fmt_mb(total_uncompressed)} "
                f"({total_uncompressed} bytes) total uncompressed size, exceeding "
                f"max_mb={budget.max_mb:g} ({_fmt_mb(budget.max_bytes)}). "
                "Raise max_mb or choose a lower resolution."
            )

        extracted: list[pathlib.Path] = []
        extracted_total = 0
        for info, target in members:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".saie_uz_", dir=str(target.parent))
            tmp_path = pathlib.Path(tmp_name)
            try:
                remaining = budget.max_bytes - extracted_total
                with (
                    zf.open(info, "r") as zsrc,
                    os.fdopen(fd, "wb") as out_fh,
                ):
                    bounded = _BoundedReader(
                        zsrc,
                        remaining,
                        max_mb=budget.max_mb,
                        label=f"{zip_path.name}:{info.filename}",
                    )
                    shutil.copyfileobj(bounded, out_fh, length=DOWNLOAD_CHUNK_BYTES)
                    extracted_total += bounded.bytes_read
                os.replace(str(tmp_path), str(target))
                extracted.append(target)
            finally:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)

    return extracted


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
# ambientCG API v3 helpers (https://ambientcg.com/api/v3/assets)
# ---------------------------------------------------------------------------

_ACG_V3_TYPE_TO_KIND: dict[str, str] = {
    "3d-model": "model",
    "terrain": "model",
    "material": "material",
    "decal": "material",
    "atlas": "material",
    "plain-image": "material",
    "brush": "material",
    "substance": "material",
    "hdri": "hdri",
    "hdri-element": "hdri",
}


def _acg_author_string(meta: dict[str, Any]) -> str:
    for key in ("author", "creator", "artist"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "ambientCG (Lennart Demes)"


def _acg_filename_from_url(dl_url: str, asset_id: str, ext: str) -> str:
    parsed = urllib.parse.urlparse(dl_url)
    q = urllib.parse.parse_qs(parsed.query)
    if q.get("file") and q["file"][0].strip():
        return pathlib.PurePosixPath(q["file"][0].strip()).name
    path_name = pathlib.PurePosixPath(parsed.path).name
    if path_name and "." in path_name:
        return path_name
    suffix = f".{ext.lstrip('.')}" if ext else ".bin"
    return f"{asset_id}{suffix}"


def _search_ambientcg(
    query: str,
    *,
    asset_type: str,
    limit: int,
    timeout: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    params: dict[str, str] = {
        "include": "type,title,url,tags,downloads",
        "limit": str(max(1, min(limit * 2, 100))),
        "sort": "popular",
    }
    if query.strip():
        params["q"] = query.strip()
    if asset_type == "material":
        params["type"] = "material"
    elif asset_type == "hdri":
        params["type"] = "hdri"
    elif asset_type == "model":
        params["type"] = "3d-model,terrain"

    url = f"{AMBIENTCG_API_V3}?{urllib.parse.urlencode(params)}"
    payload = _http_get_json(url, source="ambientcg", timeout=timeout)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected ambientCG API v3 response shape (expected JSON object)")

    warnings: list[str] = []
    results: list[dict[str, Any]] = []

    for meta in payload.get("assets") or []:
        if not isinstance(meta, dict):
            continue
        aid = str(meta.get("id") or "").strip()
        if not aid:
            continue
        ok_lic, _lic_msg = _check_metadata_licence(meta, "ambientcg")
        if not ok_lic:
            warnings.append(f"Skipped ambientCG asset {aid!r} with non-CC0 licence.")
            continue

        raw_type = str(meta.get("type") or "").strip().lower()
        kind = _ACG_V3_TYPE_TO_KIND.get(raw_type, "other")
        if asset_type != "all" and kind != asset_type:
            continue

        results.append(
            {
                "source": "ambientcg",
                "asset_id": aid,
                "name": str(meta.get("title") or aid),
                "asset_type": kind,
                "raw_data_type": raw_type,
                "author": _acg_author_string(meta),
                "licence": CC0_LICENCE,
                "licence_url": CC0_LICENCE_URL,
                "source_url": str(meta.get("url") or f"https://ambientcg.com/a/{aid}"),
                "api_url": (
                    f"{AMBIENTCG_API_V3}?id={urllib.parse.quote(aid)}"
                    "&include=type,title,url,tags,downloads"
                ),
                "categories": [raw_type] if raw_type else [],
                "tags": [str(t) for t in (meta.get("tags") or [])],
                "thumbnail_url": None,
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


def _fetch_polyhaven_asset(
    asset_id: str,
    stage_dir: pathlib.Path,
    *,
    resolution: str,
    file_format: str,
    budget: _DownloadBudget,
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
    mesh_rel: str | None = None
    diffuse_rel: str | None = None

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
        main_target = _safe_rel_target(stage_dir, main_name)
        nbytes = _stream_download_file(
            main_url,
            main_target,
            source="polyhaven",
            budget=budget,
            expected_md5=entry.get("md5"),
            timeout=timeout,
        )
        rel_main = main_target.relative_to(stage_dir.resolve()).as_posix()
        downloaded.append(
            {
                "rel_path": rel_main,
                "url": main_url,
                "size_bytes": nbytes,
                "md5": entry.get("md5"),
            }
        )
        if main_target.suffix.lower() in (".gltf", ".glb", ".obj"):
            mesh_rel = rel_main

        includes = entry.get("include") or {}
        if isinstance(includes, dict):
            for rel_key, inc_spec in includes.items():
                if not isinstance(inc_spec, dict) or not inc_spec.get("url"):
                    continue
                inc_url = str(inc_spec["url"])
                inc_target = _safe_rel_target(stage_dir, str(rel_key))
                inc_bytes = _stream_download_file(
                    inc_url,
                    inc_target,
                    source="polyhaven",
                    budget=budget,
                    expected_md5=inc_spec.get("md5"),
                    timeout=timeout,
                )
                downloaded.append(
                    {
                        "rel_path": inc_target.relative_to(stage_dir.resolve()).as_posix(),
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
            ftarget = _safe_rel_target(stage_dir, fname)
            nbytes = _stream_download_file(
                f_url,
                ftarget,
                source="polyhaven",
                budget=budget,
                expected_md5=spec.get("md5"),
                timeout=timeout,
            )
            rel_f = ftarget.relative_to(stage_dir.resolve()).as_posix()
            downloaded.append(
                {
                    "rel_path": rel_f,
                    "map": map_key,
                    "url": f_url,
                    "size_bytes": nbytes,
                    "md5": spec.get("md5"),
                }
            )
            if map_key == "Diffuse" and diffuse_rel is None:
                diffuse_rel = rel_f
        if not downloaded:
            raise ValueError(f"Poly Haven texture {asset_id!r} had no downloadable image maps.")
    else:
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
        ftarget = _safe_rel_target(stage_dir, fname)
        nbytes = _stream_download_file(
            f_url,
            ftarget,
            source="polyhaven",
            budget=budget,
            expected_md5=spec.get("md5"),
            timeout=timeout,
        )
        downloaded.append(
            {
                "rel_path": ftarget.relative_to(stage_dir.resolve()).as_posix(),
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
        "mesh_rel": mesh_rel,
        "diffuse_rel": diffuse_rel,
    }


def _select_acg_v3_download(
    downloads: list[Any],
    *,
    resolution: str,
    file_format: str,
    kind: str,
) -> dict[str, Any] | None:
    candidates = [d for d in downloads if isinstance(d, dict) and d.get("url")]
    if not candidates:
        return None

    res_u = resolution.strip().upper()
    fmt_l = file_format.strip().lower()

    def _score(dl: dict[str, Any]) -> tuple[int, int]:
        attr = str(dl.get("attributes") or "").upper()
        ext = str(dl.get("extension") or "").lower().lstrip(".")
        s = 0
        if res_u and res_u in attr:
            s += 20
        elif "1K" in attr:
            s += 10
        elif "2K" in attr:
            s += 5

        if fmt_l != "auto":
            if fmt_l in (ext, attr.lower()) or fmt_l.upper() in attr:
                s += 15
        else:
            if kind == "model":
                if ext in ("glb", "gltf", "obj"):
                    s += 15
                elif ext == "zip":
                    s += 8
            elif kind == "material":
                if ext == "zip" and "JPG" in attr:
                    s += 15
                elif ext == "zip":
                    s += 10
            elif kind == "hdri":
                if "HDR" in attr or ext == "hdr":
                    s += 15
                elif "EXR" in attr or ext == "exr":
                    s += 10

        size = int(dl.get("size") or 0)
        return (s, -size)

    candidates.sort(key=_score, reverse=True)
    return candidates[0]


def _fetch_ambientcg_asset(
    asset_id: str,
    stage_dir: pathlib.Path,
    *,
    resolution: str,
    file_format: str,
    budget: _DownloadBudget,
    timeout: float,
) -> dict[str, Any]:
    api_url = (
        f"{AMBIENTCG_API_V3}?id={urllib.parse.quote(asset_id)}"
        "&include=type,title,url,tags,downloads"
    )
    payload = _http_get_json(api_url, source="ambientcg", timeout=timeout)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected ambientCG API v3 response shape.")

    found = payload.get("assets") or []
    asset_meta = None
    for item in found:
        if isinstance(item, dict) and str(item.get("id") or "").lower() == asset_id.lower():
            asset_meta = item
            break
    if asset_meta is None:
        raise ValueError(f"ambientCG asset {asset_id!r} not found.")

    ok_lic, lic_msg = _check_metadata_licence(asset_meta, "ambientcg")
    if not ok_lic:
        raise PermissionError(lic_msg)

    raw_type = str(asset_meta.get("type") or "").strip().lower()
    kind = _ACG_V3_TYPE_TO_KIND.get(raw_type, "other")
    author = _acg_author_string(asset_meta)
    canonical_id = str(asset_meta.get("id") or asset_id)
    display_name = str(asset_meta.get("title") or canonical_id)
    source_url = str(asset_meta.get("url") or f"https://ambientcg.com/a/{canonical_id}")

    dl_spec = _select_acg_v3_download(
        asset_meta.get("downloads") or [],
        resolution=resolution,
        file_format=file_format,
        kind=kind,
    )
    if dl_spec is None:
        raise ValueError(f"ambientCG asset {asset_id!r} has no downloadable files.")

    dl_url = str(dl_spec["url"])
    ext = str(dl_spec.get("extension") or "")
    fname = _acg_filename_from_url(dl_url, canonical_id, ext)
    target = _safe_rel_target(stage_dir, fname)
    nbytes = _stream_download_file(
        dl_url,
        target,
        source="ambientcg",
        budget=budget,
        expected_md5=None,
        timeout=timeout,
    )

    downloaded: list[dict[str, Any]] = [
        {
            "rel_path": target.relative_to(stage_dir.resolve()).as_posix(),
            "url": dl_url,
            "size_bytes": nbytes,
            "attributes": dl_spec.get("attributes"),
        }
    ]
    mesh_rel: str | None = None
    diffuse_rel: str | None = None

    if target.suffix.lower() == ".zip":
        extracted = _extract_zip_safely(target, stage_dir, budget=budget)
        for ex in extracted:
            rel = ex.relative_to(stage_dir.resolve()).as_posix()
            downloaded.append(
                {"rel_path": rel, "extracted_from": fname, "size_bytes": ex.stat().st_size}
            )
            low = ex.name.lower()
            if ex.suffix.lower() in (".glb", ".gltf", ".obj") and mesh_rel is None:
                mesh_rel = rel
            if (
                diffuse_rel is None
                and ex.suffix.lower() in (".jpg", ".jpeg", ".png")
                and any(tok in low for tok in ("color", "albedo", "diff", "basecolor"))
            ):
                diffuse_rel = rel
    elif target.suffix.lower() in (".glb", ".gltf", ".obj"):
        mesh_rel = target.relative_to(stage_dir.resolve()).as_posix()

    return {
        "asset_id": canonical_id,
        "name": display_name,
        "asset_type": kind,
        "author": author,
        "source_url": source_url,
        "api_url": api_url,
        "primary_download_url": dl_url,
        "downloaded": downloaded,
        "mesh_rel": mesh_rel,
        "diffuse_rel": diffuse_rel,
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
    max_mb: float = DEFAULT_MAX_MB,
    overwrite: bool = False,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Download a CC0 asset from Poly Haven or ambientCG into a user-given folder.

    Streams files to temporary files in chunks and enforces ``max_mb`` (default 500 MB)
    against ``Content-Length``, running downloaded bytes, and declared/actual uncompressed
    ZIP size. Any failure cleans up all temporary files so nothing is left behind.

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

    if (
        isinstance(max_mb, bool)
        or not isinstance(max_mb, (int, float))
        or not math.isfinite(max_mb)
        or float(max_mb) <= 0.0
    ):
        return {"error": f"max_mb must be a finite positive number, got {max_mb!r}."}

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

    # Download & extract into an isolated temporary staging directory so any size-limit,
    # licence, MD5, zip-bomb, or network error leaves ZERO files behind in root_dir.
    root_existed = root_dir.exists()
    root_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = pathlib.Path(tempfile.mkdtemp(prefix=f".saie_stage_{aid}_", dir=str(root_dir)))
    budget = _DownloadBudget(float(max_mb))
    committed = False

    try:
        if src == "polyhaven":
            fetched = _fetch_polyhaven_asset(
                aid,
                stage_dir,
                resolution=resolution,
                file_format=file_format,
                budget=budget,
                timeout=timeout,
            )
        else:
            fetched = _fetch_ambientcg_asset(
                aid,
                stage_dir,
                resolution=resolution,
                file_format=file_format,
                budget=budget,
                timeout=timeout,
            )

        # Commit staged downloads into asset_dir atomically
        if asset_dir.exists():
            shutil.rmtree(asset_dir)
        os.replace(str(stage_dir), str(asset_dir))
        committed = True
    except (PermissionError, DownloadSizeLimitError) as exc:
        return {"error": str(exc), "asset_id": aid, "source": src}
    except Exception as exc:
        return {"error": f"Failed to fetch {src}:{aid}: {exc}", "asset_id": aid, "source": src}
    finally:
        if not committed:
            shutil.rmtree(stage_dir, ignore_errors=True)
            if not root_existed and root_dir.exists() and not any(root_dir.iterdir()):
                root_dir.rmdir()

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

    mesh_file = (asset_dir / fetched["mesh_rel"]) if fetched.get("mesh_rel") else None
    diffuse_file = (asset_dir / fetched["diffuse_rel"]) if fetched.get("diffuse_rel") else None

    if convert_to_skp:
        target_skp = asset_dir / f"{canonical_id}.skp"
        if mesh_file is not None and mesh_file.is_file():
            imp = file_import_mesh(
                str(mesh_file),
                str(target_skp),
                component_name=canonical_id,
                soften_angle_deg=soften_angle_deg,
                format=skp_format,
                overwrite=True,
                attributes={"saie_asset": saie_attrs},
            )
            if "error" in imp:
                warnings.append(f"Mesh downloaded, but .skp conversion failed: {imp['error']}")
            else:
                skp_path = target_skp
                skp_info = imp
                warnings.extend(imp.get("warnings") or [])
        elif fetched["asset_type"] == "material":
            if diffuse_file is not None and diffuse_file.is_file():
                saie_attrs["diffuse_map"] = fetched["diffuse_rel"]
            skp_info = _write_material_swatch_skp(
                target_skp,
                component_name=canonical_id,
                diffuse_path=diffuse_file,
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
        "max_mb": float(max_mb),
        "downloaded_bytes": budget.downloaded_bytes,
        "asset_dir": str(asset_dir),
        "manifest_path": str(asset_manifest_path),
        "folder_manifest_path": str(root_manifest_path),
        "skp_path": str(skp_path) if skp_path else None,
        "skp_import": skp_info,
        "files": fetched["downloaded"],
        "warnings": warnings,
    }
