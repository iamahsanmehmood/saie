"""A 3D DXF in which a component is stored once, as a block, however often it is used.

Every group and component becomes a block with its own blocks inside. What looks the same is one
block: the same faces, colours and parts in the same places. Faces are polyface meshes, which
every CAD program reads. A tag becomes a layer; untagged parts are on layer 0, so they follow the
layer of the block that they are in, as in SketchUp.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

import ezdxf
import numpy as np
from ezdxf import colors
from ezdxf.entities import Insert
from ezdxf.math import Matrix44
from ezdxf.render import MeshBuilder

# Y up (x, y, z) as Z up (x, -z, y)
_UPRIGHT = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]])
# $INSUNITS, $MEASUREMENT (1 is metric), and the decimals that keep a thousandth of a millimetre
_UNITS = {"in": (1, 0, 5), "mm": (4, 1, 3), "m": (6, 1, 6)}
# Indices of a polyface are 16-bit numbers with a sign
_MOST_FACES = 10_000
_UNTAGGED = {"", "layer0", "untagged"}


def _clean(name: str) -> str:
    """A name that a DXF table can hold."""
    text = re.sub(r'[<>/\\":;?*|=`,\x00-\x1f]', "_", name).strip()
    return text[:200] or "unnamed"


class _Writer:
    def __init__(self, scene: Any, scale: float, units: str) -> None:
        insunits, measurement, self.decimals = _UNITS[units]
        self.scale, self.materials = scale, scene.gltf_materials
        self.meshes = {r.id: r.primitives for r in scene.mesh_resources}
        self.doc = ezdxf.new("R2010", units=insunits)
        self.doc.header["$MEASUREMENT"] = measurement
        self.hidden = scene.layer_hidden
        self.layers: dict[str, str] = {}
        self.names: set[str] = set()
        # Subtrees that are alike get the same number
        self.numbers: dict[Any, int] = {}
        self.number_of: dict[int, int] = {}
        self.blocks: dict[Any, str | None] = {}

    def layer(self, tag: str) -> str:
        if tag not in self.layers:
            if tag.strip().lower() in _UNTAGGED:
                name = "0"
            else:
                name = self.free(_clean(tag), {n.lower() for n in self.layers.values()} | {"0"})
                layer = self.doc.layers.add(name)
                if self.hidden.get(tag):
                    layer.freeze()  # hides everything in the block, as SketchUp does
            self.layers[tag] = name
        return self.layers[tag]

    @staticmethod
    def free(name: str, taken: set[str]) -> str:
        found, n = name, 1
        while found.lower() in taken:
            n += 1
            found = f"{name} {n}"
        return found

    def placement(self, node: Any) -> tuple[np.ndarray, np.ndarray]:
        """The turn and the shift of a node in its parent, Z up."""
        matrix = np.array(node.matrix, dtype=float).reshape(4, 4).T
        return _UPRIGHT @ matrix[:3, :3] @ _UPRIGHT.T, _UPRIGHT @ matrix[:3, 3] * self.scale

    def number(self, node: Any) -> int:
        if id(node) in self.number_of:
            return self.number_of[id(node)]
        parts = []
        for child in node.children:
            turn, shift = self.placement(child)
            place = (*np.round(turn, 9).ravel().tolist(), *np.round(shift, 6).tolist())
            parts.append((self.number(child), self.layer(child.layer), place))
        key = (node.mesh_resource_id, node.definition_name, tuple(parts))
        self.number_of[id(node)] = self.numbers.setdefault(key, len(self.numbers))
        return self.number_of[id(node)]

    def faces(self, layout: Any, mesh_id: str | None, before: np.ndarray) -> None:
        """Add a mesh to a block or to the model, one polyface for each colour."""
        for prim in self.meshes.get(mesh_id, ()):
            if prim.unpainted_back or not len(prim.indices):
                continue
            points = np.asarray(prim.positions, dtype=float).reshape(-1, 3)
            points = points @ (before @ _UPRIGHT).T * self.scale
            corners = np.asarray(prim.indices, dtype=np.int64).reshape(-1, 3)
            if len(prim.back_triangles):
                # The same faces again for the other side. A mesh in CAD has no back side
                corners = np.delete(corners, np.asarray(prim.back_triangles, dtype=int), axis=0)
            if np.linalg.det(before) < 0:
                corners = corners[:, ::-1]
            style = self.style(prim.material_index)
            for start in range(0, len(corners), _MOST_FACES):
                used, faces = np.unique(corners[start : start + _MOST_FACES], return_inverse=True)
                spots, same = np.unique(
                    np.round(points[used], self.decimals), axis=0, return_inverse=True
                )
                faces = same.reshape(-1)[faces.reshape(-1, 3)]
                a, b, c = faces.T
                mesh = MeshBuilder()
                mesh.vertices = spots.tolist()
                mesh.faces = faces[(a != b) & (b != c) & (c != a)].tolist()
                if mesh.faces:
                    mesh.render_polyface(layout, dxfattribs=style)

    def style(self, index: int) -> dict[str, Any]:
        material = self.materials[index] if 0 <= index < len(self.materials) else {}
        rgba = material.get("pbrMetallicRoughness", {}).get("baseColorFactor", (0.8, 0.8, 0.8, 1))
        r, g, b = (max(0, min(255, round(v * 255))) for v in rgba[:3])
        style = {"layer": "0", "true_color": colors.rgb2int((r, g, b))}
        if len(rgba) > 3 and rgba[3] < 1:
            style["transparency"] = colors.float2transparency(1 - rgba[3])
        return style

    def block(self, node: Any, before: np.ndarray) -> str | None:
        """The name of the block for a node, or None when there is no face in it.

        *before* is a distortion that goes into the faces, see :func:`_split`.
        """
        key = (self.number(node), tuple(np.round(before, 9).ravel().tolist()))
        if key not in self.blocks:
            wanted = _clean(node.definition_name or node.name or "Group")
            name = self.free(wanted, self.names)
            self.names.add(name.lower())
            layout = self.doc.blocks.new(name)
            self.fill(layout, node, before)
            if not len(layout):
                self.doc.blocks.delete_block(name, safe=False)
                self.names.discard(name.lower())
            self.blocks[key] = name if name.lower() in self.names else None
        return self.blocks[key]

    def fill(self, layout: Any, node: Any, before: np.ndarray) -> None:
        self.faces(layout, node.mesh_resource_id, before)
        for child in node.children:
            turn, shift = self.placement(child)
            place, rest = _split(before @ turn, bool(child.children))
            name = self.block(child, rest)
            if name is None:
                continue
            style = {"layer": self.layer(child.layer), "name": name, "insert": (0, 0, 0)}
            insert = Insert.new(dxfattribs=style, doc=self.doc)
            insert.transform(_matrix(place, before @ shift))
            layout.add_entity(insert)


def _split(turn: np.ndarray, has_parts: bool) -> tuple[np.ndarray, np.ndarray]:
    """*turn* as what an INSERT does, and what has to go into the faces of the block before that.

    An INSERT can turn, mirror and scale, but not skew. It can stretch one way more than another,
    but turned blocks inside it would then be skewed, and not every program reads that.
    """
    sizes = np.linalg.norm(turn, axis=0)
    axes = turn / sizes
    if np.abs(axes.T @ axes - np.eye(3)).max() > 1e-6:
        return np.eye(3), turn
    if has_parts and np.ptp(sizes) > 1e-6 * sizes.max():
        return axes, np.diag(sizes)
    return turn, np.eye(3)


def _matrix(turn: np.ndarray, shift: np.ndarray) -> Matrix44:
    rows = np.zeros((4, 4))
    rows[:3, :3], rows[3, :3], rows[3, 3] = turn.T, shift, 1.0
    return Matrix44(rows.ravel().tolist())


def export(scene: Any, dest: pathlib.Path, units: str, scale: float) -> int:
    """Write an instanced scene (metres, Y up) as a DXF with Z up. Returns the number of blocks."""
    writer = _Writer(scene, scale, units)
    writer.fill(writer.doc.modelspace(), scene.scene_hierarchy, np.eye(3))
    writer.doc.saveas(dest)
    return len(writer.names)
