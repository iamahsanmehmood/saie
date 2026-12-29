"""Change parts of an existing ``.skp`` file, always into a new file, without SketchUp.

The records of the named parts are changed in place and everything else is copied as it is.
Building the file anew would lose whatever OpenSKP does not read. A new file is kept only
when a comparison finds the wanted changes in it and no others.

Only files of SketchUp 2021 and later: the older format has no records of this kind.

OpenSKP has no public function for this yet, so this module uses its record tree
(``_vff_writer.tlv``) and archive functions (``scrub``). What OpenSKP would have to offer
instead is written down in ``docs/ROADMAP.md``.
"""

from __future__ import annotations

import importlib
import math
import os
import pathlib
import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import openskp
from openskp import model as openskp_model

from su_mcp_bridge.core.file_mode import (
    _IDENTITY_MAT,
    DEFAULT_TAG,
    INCHES_TO_MM,
    _BBox,
    _build_unique_child_paths,
    _collect_definition_bounds,
    _finite_number,
    _multiply_matrices,
    _normalize_matrix,
    _open_and_parse,
    _parse_point3,
    _paths_point_to_same_file,
    _resolve_material_name,
    _rodrigues_matrix3x3,
    _transform_point,
    file_compare,
)

Matrix = tuple[float, ...]
Point = tuple[float, float, float]

# What an edit may contain: how to find the part, and what to do with it
_FIND = {"part", "near", "all", "in_all_copies"}
_DO = {"move", "move_to", "turn", "rename", "material", "tag", "delete"}
_UNTAGGED = {"", "untagged", "layer0"}

# Records (little-endian tags) that hold what this module changes or looks for
_DRAWING, _BASE, _ID = 0x07D0, 0x05DC, 0x05DE
_MATERIAL, _TAG = 0x07D1, 0x07D2
_INSTANCE, _NAME, _TRANSFORM = 0x1964, 0x1965, 0x1966
_ORDER = 0x138E
_GLUED = 0x639C  # A pair of ids: what it is glued to, and what is glued
_WRAPPERS = {0x1D4C, 0x1F40}  # A group and an image hold their instance
_LISTS = {0x138C, 0x138D, 0x1390}  # Components, groups, images
_HIDDEN_IN_SCENE = 0x714B


class EditError(ValueError):
    """The edit cannot be done as asked; the text says why and what to do."""


@dataclass
class Found:
    """A part in the model tree."""

    inst: openskp_model.Instance
    defn: openskp_model.Definition
    path: str
    parent: Matrix  # From the axes of the holder to the model
    holder: str  # Name of the component that it is in, "" for the model itself
    copies: int = 1

    @property
    def position(self) -> Point:
        m = _normalize_matrix(self.inst.matrix)
        return _in_mm(_transform_point((m[9], m[10], m[11]), self.parent))


@dataclass
class Change:
    """What will be written into the record of one part."""

    found: Found
    fields: dict[str, Any] = field(default_factory=dict)
    matrix: list[float] | None = None
    delete: bool = False


def _in_mm(point: Point) -> Point:
    x, y, z = (round(v * INCHES_TO_MM, 3) + 0.0 for v in point)
    return x, y, z


# ---------------------------------------------------------------------------
# Finding the parts
# ---------------------------------------------------------------------------


def _all_parts(model: openskp_model.SkpModel) -> list[Found]:
    out: list[Found] = []

    def walk(
        holder: openskp_model.Definition, path: str, matrix: Matrix, name: str, active: set[int]
    ) -> None:
        for inst, defn, full in _build_unique_child_paths(holder.instances, model, path):
            out.append(Found(inst, defn, full, matrix, name))
            if inst.ref_idx is not None and inst.ref_idx not in active:
                below = _multiply_matrices(matrix, _normalize_matrix(inst.matrix))
                inner = active | {inst.ref_idx}
                walk(defn, full, below, defn.name or inst.name or "<unnamed>", inner)

    walk(model.root, "", _IDENTITY_MAT, "", set())
    copies: dict[int, int] = {}
    for one in out:
        copies[one.inst.id] = copies.get(one.inst.id, 0) + 1
    for one in out:
        one.copies = copies[one.inst.id]
    return out


def _plain_path(path: str) -> str:
    """``Bay 1/L`` and ``Bay 1 / L`` are the same."""
    return re.sub(r"\s*/\s*", "/", path.strip())


