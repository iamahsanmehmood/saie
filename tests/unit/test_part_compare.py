"""file_compare part by part: changes that counts, areas and outer sizes do not show."""

from __future__ import annotations

import copy
import pathlib
import random
from collections.abc import Callable
from typing import Any

import openskp
import pytest
from openskp import model as openskp_model

from su_mcp_bridge.cli import sb
from su_mcp_bridge.core.file_mode import file_build, file_compare
from su_mcp_bridge.core.part_compare import content_changes, leftovers

Plan = dict[str, Any]


def _box(name: str, size: list[float], material: str) -> Plan:
    return {"name": name, "shapes": [{"type": "box", "size": size, "material": material}]}


def _at(definition: str, name: str, x: float = 0, y: float = 0, **more: Any) -> Plan:
    return {"definition": definition, "name": name, "translation": [x, y, 0], **more}


PLAN: Plan = {
    "units": "mm",
    "tags": [{"name": "Frame"}, {"name": "Loose"}],
    "materials": [{"name": "Oak", "color": "#B98A5A"}, {"name": "Red", "color": "#CC2222"}],
    "definitions": [
        _box("Post", [100, 100, 2000], "Oak"),
        _box("Pole", [100, 100, 2000], "Oak"),
        {
            "name": "Bay",
            "instances": [_at("Post", "L"), _at("Post", "M", 1000), _at("Post", "R", 2900)],
        },
    ],
    "instances": [
        _at("Post", "P1", 0, tag="Frame"),
        _at("Post", "P2", 1500, tag="Frame"),
        _at("Post", "P3", 2900, tag="Frame"),
        _at("Pole", "Q", 0, 3000),
        _at("Bay", "Bay 1", 0, 5000),
        _at("Bay", "Bay 2", 0, 7000),
    ],
    "scenes": [{"name": "Front", "eye": [1500, -8000, 1500], "target": [1500, 0, 1500]}],
}


def _part(plan: Plan, name: str) -> Plan:
    return next(i for i in plan["instances"] if i["name"] == name)


@pytest.fixture
def compare(tmp_path: pathlib.Path) -> Callable[..., dict[str, Any]]:
    """Compares the plan with a changed copy of it."""

    def run(change: Callable[[Plan], Any], **options: Any) -> dict[str, Any]:
        plan = copy.deepcopy(PLAN)
        change(plan)
        for name, one in (("a.skp", PLAN), ("b.skp", plan)):
            built = file_build(copy.deepcopy(one), str(tmp_path / name), overwrite=True)
            assert "error" not in built, built
        result = file_compare(str(tmp_path / "a.skp"), str(tmp_path / "b.skp"), **options)
        assert "error" not in result, result
        return result

    return run


# name of the part, what is done to it, the field, before, after
CHANGES = [
    ("P2", {"name": "Corner post"}, "name", "P2", "Corner post"),
    ("P2", {"translation": [1700, 0, 0]}, "position_mm", [1500, 0, 0], [1700, 0, 0]),
    ("P2", {"tag": "Loose"}, "tag", "Frame", "Loose"),
    ("P2", {"material": "Red"}, "material", None, "Red"),
    ("P2", {"hidden": True}, "hidden", False, True),
    ("P2", {"definition": "Pole"}, "definition", "Post", "Pole"),
    ("P2", {"attributes": {"bim": {"mark": "X1"}}}, "attributes", {}, {"bim": {"mark": "X1"}}),
]


@pytest.mark.parametrize(("part", "values", "field", "before", "after"), CHANGES)
def test_one_changed_part_is_named(
    compare: Callable[..., dict[str, Any]],
    part: str,
    values: Plan,
    field: str,
    before: Any,
    after: Any,
):
    result = compare(lambda plan: _part(plan, part).update(values))
    assert result["identical"] is False
    parts = result["parts"]
    assert (parts["added_count"], parts["removed_count"], parts["changed_count"]) == (0, 0, 1)
    assert parts["unchanged_count"] == 8
    [found] = parts["changed"]
    assert (found["name"], found["inside"]) == ("P2", None)
    assert found["changed_fields"] == [field]
    assert (found["before"], found["after"]) == ({field: before}, {field: after})


