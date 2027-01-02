"""file_edit: change parts of a file into a new file, with everything else as it was."""

from __future__ import annotations

import re
from types import SimpleNamespace

import openskp
import pytest

from su_mcp_bridge.core import file_edit as module
from su_mcp_bridge.core.file_edit import file_edit
from su_mcp_bridge.core.file_mode import file_build, file_compare

PLAN = {
    "units": "mm",
    "tags": [{"name": "Frame"}, {"name": "Loose"}],
    "materials": [{"name": "Oak", "color": "#B98A5A"}, {"name": "Red", "color": "#CC2222"}],
    "definitions": [
        {
            "name": "Post",
            "shapes": [{"type": "box", "size": [100, 100, 2000], "material": "Oak"}],
        },
        {
            "name": "Bay",
            "instances": [
                {"definition": "Post", "name": "L"},
                {"definition": "Post", "name": "R", "translation": [2900, 0, 0]},
            ],
        },
    ],
    "instances": [
        {"definition": "Post", "name": "P1", "tag": "Frame"},
        {"definition": "Post", "name": "P2", "translation": [1500, 0, 0], "tag": "Frame"},
        {"definition": "Post", "name": "P3", "translation": [2900, 0, 0], "material": "Red"},
        {
            "definition": "Bay",
            "name": "Bay 1",
            "translation": [0, 5000, 0],
            "rotation": {"axis": [0, 0, 1], "angle_deg": 90},
        },
        {"definition": "Bay", "name": "Bay 2", "translation": [9000, 5000, 0]},
        {"definition": "Post", "name": "Same", "translation": [5000, 0, 0]},
        {"definition": "Post", "name": "Same", "translation": [6000, 0, 0]},
    ],
    "scenes": [{"name": "Front", "eye": [1500, -8000, 1500], "target": [1500, 0, 1500]}],
}


@pytest.fixture
def house(tmp_path):
    path = tmp_path / "house.skp"
    built = file_build(PLAN, str(path))
    assert "error" not in built, built
    return path


def parts(path):
    """Name, place in mm, tag and material of every part of the file's top level."""
    model = openskp.SkpFile.open(str(path)).parse()
    return {
        (i.name, *(round(v * 25.4) for v in i.matrix[9:12])): (
            i.layer or "Layer0",
            model.materials_by_id[i.material_id].name if i.material_id else None,
        )
        for i in model.root.instances
    }


def edit(house, *edits, **more):
    out = house.with_name("new.skp")
    result = file_edit(str(house), str(out), list(edits), **more)
    return result, out


@pytest.mark.parametrize(
    ("change", "part"),
    [
        ({"move": [200, 0, 50]}, {("P2", 1700, 0, 50): ("Frame", None)}),
        ({"move_to": [10, 20, 30]}, {("P2", 10, 20, 30): ("Frame", None)}),
        ({"rename": "Corner"}, {("Corner", 1500, 0, 0): ("Frame", None)}),
        ({"rename": ""}, {("", 1500, 0, 0): ("Frame", None)}),
        ({"tag": "Loose"}, {("P2", 1500, 0, 0): ("Loose", None)}),
        ({"tag": "Untagged"}, {("P2", 1500, 0, 0): ("Layer0", None)}),
        ({"material": "Red"}, {("P2", 1500, 0, 0): ("Frame", "Red")}),
        ({"turn": {"angle_deg": 90}}, {("P2", 1600, 0, 0): ("Frame", None)}),
        (
            {"turn": {"angle_deg": 90, "about": [0, 0, 0]}},
            {("P2", 0, 1500, 0): ("Frame", None)},
        ),
        ({"delete": True}, {}),
        (
            {"rename": "A", "tag": "Loose", "material": "Oak", "move": [1, 2, 3]},
            {("A", 1501, 2, 3): ("Loose", "Oak")},
        ),
    ],
)
def test_one_change_and_nothing_else(house, change, part):
    before, old = parts(house), house.read_bytes()
    result, out = edit(house, {"part": "P2", **change})
    assert result.get("status") == "edited", result
    before.pop(("P2", 1500, 0, 0))
    assert parts(out) == before | part
    assert house.read_bytes() == old
    assert not list(house.parent.glob("*.draft.skp"))


def test_a_colour_and_a_tag_can_be_taken_away(house):
    result, out = edit(house, {"part": "P3", "material": None})
    assert result["status"] == "edited", result
    assert parts(out)["P3", 2900, 0, 0] == ("Layer0", None)


