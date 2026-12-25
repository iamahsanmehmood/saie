"""What lies above and below a point (core/surfaces.py)."""

from __future__ import annotations

import itertools
from types import SimpleNamespace

import numpy as np

from su_mcp_bridge.core.surfaces import Surfaces


def _slab(low: float, high: float, tag: str = "") -> SimpleNamespace:
    def level(z: float, up: bool) -> list:
        a, b, c, d = ([0, 0, z], [9, 0, z], [9, 9, z], [0, 9, z])
        return [[a, b, c], [a, c, d]] if up else [[a, c, b], [a, d, c]]

    tris = np.array(level(high, True) + level(low, False), dtype=float)
    return SimpleNamespace(tag=tag, bodies=[SimpleNamespace(tris=tris, closed=True)])


def test_solids_that_lie_on_each_other_come_in_a_fixed_order():
    # Wall below, slab on it, wall on the slab: any order in the file gives the same answer
    solids = [_slab(0, 2700.001), _slab(2700, 2900), _slab(2900, 5000)]
    for order in itertools.permutations(solids):
        (found,) = Surfaces(list(order), set()).at(np.array([[4, 5]]))
        assert found[0].round().tolist() == [0, 2700, 2700, 2900, 2900, 5000]
        assert found[1].tolist() == [-1, 1, -1, 1, -1, 1]


def test_skipped_tags_and_points_beside():
    surfaces = Surfaces([_slab(0, 10, "Doors"), _slab(20, 30)], {"doors"})
    inside, outside = surfaces.at(np.array([[4, 5], [40, 5]]))
    assert inside[0].tolist() == [20, 30]
    assert len(outside[0]) == 0
    assert len(Surfaces([], set()).at(np.array([[0, 0]]))[0][0]) == 0
