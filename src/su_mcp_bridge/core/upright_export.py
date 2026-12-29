"""STL and PLY that stand upright in CAD programs and 3D printing.

OpenSKP bakes a scene in glTF's frame: metres, Y up. Its GLB and OBJ writers keep that frame, and
its IFC and DAE writers turn it, but its STL and PLY writers (1.11.0) write it as it is, so a
building lies on its side in a program that expects Z up. Here the scene is turned once, before
these two writers get it. (Its DXF writer does the same; see dxf_blocks.py for ours.)
"""

from __future__ import annotations

import dataclasses
import pathlib
from array import array
from typing import Any

import numpy as np
from openskp.export import ply as openskp_ply
from openskp.export import stl as openskp_stl

# How many of each unit make a metre
UNITS = {"mm": 1000.0, "m": 1.0, "in": 1 / 0.0254}


def _turned(values: Any, scale: float = 1.0, origin: Any = (0.0, 0.0, 0.0)) -> array:
    """(x, y, z) with Y up as (x, -z, y) with Z up. A turn, so no face changes its side."""
    points = np.asarray(values, dtype=np.float64).reshape(-1, 3) + origin
    return array("d", (points[:, [0, 2, 1]] * (scale, -scale, scale)).tobytes())


def upright(scene: Any, scale: float = 1.0) -> Any:
    """A copy of a baked scene with Z up, its coordinates multiplied by *scale*."""
    return dataclasses.replace(
        scene,
        glb_primitives=[
            dataclasses.replace(
                prim,
                positions=_turned(prim.positions, scale, prim.origin),
                normals=_turned(prim.normals),
                origin=(0.0, 0.0, 0.0),
            )
            for prim in scene.glb_primitives
        ],
    )


def _ply(scene: Any) -> bytes:
    """A binary PLY. OpenSKP 1.11.0 counts the vertices of the parts wrongly there (openskp#981),
    so that faces point at vertices of other parts. The faces are at the end; write them again."""
    data = openskp_ply.to_ply_binary(scene)
    faces, start = [], 0
    for prim in scene.surface_primitives:
        faces.append(np.asarray(prim.indices, dtype=np.int64).reshape(-1, 3) + start)
        start += len(prim.positions) // 3
    corners = np.concatenate(faces) if faces else np.empty((0, 3), dtype=np.int64)
    rows = np.empty(len(corners), dtype=[("count", "u1"), ("corners", "<i4", 3)])
    rows["count"], rows["corners"] = 3, corners
    return data[: len(data) - rows.nbytes] + rows.tobytes()


def export(scene: Any, dest: pathlib.Path, fmt: str, units: str, *, binary: bool = True) -> None:
    """Write a baked scene as STL or PLY, Z up, in *units*."""
    scene = upright(scene, UNITS[units])
    if fmt == "stl":
        openskp_stl.export(scene, dest, binary=binary)
    elif binary:
        dest.write_bytes(_ply(scene))
    else:
        openskp_ply.export(scene, dest, binary=False)
