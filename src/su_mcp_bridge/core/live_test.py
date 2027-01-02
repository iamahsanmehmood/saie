"""``saie livetest``: try every live tool in a real SketchUp and write a report with pictures.

The unit tests stand in for SketchUp. This run does not: it starts a SketchUp of its own, makes a
new empty model, calls every live tool and looks at what came of it: a volume, a file, a picture.
It never touches a model of the user: while any SketchUp is open it does not start.

A step passes only when its own checks were made. A tool that no step has called is named in the
report, and then the run has not passed.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import html
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from su_mcp_bridge.core import lifecycle

VERSIONS = ("2025", "2026")
_WALL = 6000 * 200 * 2700.0  # mm3 of the wall that the openings are cut into
_BOX = ("width_mm", "depth_mm", "height_mm")


class CheckFailed(Exception):
    """What a tool did is not what was asked for."""


class SketchUpIsOpen(RuntimeError):
    """There is a SketchUp that this run did not start."""


@dataclass
class Result:
    title: str
    status: str  # passed, failed or not run
    detail: str
    seconds: float
    pictures: list[str] = field(default_factory=list)


STEPS: list[tuple[str, tuple[str, ...], Callable[[Run], str]]] = []


def _step(title: str, *tools: str) -> Callable[[Callable[[Run], str]], Callable[[Run], str]]:
    """Register a step with the live tools that it tries."""

    def add(function: Callable[[Run], str]) -> Callable[[Run], str]:
        STEPS.append((title, tools, function))
        return function

    return add


def live_tools() -> set[str]:
    """Every tool that works on the model that is open in SketchUp."""
    from su_mcp_bridge.mcp_server.tool_groups import GROUPS

    found = {"view_snapshot", "execute_ruby"}
    for name, group in GROUPS.items():
        if name.startswith("sketchup_"):
            found.update(group.actions)
    return found


class Run:
    """One run: it calls the tools as an AI does, and keeps what came back."""

    def __init__(self, folder: Path, tools: Any = None) -> None:
        if tools is None:
            from su_mcp_bridge.mcp_server import server as tools
        self.folder, self.tools = folder, tools
        self.called: set[str] = set()
        self.pictures: list[str] = []
        self.questions: list[str] = []

    def raw(self, tool: str, *args: Any, **kwargs: Any) -> Any:
        self.called.add(tool)
        return getattr(self.tools, tool)(*args, **kwargs)

    def call(self, tool: str, *args: Any, **kwargs: Any) -> Any:
        """Call a tool that has to work, and give back its answer."""
        answer = self.raw(tool, *args, **kwargs)
        told = json.loads(answer) if isinstance(answer, str) else answer
        if isinstance(told, dict) and told.get("error"):
            raise CheckFailed(f"{tool}: {told['error']}")
        return told

    def refused(self, tool: str, *args: Any, **kwargs: Any) -> str:
        """Call a tool that has to say no, and give back why."""
        answer = self.raw(tool, *args, **kwargs)
        told = json.loads(answer) if isinstance(answer, str) else answer
        why = told.get("error") if isinstance(told, dict) else None
        if not why:
            raise CheckFailed(f"{tool} was not refused, it answered {str(answer)[:200]}")
        if "Cannot connect" in str(why) or "did not answer" in str(why):
            raise CheckFailed(f"{tool}: {why}")
        return str(why)

    def check(self, right: bool, what: str) -> None:
        if not right:
            raise CheckFailed(what)

    def near(self, what: str, value: Any, expected: float, tolerance: float = 1.0) -> None:
        good = isinstance(value, (int, float)) and abs(value - expected) <= tolerance
        self.check(good, f"{what} is {value}, expected {expected:g}")

    def part(self, ai_id: str) -> dict[str, Any]:
        """A part as ``deep_scan`` sees it, in millimetres."""
        for entity in self.call("deep_scan")["entities"]:
            if entity.get("ai_id") == ai_id:
                return dict(entity)
        raise CheckFailed(f"{ai_id} is not in the model")

    def there(self, *ai_ids: str) -> set[str]:
        """Which of these parts are in the model."""
        return set(self.call("verify_model", list(ai_ids))["found"])

    def image(self, source: Any, name: str) -> None:
        """Keep a picture for the report. An empty one is a fault."""
        from PIL import Image

        if not isinstance(source, bytes):
            file = Path(str(source))
            self.check(file.is_file(), f"there is no picture at {source}")
            source = file.read_bytes()
        picture = Image.open(io.BytesIO(source)).convert("RGB")
        tones = picture.convert("L").histogram()
        other = 1 - max(tones) / sum(tones)  # all that is not the background
        dark, light = (next(i for i in way if tones[i]) for way in (range(256), range(255, -1, -1)))
        self.check(other > 0.003 and light - dark > 60, f"the picture {name} shows nothing")
        picture.thumbnail((1280, 960))
        target = self.folder / f"{name}.png"
        picture.save(target)
        self.pictures.append(target.name)


@_step("A new empty model", "ping", "hello", "model_info", "new_file", "clear_model")
def _empty(run: Run) -> str:
    run.check(run.call("ping").get("pong") is True, "ping got no answer")
    version = run.call("hello").get("plugin_version")
    run.call("new_file", discard_changes=True)
    for _ in range(40):  # SketchUp needs a moment for it
        if not run.call("model_info")["path"]:
            break
        time.sleep(0.25)
    run.check(not run.call("model_info")["path"], "the new model has the path of the old one")
    run.call("clear_model")
    run.check(run.call("scene_summary")["ai_entity_total"] == 0, "the new model is not empty")
    return f"plugin {version}"


@_step("Errors are told", "inspect_entity", "cut_opening", "open_file", "execute_ruby")
def _errors(run: Run) -> str:
    run.refused("inspect_entity", "not there")
    run.refused("cut_opening", "O", "not there", 500, 900, 2100)
    run.refused("open_file", str(run.folder / "not there.skp"))
    from su_mcp_bridge.core.config import get_config

    if get_config().experimental.enable_raw_ruby_exec:
        run.call("execute_ruby", "1 + 1")
        return "execute_ruby is turned on in your settings, so it was not refused"
    run.refused("execute_ruby", "1 + 1")
    return "unknown parts and files, and Ruby while it is turned off"


@_step("Walls", "create_wall", "modify_wall", "deep_scan", "scene_summary", "verify_model")
def _walls(run: Run) -> str:
    run.call("create_wall", "W1", [[0, 0], [6000, 0]], 200, 2700)
    run.call("create_wall", "W2", [[6000, 100], [6000, 4000]], 200, 2700)
    run.call("modify_wall", "W2", [[6000, 100], [6000, 5000]], 200, 2700)
    run.check(run.there("W1", "W2", "W3") == {"W1", "W2"}, "the walls are not in the model")
    run.near("the volume of W1", run.part("W1")["volume_mm3"], _WALL, 1e4)
    bounds = run.part("W2")["bounds_mm"]
    run.near("the end of W2", bounds["max"][1], 5000)
    size = run.call("scene_summary")["bounds"]
    told = [float(str(size[side]).split()[0]) for side in ("width_in", "depth_in", "height_in")]
    run.check(
        told == [6100, 5100, 2700],
        f"scene_summary gives width, depth and height as {told}, expected 6100, 5100 and 2700 mm",
    )
    return "two walls, one of them made longer"


@_step(
    "Openings",
    "cut_openings",
    "cut_opening",
    "modify_opening",
    "delete_opening",
    "view_snapshot",
)
def _openings(run: Run) -> str:
    window = {"ai_id": "O1", "offset_mm": 800, "width_mm": 1200, "height_mm": 1200, "sill_mm": 900}
    run.call("cut_openings", "W1", [window])
    left = _WALL - 1200 * 1200 * 200
    run.near("the wall with a window", run.part("W1")["volume_mm3"], left, 1e4)
    run.call("cut_opening", "O2", "W1", 3500, 900, 2100, 0)
    with_door = left - 900 * 2100 * 200
    run.near("the wall with a door too", run.part("W1")["volume_mm3"], with_door, 1e4)
    run.call("modify_opening", "O2", "W1", 3500, 1000, 2100, 0)
    wider = left - 1000 * 2100 * 200
    run.near("the wall with a wider door", run.part("W1")["volume_mm3"], wider, 1e4)
    run.call("cut_opening", "O3", "W1", 5000, 600, 600, 1200)
    run.call("delete_opening", "O3", "W1")
    run.near("the wall with O3 closed again", run.part("W1")["volume_mm3"], wider, 1e4)
    _look(run, "openings", [-3000, -7000, 4000], [3000, 0, 1300])
    return "the volume of the wall is right after each cut"


def _look(
    run: Run, name: str, eye: list[float], target: list[float], up: list[float] | None = None
) -> None:
    run.call("set_camera", eye, target, up or [0, 0, 1], True, 40)
    picture = run.raw("view_snapshot", 1280, 960, 90, "view")
    if isinstance(picture, str):
        raise CheckFailed(f"view_snapshot: {picture[:300]}")
    run.image(picture.data, name)


@_step("Undo", "undo", "batch_operations", "create_primitive")
def _undo(run: Run) -> str:
    before = run.part("W1")["volume_mm3"]
    run.call("cut_opening", "O4", "W1", 5000, 600, 600, 1200)
    run.check(run.part("W1")["volume_mm3"] < before - 1e6, "O4 was not cut")
    run.call("undo")
    run.near("the wall after undo", run.part("W1")["volume_mm3"], before, 1e4)
    run.call("create_primitive", "U1", "box", {"width_mm": 99, "depth_mm": 99, "height_mm": 99})
    run.check(run.there("U1") == {"U1"}, "the box is not in the model")
    run.call("undo")
    run.check(not run.there("U1"), "undo left the box in the model")
    box = {"ai_id": "U2", "kind": "box", "dimensions": dict.fromkeys(_BOX, 100)}
    good = {"method": "ops.primitive.create", "params": box}
    run.refused("batch_operations", [good, {"method": "ops.wall.create", "params": {"ai_id": "X"}}])
    run.check(not run.there("U2"), "a batch that failed left a part behind")
    run.call("batch_operations", [good])
    run.check(run.there("U2") == {"U2"}, "the batch made no box")
    run.call("undo")
    run.check(not run.there("U2"), "undo did not take back the batch")
    return "one command is one step, and a batch that fails changes nothing"


@_step("Floors, roofs and parts", "create_slab", "create_roof", "place_component")
def _parts(run: Run) -> str:
    run.call("create_slab", "S1", [[0, -100], [6100, -100], [6100, 5000], [0, 5000]], 200)
    run.near("the volume of the floor", run.part("S1")["volume_mm3"], 6100 * 5100 * 200, 1e5)
    run.call("place_component", "C1", [3500, 0, 0], "door")
    box = dict(zip(_BOX, (800, 600, 850), strict=True))
    run.call("create_primitive", "P1", "box", box, [1000, 3000, 0])
    run.near("the top of the box", run.part("P1")["bounds_mm"]["max"][2], 850)
    run.call(
        "create_primitive", "P2", "cylinder", {"radius_mm": 300, "height_mm": 900}, [3e3, 3e3, 0]
    )
    outline = [[0, -100], [6100, -100], [6100, 5000], [0, 5000]]
    run.call("create_roof", "R1", outline, "gable", 30, 0, 300, 2700)
    everything = {"S1", "C1", "P1", "P2", "R1"}
    run.check(run.there(*everything) == everything, "not every part is in the model")
    return "floor, gable roof, door, box and cylinder"


@_step("Dimensions", "create_dimension", "delete_entity")
def _dimension(run: Run) -> str:
    _look(run, "house", [-5000, -11000, 8000], [3000, 1800, 1500])
    run.call("create_dimension", "D1", [0, -100, 0], [6000, -100, 0], [0, -1200, 0])
    run.check(run.there("D1") == {"D1"}, "the dimension is not in the model")
    # From straight above: many templates hide a dimension that is seen at a slant
    above = ([3000, 1000, 15000], [3000, 1000, 0], [0, 1, 0])
    _look(run, "dimension", *above)
    run.call("delete_entity", "D1")
    run.check(not run.there("D1"), "the dimension is still in the model")
    _look(run, "dimension deleted", *above)
    with_it, without = (_pixels(run, name) for name in ("dimension", "dimension deleted"))
    run.check(with_it != without, "the dimension does not show in the picture")
    return "drawn, seen from above and deleted"


def _pixels(run: Run, name: str) -> bytes:
    from PIL import Image

    with Image.open(run.folder / f"{name}.png") as picture:
        return bytes(picture.convert("L").tobytes())


@_step("Materials and tags", "upsert_material", "assign_material", "upsert_layer", "assign_layer")
def _materials(run: Run) -> str:
    made = run.call("upsert_material", "Oak", "#C08040")
    run.check(run.call("assign_material", "Oak", ["P1"])["applied"] == ["P1"], "Oak is not on P1")
    run.call("upsert_layer", "Furniture", [200, 100, 50])
    run.call("assign_layer", "Furniture", ["P1", "P2"])
    part = run.part("P1")
    run.check(part["material"] == "Oak", f"the material of P1 is {part['material']}")
    run.check(part["layer"] == "Furniture", f"the tag of P1 is {part['layer']}")
    _look(run, "materials", [-1500, 500, 2500], [1400, 3300, 400])
    run.check(made.get("rgb") == [192, 128, 64], f"#C08040 became {made.get('rgb')}")
    return "a brown box with a tag"


@_step(
    "Attributes",
    "set_entity_attribute",
    "set_entity_attributes_bulk",
    "get_entity_attribute",
    "list_entity_dictionaries",
    "find_entities_by_attribute",
)
def _attributes(run: Run) -> str:
    run.call("set_entity_attribute", "P1", "livetest", "fire", "F90")
    value = run.call("get_entity_attribute", "P1", "livetest", "fire")["value"]
    run.check(value == "F90", f"the attribute came back as {value}")
    rows = [
        {"ai_id": n, "dict_name": "livetest", "key": "role", "value": "outer"} for n in ("W1", "W2")
    ]
    run.call("set_entity_attributes_bulk", rows)
    found = run.call("find_entities_by_attribute", "livetest", "role", "outer")["matches"]
    run.check({m["ai_id"] for m in found} == {"W1", "W2"}, f"the search found {found}")
    names = run.call("list_entity_dictionaries", "P1")["dictionaries"]
    run.check("livetest" in names, f"the dictionaries of P1 are {names}")
    return "written, read and searched"


@_step(
    "Selecting and hiding",
    "select_entity",
    "get_selection",
    "deselect_entity",
    "clear_selection",
    "isolate_entity",
    "show_all",
    "zoom_selection",
)
def _selection(run: Run) -> str:
    def selected() -> set[str]:
        return {item["ai_id"] for item in run.call("get_selection")["items"]}

    run.call("clear_selection")
    run.call("select_entity", ai_ids=["P1", "P2"])
    run.check(selected() == {"P1", "P2"}, f"selected is {selected()}")
    before = run.call("get_camera")["eye"]
    run.call("zoom_selection")
    run.check(run.call("get_camera")["eye"] != before, "zoom_selection did not move the camera")
    run.call("deselect_entity", "P2")
    run.check(selected() == {"P1"}, f"selected is {selected()}")
    run.call("clear_selection")
    run.check(not selected(), f"selected is {selected()}")
    hidden = run.call("isolate_entity", "P1")["hidden_count"]
    _look(run, "only the box", [-1500, 500, 2500], [1400, 3300, 400])
    shown = run.call("show_all")["shown_count"]
    run.check(hidden == shown > 0, f"{hidden} parts were hidden and {shown} shown again")
    return f"{hidden} other parts hidden and shown again"


@_step(
    "The camera",
    "set_camera",
    "get_camera",
    "orbit_view",
    "pan_view",
    "zoom_view",
    "zoom_extents",
)
def _camera(run: Run) -> str:
    def now() -> dict[str, Any]:
        return dict(run.call("get_camera"))

    eye, target = [9000, -9000, 6000], [3000, 2000, 1000]
    run.call("set_camera", eye, target, [0, 0, 1], True, 40)
    for axis in range(3):
        run.near("the place of the camera", now()["eye"][axis], eye[axis])
        run.near("the target of the camera", now()["target"][axis], target[axis])
    run.near("the field of view", now()["fov"], 40, 0.1)

    def distance(camera: dict[str, Any]) -> float:
        pairs = zip(camera["eye"], camera["target"], strict=True)
        return float(sum((a - b) ** 2 for a, b in pairs) ** 0.5)

    far = distance(now())
    run.call("orbit_view", 30, 10)
    run.near("the distance after orbiting", distance(now()), far, 5)
    run.check(abs(now()["eye"][0] - 9000) > 500, "orbit_view did not move the camera")
    before = now()["target"]
    run.call("pan_view", 500, 0, 0)
    run.near("the target after panning", now()["target"][0], before[0] + 500)
    wide = (distance(now()), now()["fov"])
    run.call("zoom_view", 1.5)
    run.check((distance(now()), now()["fov"]) != wide, "zoom_view changed nothing")
    before = now()
    run.call("zoom_extents")
    run.check(now() != before, "zoom_extents changed nothing")
    return "the numbers that come back are those that were sent"


@_step(
    "Pictures",
    "capture_view",
    "capture_canonical",
    "capture_view_to_dir",
    "capture_hq_render",
)
def _pictures(run: Run) -> str:
    folder = run.folder / "captures"
    run.image(run.call("capture_view", "iso", "med")["path"], "iso")
    views = run.call("capture_canonical", "low", str(folder))["captures"]
    run.check(len(views) == 6, f"capture_canonical made {len(views)} pictures, not 6")
    for view in views:
        run.image(view["path"], f"view {view['preset']}")
    plan = run.call("capture_view_to_dir", "plan", "med", str(folder / "plan"))
    run.image(plan["path"], "plan")
    large = run.call("capture_hq_render", "iso", "high", str(folder / "hq"))
    run.check(large["width"] >= 1900, f"the large picture is {large['width']} wide")
    run.image(large["path"], "large")
    return "nine pictures, and none of them is empty"


@_step("A walkthrough", "generate_walkthrough")
def _walkthrough(run: Run) -> str:
    folder = run.folder / "walkthrough"
    made = run.call("generate_walkthrough", "orbit", 6, 6, "low", str(folder))
    frames = sorted(folder.glob("frame_*.png"))
    run.check(len(frames) == 6, f"there are {len(frames)} frames, not 6")
    run.check(frames[0].read_bytes() != frames[3].read_bytes(), "the camera does not move")
    film = made.get("mp4")
    if film:
        run.check(Path(film).is_file(), f"there is no film at {film}")
        return "six frames and a film"
    return "six frames, no film (ffmpeg was not found)"


@_step(
    "The live view in a browser",
    "configure_live_view",
    "start_live_view",
    "live_view_status",
    "stop_live_view",
)
def _stream(run: Run) -> str:
    run.call("configure_live_view", 640, 480, 70, 200)
    started = run.call("start_live_view", 3)
    try:
        run.check(run.call("live_view_status")["running"] is True, "the live view is not running")
        with urllib.request.urlopen(started["stream_url"], timeout=15) as stream:
            data = b""
            end = time.time() + 15
            while data.count(b"\xff\xd9") < 1 and time.time() < end:
                data += stream.read(4096)
        first = data.find(b"\xff\xd8")
        last = data.find(b"\xff\xd9", first)
        run.check(0 <= first < last, "no picture came through the live view")
        run.image(data[first : last + 2], "live view")
    finally:
        run.call("stop_live_view")
    run.check(run.call("live_view_status")["running"] is False, "the live view did not stop")
    return "one picture was read from its address"


@_step("A plan built into the open model", "build_live")
def _build(run: Run) -> str:
    wall = {"type": "wall", "name": "Shed", "path": [[0, 0], [2000, 0]], "thickness": 100}
    plan = {"units": "mm", "parts": [wall | {"height": 2000}]}
    run.call("build_live", "Shed", plan, None, [8000, 0, 0])
    plan["parts"] = [wall | {"height": 2500}]
    run.call("build_live", "Shed", plan)
    bounds = run.part("Shed")["bounds_mm"]
    run.near("the height of the new version", bounds["max"][2], 2500)
    run.near("the place of the new version", bounds["min"][0], 8000, 101)
    return "built, and built again higher in the same place"


@_step("Saving and opening", "save_as", "save_file", "open_file")
def _saving(run: Run) -> str:
    from su_mcp_bridge.core.file_mode import file_info

    why = run.refused("new_file")
    run.check("Nothing was done" in why, f"new_file was refused for another reason: {why}")
    house, other = run.folder / "house.skp", run.folder / "other.skp"
    run.call("save_as", str(house))
    run.check(house.is_file(), "save_as wrote no file")
    run.check(run.call("model_info")["modified"] is False, "the saved model counts as changed")
    size = [house.stat().st_mtime_ns, hashlib.md5(house.read_bytes()).hexdigest()]
    run.call("create_primitive", "N1", "box", dict.fromkeys(_BOX, 700), [9000, 3000, 0])
    run.call("save_file")
    run.check(
        size != [house.stat().st_mtime_ns, hashlib.md5(house.read_bytes()).hexdigest()],
        "save_file did not write the file",
    )
    run.check("error" not in file_info(str(house)), "the saved file cannot be read")
    run.call("save_as", str(other))
    run.call("delete_entity", "N1")
    run.refused("open_file", str(house))
    run.check(not run.there("N1"), "the refused open_file changed the model")
    run.call("open_file", str(house), discard_changes=True)
    run.check(run.there("N1", "W1") == {"N1", "W1"}, "the opened model is not the saved one")
    nowhere = run.folder / "no such folder" / "x.skp"
    answer = run.raw("save_as", str(nowhere))
    run.check('"saved"' not in answer, "save_as says saved for a folder that does not exist")
    return "unsaved work was kept until it was given up"


@_step(
    "Checks and reports",
    "detect_clashes",
    "verify_saved",
    "generate_report",
    "export_model_json",
)
def _checks(run: Run) -> str:
    box = dict.fromkeys(_BOX, 500.0)
    run.call("create_primitive", "K1", "box", box, [3000, 3000, 100])
    clashes = run.call("detect_clashes")["clash_count"]
    run.call("undo")
    run.check(run.call("detect_clashes")["clash_count"] == clashes - 1, "the clash was not found")
    saved = run.call("verify_saved", {"materials": ["Oak"], "tags": ["Furniture"]})
    run.check(saved["passed"] is True, f"verify_saved: {saved.get('mismatches')}")
    told = {e.get("ai_id") for e in run.call("export_model_json")["entities"]}
    run.check({"W1", "S1", "R1"} <= told, f"export_model_json has only {sorted(map(str, told))}")
    before = Path.cwd()
    os.chdir(run.folder)  # the report goes into the folder of the command
    try:
        report = Path(run.call("generate_report", "md")["path"]).read_text(encoding="utf-8")
    finally:
        os.chdir(before)
    run.check("W1" in report and "Oak" in report, "the report does not name W1 and Oak")
    return "a box in the cylinder was found, the saved copy is right"


@_step("Deleting", "delete_wall", "delete_roof", "delete_component", "clear_model")
def _deleting(run: Run) -> str:
    for tool, ai_id in (("delete_roof", "R1"), ("delete_component", "C1"), ("delete_wall", "W2")):
        run.call(tool, ai_id)
        run.check(not run.there(ai_id), f"{ai_id} is still in the model after {tool}")
    run.check(run.there("W1") == {"W1"}, "W1 is gone too")
    run.call("clear_model")
    run.check(run.call("scene_summary")["ai_entity_total"] == 0, "clear_model left parts behind")
    return "one by one, then all"


# --- Questions that SketchUp asks in a window of its own -----------------------------------

# Reads a window with the accessibility interface of Windows and presses a button in it. What
# SketchUp draws in its windows cannot be read in any other way
_ANSWER = """
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$kind=[System.Windows.Automation.ControlType]
$window=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][long]$env:SAIE_WINDOW)
$all=@($window.FindAll('Descendants',[System.Windows.Automation.Condition]::TrueCondition))
$text=@($all | Where-Object { $_.Current.ControlType -eq $kind::Text } |
  ForEach-Object { $_.Current.Name }) -join ' '
