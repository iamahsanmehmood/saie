"""core/library.py — Offline .skp component library indexing and search via OpenSKP.

Scans a user-specified folder of `.skp` files directly from disk using OpenSKP's
public API (works without SketchUp, never touches the WebSocket bridge), caches per-file
metadata keyed by `(relative path, size_bytes, mtime_ns)` in a JSON index file so
subsequent runs only re-read new or modified files, and supports word + size-range
search across names, definitions, tags, and materials.

Never scans or indexes any default directory; callers must always provide the folder.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import pathlib
import re
import tempfile
import zipfile
from typing import Any

from PIL import Image

from su_mcp_bridge.core import file_mode

INDEX_FILENAME = ".saie_library_index.json"
THUMBS_DIRNAME = ".saie_library_thumbs"
SCHEMA_VERSION = 1
THUMBNAIL_MAX_PX = 128

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    """Split text into lowercase alphanumeric word tokens."""
    return _TOKEN_RE.findall(text.lower())


def _make_cache_key(rel_path: str, stat_res: os.stat_result) -> dict[str, Any]:
    return {
        "path": rel_path,
        "size_bytes": int(stat_res.st_size),
        "mtime_ns": int(stat_res.st_mtime_ns),
    }


def _origin_relative_to_bounds(
    bounds_mm: dict[str, list[float]] | None,
    tol_mm: float = 1.0,
) -> dict[str, Any] | None:
    """Describe where the model origin (0, 0, 0) sits relative to *bounds_mm*."""
    if not bounds_mm:
        return None
    mn = bounds_mm["min"]
    mx = bounds_mm["max"]
    sz = bounds_mm["size"]
    ctr = [(mn[i] + mx[i]) / 2.0 for i in range(3)]

    offset_from_min = [round(-mn[i], 4) for i in range(3)]
    offset_from_center = [round(-ctr[i], 4) for i in range(3)]
    normalized: list[float | None] = []
    for i in range(3):
        if sz[i] > 1e-6:
            normalized.append(round((0.0 - mn[i]) / sz[i], 4))
        else:
            normalized.append(None)

    # Horizontal classification (X, Y)
    in_xy = (mn[0] - tol_mm <= 0.0 <= mx[0] + tol_mm) and (mn[1] - tol_mm <= 0.0 <= mx[1] + tol_mm)
    if abs(ctr[0]) <= tol_mm and abs(ctr[1]) <= tol_mm:
        horiz = "center"
    elif abs(mn[0]) <= tol_mm and abs(mn[1]) <= tol_mm:
        horiz = "min_corner"
    elif abs(mx[0]) <= tol_mm and abs(mx[1]) <= tol_mm:
        horiz = "max_corner"
    elif in_xy:
        horiz = "inside"
    else:
        horiz = "outside"

    # Vertical classification (Z)
    in_z = mn[2] - tol_mm <= 0.0 <= mx[2] + tol_mm
    if abs(mn[2]) <= tol_mm:
        vert = "bottom"
    elif abs(ctr[2]) <= tol_mm:
        vert = "center"
    elif abs(mx[2]) <= tol_mm:
        vert = "top"
    elif in_z:
        vert = "inside"
    else:
        vert = "outside"

    if horiz == "outside" or vert == "outside":
        summary = "outside"
    elif horiz == "center" and vert == "center":
        summary = "center"
    else:
        summary = f"{vert}_{horiz}"

    return {
        "offset_from_min_mm": offset_from_min,
        "offset_from_center_mm": offset_from_center,
        "normalized": normalized,
        "horizontal": horiz,
        "vertical": vert,
        "summary": summary,
    }


_THUMBNAIL_PRIORITY: tuple[str, ...] = (
    "meta/preview_thumbnail.png",
    "meta/model_thumbnail.png",
    "doc_thumbnail.png",
    "thumbnail.png",
    "doc_thumbnail.jpg",
    "doc_thumbnail.jpeg",
)


def _resolve_thumbnail_path(thumb_path: str, index_dir: pathlib.Path) -> pathlib.Path:
    """Resolve a stored thumbnail path (relative to *index_dir* or legacy absolute)."""
    p = pathlib.Path(thumb_path)
    if p.is_absolute():
        return p
    return (index_dir / p).resolve()


def _with_resolved_thumbnail(entry: dict[str, Any], index_dir: pathlib.Path) -> dict[str, Any]:
    """Return a copy of *entry* adding ``thumbnail.abs_path`` for direct file opening.

    The persisted index JSON stores only the portable relative ``thumbnail.path``;
    tool responses add ``thumbnail.abs_path`` resolved against *index_dir* so callers
    and agents can open the image directly regardless of working directory.
    """
    thumb = entry.get("thumbnail")
    if not isinstance(thumb, dict) or not thumb.get("path"):
        return dict(entry)
    out = dict(entry)
    thumb_copy = dict(thumb)
    thumb_copy["abs_path"] = str(_resolve_thumbnail_path(str(thumb["path"]), index_dir))
    out["thumbnail"] = thumb_copy
    return out


def _extract_thumbnail(
    skp_path: pathlib.Path,
    thumb_dir: pathlib.Path,
    rel_path: str,
    max_px: int = THUMBNAIL_MAX_PX,
    *,
    index_dir: pathlib.Path | None = None,
) -> dict[str, Any] | None:
    """Extract and resize an embedded VFF preview image if a non-placeholder image exists.

    Checks SketchUp VFF preview entries (``meta/preview_thumbnail.png``,
    ``meta/model_thumbnail.png``) and skips 1x1 dummy placeholders.
    Stores ``path`` relative to *index_dir* (defaults to ``thumb_dir.parent``) in POSIX
    form so moving a library folder does not leave stale absolute thumbnail paths.
    """
    if not zipfile.is_zipfile(skp_path):
        return None
    base_dir = (index_dir if index_dir is not None else thumb_dir.parent).resolve()
    try:
        with zipfile.ZipFile(skp_path, "r") as zf:
            by_lower = {m.lower(): m for m in zf.namelist()}
            candidates: list[str] = []
            for key in _THUMBNAIL_PRIORITY:
                if key in by_lower:
                    candidates.append(by_lower[key])
            if not candidates:
                for member in zf.namelist():
                    base = pathlib.PurePosixPath(member).name.lower()
                    if base in (
                        "preview_thumbnail.png",
                        "model_thumbnail.png",
                        "doc_thumbnail.png",
                        "thumbnail.png",
                    ):
                        candidates.append(member)

            for candidate in candidates:
                raw = zf.read(candidate)
                if not raw:
                    continue
                with Image.open(io.BytesIO(raw)) as img:
                    # Skip 1x1 dummy placeholder PNGs emitted when no viewport render exists
                    if img.width <= 1 or img.height <= 1:
                        continue
                    if img.mode not in ("RGB", "RGBA"):
                        img = img.convert("RGBA")
                    img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
                    thumb_dir.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:16]
                    out_file = (thumb_dir / f"{digest}.png").resolve()
                    img.save(out_file, format="PNG")
                    w, h = img.size
                    try:
                        stored_path = out_file.relative_to(base_dir).as_posix()
                    except ValueError:
                        stored_path = str(out_file)
                    return {
                        "path": stored_path,
                        "width": int(w),
                        "height": int(h),
                        "format": "png",
                        "source": candidate,
                    }
        return None
    except Exception:
        return None


def _index_single_file(
    skp_path: pathlib.Path,
    rel_path: str,
    cache_key: dict[str, Any],
    *,
    thumb_dir: pathlib.Path,
    index_dir: pathlib.Path,
    thumbnails: bool,
) -> dict[str, Any]:
    """Parse one `.skp` via OpenSKP's public API and return its library index record."""
    resolved, _skp, model, err = file_mode._open_and_parse(str(skp_path))
    if err is not None or model is None:
        return {
            "name": skp_path.stem,
            "file_stem": skp_path.stem,
            "file_path": str(skp_path),
            "rel_path": rel_path,
            "cache_key": cache_key,
            "format": "unknown",
            "sketchup_version": "unknown",
            "bounds_mm": None,
            "origin_relative_to_bounds": None,
            "face_count": 0,
            "edge_count": 0,
            "instance_count": 0,
            "definitions": [],
            "tags": [],
            "materials": [],
            "thumbnail": None,
            "error": (err or {}).get("error", "Failed to parse .skp file"),
        }

    info = file_mode._compute_info_from_model(resolved, model, include_provenance=True)
    def_names = sorted({d.name for d in model.definitions.values() if d.name})
    bounds_mm = info.get("bounds_mm")
    thumb = (
        _extract_thumbnail(resolved, thumb_dir, rel_path, index_dir=index_dir)
        if thumbnails
        else None
    )

    display_name = (info.get("model_name") or "").strip() or skp_path.stem
    return {
        "name": display_name,
        "file_stem": skp_path.stem,
        "file_path": str(resolved),
        "rel_path": rel_path,
        "cache_key": cache_key,
        "format": info["format"],
        "sketchup_version": info["sketchup_version"],
        "bounds_mm": bounds_mm,
        "origin_relative_to_bounds": _origin_relative_to_bounds(bounds_mm),
        "face_count": info["counts"]["faces"],
        "edge_count": info["counts"]["edges"],
        "instance_count": info["counts"]["instances"],
        "definitions": def_names,
        "tags": list(info.get("tags", [])),
        "materials": list(info.get("materials", [])),
        "thumbnail": thumb,
        "error": None,
    }


