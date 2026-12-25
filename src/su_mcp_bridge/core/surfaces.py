"""core/surfaces.py — What lies above and below a point of a model, for the offline checks."""

from __future__ import annotations

from typing import Any

import numpy as np


class Surfaces:
    """All faces of a model that are not upright, to ask what lies above and below a point."""

    def __init__(self, objects: list[Any], skip: set[str]) -> None:
        import shapely

        self.objects = objects
        self.skipped: set[int] = set()
        tris, owner, side = [], [], []
        for i, item in enumerate(objects):
            if item.tag.strip().lower() in skip:
                self.skipped.add(i)
                continue
            for body in item.bodies:
                t = body.tris
                cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
                up = np.sign(cross[:, 2])
                if body.closed:
                    # The outside of a solid, also when it was made inside out or is mirrored
                    middle = t.reshape(-1, 3).mean(0)
                    volume = ((t[:, 0] - middle) * cross).sum()
                    up = up if volume >= 0 else -up
                else:
                    up = np.zeros(len(t))  # a loose face has two sides
                keep = np.abs(cross[:, 2]) > np.maximum(2.0, 0.02 * np.linalg.norm(cross, axis=1))
                tris.append(t[keep])
                owner.append(np.full(int(keep.sum()), i))
                side.append(up[keep])
        self.tris = np.concatenate(tris) if tris else np.empty((0, 3, 3))
        self.owner = np.concatenate(owner) if owner else np.empty(0, dtype=int)
        self.side = np.concatenate(side) if side else np.empty(0)
        lo, hi = self.tris.min(1), self.tris.max(1)
        self.tree = shapely.STRtree(shapely.box(lo[:, 0], lo[:, 1], hi[:, 0], hi[:, 1]))

    def at(self, points: np.ndarray) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """For each point ``[x, y]``: heights of the faces there, their side (1 is a top, -1 an
        underside, 0 both) and the number of the object, from low to high."""
        import shapely

        points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        none = (np.empty(0), np.empty(0), np.empty(0, dtype=int))
        if not len(self.tris):
            return [none] * len(points)
        which, tri = self.tree.query(shapely.points(points))
        a, b, c = (self.tris[tri, i] for i in range(3))
        x, y = points[which].T
        area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
        u = ((x - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (y - a[:, 1])) / area
        v = ((b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (x - a[:, 0]) * (b[:, 1] - a[:, 1])) / area
        hit = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
        z = a[:, 2] + u * (b[:, 2] - a[:, 2]) + v * (c[:, 2] - a[:, 2])
        which, tri, z = which[hit], tri[hit], z[hit]
        # At the same height the top of what is below comes first, then the underside of the next
        order = np.lexsort((-self.side[tri], z.round(2), which))
        which, tri, z = which[order], tri[order], z[order]
        ends = np.searchsorted(which, np.arange(len(points) + 1))
        return [
            (z[i:j], self.side[tri[i:j]], self.owner[tri[i:j]])
            for i, j in zip(ends[:-1], ends[1:], strict=True)
        ]