def _find(parts: list[Found], edit: dict[str, Any], where: str) -> list[Found]:
    """The parts that *edit* means. Raises when none fits, or several without ``all``."""
    wanted = edit.get("part")
    if not isinstance(wanted, str) or not wanted.strip():
        raise EditError(f"{where}: part is needed: the name of a part, or its path from file_tree.")
    plain = _plain_path(wanted)
    tests = (
        lambda p: _plain_path(p.path) == plain,
        lambda p: (p.inst.name or "") == wanted,
        lambda p: (p.defn.name or "") == wanted,
    )
    fits = next((hit for test in tests if (hit := [p for p in parts if test(p)])), [])
    if not fits:
        close = [p.path for p in parts if wanted.lower() in p.path.lower()][:10]
        more = f" Similar: {', '.join(close)}." if close else " file_tree lists all parts."
        raise EditError(f"{where}: no part has the name or path {wanted!r}.{more}")
    # The same part again and again, once for each copy of the component that it is in
    fits = list({p.inst.id: p for p in reversed(fits)}.values())[::-1]
    if (near := edit.get("near")) is not None:
        errors: list[str] = []
        point = _parse_point3(near, f"{where}.near", 1.0, errors)
        if errors or point is None:
            raise EditError(errors[0])
        fits.sort(key=lambda p: math.dist(p.position, point))
        first = math.dist(fits[0].position, point)
        fits = [p for p in fits if math.dist(p.position, point) - first < 1.0]
    if len(fits) > 1 and not edit.get("all"):
        shown = "; ".join(f"{p.path} at {list(p.position)}" for p in fits[:20])
        more = f" and {len(fits) - 20} more" if len(fits) > 20 else ""
        raise EditError(
            f"{where}: {len(fits)} parts are called {wanted!r}. Give the path of one, or near "
            f"[x, y, z], or all: true for all of them. They are: {shown}{more}."
        )
    for p in fits:
        if p.copies > 1 and not edit.get("in_all_copies"):
            raise EditError(
                f"{where}: {p.path} is inside {p.holder!r}, which is placed {p.copies} times, so "
                "the change shows in every copy. Give in_all_copies: true when that is wanted."
            )
    return fits


# ---------------------------------------------------------------------------
# What to change
# ---------------------------------------------------------------------------


def _inverse(m: Matrix) -> Matrix:
    a, b, c, d, e, f, g, h, i = m[:9]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-12:
        raise EditError("The component around this part is squeezed flat, so it cannot be moved.")
    turn = (
        (e * i - f * h) / det,
        (c * h - b * i) / det,
        (b * f - c * e) / det,
        (f * g - d * i) / det,
        (a * i - c * g) / det,
        (c * d - a * f) / det,
        (d * h - e * g) / det,
        (b * g - a * h) / det,
        (a * e - b * d) / det,
    )
    back = _transform_point((m[9], m[10], m[11]), (*turn, 0.0, 0.0, 0.0, 1.0))
    return (*turn, -back[0], -back[1], -back[2], 1.0)


def _numbers(value: Any, label: str) -> Point:
    errors: list[str] = []
    point = _parse_point3(value, label, 1 / INCHES_TO_MM, errors)
    if errors or point is None:
        raise EditError(errors[0] if errors else f"{label} must be [x, y, z]")
    return point


def _shift(by: Point) -> Matrix:
    return (*_IDENTITY_MAT[:9], *by, 1.0)


def _turned(turn: Any, now: Matrix, change: Change, model: Any, where: str) -> Matrix:
    """The way from the place now to the place after the turn, in the axes of the model."""
    if not isinstance(turn, dict) or set(turn) - {"axis", "angle_deg", "about"}:
        raise EditError(f"{where}.turn needs angle_deg, and may have axis and about.")
    errors: list[str] = []
    angle = _finite_number(turn.get("angle_deg"), f"{where}.turn.angle_deg", errors)
    axis = _parse_point3(turn.get("axis", [0, 0, 1]), f"{where}.turn.axis", 1.0, errors)
    if errors or angle is None or axis is None:
        raise EditError(errors[0])
    size = math.hypot(*axis)
    if size < 1e-9:
        raise EditError(f"{where}.turn.axis must not be zero")
    if turn.get("about") is not None:
        about = _numbers(turn["about"], f"{where}.turn.about")
    else:
        # The middle of its own box, as in SketchUp: turned back, it stands where it was
        box = _BBox()
        defn = change.found.defn
        _collect_definition_bounds(defn, model, _IDENTITY_MAT, box, {defn.id})
        sizes = box.to_mm_dict()
        ends = zip(sizes["min"], sizes["max"], strict=True) if sizes else ((0.0, 0.0),) * 3
        about = _transform_point(_numbers([(a + b) / 2 for a, b in ends], where), now)
    x, y, z = (v / size for v in axis)
    flat = _rodrigues_matrix3x3((x, y, z), math.radians(angle))
    there = _multiply_matrices(_shift(about), (*flat, 0.0, 0.0, 0.0, 1.0))
    return _multiply_matrices(there, _shift((-about[0], -about[1], -about[2])))