def test_a_part_turned_where_it_stands(compare: Callable[..., dict[str, Any]]):
    turn = {"rotation": {"axis": [0, 0, 1], "angle_deg": 90}}
    [found] = compare(lambda plan: _part(plan, "P2").update(turn))["parts"]["changed"]
    assert found["changed_fields"] == ["axes"]
    assert found["after"]["axes"] == [[0, -1, 0], [1, 0, 0], [0, 0, 1]]


def test_two_parts_that_change_names(compare: Callable[..., dict[str, Any]]):
    def swap(plan: Plan) -> None:
        a, b = _part(plan, "P1"), _part(plan, "P2")
        a["name"], b["name"] = "P2", "P1"

    changed = compare(swap)["parts"]["changed"]
    assert [(c["before"], c["after"]) for c in changed] == [
        ({"name": "P1"}, {"name": "P2"}),
        ({"name": "P2"}, {"name": "P1"}),
    ]


def test_a_part_inside_a_component_is_one_entry(compare: Callable[..., dict[str, Any]]):
    result = compare(
        lambda plan: plan["definitions"][2]["instances"][1].update(translation=[1200, 0, 0])
    )
    [found] = result["parts"]["changed"]
    assert (found["name"], found["inside"], found["placed_times"]) == ("M", "Bay", 2)


def test_added_and_removed_parts(compare: Callable[..., dict[str, Any]]):
    def change(plan: Plan) -> None:
        plan["instances"].remove(_part(plan, "P2"))
        plan["instances"].append(_at("Pole", "New", 9000))

    parts = compare(change)["parts"]
    assert [p["name"] for p in parts["removed"]] == ["P2"]
    assert [(p["name"], p["position_mm"]) for p in parts["added"]] == [("New", [9000, 0, 0])]
    assert parts["changed"] == []


@pytest.mark.parametrize("move", [0.005, 0.015])
def test_the_tolerance_counts_for_places(compare: Callable[..., dict[str, Any]], move: float):
    result = compare(lambda plan: _part(plan, "P2").update(translation=[1500 + move, 0, 0]))
    assert result["parts"]["changed_count"] == (move > 0.01)


def test_empty_sketchup_fields_are_no_change(compare: Callable[..., dict[str, Any]]):
    """SketchUp adds these to every component when it saves a file."""
    empty = {"SU_InstanceSet": {"Owner": "", "Status": ""}}
    assert compare(lambda plan: _part(plan, "P2").update(attributes=empty))["identical"] is True
    filled = {"SU_InstanceSet": {"Owner": "", "Status": "Ordered"}}
    result = compare(lambda plan: _part(plan, "P2").update(attributes=filled))
    assert result["parts"]["changed"][0]["after"] == {"attributes": filled}


def test_long_lists_are_cut_and_say_so(compare: Callable[..., dict[str, Any]]):
    def all_loose(plan: Plan) -> None:
        for name in ("P1", "P2", "P3"):
            _part(plan, name)["tag"] = "Loose"

    parts = compare(all_loose, max_results=2)["parts"]
    assert (parts["changed_count"], len(parts["changed"])) == (3, 2)
    assert "first 2" in parts["note"]


def test_scenes(compare: Callable[..., dict[str, Any]]):
    def change(plan: Plan) -> None:
        plan["scenes"][0]["eye"] = [4000, -8000, 1500]
        plan["scenes"].append({"name": "Back", "eye": [0, 9000, 0], "target": [0, 0, 0]})

    result = compare(change)
    assert result["identical"] is False
    assert result["scenes"]["added"] == ["Back"]
    assert result["scenes"]["changed"] == [{"name": "Front", "changed_fields": ["camera"]}]