def _discover_skp_files(root: pathlib.Path, *, recursive: bool) -> list[tuple[str, pathlib.Path]]:
    """Return sorted `(rel_posix_path, abs_path)` pairs for every `.skp` under *root*."""
    found: list[tuple[str, pathlib.Path]] = []
    if recursive:
        for dirpath, dirnames, filenames in os.walk(root):
            # Prune internal SAIE library metadata directories
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".saie_library"))
            base = pathlib.Path(dirpath)
            for fname in sorted(filenames):
                if fname.lower().endswith(".skp"):
                    full = (base / fname).resolve()
                    rel = full.relative_to(root).as_posix()
                    found.append((rel, full))
    else:
        for child in sorted(root.iterdir()):
            if child.is_file() and child.suffix.lower() == ".skp":
                full = child.resolve()
                found.append((full.relative_to(root).as_posix(), full))
    found.sort(key=lambda item: item[0])
    return found


def _load_existing_index(idx_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Load cached entries keyed by `rel_path` if *idx_path* is a valid schema v1 index."""
    if not idx_path.is_file():
        return {}
    try:
        data = json.loads(idx_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return {}
    entries = data.get("entries")
    if not isinstance(entries, list):
        return {}
    by_rel: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("rel_path"), str):
            by_rel[entry["rel_path"]] = entry
    return by_rel


def _write_json_atomic(path: pathlib.Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".saie_idx_", suffix=".json", dir=str(path.parent))
    os.close(fd)
    tmp_path = pathlib.Path(tmp_name)
    try:
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(str(tmp_path), str(path))
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def library_index(
    folder: str,
    *,
    index_path: str = "",
    recursive: bool = True,
    thumbnails: bool = True,
) -> dict[str, Any]:
    """Index every `.skp` file under a user-specified *folder* via OpenSKP (offline).

    Never indexes a default folder — *folder* must be an explicit existing directory.
    Unless *index_path* is given, both the JSON index
    (``<folder>/.saie_library_index.json``) and the thumbnail folder
    (``<folder>/.saie_library_thumbs/``) are written inside *folder* (when *index_path*
    is given, ``.saie_library_thumbs/`` is written next to *index_path*). Thumbnail paths
    are stored relative to the index file's directory so moving the library folder keeps
    paths valid. Per-file cache keys ``(path, size_bytes, mtime_ns)`` ensure subsequent
    calls only re-parse new or changed files.
    """
    folder_str = (folder or "").strip()
    if not folder_str:
        return {"error": "folder is required (SAIE never indexes a default directory)."}
    try:
        root = pathlib.Path(folder_str).expanduser().resolve()
    except OSError as exc:
        return {"error": f"Invalid folder path {folder!r}: {exc}"}
    if not root.exists():
        return {"error": f"Library folder not found: {root}", "folder": str(root)}
    if not root.is_dir():
        return {"error": f"Library path is not a directory: {root}", "folder": str(root)}

    idx_str = (index_path or "").strip()
    idx_file = pathlib.Path(idx_str).expanduser().resolve() if idx_str else (root / INDEX_FILENAME)
    if idx_file.exists() and idx_file.is_dir():
        return {"error": f"index_path is a directory, not a JSON file: {idx_file}"}

    thumb_dir = idx_file.parent / THUMBS_DIRNAME
    cached_by_rel = _load_existing_index(idx_file)
    discovered = _discover_skp_files(root, recursive=recursive)

    entries: list[dict[str, Any]] = []
    indexed_count = 0
    cached_count = 0
    error_count = 0
    seen_rels: set[str] = set()

    for rel_path, abs_path in discovered:
        seen_rels.add(rel_path)
        try:
            st = abs_path.stat()
        except OSError as exc:
            error_count += 1
            entries.append(
                {
                    "name": abs_path.stem,
                    "file_stem": abs_path.stem,
                    "file_path": str(abs_path),
                    "rel_path": rel_path,
                    "cache_key": {"path": rel_path, "size_bytes": 0, "mtime_ns": 0},
                    "format": "unknown",
                    "sketchup_version": "unknown",
                    "bounds_mm": None,
                    "origin_relative_to_bounds": None,
                    "face_count": 0,
                    "edge_count": 0,
                    "instance_count": 0,
                    "definitions": [],
                    "tags": [],
                    "materials": [],
                    "thumbnail": None,
                    "error": f"Could not stat file: {exc}",
                }
            )
            continue

        ckey = _make_cache_key(rel_path, st)
        prev = cached_by_rel.get(rel_path)
        cache_hit = False
        normalized_prev: dict[str, Any] | None = None
        if prev is not None and prev.get("cache_key") == ckey:
            prev_thumb = prev.get("thumbnail")
            thumb_ok = True
            updated_thumb = prev_thumb
            if thumbnails and isinstance(prev_thumb, dict) and prev_thumb.get("path"):
                raw_tpath = str(prev_thumb["path"])
                resolved_thumb = _resolve_thumbnail_path(raw_tpath, idx_file.parent)
                thumb_ok = resolved_thumb.is_file()
                if thumb_ok and (pathlib.Path(raw_tpath).is_absolute() or "abs_path" in prev_thumb):
                    updated_thumb = {k: v for k, v in prev_thumb.items() if k != "abs_path"}
                    if pathlib.Path(raw_tpath).is_absolute():
                        try:
                            rel_t = resolved_thumb.resolve().relative_to(idx_file.parent.resolve())
                            updated_thumb["path"] = rel_t.as_posix()
                        except ValueError:
                            pass
            if thumb_ok:
                cache_hit = True
                normalized_prev = dict(prev)
                normalized_prev["file_path"] = str(abs_path)
                if updated_thumb is not prev_thumb:
                    normalized_prev["thumbnail"] = updated_thumb

        if cache_hit and normalized_prev is not None:
            cached_count += 1
            if normalized_prev.get("error"):
                error_count += 1
            entries.append(normalized_prev)
        else:
            entry = _index_single_file(
                abs_path,
                rel_path,
                ckey,
                thumb_dir=thumb_dir,
                index_dir=idx_file.parent,
                thumbnails=thumbnails,
            )
            indexed_count += 1
            if entry.get("error"):
                error_count += 1
            entries.append(entry)

    removed_count = sum(1 for old_rel in cached_by_rel if old_rel not in seen_rels)

    index_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "folder": str(root),
        "recursive": bool(recursive),
        "total_files": len(entries),
        "entries": entries,
    }
    try:
        _write_json_atomic(idx_file, index_payload)
    except OSError as exc:
        return {"error": f"Failed to write library index {idx_file}: {exc}", "folder": str(root)}

    return {
        "status": "indexed",
        "folder": str(root),
        "index_path": str(idx_file),
        "recursive": bool(recursive),
        "total_files": len(entries),
        "indexed_count": indexed_count,
        "cached_count": cached_count,
        "removed_count": removed_count,
        "error_count": error_count,
        "entries": [_with_resolved_thumbnail(e, idx_file.parent) for e in entries],
    }


def _validate_size_bound(
    val: float | None,
    name: str,
) -> tuple[float | None, str | None]:
    if val is None:
        return None, None
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        return None, f"{name} must be a finite number"
    fval = float(val)
    if fval < 0.0:
        return None, f"{name} must be >= 0, got {fval}"
    return fval, None


def library_search(
    query: str = "",
    folder: str = "",
    *,
    index_path: str = "",
    min_width_mm: float | None = None,
    max_width_mm: float | None = None,
    min_depth_mm: float | None = None,
    max_depth_mm: float | None = None,
    min_height_mm: float | None = None,
    max_height_mm: float | None = None,
    tag: str | None = None,
    material: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Search an indexed `.skp` library by words (names, definitions, tags, materials) and size ranges.

    Requires an explicit *folder* (containing ``.saie_library_index.json``) or an explicit
    *index_path*. Never searches or indexes a default directory.
    """
    folder_str = (folder or "").strip()
    idx_str = (index_path or "").strip()
    if not folder_str and not idx_str:
        return {
            "error": (
                "folder or index_path is required "
                "(SAIE never indexes or searches a default directory)."
            )
        }

    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return {"error": f"limit must be a positive integer, got {limit!r}"}

    bounds_spec = [
        ("min_width_mm", min_width_mm, "max_width_mm", max_width_mm, 0),
        ("min_depth_mm", min_depth_mm, "max_depth_mm", max_depth_mm, 1),
        ("min_height_mm", min_height_mm, "max_height_mm", max_height_mm, 2),
    ]
    parsed_ranges: list[tuple[int, float | None, float | None]] = []
    for min_name, min_raw, max_name, max_raw, axis in bounds_spec:
        lo, err_lo = _validate_size_bound(min_raw, min_name)
        if err_lo:
            return {"error": err_lo}
        hi, err_hi = _validate_size_bound(max_raw, max_name)
        if err_hi:
            return {"error": err_hi}
        if lo is not None and hi is not None and lo > hi:
            return {"error": f"{min_name} ({lo}) cannot exceed {max_name} ({hi})"}
        if lo is not None or hi is not None:
            parsed_ranges.append((axis, lo, hi))

    if idx_str:
        idx_file = pathlib.Path(idx_str).expanduser().resolve()
    else:
        idx_file = pathlib.Path(folder_str).expanduser().resolve() / INDEX_FILENAME

    if not idx_file.is_file():
        return {
            "error": (
                f"Library index not found at {idx_file}. "
                "Run library_index(folder) first to build the index."
            ),
            "index_path": str(idx_file),
        }

    try:
        data = json.loads(idx_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"error": f"Failed to read library index {idx_file}: {exc}"}

    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return {"error": f"Malformed library index at {idx_file}"}

    query_tokens = _tokenize(query or "")
    tag_filter = (tag or "").strip().lower()
    mat_filter = (material or "").strip().lower()

    scored: list[tuple[int, str, dict[str, Any]]] = []
    valid_entries = 0

    for entry in data["entries"]:
        if not isinstance(entry, dict) or entry.get("error"):
            continue
        valid_entries += 1

        # Optional tag / material filters
        entry_tags = [str(t) for t in entry.get("tags", [])]
        entry_mats = [str(m) for m in entry.get("materials", [])]
        if tag_filter and not any(tag_filter in t.lower() for t in entry_tags):
            continue
        if mat_filter and not any(mat_filter in m.lower() for m in entry_mats):
            continue

        # Size-range filters (width=X, depth=Y, height=Z in mm)
        if parsed_ranges:
            bmm = entry.get("bounds_mm")
            if not bmm or not isinstance(bmm.get("size"), list) or len(bmm["size"]) < 3:
                continue
            sizes = [float(bmm["size"][0]), float(bmm["size"][1]), float(bmm["size"][2])]
            size_ok = True
            for axis, lo, hi in parsed_ranges:
                val = sizes[axis]
                if lo is not None and val < lo - 1e-6:
                    size_ok = False
                    break
                if hi is not None and val > hi + 1e-6:
                    size_ok = False
                    break
            if not size_ok:
                continue

        # Word matching across names, file stem, relative path, definitions, tags, materials
        name_text = f"{entry.get('name', '')} {entry.get('file_stem', '')}".lower()
        path_text = str(entry.get("rel_path", "")).lower()
        defs_text = " ".join(str(d) for d in entry.get("definitions", [])).lower()
        tags_text = " ".join(entry_tags).lower()
        mats_text = " ".join(entry_mats).lower()

        name_tokens = set(_tokenize(name_text))
        all_fields = f"{name_text} {path_text} {defs_text} {tags_text} {mats_text}"

        score = 0
        matched_all = True
        for tok in query_tokens:
            if tok in name_tokens:
                score += 10
            elif tok in name_text:
                score += 7
            elif tok in defs_text:
                score += 5
            elif tok in tags_text or tok in mats_text:
                score += 4
            elif tok in path_text:
                score += 2
            elif tok in all_fields:
                score += 1
            else:
                matched_all = False
                break
        if not matched_all:
            continue

        scored.append((-score, str(entry.get("rel_path", "")), entry))

    scored.sort(key=lambda item: (item[0], item[1]))
    resolved_folder = (
        pathlib.Path(folder_str).expanduser().resolve() if folder_str else idx_file.parent
    )
    matches: list[dict[str, Any]] = []
    for _score, _rel, raw_entry in scored[:limit]:
        entry_copy = _with_resolved_thumbnail(raw_entry, idx_file.parent)
        rel_p = entry_copy.get("rel_path")
        stored_fp = entry_copy.get("file_path")
        if isinstance(rel_p, str) and rel_p:
            candidate_fp = (resolved_folder / rel_p).resolve()
            if candidate_fp.is_file() and (
                not stored_fp or not pathlib.Path(str(stored_fp)).is_file() or bool(folder_str)
            ):
                entry_copy["file_path"] = str(candidate_fp)
        matches.append(entry_copy)

    effective_folder = (
        str(resolved_folder)
        if folder_str
        else (
            str(idx_file.parent)
            if not data.get("folder") or not pathlib.Path(str(data["folder"])).is_dir()
            else str(data["folder"])
        )
    )

    return {
        "folder": effective_folder,
        "index_path": str(idx_file),
        "query": query,
        "total_indexed": valid_entries,
        "total_matches": len(scored),
        "returned": len(matches),
        "matches": matches,
    }