def _apply(edit: dict[str, Any], change: Change, model: openskp_model.SkpModel, where: str) -> None:
    """Add one edit to what is already wanted for the same part."""
    inst, parent = change.found.inst, change.found.parent
    if edit.get("delete"):
        change.delete = True
    for key in ("rename", "material", "tag"):
        if key not in edit:
            continue
        value = edit[key]
        if key == "material":
            value = value or None
            known = [m.name for m in model.materials]
        elif key == "tag":
            value = DEFAULT_TAG if str(value or "").lower() in _UNTAGGED else value
            known = [layer.name for layer in model.layers] + [DEFAULT_TAG]
        else:
            known = [value]
            if not isinstance(value, str):
                raise EditError(f"{where}.rename must be a text")
        if value is not None and value not in known:
            have = ", ".join(sorted(known)[:30]) or "none"
            raise EditError(
                f"{where}: the file has no {key} {value!r}. It has: {have}. file_edit uses only "
                f"what is in the file; a new {key} needs file_build or SketchUp."
            )
        change.fields["name" if key == "rename" else key] = value
    if not {"move", "move_to", "turn"} & set(edit):
        return
    raw = change.matrix or list(inst.matrix)
    now = _multiply_matrices(parent, _normalize_matrix(raw))
    step = _IDENTITY_MAT
    if edit.get("turn") is not None:
        step = _turned(edit["turn"], now, change, model, where)
    if edit.get("move") is not None:
        step = _multiply_matrices(_shift(_numbers(edit["move"], f"{where}.move")), step)
    if edit.get("move_to") is not None:
        goal = _numbers(edit["move_to"], f"{where}.move_to")
        at = _multiply_matrices(step, now)
        step = _multiply_matrices(
            _shift((goal[0] - at[9], goal[1] - at[10], goal[2] - at[11])), step
        )
    new = _multiply_matrices(_inverse(parent), _multiply_matrices(step, now))
    if edit.get("turn") is None and len(raw) == 13:
        # Only moved: its turn and scale stay as they are, to the last digit
        change.matrix = [*raw[:9], *(v / raw[12] for v in new[9:12]), raw[12]]
    else:
        change.matrix = list(new)


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------


def _internals() -> tuple[Any, Any, Any]:
    names = ("openskp.scrub", "openskp._vff_writer.tlv", "openskp._vff_writer.template")
    try:
        return tuple(map(importlib.import_module, names))  # type: ignore[return-value]
    except ImportError as exc:
        raise EditError(f"This version of OpenSKP cannot change files: {exc}") from exc


def _records(node: Any) -> Iterator[Any]:
    yield node
    for child in node.children or []:
        yield from _records(child)


def _entity_id(record: Any) -> int | None:
    drawing = record.child(_DRAWING)
    base = drawing.child(_BASE) if drawing else None
    own = base.child(_ID) if base else None
    return int.from_bytes(own.payload, "little") if own else None


def _runs(payload: bytes) -> list[bytes]:
    """The ids of a list of ``<width><id>``; empty when it is not such a list."""
    out, pos = [], 0
    while pos < len(payload):
        width = payload[pos]
        if not 0 < width <= 8 or pos + 1 + width > len(payload):
            return []
        out.append(payload[pos + 1 : pos + 1 + width])
        pos += 1 + width
    return out


def _set_child(record: Any, tag: int, payload: bytes | None, after: tuple[int, ...]) -> None:
    """Replace, add behind the last of *after*, or with ``None`` take out one small record."""
    old = record.child(tag)
    if payload is None:
        record.children = [c for c in record.children if c is not old]
    elif old is not None:
        old.payload = payload
    else:
        spot = max((i for i, c in enumerate(record.children) if c.tag in after), default=-1)
        record.children.insert(spot + 1, type(record)(tag, payload))