$pressed=''
foreach ($name in 'No','Nein','Non','Cancel','Abbrechen','Annuler','OK') {
  $button=$all | Where-Object { $_.Current.ControlType -eq $kind::Button -and
    $_.Current.Name.Replace('&','') -eq $name } | Select-Object -First 1
  if ($button) {
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    $pressed=$name; break
  }
}
@{text=($text -replace '\\s+',' '); pressed=$pressed} | ConvertTo-Json -Compress
"""


def _question(pid: int) -> int | None:
    """The window in which a SketchUp waits for an answer: then its main window is blocked."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindow.restype = wintypes.HWND
    user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    windows: list[tuple[int, int, bool, str]] = []

    def look(window: int, _: int) -> bool:
        process = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(process))
        if process.value == pid and user.IsWindowVisible(window):
            kind = ctypes.create_unicode_buffer(256)
            user.GetClassNameW(window, kind, 256)
            owner = user.GetWindow(window, 4) or 0
            windows.append((window, owner, bool(user.IsWindowEnabled(window)), kind.value))
        return True

    user.EnumWindows(each(look), 0)
    blocked = {w for w, owner, enabled, kind in windows if not (owner or enabled) and "Qt" in kind}
    asking = [w for w, owner, enabled, _ in windows if enabled and owner in blocked]
    # The windows of extensions stay usable beside a question. SketchUp draws its own with Qt
    return next((w for w, _, _, kind in windows if w in asking and "Qt" in kind), None)


