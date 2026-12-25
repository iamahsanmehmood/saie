"""core/model_weight.py — How much SketchUp has to draw for a model, with every copy counted.

A ``.skp`` file stores a component once, however often it is used, so a small file can still be a
slow model: a leaded window of 5,144 triangles, used 108 times, is half a million triangles in a file
of 3 MB. The size of the file says nothing about that; the triangles with all copies do.

The result is advice. Nothing here refuses a model or changes it.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from typing import Any, NamedTuple

# From here on a model gets a warning. Not a limit of SketchUp but a choice between real models: a
# complete furnished house has about 170,000, one with too much detail had 1,100,000.
HEAVY_TRIANGLES = 500_000
_LISTED = 5


class Part(NamedTuple):
    """One definition: its own triangles, and the definitions placed inside it."""

    name: str
    triangles: int
    children: list[Hashable]


def face_triangles(corners: Iterable[int]) -> int:
    """Triangles of a flat face whose outline and holes have so many corners each.

    SketchUp's own library gives the same number, also for a sheet with 164 holes. ``file_view``
    leaves out triangles without area, so it can show a few percent less.
    """
    return max(sum(n + 2 for n in corners) - 4, 0)


def weigh(parts: dict[Hashable, Part], root: Hashable) -> dict[str, Any]:
    """Count the triangles below *root* with every copy, and name what they belong to.

    Copies are multiplied along the definitions instead of visited one by one, so a million copies
    cost no more than one.
    """
    order: list[Hashable] = []  # children before parents
    state: dict[Hashable, int] = {root: 1}  # 1 = open, 2 = done
    links: dict[Hashable, list[Hashable]] = {}
    stack = [(root, iter(parts[root].children))]
    while stack:
        key, rest = stack[-1]
        for child in rest:
            if child not in parts or state.get(child) == 1:  # missing, or a component in itself
                continue
            links.setdefault(key, []).append(child)
            if child not in state:
                state[child] = 1
                stack.append((child, iter(parts[child].children)))
                break
        else:
            state[key] = 2
            order.append(key)
            stack.pop()

    copies = dict.fromkeys(order, 0)
    copies[root] = 1
    for key in reversed(order):
        for child in links.get(key, ()):
            copies[child] += copies[key]

    total = sum(copies[k] * parts[k].triangles for k in order)
    heaviest = sorted(
        (k for k in order if parts[k].triangles), key=lambda k: -copies[k] * parts[k].triangles
    )
    return {
        "triangles_with_copies": total,
        "triangles_stored": sum(parts[k].triangles for k in order),
        "heavy": total >= HEAVY_TRIANGLES,
        "heaviest": [
            {
                "definition": parts[k].name,
                "triangles_each": parts[k].triangles,
                "copies": copies[k],
                "triangles": copies[k] * parts[k].triangles,
                "share_percent": round(100 * copies[k] * parts[k].triangles / total, 1),
            }
            for k in heaviest[:_LISTED]
        ],
    }


def weight_warning(weight: dict[str, Any]) -> list[str]:
    """What to tell the user about a heavy model; nothing for any other."""
    if not weight["heavy"]:
        return []
    most = "; ".join(
        f"{h['definition']!r} with {h['triangles_each']:,} triangles x {h['copies']:,}"
        f" ({h['share_percent']:.0f}%)"
        for h in weight["heaviest"][:3]
    )
    return [
        f"Heavy model: SketchUp has to draw {weight['triangles_with_copies']:,} triangles, because "
        f"every copy counts ({weight['triangles_stored']:,} are stored in the file). It may be slow "
        f"to turn and to open. Most of it: {most}. If so much detail is not needed, simplify these, "
        "for example with a texture instead of modelled bars. Nothing was left out."
    ]
