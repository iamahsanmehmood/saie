"""What changed between two models, part by part.

Counts, areas and outer sizes say little about a single part: one that was renamed, moved
between two others, hidden or painted changes none of them. Here every placed part of one
model is matched with a part of the other, by what it is and where it stands. The ids inside
the files play no role, because two saves of the same model may number everything anew.

A part inside a component is one entry, however often that component is placed.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable, Sequence
from typing import Any, NamedTuple

from openskp import model as openskp_model

from su_mcp_bridge.core.file_mode import (
    DEFAULT_TAG,
    INCHES_TO_MM,
    _instance_kind,
    _json_safe,
    _loop_vertex_ids,
    _normalize_matrix,
    _resolve_material_name,
)

# What the reply names as not looked at, so that "identical" does not promise more than it can
NOT_COMPARED = [
    "styles, shadows and other display settings",
    "the view that the file opens with",
    "geo-location",
    "who saved the file and when, and the ids inside it",
]

# SketchUp's own records of the last two
_OWN_RECORDS = {"GSU_ContributorsInfo", "GeoReference"}

Numbers = tuple[float, ...]
Item = tuple[Hashable, Numbers]


def _near(a: Numbers, b: Numbers, tolerance: float) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tolerance for x, y in zip(a, b, strict=True))


def leftovers(a: Sequence[Item], b: Sequence[Item], tolerance: float) -> tuple[list, list]:
    """The indices in *a* and *b* that have no partner in the other list.

    Partners have the same key, and numbers that differ by no more than *tolerance*. The first
    three numbers are a place, which is used to find a partner without trying all of them.
    """
    if len(a) == len(b) and all(
        x[0] == y[0] and (x[1] == y[1] or _near(x[1], y[1], tolerance))
        for x, y in zip(a, b, strict=True)
    ):
        return [], []
    size = max(1.0, 10 * tolerance)
    cells: dict[Hashable, list[int]] = defaultdict(list)
    for i, (key, numbers) in enumerate(a):
        cells[key, tuple(math.floor(v / size) for v in numbers[:3])].append(i)
    free = set(range(len(a)))
    only_b = []
    for j, (key, numbers) in enumerate(b):
        spots: list[tuple[int, ...]] = [()]
        for v in numbers[:3]:
            ends = {math.floor((v - tolerance) / size), math.floor((v + tolerance) / size)}
            spots = [(*spot, end) for spot in spots for end in ends]
        for spot in spots:
            found = cells.get((key, spot), [])
            i = next((i for i in found if _near(a[i][1], numbers, tolerance)), None)
            if i is not None:
                found.remove(i)
                free.discard(i)
                break
        else:
            only_b.append(j)
    return sorted(free), only_b


# ---------------------------------------------------------------------------
# Placed parts
# ---------------------------------------------------------------------------


class Part(NamedTuple):
    """One placed group or component."""

    name: str
    definition: str
    kind: str
    tag: str
    material: str | None
    hidden: bool
    attributes: str
    position: Numbers  # mm
    axes: Numbers  # where a step of 1 m along x, y and z leads, in mm

    @property
    def place(self) -> Numbers:
        return self.position + self.axes


def _text(value: Any) -> str:
    """Attributes as text, for comparing: the same whatever order they were written in."""
    if isinstance(value, dict):
        # SketchUp adds SU_InstanceSet and SU_DefinitionSet with empty fields when it saves
        value = {
            name: fields
            for name, fields in value.items()
            if name not in _OWN_RECORDS
            and not (
                name.startswith("SU_") and isinstance(fields, dict) and not any(fields.values())
            )
        }
    return json.dumps(_json_safe(value), sort_keys=True, ensure_ascii=False) if value else ""


def _differing(before: str, after: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Of two sets of attributes only the dictionaries that differ."""
    old, new = json.loads(before or "{}"), json.loads(after or "{}")
    names = [n for n in {**old, **new} if old.get(n) != new.get(n)]
    return {n: old[n] for n in names if n in old}, {n: new[n] for n in names if n in new}


def _parts(
    holder: openskp_model.Definition, model: openskp_model.SkpModel, keys: dict[int, str]
) -> list[Part]:
    out = []
    for inst in holder.instances:
        defn = model.definitions.get(inst.ref_idx) if inst.ref_idx is not None else None
        m = _normalize_matrix(inst.matrix)
        out.append(
            Part(
                name=inst.name or "",
                definition=keys.get(defn.id, defn.name) if defn else "<missing>",
                kind=_instance_kind(inst, defn) if defn else "component",
                tag=inst.layer or DEFAULT_TAG,
                material=_resolve_material_name(model, inst.material_id),
                hidden=bool(inst.hidden),
                attributes=_text(inst.attribute_dictionaries),
                position=tuple(v * INCHES_TO_MM for v in m[9:12]),
                axes=tuple(v * 1000.0 for v in m[:9]),
            )
        )
    return out