def _answer(window: int) -> str:
    """Read a question and say No to it. Returns both, for the report."""
    done = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _ANSWER],
        env=os.environ | {"SAIE_WINDOW": str(window)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    try:
        told = json.loads(done.stdout)
    except ValueError:
        return f"a window that could not be read ({done.stderr.strip()[:200]})"
    return f"{told['text']} (answered: {told['pressed'] or 'nothing, it has no button No'})"


class _Watcher:
    """Answers the questions of our own SketchUp with No, so that the run can go on."""

    def __init__(self, pid: int, run: Run) -> None:
        self.pid, self.run, self.done = pid, run, threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True)

    def __enter__(self) -> _Watcher:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.done.set()
        self.thread.join(5)

    def _watch(self) -> None:
        while not self.done.wait(1.0):
            window = _question(self.pid)
            if window is not None:
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    said = _answer(window)
                    if not self.run.questions or self.run.questions[-1] != said:
                        self.run.questions.append(said)


# --- The run -----------------------------------------------------------------------------


def sketchup_is_open() -> bool:
    """Whether any SketchUp runs on this computer, whoever started it."""
    if sys.platform == "win32":
        command = ["tasklist", "/FI", "IMAGENAME eq SketchUp.exe", "/FO", "CSV", "/NH"]
    else:
        command = ["pgrep", "-x", "SketchUp"]
    listed = subprocess.run(command, capture_output=True, text=True, check=False)
    return "SketchUp.exe" in listed.stdout if sys.platform == "win32" else bool(listed.stdout)