def test_several_edits_of_one_part_add_up(house):
    result, out = edit(
        house, {"part": "P2", "move": [100, 0, 0]}, {"part": "P2", "move": [100, 0, 0]}
    )
    assert result["parts_changed"] == 1
    assert ("P2", 1700, 0, 0) in parts(out)


def test_turned_forth_and_back(house):
    middle = house.with_name("turned.skp")
    turn = [{"part": "Bay 1", "turn": {"angle_deg": 33}}]
    assert file_edit(str(house), str(middle), turn)["status"] == "edited"
    turn[0]["turn"]["angle_deg"] = -33
    back = house.with_name("back.skp")
    assert file_edit(str(middle), str(back), turn)["status"] == "edited"
    assert not file_compare(str(house), str(middle))["identical"]
    assert file_compare(str(house), str(back))["identical"]


def test_a_part_inside_a_component_changes_in_every_copy(house):
    path = "Bay 1 / L"
    result, out = edit(house, {"part": path, "move": [0, 0, 500]})
    assert "placed 2 times" in result["error"]
    assert not out.exists()
    result, out = edit(house, {"part": "Bay 1/L", "move": [100, 0, 0], "in_all_copies": True})
    assert result["status"] == "edited", result
    # Bay 1 is turned by 90 degrees: along the axes of the model it is another way inside it
    model = openskp.SkpFile.open(str(out)).parse()
    bay = next(d for d in model.definitions.values() if d.name == "Bay")
    left = next(i for i in bay.instances if i.name == "L")
    assert [round(v * 25.4, 3) for v in left.matrix[9:12]] == [0, -100, 0]


def test_a_name_that_fits_several_parts(house):
    result, out = edit(house, {"part": "Same", "tag": "Loose"})
    assert "2 parts" in result["error"] and "[5000.0, 0.0, 0.0]" in result["error"]
    assert not out.exists()
    result, out = edit(house, {"part": "Same", "tag": "Loose", "near": [6100, 0, 0]})
    assert result["parts_changed"] == 1
    assert parts(out)["Same", 6000, 0, 0][0] == "Loose"
    assert parts(out)["Same", 5000, 0, 0][0] == "Layer0"
    result, out = edit(house, {"part": "Same", "tag": "Loose", "all": True}, overwrite=True)
    assert result["parts_changed"] == 2


def test_a_deleted_part_is_gone_for_good(house):
    result, out = edit(house, {"part": "Same", "delete": True, "all": True})
    assert result["parts_deleted"] == 2, result
    assert not [name for name, *_ in parts(out) if name == "Same"]
    scrub, tlv, template = module._internals()
    raw = out.read_bytes()
    members, _ = scrub._read_raw_vff_zip(raw, raw.find(b"PK\x03\x04"), decompress_all=True)
    data = next(m for m in members if m.name == "model.dat").uncompressed
    assert b"Same" not in data


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"part": "P9", "delete": True}, "no part"),
        ({"part": "p2", "delete": True}, "Similar: P2"),
        ({"part": "P2"}, "nothing to do"),
        ({"part": "P2", "delete": False}, "nothing to do"),
        ({"part": "P2", "colour": "Red"}, "unknown colour"),
        ({"part": "P2", "tag": "Roof"}, "no tag 'Roof'. It has: Frame"),
        ({"part": "P2", "material": "Gold"}, "no material 'Gold'"),
        ({"part": "P2", "move": [1, 2]}, "move"),
        ({"part": "P2", "move": [1, 2, float("nan")]}, "finite"),
        ({"part": "P2", "rename": None}, "text"),
        ({"part": "P2", "turn": {"angle_deg": 5, "axis": [0, 0, 0]}}, "zero"),
        ({"part": "P2", "turn": 90}, "angle_deg"),
        ({"part": "P2", "delete": True, "tag": "Frame"}, "combined"),
        ({"move": [1, 2, 3]}, "part is needed"),
        ("P2", "must be an object"),
    ],
)
def test_what_cannot_be_done_is_said_and_no_file_is_left(house, change, says):
    result, out = edit(house, change)
    assert says in result["error"]
    assert sorted(p.name for p in out.parent.iterdir()) == ["house.skp"]