def _ids_of(tree: list[Any], tag: int, known: dict[Any, Any]) -> dict[str, int]:
    """Name to id, for ids that have a record: OpenSKP also lists Layer0 under an id of its own.

    SketchUp refuses a whole file as "Unexpected file format" for one id that is not there.
    """
    there = set()
    for record in (r for top in tree for r in _records(top) if r.tag == tag):
        base = record.child(_BASE)
        own = base.child(_ID) if base else None
        if own is not None:
            there.add(int.from_bytes(own.payload, "little"))
    return {one.name: ident for ident, one in known.items() if ident in there}


def _held_by_text(tree: list[Any], tag: int, ids: set[int]) -> set[int]:
    """Of *ids* those that a text or a dimension is attached to; *tag* holds the way to them."""
    ways = (r.payload for top in tree for r in _records(top) if r.tag == tag)
    return {i for way in ways for i in _ids_in(way)} & ids


def _glued(tree: list[Any], ids: set[int]) -> set[int]:
    pairs = (r for top in tree for r in _records(top) if r.tag == _GLUED)
    return {i for pair in pairs for i in _pair(pair)} & ids


def _pair(record: Any) -> set[int]:
    return {int.from_bytes(c.payload, "little") for c in record.children or []}


def _strip(tree: list[Any], ids: set[int], container: int) -> list[int]:
    """Take the parts *ids* out, and all that refers to them. Returns the ids found."""
    done = []
    for holder in [r for top in tree for r in _records(top) if r.children]:
        kept = []
        for child in holder.children:
            inst = child.child(_INSTANCE) if child.tag in _WRAPPERS else child
            ident = _entity_id(inst) if inst is not None and inst.tag == _INSTANCE else None
            if ident in ids and holder.tag not in _WRAPPERS:
                done.append(ident)
            elif not (child.tag == _GLUED and _pair(child) & ids):
                kept.append(child)
        if len(kept) != len(holder.children):
            holder.children = kept
    for record in [r for top in tree for r in _records(top)]:
        if record.tag == container:
            # SketchUp writes no list when there is nothing in it
            record.children = [
                c for c in record.children or [] if not (c.tag in _LISTS and not c.children)
            ]
        elif record.tag in (_ORDER, _HIDDEN_IN_SCENE) and record.children is None:
            runs = _runs(record.payload)
            stay = [v for v in runs if int.from_bytes(v, "little") not in ids]
            if len(stay) != len(runs):
                record.payload = b"".join(bytes([len(v)]) + v for v in stay)
    return done


def _ids_in(payload: bytes) -> set[int]:
    """Every id that *payload* can hold: rather one too many than a loose end in the file."""
    runs = _runs(payload)
    if runs:
        return {int.from_bytes(v, "little") for v in runs}
    return {
        int.from_bytes(payload[i : i + width], "little")
        for width in range(1, min(8, len(payload)) + 1)
        for i in range(len(payload) - width + 1)
    }


@dataclass
class _File:
    """A .skp taken apart: the head, the packed members, and the records of the model."""

    head: bytearray
    members: list[Any]
    comment: bytes
    model: Any
    tree: list[Any]


def _take_apart(path: pathlib.Path) -> _File:
    scrub, tlv, template = _internals()
    from openskp._vff_writer.archive import ZIP_LOCAL

    raw = path.read_bytes()
    start = raw.find(ZIP_LOCAL)
    members, comment = scrub._read_raw_vff_zip(raw, start, decompress_all=False)
    member = next(m for m in members if m.name == "model.dat")
    names = "TEXT DIMENSION TEXT_ANCHOR DIM_START DIM_END CONNECTION CONNECTION_REF DEFINITION"
    names += " CONNECTION_REF_A CONNECTION_REF_B RELATIONSHIP_GROUP RELATIONSHIP_LIST"
    walk = template.MODEL_CONTAINERS | _WRAPPERS | _LISTS | {_INSTANCE, _DRAWING, _GLUED}
    walk |= {getattr(template, f"T_{name}") for name in names.split()}
    tree = tlv.parse_records(member.uncompressed, walk)
    if tlv.encode_records(tree) != member.uncompressed:
        raise EditError(
            "This file has records that cannot be copied exactly, so it was left alone."
        )
    return _File(bytearray(raw[:start]), members, comment, member, tree)