def test_the_reply_says_what_was_not_compared(compare: Callable[..., dict[str, Any]]):
    result = compare(lambda plan: None)
    assert result["identical"] is True
    assert any("styles" in what for what in result["not_compared"])


def test_the_command_line_names_the_parts(
    compare: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    result = compare(lambda plan: _part(plan, "P2").update(name="Corner post"))
    monkeypatch.setattr("sys.argv", ["saie", "file", "compare", result["path_a"], result["path_b"]])
    sb.main()
    text = capsys.readouterr().out
    assert "+0 / -0 / ~1 (8 unchanged)" in text
    assert "~ P2 at [1500.0, 0.0, 0.0]  name: P2 -> Corner post" in text
    assert "Not compared:" in text


@pytest.fixture
def post(tmp_path: pathlib.Path) -> tuple[openskp_model.Definition, openskp_model.SkpModel]:
    file_build(copy.deepcopy(PLAN), str(tmp_path / "one.skp"))
    model = openskp.SkpFile.open(str(tmp_path / "one.skp")).parse()
    return next(d for d in model.definitions.values() if d.name == "Post"), model


def test_the_content_of_a_component(post: tuple[openskp_model.Definition, openskp_model.SkpModel]):
    before, model = post

    def changes(change: Callable[[openskp_model.Definition], Any]) -> dict[str, dict[str, int]]:
        after = copy.deepcopy(before)
        change(after)
        return content_changes(before, model, after, model, 0.01)

    def shuffle(defn: openskp_model.Definition) -> None:
        for name in ("faces", "edges"):
            pieces = list(getattr(defn, name).items())
            random.Random(1).shuffle(pieces)
            setattr(defn, name, dict(pieces))

    def push(defn: openskp_model.Definition) -> None:
        next(iter(defn.vertices.values())).x += 1

    text = openskp_model.TextEntity(text="Oak", point=(0, 0, 0))
    first = {"only_before": 0, "only_after": 1}
    assert changes(lambda d: None) == {}
    assert changes(shuffle) == {}
    assert set(changes(push)) == {"faces", "edges"}
    assert changes(lambda d: d.texts.append(text)) == {"texts": first}
    assert changes(lambda d: setattr(d, "description", "new")) == {"description": {}}
    one = {"only_before": 1, "only_after": 1}
    assert changes(lambda d: setattr(next(iter(d.edges.values())), "soft", True)) == {"edges": one}
    assert changes(lambda d: setattr(next(iter(d.faces.values())), "hidden", True)) == {
        "faces": one
    }


def test_partners_are_found_across_a_rounding_border():
    a = [("x", (9.9999, 0.0, 5.0)), ("x", (20.0, 0.0, 0.0)), ("y", (0.0, 0.0, 0.0))]
    b = [("y", (0.0, 0.0, 0.0)), ("x", (10.0001, 0.0, 5.0)), ("x", (21.0, 0.0, 0.0))]
    assert leftovers(a, b, 0.01) == ([1], [2])


def test_a_thousand_equal_parts_of_which_one_is_gone(tmp_path: pathlib.Path):
    plan = {
        "units": "mm",
        "definitions": [{"name": "Stud", "shapes": [{"type": "box", "size": [40, 90, 2400]}]}],
        "instances": [{"definition": "Stud", "translation": [i * 400, 0, 0]} for i in range(1000)],
    }
    file_build(copy.deepcopy(plan), str(tmp_path / "a.skp"))
    random.Random(2).shuffle(plan["instances"])
    gone = plan["instances"].pop(17)["translation"]
    file_build(plan, str(tmp_path / "b.skp"))
    parts = file_compare(str(tmp_path / "a.skp"), str(tmp_path / "b.skp"))["parts"]
    assert [p["position_mm"] for p in parts["removed"]] == [gone]
    assert (parts["added_count"], parts["changed_count"], parts["unchanged_count"]) == (0, 0, 999)