def test_a_part_cannot_be_changed_and_deleted(house):
    for edits in (
        [{"part": "P2", "delete": True}, {"part": "P2", "tag": "Loose"}],
        [{"part": "P2", "tag": "Loose"}, {"part": "P2", "delete": True}],
    ):
        assert "earlier edit" in edit(house, *edits)[0]["error"]


def test_the_original_and_other_files_are_never_overwritten(house):
    change = [{"part": "P2", "delete": True}]
    old = house.read_bytes()
    assert "another file" in file_edit(str(house), str(house), change, overwrite=True)["error"]
    assert "out_path is needed" in file_edit(str(house), "", change)["error"]
    assert ".skp" in file_edit(str(house), str(house.with_suffix(".txt")), change)["error"]
    assert house.read_bytes() == old
    there = house.with_name("new.skp")
    there.write_bytes(b"mine")
    assert "exists" in edit(house, *change)[0]["error"]
    assert there.read_bytes() == b"mine"
    assert edit(house, *change, overwrite=True)[0]["status"] == "edited"


def test_a_dry_run_leaves_no_file(house):
    result, out = edit(house, {"part": "P2", "move": [200, 0, 0]}, dry_run=True)
    assert result["status"] == "dry_run"
    assert result["changes"]["changed"][0]["name"] == "P2"
    assert sorted(p.name for p in out.parent.iterdir()) == ["house.skp"]


def test_a_change_that_changes_nothing_is_said(house):
    result, _ = edit(house, {"part": "P2", "tag": "Frame"})
    assert "Already as wanted: P2" in result["notes"][0]
    assert result["changes"] == {}


def test_an_older_file_is_refused(house, tmp_path):
    old = tmp_path / "old.skp"
    assert "error" not in file_build(PLAN | {"format": "classic"}, str(old))
    result = file_edit(str(old), str(tmp_path / "x.skp"), [{"part": "P2", "delete": True}])
    assert "2021" in result["error"]


def test_a_new_file_with_another_change_is_not_kept(house, monkeypatch):
    """The proof itself: something that nobody asked for must stop the file."""
    write = module._write

    def also_moves_another(source, target, changes, model):
        other = next(p for p in module._all_parts(model) if p.path == "P1")
        also = module.Change(other, matrix=[*other.inst.matrix[:9], 9.0, 9.0, 9.0, 1.0])
        return write(source, target, changes | {other.inst.id: also}, model)

    monkeypatch.setattr(module, "_write", also_moves_another)
    result, out = edit(house, {"part": "P2", "tag": "Loose"})
    assert "not kept" in result["error"] and "P1" in result["differences"][0]
    assert sorted(p.name for p in out.parent.iterdir()) == ["house.skp"]


def test_all_other_records_are_the_same_bytes(house):
    """Stronger than the comparison: also what OpenSKP does not read is still there."""
    scrub, tlv, template = module._internals()

    def inside(path):
        raw = path.read_bytes()
        members, _ = scrub._read_raw_vff_zip(raw, raw.find(b"PK\x03\x04"), decompress_all=True)
        return {m.name: m.uncompressed for m in members}

    result, out = edit(house, {"part": "P2", "rename": "P7"})
    old, new = inside(house), inside(out)
    assert old.keys() == new.keys()
    assert [name for name in old if old[name] != new[name]] == ["model.dat"]
    # Only the name: the random ids in the file can have the same two bytes by chance
    before, after = old["model.dat"], new["model.dat"]
    places = [m.start() for m in re.finditer(b"P2", before)]
    assert after in [before[:at] + b"P7" + before[at + 2 :] for at in places]


def test_the_result_says_what_changed(house):
    result, out = edit(house, {"part": "P2", "move": [200, 0, 0]}, {"part": "P3", "delete": True})
    assert result["parts_changed"] == 1 and result["parts_deleted"] == 1
    assert [c["name"] for c in result["changes"]["removed"]] == ["P3"]
    assert "not read" in result["not_compared"]
    assert not file_compare(str(house), str(out))["identical"]


@pytest.mark.parametrize("ident", [1, 4])
def test_untagged_has_an_id_that_is_in_the_file(ident):
    """OpenSKP lists Layer0 also as 1. SketchUp refuses a file with an id that is not there."""
    _, tlv, template = module._internals()
    layer = tlv.Record(
        template.T_LAYER,
        children=[
            tlv.Record(module._BASE, children=[tlv.record(module._ID, tlv.varint(ident))]),
            tlv.record(template.T_LAYER_NAME, b"Layer0"),
        ],
    )
    known = {ident: SimpleNamespace(name="Layer0"), 1: SimpleNamespace(name="Layer0")}
    assert module._ids_of([layer], template.T_LAYER, known) == {"Layer0": ident}