def _write(
    source: pathlib.Path, target: pathlib.Path, changes: dict[int, Change], model: Any
) -> tuple[list[str], bool]:
    """Write *target* with the changed records.

    Returns what the caller should know, and whether texts or dimensions move along.
    """
    scrub, tlv, template = _internals()
    from openskp._vff_writer.archive import _header_word_offset

    file = _take_apart(source)
    tree, member = file.tree, file.model
    crcs = [m.crc for m in file.members]
    gone = {i for i, c in changes.items() if c.delete}
    moved = {i for i, c in changes.items() if c.matrix}
    held = _held_by_text(tree, template.T_CONNECTION_PATH, gone | moved)
    if held & gone:
        names = ", ".join(changes[i].found.path for i in held & gone)
        raise EditError(
            f"A text or dimension is attached to {names}, so it cannot be deleted without SketchUp."
        )
    notes = []
    if held:
        names = ", ".join(changes[i].found.path for i in held)
        notes.append(f"Texts or dimensions are attached to {names} and move along.")
    if glued := _glued(tree, moved):
        names = ", ".join(changes[i].found.path for i in glued)
        notes.append(
            f"Glued to a face or holding a glued part: {names}. See whether it still fits."
        )

    materials = _ids_of(tree, template.T_MATERIAL, model.materials_by_id)
    tags = _ids_of(tree, template.T_LAYER, model.layers_by_id)
    if tags.get(DEFAULT_TAG) == 1:
        del tags[DEFAULT_TAG]  # SketchUp writes no tag for these parts
    done = _strip(tree, gone, template.T_DEFINITION_CONTAINER)
    for inst in [r for top in tree for r in _records(top) if r.tag == _INSTANCE]:
        ident = _entity_id(inst)
        change = changes.get(ident) if ident is not None else None
        if change is None or ident is None:
            continue
        done.append(ident)
        drawing = inst.child(_DRAWING)
        if "name" in change.fields:
            _set_child(inst, _NAME, change.fields["name"].encode("utf-8"), (_DRAWING,))
        if change.matrix:
            _set_child(inst, _TRANSFORM, tlv.f64s(change.matrix), (_DRAWING, _NAME))
        if "material" in change.fields:
            own = change.fields["material"]
            if own is not None and own not in materials:
                raise EditError(f"The material {own!r} has no record in this file.")
            ref = tlv.varint(materials[own]) if own is not None else None
            _set_child(drawing, _MATERIAL, ref, (_BASE,))
        if "tag" in change.fields:
            own = change.fields["tag"]
            if own not in tags and own != DEFAULT_TAG:
                raise EditError(f"The tag {own!r} has no record in this file.")
            ref = tlv.varint(tags[own]) if own in tags else None
            _set_child(drawing, _TAG, ref, (_BASE, _MATERIAL))
    if sorted(done) != sorted(changes):
        raise EditError("A part was not found exactly once in the file, so nothing was written.")

    new = tlv.encode_records(tree)
    packed, method, flag = scrub._compress_like_member(new, member)
    member.uncompressed, member.uncompressed_size, member.raw_compressed = new, len(new), packed
    member.method, member.flag, member.crc = method, flag, zlib.crc32(new) & 0xFFFFFFFF
    spot = _header_word_offset(bytes(file.head))
    word = scrub._compute_vff_header_word(
        file.members,
        orig_header_word=struct.unpack_from("<I", file.head, spot)[0],
        orig_crcs=crcs,
        meta_unchanged=True,
    )
    if word is None:
        raise EditError("The check number of this file cannot be calculated.")
    struct.pack_into("<I", file.head, spot, word)
    target.write_bytes(bytes(file.head) + scrub._write_raw_vff_zip(file.members, file.comment))
    return notes, bool(held)


# ---------------------------------------------------------------------------
# The proof
# ---------------------------------------------------------------------------


def _rest(path: pathlib.Path, ids: set[int]) -> tuple[dict[str, int], bytes]:
    """All of the file but the parts *ids*, also what OpenSKP does not read, to compare."""
    _scrub, tlv, template = _internals()
    file = _take_apart(path)
    _strip(file.tree, ids, template.T_DEFINITION_CONTAINER)
    others = {m.name: m.crc for m in file.members if m is not file.model}
    return others, tlv.encode_records(file.tree)