def compare_plugin(version: str) -> str:
    """Whether the installed plugin is the one that belongs to this source folder."""
    source = Path(__file__).resolve().parents[3] / "ruby_plugin"
    if not source.is_dir():
        return "not compared with the source: this SAIE was not installed from a source folder"
    appdata = os.environ.get("APPDATA", "")
    installed = Path(appdata, "SketchUp", f"SketchUp {version}", "SketchUp", "Plugins")
    other = [
        str(file.relative_to(source)).replace("\\", "/")
        for file in sorted(source.rglob("*.rb"))
        if not (installed / file.relative_to(source)).is_file()
        or (installed / file.relative_to(source)).read_bytes().replace(b"\r\n", b"\n")
        != file.read_bytes().replace(b"\r\n", b"\n")
    ]
    if not other:
        return "the same as in the source folder"
    more = f" and {len(other) - 5} more" if len(other) > 5 else ""
    return f"NOT the same as in the source folder: {', '.join(other[:5])}{more}"


def run_steps(run: Run) -> list[Result]:
    """Every step, one after the other. When SketchUp no longer answers, the rest is not run."""
    results: list[Result] = []
    gone = ""
    for title, _tools, function in STEPS:
        if gone:
            results.append(Result(title, "not run", gone, 0.0))
            continue
        start, had = time.time(), len(run.pictures)
        try:
            status, detail = "passed", function(run)
        except CheckFailed as problem:
            status, detail = "failed", str(problem)
        except Exception as problem:  # noqa: BLE001 - one broken step must not hide the others
            status, detail = "failed", f"{type(problem).__name__}: {problem}"
        taken = time.time() - start
        results.append(Result(title, status, detail, taken, run.pictures[had:]))
        if status == "failed":
            with contextlib.suppress(Exception):
                run.raw("show_all")
            try:
                run.call("ping")
            except Exception as problem:  # noqa: BLE001
                gone = f"SketchUp did not answer after '{title}': {problem}"
    return results