def _pair_up(
    a: list[Part],
    b: list[Part],
    key: Callable[[Part], Hashable],
    reach: float | None,
) -> list[tuple[Part, Part]]:
    """Take pairs with the same *key* out of both lists, the nearest first.

    With *reach* only parts in the same place are a pair.
    """
    groups: dict[Hashable, tuple[list[Part], list[Part]]] = defaultdict(lambda: ([], []))
    for side, parts in enumerate((a, b)):
        for part in parts:
            groups[key(part)][side].append(part)
    pairs: list[tuple[Part, Part]] = []
    a.clear()
    b.clear()
    for left, right in groups.values():
        if left and right and reach is not None:
            rest_a, rest_b = leftovers(
                [(0, p.place) for p in left], [(0, p.place) for p in right], reach
            )
            # What found a partner is matched again here, now to know which one it is
            gone_a = [p for i, p in enumerate(left) if i not in set(rest_a)]
            gone_b = [p for i, p in enumerate(right) if i not in set(rest_b)]
            pairs += _nearest(gone_a, gone_b)
            left, right = [left[i] for i in rest_a], [right[i] for i in rest_b]
        elif left and right:
            found = _nearest(left, right)
            pairs += found
            used = {id(p) for pair in found for p in pair}
            left = [p for p in left if id(p) not in used]
            right = [p for p in right if id(p) not in used]
        a += left
        b += right
    return pairs


def _nearest(left: list[Part], right: list[Part]) -> list[tuple[Part, Part]]:
    if len(left) * len(right) > 250_000:
        # Too many alike to try each with each; their order in the file is the best guess left
        return list(zip(left, right, strict=False))
    order = sorted(
        (math.dist(p.place, q.place), i, j) for i, p in enumerate(left) for j, q in enumerate(right)
    )
    used_a: set[int] = set()
    used_b: set[int] = set()
    pairs = []
    for _far, i, j in order:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            pairs.append((left[i], right[j]))
    return pairs


def _rounded(numbers: Iterable[float], digits: int) -> list[float]:
    return [round(v, digits) + 0.0 for v in numbers]


def _record(part: Part, inside: str | None, copies: int) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": part.name,
        "definition": part.definition,
        "position_mm": _rounded(part.position, 3),
        "inside": inside,
    }
    if copies != 1:
        out["placed_times"] = copies
    return out


def _change(before: Part, after: Part, tolerance: float) -> dict[str, Any]:
    """The fields that differ, with their value before and after."""
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    for field in ("name", "definition", "kind", "tag", "material", "hidden"):
        if getattr(before, field) != getattr(after, field):
            old[field], new[field] = getattr(before, field), getattr(after, field)
    if before.attributes != after.attributes:
        old["attributes"], new["attributes"] = _differing(before.attributes, after.attributes)
    if not _near(before.position, after.position, tolerance):
        old["position_mm"] = _rounded(before.position, 3)
        new["position_mm"] = _rounded(after.position, 3)
    if not _near(before.axes, after.axes, tolerance):
        # Rows of the turn and scale, as in file_inspect
        old["axes"], new["axes"] = (
            [_rounded((v / 1000 for v in p.axes[i : i + 3]), 6) for i in (0, 3, 6)]
            for p in (before, after)
        )
    return {"changed_fields": list(old), "before": old, "after": new}


def _compare_holder(
    a: list[Part], b: list[Part], tolerance: float
) -> tuple[list[Part], list[Part], list[tuple[Part, Part]]]:
    """Parts only in *a*, parts only in *b*, and the pairs that differ."""
    items_a, items_b = ([(p[:7], p.place) for p in parts] for parts in (a, b))
    only_a, only_b = leftovers(items_a, items_b, tolerance)
    a, b = [a[i] for i in only_a], [b[j] for j in only_b]
    pairs: list[tuple[Part, Part]] = []
    # From what surely is the same part to what most likely is
    steps: list[tuple[Callable[[Part], Hashable], float | None]] = [
        (lambda p: (p.name, p.definition), tolerance),
        (lambda p: p.definition, tolerance),
        (lambda p: (p.name, p.definition), None),
        (lambda p: p.name or id(p), tolerance),
    ]
    for key, reach in steps:
        if a and b:
            pairs += _pair_up(a, b, key, reach)
    return a, b, pairs