def _by_id(model: openskp_model.SkpModel) -> dict[int, dict[str, Any]]:
    """Every part with all that OpenSKP reads of it. The ids stay the same in an edited file."""
    out = {}
    for holder in (model.root, *model.definitions.values()):
        for inst in holder.instances:
            out[inst.id] = {
                "in": holder.id,
                "name": inst.name or "",
                "definition": inst.ref_idx,
                "matrix": _normalize_matrix(inst.matrix),
                "tag": inst.layer or DEFAULT_TAG,
                "material": _resolve_material_name(model, inst.material_id),
                "hidden": bool(inst.hidden),
                "guid": inst.guid,
                "attributes": inst.attribute_dictionaries,
            }
    return out


def _wrong(
    before: openskp_model.SkpModel,
    after: openskp_model.SkpModel,
    changes: dict[int, Change],
    compared: dict[str, Any],
    texts_follow: bool,
) -> list[str]:
    """What the new file has that was not asked for, or lacks that was."""
    if "error" in compared:
        return [compared["error"]]
    old, new = _by_id(before), _by_id(after)
    wrong = []
    for ident in old | new:
        change = changes.get(ident)
        want = old.get(ident)
        if change and change.delete:
            want = None
        elif change and want:
            want = want | change.fields
            if change.matrix:
                want["matrix"] = _normalize_matrix(change.matrix)
        if want != new.get(ident):
            wrong.append(f"part {ident}: {want} became {new.get(ident)}")
    touched = {k for k, c in changes.items() if c.delete or "name" in c.fields}
    hidden = {p.name for p in before.pages if touched & set(p.hidden_entity_ids or [])}
    for scene in compared["scenes"]["changed"]:
        if scene["changed_fields"] != ["hidden_objects"] or scene["name"] not in hidden:
            wrong.append(f"scene {scene['name']}: {scene['changed_fields']}")
    for defn in compared["definitions"]["changed"]:
        # What holds a changed part may have another size, or fewer parts
        if set(defn["changed_fields"]) - {"local_bounds_mm", "child_count", "child_definitions"}:
            wrong.append(f"component {defn['name']}: {defn['changed_fields']}")
    for key in ("materials", "tags", "definitions"):
        for kind in ("added", "removed") + (("changed",) if key != "definitions" else ()):
            wrong += [f"{key} {kind}: {name}" for name in compared[key][kind]]
    wrong += [f"scene {n}" for n in compared["scenes"]["added"] + compared["scenes"]["removed"]]
    follow = {"texts", "dimensions"} if texts_follow else set()
    wrong += [f"loose {kind}" for kind in compared["outside_groups"] if kind not in follow]
    wrong += [f"model {name}" for name in compared["summary"]["model_changes"]]
    return wrong


# ---------------------------------------------------------------------------
# The tool
# ---------------------------------------------------------------------------


def _plan(edits: Any, model: openskp_model.SkpModel) -> dict[int, Change]:
    if not isinstance(edits, list) or not edits:
        raise EditError('edits must be a list such as [{"part": "Post 3", "move": [500, 0, 0]}].')
    parts = _all_parts(model)
    changes: dict[int, Change] = {}
    for n, edit in enumerate(edits):
        where = f"edits[{n}]"
        if not isinstance(edit, dict):
            raise EditError(f"{where} must be an object")
        if unknown := set(edit) - _FIND - _DO:
            raise EditError(
                f"{where}: unknown {', '.join(sorted(unknown))}. Possible: "
                f"{', '.join(sorted(_FIND))}; {', '.join(sorted(_DO))}."
            )
        wanted = _DO & set(edit)
        if not wanted or (wanted == {"delete"} and edit["delete"] is not True):
            raise EditError(f"{where} says nothing to do. Possible: {', '.join(sorted(_DO))}.")
        if "delete" in wanted and len(wanted) > 1:
            raise EditError(f"{where}: delete cannot be combined with other changes.")
        # Every part is looked up in the file as it was, so the order of the edits is no trap
        for found in _find(parts, edit, where):
            change = changes.setdefault(found.inst.id, Change(found))
            if change.delete:
                raise EditError(f"{where}: {found.path} is deleted by an earlier edit.")
            _apply(edit, change, model, where)
            if change.delete and (change.fields or change.matrix):
                raise EditError(f"{where}: {found.path} is changed by an earlier edit.")
    return changes