def summary(results: list[Result], called: set[str]) -> dict[str, Any]:
    """Passed only when every step passed and every live tool was called."""
    counts = {s: sum(r.status == s for r in results) for s in ("passed", "failed", "not run")}
    missed = sorted(live_tools() - called)
    good = bool(results) and counts["passed"] == len(results) and not missed
    return {"passed": good, "steps": counts, "tools_called": len(called), "tools_missed": missed}


def write_report(folder: Path, facts: dict[str, str], results: list[Result], run: Run) -> Path:
    """One page, ``report.html``, that shows the pictures of the run. Also ``report.json``."""
    told = summary(results, run.called)
    data = facts | told | {"results": [vars(r) for r in results], "questions": run.questions}
    (folder / "report.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    say = html.escape
    rows = "".join(
        f'<tr class="{r.status.replace(" ", "")}"><td>{say(r.title)}</td><td>{r.status}</td>'
        f"<td>{say(r.detail)}</td><td>{r.seconds:.1f} s</td></tr>"
        for r in results
    )
    shown = "".join(
        f'<figure><img src="data:image/png;base64,'
        f'{base64.b64encode((folder / p).read_bytes()).decode()}" alt="">'
        f"<figcaption>{say(r.title)}: {say(Path(p).stem)}</figcaption></figure>"
        for r in results
        for p in r.pictures
    )
    notes = [f"{say(k)}: {say(v)}" for k, v in facts.items()]
    notes += [f"SketchUp asked: {say(q)}" for q in run.questions]
    if told["tools_missed"]:
        notes.append("Live tools that were not tried: " + ", ".join(told["tools_missed"]))
    head = "Every step passed" if told["passed"] else "Not everything passed"
    page = f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>SAIE live test</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:70rem;margin:2rem auto;padding:0 1rem;
color:#1c2126;background:#fff}}table{{border-collapse:collapse;width:100%}}td{{padding:.4rem .6rem;
border-bottom:1px solid #d5dade;vertical-align:top}}.failed td:nth-child(2){{color:#b3261e;
font-weight:600}}.passed td:nth-child(2){{color:#1b6e3c}}.notrun{{color:#6b747c}}
div{{display:grid;grid-template-columns:repeat(auto-fill,minmax(18rem,1fr));gap:1rem}}
figure{{margin:0}}img{{width:100%;border:1px solid #d5dade}}</style>
<h1>{head}</h1><p>{told["steps"]["passed"]} of {len(results)} steps passed,
{told["tools_called"]} of {len(live_tools())} live tools tried.</p>
<ul>{"".join(f"<li>{n}</li>" for n in notes)}</ul><table>{rows}</table><h2>Pictures</h2>
<div>{shown}</div></html>"""
    target = folder / "report.html"
    target.write_text(page, encoding="utf-8")
    return target


def live_test(
    folder: Path,
    version: str,
    *,
    keep_open: bool = False,
    on_start: Callable[[], object] = lambda: None,
) -> dict[str, Any]:
    """Run every step in a SketchUp of our own and write the report into *folder*."""
    exe = lifecycle.installed_sketchup(version)
    if exe is None:
        raise lifecycle.SketchUpNotFound(f"SketchUp {version} is not installed.")
    if sketchup_is_open():
        raise SketchUpIsOpen(
            "SketchUp is open. The live test starts a SketchUp of its own and does not go near "
            "your model: save your work, close SketchUp and try again."
        )
    from su_mcp_bridge.core.file_mode import file_build
    from su_mcp_bridge.mcp_server import server

    folder.mkdir(parents=True, exist_ok=True)
    folder = folder.resolve()
    with tempfile.TemporaryDirectory(prefix="saie_livetest_", ignore_cleanup_errors=True) as temp:
        empty = Path(temp, "livetest_start.skp")
        # A file keeps SketchUp from its Welcome window. The first step makes the empty model
        box = {"type": "box", "size": [10, 10, 10]}
        built = file_build({"units": "mm", "shapes": [box]}, str(empty), overwrite=True)
        if built.get("error"):
            raise RuntimeError(f"The empty start file could not be made: {built['error']}")
        on_start()
        process = subprocess.Popen([str(exe), str(empty)])
        run = Run(folder, server)
        try:
            with _Watcher(process.pid, run):
                _wait_for(run, empty, process)
                results = run_steps(run)
        finally:
            if not keep_open:
                _close(process)
    facts = {
        "SketchUp": f"{version}, {exe}",
        "Plugin": compare_plugin(version),
        "Date": time.strftime("%Y-%m-%d %H:%M"),
    }
    report = write_report(folder, facts, results, run)
    return summary(results, run.called) | {
        "version": version,
        "report": str(report),
        "results": [vars(r) for r in results],
        "plugin": facts["Plugin"],
        "questions": run.questions,
    }


def _wait_for(run: Run, start_file: Path, process: subprocess.Popen[bytes]) -> None:
    """Until our SketchUp answers. Any other model than our start file is left alone."""
    from su_mcp_bridge.transport.ws_client import resolve_bridge_port

    end = time.time() + 120
    while time.time() < end:
        if process.poll() is not None:
            raise RuntimeError("SketchUp closed again before its plugin answered.")
        try:
            socket.create_connection(("127.0.0.1", resolve_bridge_port()), timeout=1).close()
        except OSError:
            time.sleep(1)
            continue
        told = json.loads(run.tools.model_info())
        if told.get("path"):
            if Path(told["path"]).name.lower() == start_file.name.lower():
                return
            raise SketchUpIsOpen(f"Another model is open in SketchUp: {told['path']}")
        time.sleep(1)
    raise RuntimeError(
        "The SAIE plugin did not answer within two minutes. Is it installed? See docs/SETUP.md."
    )


def _close(process: subprocess.Popen[bytes]) -> None:
    """Close the SketchUp that this run has started, and only that one."""
    if process.poll() is not None:
        return
    with contextlib.suppress(Exception):
        lifecycle.close_sketchup(discard_changes=True)
    try:
        process.wait(20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(20)