# ---------------------------------------------------------------------------
# What a definition consists of
# ---------------------------------------------------------------------------


def _mm(*points: Any) -> Numbers:
    return tuple(float(v) * INCHES_TO_MM for p in points if p is not None for v in p)


def _tag(entity: Any, model: openskp_model.SkpModel) -> str:
    name = getattr(entity, "layer_name", "") or getattr(entity, "layer", None)
    if isinstance(name, int):
        layer = model.layers_by_id.get(name)
        name = layer.name if layer else ""
    return name or DEFAULT_TAG


def _faces(defn: openskp_model.Definition, model: openskp_model.SkpModel) -> list[Item]:
    points = {key: (v.x, v.y, v.z) for key, v in defn.vertices.items()}
    out = []
    for face in defn.faces.values():
        loops = [_loop_vertex_ids(loop, defn.edges) for loop in face.loops]
        spots = [points[v] for loop in loops for v in loop if v in points]
        if not spots:
            continue
        xyz = list(zip(*spots, strict=True))
        key = (
            _resolve_material_name(model, face.material_id),
            _resolve_material_name(model, face.back_material_id),
            _tag(face, model),
            bool(face.hidden),
            tuple(sorted(map(len, loops))),
            _text(face.attribute_dictionaries),
        )
        middle = [sum(v) / len(v) for v in xyz]
        # The normal in the last place counts as mm: only turned over or tilted matters
        out.append((key, _mm(middle, map(min, xyz), map(max, xyz)) + tuple(face.normal or ())))
    return out


def _edges(defn: openskp_model.Definition, model: openskp_model.SkpModel) -> list[Item]:
    out = []
    for edge in defn.edges.values():
        a, b = defn.vertices.get(edge.v1_id), defn.vertices.get(edge.v2_id)
        if a is None or b is None:
            continue
        key = (_tag(edge, model), bool(edge.soft), bool(edge.smooth), bool(edge.hidden))
        dx, dy, dz = b.x - a.x, b.y - a.y, b.z - a.z
        middle = ((a.x + b.x) / 2, (a.y + b.y) / 2, (a.z + b.z) / 2)
        # The same whichever end comes first
        way = map(abs, (dx, dy, dz, dx + dy, dy + dz, dz + dx))
        out.append((key, _mm(middle, way)))
    return out


def _extras(defn: openskp_model.Definition, model: openskp_model.SkpModel) -> dict[str, list[Item]]:
    """Texts, dimensions, section planes and guides."""

    def key(entity: Any, *more: Hashable) -> Hashable:
        return (_tag(entity, model), bool(entity.hidden), *more)

    return {
        "texts": [(key(t, t.text), _mm(t.point, t.label_point)) for t in defn.texts],
        "dimensions": [(key(d, d.text), _mm(d.a, d.b, d.offset_vector)) for d in defn.dimensions],
        "section_planes": [
            (key(s, s.name, s.label), _mm(s.plane[3:]) + tuple(v * 1000 for v in s.plane[:3]))
            for s in defn.section_planes
        ],
        "guides": [
            (key(g, g.start is None, g.end is None), _mm(g.point, g.start, g.end, g.direction))
            for g in defn.construction_lines
        ]
        + [(key(g, "point"), _mm(g.position)) for g in defn.construction_points],
    }


def content_changes(
    before: openskp_model.Definition,
    model_a: openskp_model.SkpModel,
    after: openskp_model.Definition,
    model_b: openskp_model.SkpModel,
    tolerance: float,
) -> dict[str, dict[str, int]]:
    """Which kinds of content differ, with how many pieces are only in one of the two."""
    out = {}
    lists_a = {"faces": _faces(before, model_a), "edges": _edges(before, model_a)}
    lists_b = {"faces": _faces(after, model_b), "edges": _edges(after, model_b)}
    lists_a |= _extras(before, model_a)
    lists_b |= _extras(after, model_b)
    for kind, items in lists_a.items():
        only_a, only_b = leftovers(items, lists_b[kind], tolerance)
        if only_a or only_b:
            out[kind] = {"only_before": len(only_a), "only_after": len(only_b)}
    for field in ("description", "attribute_dictionaries"):
        old, new = getattr(before, field), getattr(after, field)
        if _text(old) != _text(new):
            out[field.replace("attribute_dictionaries", "attributes")] = {}
    return out


# ---------------------------------------------------------------------------
# The whole model
# ---------------------------------------------------------------------------