def file_edit(
    path: str,
    out_path: str,
    edits: list[dict[str, Any]],
    overwrite: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Move, turn, rename, retag, repaint or delete parts of a ``.skp`` into a new file.

    See the module text. Points are in mm, in the axes of the model.
    """
    resolved, _skp, model, err = _open_and_parse(path)
    if err is not None or resolved is None or model is None:
        return err or {"error": "Unable to read the file."}
    out: dict[str, Any] = {"path": str(resolved)}
    with resolved.open("rb") as file:
        modern = b"PK\x03\x04" in file.read(4096)
    if not modern:
        return out | {
            "error": "file_edit works on files of SketchUp 2021 and later. This one is older: "
            "open it in SketchUp, save it as a new version, and use that file."
        }
    text = (out_path or "").strip()
    if not text:
        return out | {"error": "out_path is needed: file_edit always writes a new file."}
    target = pathlib.Path(text).expanduser().resolve()
    if target.suffix.lower() != ".skp":
        return out | {"error": f"out_path must end in .skp, got {out_path!r}"}
    if _paths_point_to_same_file(resolved, target):
        return out | {
            "error": "out_path must be another file than path; the original stays as it is."
        }
    if target.exists() and not overwrite:
        return out | {"error": f"{target} exists. Give another out_path, or overwrite=True."}

    draft = target.with_name(f".{target.stem}.{os.getpid()}.draft.skp")
    try:
        changes = _plan(edits, model)
        # Also a dry run needs a folder for the draft that is checked
        target.parent.mkdir(parents=True, exist_ok=True)
        notes, texts_follow = _write(resolved, draft, changes, model)
        after = openskp.SkpFile.open(str(draft)).parse()
        compared = file_compare(str(resolved), str(draft))
        wrong = _wrong(model, after, changes, compared, texts_follow)
        if _rest(resolved, set(changes)) != _rest(draft, set(changes)):
            wrong.append("something beside the parts is not the same")
        if wrong:
            return out | {
                "error": "The new file did not come out as wanted, so it was not kept. This is a "
                "fault of SAIE; please report it.",
                "differences": wrong[:20],
            }
        if not dry_run:
            os.replace(draft, target)
    except EditError as exc:
        return out | {"error": str(exc)}
    except (OSError, ValueError, KeyError, StopIteration, struct.error) as exc:
        return out | {"error": f"Nothing was written: {type(exc).__name__}: {exc}"}
    finally:
        draft.unlink(missing_ok=True)

    parts = compared["parts"]
    out |= {
        "status": "dry_run" if dry_run else "edited",
        "out_path": None if dry_run else str(target),
        "parts_changed": sum(not c.delete for c in changes.values()),
        "parts_deleted": sum(c.delete for c in changes.values()),
        "changes": {key: parts[key] for key in ("changed", "removed", "added") if parts[key]},
        "everything_else": "the same",
        "not_compared": "Copied as it was, and not read: " + "; ".join(compared["not_compared"]),
        "bounds_mm": compared["bounds_mm"]["after"],
    }
    if "note" in parts:
        notes.append(parts["note"])
    same = [c.found.path for c in changes.values() if c.found.inst.id in _unchanged(changes, model)]
    if hidden := _paint_that_does_not_show(changes, model):
        notes.append(
            "A material on a part shows only on faces that have none of their own, and all faces "
            f"of these have one: {', '.join(hidden[:20])}."
        )
    if same:
        notes.append(f"Already as wanted: {', '.join(same[:20])}.")
    if notes:
        out["notes"] = notes
    return out


def _unchanged(changes: dict[int, Change], model: openskp_model.SkpModel) -> set[int]:
    old = _by_id(model)
    return {
        ident
        for ident, change in changes.items()
        if not change.delete
        and all(old[ident][key] == value for key, value in change.fields.items())
        and (not change.matrix or _normalize_matrix(change.matrix) == old[ident]["matrix"])
    }


def _paint_that_does_not_show(
    changes: dict[int, Change], model: openskp_model.SkpModel
) -> list[str]:
    def bare(defn: openskp_model.Definition, active: set[int]) -> bool:
        """True when a face in there takes the material of the part."""
        if any(f.material_id is None for f in defn.faces.values()):
            return True
        return any(
            i.material_id is None
            and i.ref_idx in model.definitions
            and i.ref_idx not in active
            and bare(model.definitions[i.ref_idx], active | {i.ref_idx})
            for i in defn.instances
        )

    return [
        c.found.path
        for c in changes.values()
        if c.fields.get("material") and not bare(c.found.defn, {c.found.defn.id})
    ]
