"""file_build tells when a closed solid is inside out."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from su_mcp_bridge.core.file_mode import file_build

Loop = list[list[float]]


def _box(x0: float, y0: float, x1: float, y1: float, z1: float) -> list[dict[str, Any]]:
    a, b, c, d = [x0, y0], [x1, y0], [x1, y1], [x0, y1]
    faces: list[Loop] = [[[*p, z1] for p in (a, b, c, d)], [[*p, 0] for p in (d, c, b, a)]]
    for p, q in ((a, b), (b, c), (c, d), (d, a)):
        faces.append([[*p, 0], [*q, 0], [*q, z1], [*p, z1]])
    return [{"points": f} for f in faces]


def _tube() -> list[dict[str, Any]]:
    """A box with a square hole right through it."""
    outer, inner = _box(0, 0, 900, 900, 500), _box(300, 300, 600, 600, 500)
    for face, hole in zip(outer[:2], inner[:2], strict=True):
        face["holes"] = [hole["points"][::-1]]
    return outer + [{"points": f["points"][::-1]} for f in inner[2:]]


def _turned(faces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for f in faces:
        new: dict[str, Any] = {"points": f["points"][::-1]}
        if "holes" in f:
            new["holes"] = [h[::-1] for h in f["holes"]]
        out.append(new)
    return out


def _built(tmp_path: Path, faces: list[dict[str, Any]]) -> dict[str, Any]:
    far = [[p[0] + 90000, p[1] - 70000, p[2] - 5000] for f in faces for p in f["points"]]
    assert far  # the place in the model must not matter
    moved = [
        {
            k: [[x + 90000, y - 70000, z - 5000] for x, y, z in v]
            if k == "points"
            else [[[x + 90000, y - 70000, z - 5000] for x, y, z in h] for h in v]
            for k, v in f.items()
        }
        for f in faces
    ]
    plan = {
        "units": "mm",
        "definitions": [{"name": "A", "faces": faces}, {"name": "B", "faces": moved}],
        "instances": [{"definition": "A"}, {"definition": "B"}],
    }
    result = file_build(plan, str(tmp_path / "a.skp"))
    assert "error" not in result, result
    return result


@pytest.mark.parametrize("faces", [_box(0, 0, 100, 200, 300), _tube()], ids=["box", "tube"])
def test_inside_out(tmp_path: Path, faces: list[dict[str, Any]]):
    good = _built(tmp_path / "good", faces)["geometry_check"]
    assert (good["solid_definitions"], good["inside_out_count"]) == (2, 0)
    result = _built(tmp_path / "bad", _turned(faces))
    check = result["geometry_check"]
    assert (check["solid_definitions"], check["non_solid_count"]) == (2, 0)
    assert check["inside_out_definitions"] == ["A", "B"]
    assert sum("inside out" in w for w in result["warnings"]) == 2


def test_an_open_shape_is_only_called_open(tmp_path: Path):
    check = _built(tmp_path, _turned(_box(0, 0, 100, 200, 300))[:-1])["geometry_check"]
    assert (check["non_solid_count"], check["inside_out_count"]) == (2, 0)