def compare_parts(
    model_a: openskp_model.SkpModel,
    keys_a: dict[int, str],
    model_b: openskp_model.SkpModel,
    keys_b: dict[int, str],
    placed: Callable[[str], int],
    tolerance_mm: float,
    max_results: int,
) -> dict[str, Any]:
    """Match all placed parts, and the content of every definition that both models have.

    ``keys_*`` name the definitions so that both models use the same name for the same one.
    """
    holders_a: dict[str | None, Any] = {keys_a[d.id]: d for d in model_a.definitions.values()}
    holders_b: dict[str | None, Any] = {keys_b[d.id]: d for d in model_b.definitions.values()}
    holders_a[None], holders_b[None] = model_a.root, model_b.root
    added, removed, changed, contents = [], [], [], {}
    total = same = 0
    for inside in sorted(set(holders_a) & set(holders_b), key=lambda k: (k is not None, k or "")):
        a = _parts(holders_a[inside], model_a, keys_a)
        b = _parts(holders_b[inside], model_b, keys_b)
        copies = 1 if inside is None else placed(inside)
        only_a, only_b, pairs = _compare_holder(a, b, tolerance_mm)
        total += len(a)
        same += len(a) - len(only_a) - len(pairs)
        removed += [_record(p, inside, copies) for p in only_a]
        added += [_record(p, inside, copies) for p in only_b]
        for old, new in pairs:
            changed.append(_record(old, inside, copies) | _change(old, new, tolerance_mm))
        content = content_changes(
            holders_a[inside], model_a, holders_b[inside], model_b, tolerance_mm
        )
        if content:
            contents[inside] = content
    lists = {"added": added, "removed": removed, "changed": changed}
    out: dict[str, Any] = {
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "unchanged_count": same,
    }
    out |= {key: found[:max_results] for key, found in lists.items()}
    if any(len(found) > max_results for found in lists.values()):
        out["note"] = f"Each list shows the first {max_results}; the counts are complete."
    # These two belong to the model as a whole
    top = contents.get(None, {})
    model_changes = [key for key in ("description", "attributes") if top.pop(key, None) is not None]
    return {"parts": out, "contents": contents, "model_changes": model_changes}


def _up(page: openskp_model.Page) -> Numbers:
    """What is up in the picture. A file may give any direction that leads there."""
    if not (page.eye and page.target and page.up):
        return tuple(page.up or ())
    way = [t - e for t, e in zip(page.target, page.eye, strict=True)]
    along = sum(u * w for u, w in zip(page.up, way, strict=True)) / (math.hypot(*way) ** 2 or 1.0)
    up = [u - along * w for u, w in zip(page.up, way, strict=True)]
    size = math.hypot(*up) or 1.0
    return tuple(u / size for u in up)


def compare_scenes(
    model_a: openskp_model.SkpModel, model_b: openskp_model.SkpModel, tolerance_mm: float
) -> dict[str, Any]:
    """Scenes by name: the camera, and what each one hides or cuts."""

    def index(model: openskp_model.SkpModel) -> dict[str, dict[str, Any]]:
        everything = [model.root, *model.definitions.values()]
        parts = {i.id: i.name or "<unnamed>" for d in everything for i in d.instances}
        planes = {s.id: s.name or "<unnamed>" for d in everything for s in d.section_planes}
        seen: Counter[str] = Counter()
        out = {}
        for page in model.pages:
            seen[page.name] += 1
            name = page.name if seen[page.name] == 1 else f"{page.name}#{seen[page.name]}"
            look = (page.fov, page.ortho_height * INCHES_TO_MM if page.parallel else 0.0)
            out[name] = {
                "camera": _mm(page.eye, page.target) + _up(page) + look,
                "parallel": bool(page.parallel),
                "hidden_tags": sorted(page.hidden_layers or []),
                "hidden_objects": sorted(
                    parts.get(i, "<face or edge>") for i in page.hidden_entity_ids or []
                ),
                "section_plane": planes.get(page.active_section_plane_id),
            }
        return out

    a, b = index(model_a), index(model_b)
    changed = []
    for name in (n for n in a if n in b):
        fields = [
            key
            for key, value in a[name].items()
            if not (
                _near(value, b[name][key], tolerance_mm)
                if key == "camera"
                else value == b[name][key]
            )
        ]
        if fields:
            changed.append({"name": name, "changed_fields": fields})
    common_a, common_b = [n for n in a if n in b], [n for n in b if n in a]
    return {
        "added": [n for n in b if n not in a],
        "removed": [n for n in a if n not in b],
        "changed": changed,
        "order_changed": common_a != common_b,
    }