def test_a_material_that_would_not_show_is_said(house):
    result, _ = edit(house, {"part": "P2", "material": "Red"})
    assert "shows only on faces" in result["notes"][0] and "P2" in result["notes"][0]


def test_on_the_command_line(house, capsys, tmp_path, monkeypatch):
    from su_mcp_bridge.cli import sb

    def main(arguments):
        monkeypatch.setattr("sys.argv", ["saie", *arguments])
        sb.main()

    edits, out = tmp_path / "edits.json", tmp_path / "new.skp"
    edits.write_text('[{"part": "P2", "move": [200, 0, 0]}]', encoding="utf-8")
    call = ["file", "edit", str(house), str(out), str(edits)]
    main(call)
    said = capsys.readouterr().out
    assert "1 changed" in said and "P2" in said and out.exists()
    for arguments, says in (
        (call, "--overwrite"),
        ([*call[:-1], str(tmp_path / "none.json")], "Cannot read"),
    ):
        with pytest.raises(SystemExit) as stop:
            main(arguments)
        assert stop.value.code == 1
        assert says in "".join(capsys.readouterr())


def _placed(tlv, ident):
    base = tlv.Record(module._BASE, children=[tlv.record(module._ID, tlv.varint(ident))])
    return tlv.Record(module._INSTANCE, children=[tlv.Record(module._DRAWING, children=[base])])


def test_deleting_leaves_no_loose_end():
    """The order, the glue and the scenes that hide a part, as SketchUp writes them."""
    _, tlv, template = module._internals()
    ids = [5, 300, 7]
    glue = [
        tlv.Record(
            module._GLUED,
            children=[tlv.record(0x639D, tlv.varint(90)), tlv.record(0x639E, tlv.varint(one))],
        )
        for one in ids
    ]
    group = tlv.Record(0x1D4C, children=[_placed(tlv, 7)])
    box = tlv.Record(
        template.T_DEFINITION_CONTAINER,
        children=[
            tlv.Record(0x138C, children=[_placed(tlv, 5), _placed(tlv, 300)]),
            tlv.Record(0x138D, children=[group]),
            tlv.record(module._ORDER, tlv.id_list(ids)),
            tlv.Record(template.T_RELATIONSHIP_LIST, children=glue),
            tlv.record(module._HIDDEN_IN_SCENE, tlv.id_list([300, 8])),
        ],
    )
    assert module._glued([box], {300, 8}) == {300}
    assert sorted(module._strip([box], {300, 7}, template.T_DEFINITION_CONTAINER)) == [7, 300]
    assert [c.tag for c in box.children] == [
        0x138C,
        module._ORDER,
        template.T_RELATIONSHIP_LIST,
        module._HIDDEN_IN_SCENE,
    ]
    assert [module._entity_id(c) for c in box.children[0].children] == [5]
    assert box.children[1].payload == tlv.id_list([5])
    assert [module._pair(c) for c in box.children[2].children] == [{90, 5}]
    assert box.children[3].payload == tlv.id_list([8])


def test_the_way_to_a_part_with_a_dimension():
    _, tlv, template = module._internals()
    way = tlv.record(template.T_CONNECTION_PATH, tlv.id_list([128, 121]))
    assert module._held_by_text([way], template.T_CONNECTION_PATH, {121, 5}) == {121}


def test_a_part_with_a_dimension(house, monkeypatch):
    monkeypatch.setattr(module, "_held_by_text", lambda tree, tag, ids: ids)
    result, out = edit(house, {"part": "P2", "delete": True})
    assert "attached to P2" in result["error"] and not out.exists()
    result, _ = edit(house, {"part": "P2", "move": [0, 0, 5]})
    assert "move along" in result["notes"][0]


def test_something_else_that_changed_stops_the_file(house, monkeypatch):
    """What OpenSKP does not read is proved with the bytes."""
    rest = module._rest
    monkeypatch.setattr(
        module, "_rest", lambda path, ids: (rest(path, ids), path.name == "house.skp")
    )
    result, out = edit(house, {"part": "P2", "tag": "Loose"})
    assert result["differences"] == ["something beside the parts is not the same"]
    assert not out.exists()
