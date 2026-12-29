"""The axes and units of the exported files, measured in the files themselves."""

from __future__ import annotations

import json
import pathlib
import re
import struct
import xml.etree.ElementTree as ET

import ezdxf
import numpy as np
import pytest
from ezdxf.disassemble import recursive_decompose

from su_mcp_bridge.core.file_mode import file_build, file_export

# Width, depth and height in mm, all different, and away from the origin
LOW, HIGH = (100.0, 200.0, 300.0), (8400.0, 5450.0, 1412.0)
MM = {"mm": 1.0, "m": 0.001, "in": 1 / 25.4}


@pytest.fixture(scope="module")
def model(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Two boxes and a wedge in three colours, so that the parts differ in their vertices."""
    plan = {
        "units": "mm",
        "materials": [
            {"name": "Red", "color": [200, 0, 0]},
            {"name": "Blue", "color": [0, 0, 200]},
        ],
        "definitions": [
            {
                "name": "house",
                "shapes": [
                    {"type": "box", "min": LOW, "max": (HIGH[0], HIGH[1], 600), "material": "Red"},
                    {
                        "type": "extrude",
                        "points": [[100, 200, 600], [8400, 200, 600], [100, 200, 1412]],
                        "vector": [0, 900, 0],
                        "material": "Blue",
                    },
                    {"type": "box", "min": [900, 2000, 600], "max": [1500, 2600, 900]},
                ],
            }
        ],
        "instances": [{"definition": "house"}],
    }
    out = tmp_path_factory.mktemp("upright") / "house.skp"
    result = file_build(plan, str(out))
    assert "error" not in result, result
    return str(out)


def _export(model: str, folder: pathlib.Path, fmt: str, **options) -> tuple[dict, pathlib.Path]:
    out = folder / f"out.{fmt}"
    result = file_export(model, format=fmt, out_path=str(out), **options)
    assert "error" not in result, result
    return result, out


def _triangles(path: pathlib.Path, binary: bool) -> np.ndarray:
    """(n, 3, 3) corners of an STL, a PLY or a DXF."""
    if path.suffix == ".dxf":
        return np.array(
            [
                [tuple(v.dxf.location) for v in face[:3]]
                for mesh in recursive_decompose(ezdxf.readfile(path).modelspace())
                for face in mesh.faces()
            ]
        )
    if path.suffix == ".stl":
        if not binary:
            corners = re.findall(r"vertex (\S+) (\S+) (\S+)", path.read_text())
            return np.array(corners, dtype=float).reshape(-1, 3, 3)
        data = np.frombuffer(path.read_bytes()[84:], dtype=[("v", "<f4", 12), ("a", "<u2")])
        return data["v"][:, 3:].reshape(-1, 3, 3).astype(float)
    raw = path.read_bytes() if binary else path.read_text().encode()
    head, body = raw.split(b"end_header\n", 1)
    vertices, faces = (int(n) for n in re.findall(rb"element \w+ (\d+)", head))
    if binary:
        points = np.frombuffer(body, dtype=[("p", "<f4", 8), ("c", "u1", 4)], count=vertices)["p"]
        rows = np.frombuffer(body[36 * vertices :], dtype=[("n", "u1"), ("i", "<i4", 3)])["i"]
    else:
        lines = body.decode().splitlines()
        points = np.array([ln.split()[:3] for ln in lines[:vertices]], dtype=float)
        rows = np.array([ln.split()[1:] for ln in lines[vertices:]], dtype=int)
    assert len(rows) == faces
    return points[rows][:, :, :3].astype(float)


def _sorted(triangles: np.ndarray) -> np.ndarray:
    """The triangles in a fixed order, each from its lowest corner on, its side kept."""
    turned = []
    for corners in np.round(triangles, 3).tolist():
        first = corners.index(min(corners))
        turned.append(corners[first:] + corners[:first])
    return np.array(sorted(turned))


def _volume(triangles: np.ndarray) -> float:
    a, b, c = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)


@pytest.mark.parametrize("units", ["mm", "m", "in"])
@pytest.mark.parametrize(
    ("fmt", "options"),
    [
        ("stl", {"binary_stl": True}),
        ("stl", {"binary_stl": False}),
        ("ply", {"binary_ply": True}),
        ("ply", {"binary_ply": False}),
        ("dxf", {}),
    ],
)
def test_z_is_up(model: str, tmp_path: pathlib.Path, fmt: str, options: dict, units: str):
    result, path = _export(model, tmp_path, fmt, units=units, **options)
    assert (result["units"], result["up_axis"]) == (units, "Z")
    triangles = _triangles(path, any(options.values()))
    points, scale = triangles.reshape(-1, 3), MM[units]
    assert points.min(0) == pytest.approx(np.array(LOW) * scale, rel=1e-5)
    assert points.max(0) == pytest.approx(np.array(HIGH) * scale, rel=1e-5)
    if fmt != "ply":
        # Turned, not mirrored: the volume inside the outward faces is right
        solids = 8300 * 5250 * 300 + 8300 * 812 / 2 * 900 + 600 * 600 * 300
        assert _volume(triangles) == pytest.approx(solids * scale**3, rel=1e-4)
        return
    # A PLY also holds the back sides of painted faces. The same faces as in the OBJ, turned
    lines = _export(model, tmp_path, "obj")[1].read_text().splitlines()
    points = np.array([ln.split()[1:4] for ln in lines if ln.startswith("v ")], dtype=float)
    points = points[:, [0, 2, 1]] * (1000, -1000, 1000)
    faces = [
        [int(c.split("/")[0]) - 1 for c in ln.split()[1:]] for ln in lines if ln.startswith("f ")
    ]
    assert _sorted(triangles / scale) == pytest.approx(_sorted(points[np.array(faces)]), abs=0.01)


@pytest.mark.parametrize(
    ("units", "header"), [("", (4, 1)), ("mm", (4, 1)), ("m", (6, 1)), ("in", (1, 0))]
)
def test_a_dxf_names_its_units(model: str, tmp_path: pathlib.Path, units: str, header: tuple):
    result, path = _export(model, tmp_path, "dxf", units=units)
    assert result["units"] == (units or "mm")
    doc = ezdxf.readfile(path)
    assert (doc.header["$INSUNITS"], doc.header["$MEASUREMENT"]) == header
    assert doc.audit().errors == []


def test_glb_and_obj_keep_y_up(model: str, tmp_path: pathlib.Path):
    result, path = _export(model, tmp_path, "obj")
    assert (result["units"], result["up_axis"]) == ("m", "Y")
    points = np.array(re.findall(r"^v (\S+) (\S+) (\S+)", path.read_text(), re.M), dtype=float)
    assert np.ptp(points, axis=0) == pytest.approx([8.3, 1.112, 5.25], abs=1e-4)
    result, path = _export(model, tmp_path, "glb")
    assert (result["units"], result["up_axis"]) == ("m", "Y")
    raw = path.read_bytes()
    gltf = json.loads(raw[20 : 20 + struct.unpack_from("<I", raw, 12)[0]])
    parts = [p["attributes"]["POSITION"] for m in gltf["meshes"] for p in m["primitives"]]
    boxes = [gltf["accessors"][i] for i in parts]
    low = np.min([a["min"] for a in boxes], axis=0)
    high = np.max([a["max"] for a in boxes], axis=0)
    assert high - low == pytest.approx([8.3, 1.112, 5.25], abs=1e-4)


def test_ifc_and_dae_already_had_z_up(model: str, tmp_path: pathlib.Path):
    result, path = _export(model, tmp_path, "ifc")
    assert (result["units"], result["up_axis"]) == ("mm", "Z")
    lists = re.findall(r"IFCCARTESIANPOINTLIST3D\(\((.*?)\)\)", path.read_text())
    points = np.array(re.findall(r"\(?([-\d.E+]+),([-\d.E+]+),([-\d.E+]+)\)?", ",".join(lists)))
    assert np.ptp(points.astype(float), axis=0) == pytest.approx([8300, 5250, 1112], abs=0.1)
    result, path = _export(model, tmp_path, "dae")
    assert (result["units"], result["up_axis"]) == ("m", "Z")
    root = ET.parse(path).getroot()
    space = "{http://www.collada.org/2005/11/COLLADASchema}"
    assert root.findtext(f".//{space}up_axis") == "Z_UP"
    arrays = [
        np.array(source.findtext(f"{space}float_array").split(), dtype=float).reshape(-1, 3)
        for source in root.iter(f"{space}source")
        if "pos" in source.get("id", "").lower()
    ]
    assert np.ptp(np.concatenate(arrays), axis=0) == pytest.approx([8.3, 5.25, 1.112], abs=1e-4)


@pytest.mark.parametrize(("fmt", "units"), [("obj", "mm"), ("glb", "in"), ("ifc", "m")])
def test_units_that_a_format_cannot_have(model: str, tmp_path: pathlib.Path, fmt: str, units: str):
    out = tmp_path / "sub" / f"out.{fmt}"
    result = file_export(model, format=fmt, units=units, out_path=str(out))
    assert f"Invalid units '{units}'" in result["error"]
    assert not out.parent.exists()
