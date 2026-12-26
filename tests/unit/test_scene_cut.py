"""Scenes with a section cut: written by ``file_build``, shown by ``file_view``."""

from __future__ import annotations

import inspect
import json
import pathlib

import openskp
import pytest

from su_mcp_bridge.core.file_mode import file_build
from su_mcp_bridge.core.file_view import file_view

SUPPORTED = "section_plane" in inspect.signature(openskp.VffBuilder.add_scene).parameters
needs_openskp = pytest.mark.skipif(not SUPPORTED, reason="needs an openskp newer than 1.11.0")
CAMERA = {"eye": [9000, -9000, 8000], "target": [2000, 1500, 1000]}


def _plan(*scenes: dict, **extra) -> dict:
    return {
        "units": "mm",
        "definitions": [
            {"name": "Block", "shapes": [{"type": "box", "size": [4000, 3000, 2800]}]},
        ],
        "instances": [{"definition": "Block"}],
        "scenes": [{**CAMERA, **scene} for scene in scenes],
        **extra,
    }


def _build(tmp_path: pathlib.Path, *scenes: dict) -> tuple[str, openskp.SkpModel]:
    out = tmp_path / "cuts.skp"
    result = file_build(plan=_plan(*scenes), out_path=str(out))
    assert result.get("status") == "built", result
    return str(out), openskp.SkpFile.open(out).parse()


@needs_openskp
def test_every_scene_has_its_own_cut(tmp_path):
    _path, model = _build(
        tmp_path,
        {"name": "Whole"},
        {"name": "Plan", "cut": 1200},
        {"name": "Plan close", "cut": 1200},
        {"name": "Across", "cut": {"axis": "y", "value": 1000, "keep": "above"}},
    )
    planes = {plane.id: plane for plane in model.root.section_planes}
    assert len(planes) == 2  # the two plans share one
    assert all(plane.hidden for plane in planes.values())
    cut = {page.name: planes.get(page.active_section_plane_id) for page in model.pages}
    assert cut["Whole"] is None
    assert cut["Plan"] is cut["Plan close"]
    # The normal points to what stays: down for a plan
    assert cut["Plan"].plane == pytest.approx([0, 0, -1, 1200 / 25.4])
    assert cut["Across"].plane == pytest.approx([0, 1, 0, -1000 / 25.4])
    assert all(page.use_section_planes for page in model.pages)


@needs_openskp
@pytest.mark.parametrize(
    "cut, normal, offset",
    [
        (1200, [0, 0, 1], 1200),
        ({"axis": "x", "value": 500}, [1, 0, 0], 500),
        ({"axis": "x", "value": 500, "keep": "above"}, [-1, 0, 0], -500),
        ({"normal": [3, 4, 0], "point": [1000, 1000, 0]}, [0.6, 0.8, 0], 1400),
        ({"normal": [0, 0, 2], "offset": 900}, [0, 0, 1], 900),
        ({"normal": [0, 0, 1], "offset": 0}, [0, 0, 1], 0),
    ],
)
def test_the_picture_of_a_scene_shows_its_cut(tmp_path, cut, normal, offset):
    path, _model = _build(tmp_path, {"name": "Whole"}, {"name": "Cut", "cut": cut})
    shown = file_view(path, scene="Cut", out_path=str(tmp_path / "cut.png"))["cut"]
    assert shown["normal"] == pytest.approx(normal, abs=1e-6)
    assert shown["offset_mm"] == pytest.approx(offset, abs=0.01)
    assert shown["description"] == "Cut 'Cut'"
    assert file_view(path, scene="Whole", out_path=str(tmp_path / "w.png"))["cut"] is None
    # An own cut wins over that of the scene
    own = file_view(path, scene="Cut", cut_z_mm=2000, out_path=str(tmp_path / "own.png"))
    assert own["cut"]["offset_mm"] == 2000


@needs_openskp
@pytest.mark.parametrize(
    "cut, message",
    [
        ("low", "scenes[0].cut.value"),
        ({"axis": "q", "value": 1}, "scenes[0].cut.axis must be 'x', 'y', or 'z'"),
        ({"axis": "z"}, "scenes[0].cut with 'axis' requires 'value'"),
        ({"axis": "z", "value": 1, "keep": "left"}, "scenes[0].cut.keep"),
        ({"normal": [0, 0, 0], "offset": 1}, "scenes[0].cut.normal must be a non-zero"),
        ({"normal": [0, 0, 1]}, "scenes[0].cut requires either 'offset' or 'point'"),
        ({"axis": "z", "value_mm": 1}, "unknown key(s): 'value_mm'"),
    ],
)
def test_a_wrong_cut_is_explained(cut, message):
    result = file_build(plan=_plan({"name": "Cut", "cut": cut}), dry_run=True)
    assert any(message in error for error in result["validation_errors"]), result


def test_files_and_libraries_that_cannot_hold_a_cut(monkeypatch):
    plan = _plan({"name": "Cut", "cut": 1200}, format="classic")
    assert "2021 or later" in file_build(plan=plan, dry_run=True)["error"]
    assert "error" not in file_build(plan=_plan({"name": "Whole"}, format="classic"), dry_run=True)

    def old_add_scene(self, name, eye, target):
        """As in openskp 1.11.0."""

    monkeypatch.setattr(openskp.VffBuilder, "add_scene", old_add_scene)
    error = file_build(plan=_plan({"name": "Cut", "cut": 1200}), dry_run=True)["error"]
    assert "needs a newer openskp" in error and "hidden_tags" in error


def test_the_schema_knows_the_cut():
    root = pathlib.Path(__file__).resolve().parents[2]
    schema = json.loads((root / "docs/file_build_plan.schema.json").read_text("utf-8"))
    forms = schema["$defs"]["scene"]["properties"]["cut"]["oneOf"]
    keys = {key for form in forms for key in form.get("properties", {})}
    assert keys == {"axis", "value", "keep", "normal", "point", "offset"}
