"""The live test itself: what it says about a run. SketchUp is not needed for these tests."""

import inspect
import io
import json
import re
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from su_mcp_bridge.core import live_test
from su_mcp_bridge.core.live_test import CheckFailed, Result, Run


def _tools(**answers):
    def tool(answer):
        return lambda *args, **kwargs: answer if isinstance(answer, str) else json.dumps(answer)

    return SimpleNamespace(**{name: tool(answer) for name, answer in answers.items()})


def test_every_live_tool_has_a_step():
    named = {tool for _title, tools, _function in live_test.STEPS for tool in tools}
    missing = live_test.live_tools() - named
    assert not missing, f"write a step in core/live_test.py for {sorted(missing)}"
    assert named <= live_test.live_tools(), "a step names a tool that is not a live tool"


def test_a_step_calls_the_tools_that_it_names():
    for title, tools, function in live_test.STEPS:
        source = inspect.getsource(function)
        body = source.split("def ", 1)[1]  # without the line that names the tools
        for helper in (live_test._look, Run.part, Run.there):
            body += inspect.getsource(helper) if f"{helper.__name__}(" in body else ""
        for tool in tools:
            assert re.search(rf'"{tool}"', body), f"'{title}' does not call {tool}"


def test_an_error_is_not_taken_for_an_answer(tmp_path):
    run = Run(tmp_path, _tools(ping={"error": "Cannot connect to SketchUp"}, hello={"ok": 1}))
    with pytest.raises(CheckFailed, match="Cannot connect"):
        run.call("ping")
    with pytest.raises(CheckFailed, match="was not refused"):
        run.refused("hello")
    with pytest.raises(CheckFailed, match="Cannot connect"):
        run.refused("ping")  # no connection is not a refusal


def test_an_empty_picture_is_a_fault(tmp_path):
    def data(draw):
        picture = Image.new("RGB", (400, 300), "white")
        if draw:
            ImageDraw.Draw(picture).rectangle((100, 80, 300, 200), outline="black", width=3)
        file = io.BytesIO()
        picture.save(file, "PNG")
        return file.getvalue()

    run = Run(tmp_path, _tools())
    run.image(data(draw=True), "outline")
    with pytest.raises(CheckFailed, match="shows nothing"):
        run.image(data(draw=False), "white")
    with pytest.raises(CheckFailed, match="no picture"):
        run.image(tmp_path / "missing.webp", "missing")
    assert run.pictures == ["outline.png"]


def _steps(monkeypatch, *functions):
    monkeypatch.setattr(live_test, "STEPS", [(f.__name__, (), f) for f in functions])


def test_a_failed_step_does_not_stop_the_others(monkeypatch, tmp_path):
    def first(run):
        raise ValueError("broken")

    def second(run):
        return "fine"

    _steps(monkeypatch, first, second)
    results = live_test.run_steps(Run(tmp_path, _tools(ping={"pong": True}, show_all={})))
    assert [(r.status, r.detail) for r in results] == [
        ("failed", "ValueError: broken"),
        ("passed", "fine"),
    ]


def test_after_sketchup_hangs_the_rest_is_not_run(monkeypatch, tmp_path):
    def first(run):
        raise CheckFailed("no answer")

    def second(run):
        raise AssertionError("must not run")

    _steps(monkeypatch, first, second)
    gone = {"error": "SketchUp did not answer in time"}
    results = live_test.run_steps(Run(tmp_path, _tools(ping=gone, show_all=gone)))
    assert [r.status for r in results] == ["failed", "not run"]
    assert "first" in results[1].detail
    assert live_test.summary(results, live_test.live_tools())["passed"] is False


def test_a_tool_that_was_not_tried_keeps_the_run_from_passing():
    good = [Result("a", "passed", "", 1.0)]
    every = live_test.live_tools()
    assert live_test.summary(good, every)["passed"] is True
    told = live_test.summary(good, every - {"undo"})
    assert told["passed"] is False
    assert told["tools_missed"] == ["undo"]
    assert live_test.summary([], every)["passed"] is False


def test_the_report_shows_failures_pictures_and_questions(monkeypatch, tmp_path):
    Image.new("RGB", (20, 10), "red").save(tmp_path / "iso.png")
    run = Run(tmp_path, _tools())
    run.questions.append("Purge Unused? (answered: No)")
    results = [
        Result("Walls", "failed", "depth <b>2700</b>", 1.0),
        Result("Pictures", "passed", "one", 1.0, ["iso.png"]),
    ]
    page = live_test.write_report(tmp_path, {"Plugin": "other"}, results, run).read_text("utf-8")
    assert "Not everything passed" in page
    assert "depth &lt;b&gt;2700&lt;/b&gt;" in page
    assert "data:image/png;base64," in page
    assert "Purge Unused?" in page
    assert "Live tools that were not tried: " in page
    told = json.loads((tmp_path / "report.json").read_text("utf-8"))
    assert told["passed"] is False
    assert told["steps"] == {"passed": 1, "failed": 1, "not run": 0}


def test_it_does_not_start_while_sketchup_is_open(monkeypatch, tmp_path):
    monkeypatch.setattr(live_test.lifecycle, "installed_sketchup", lambda version: "SketchUp.exe")
    monkeypatch.setattr(live_test, "sketchup_is_open", lambda: True)

    def start(*args, **kwargs):
        raise AssertionError("must not start a SketchUp")

    monkeypatch.setattr(live_test.subprocess, "Popen", start)
    with pytest.raises(live_test.SketchUpIsOpen, match="close SketchUp"):
        live_test.live_test(tmp_path / "out", "2025")
    assert not (tmp_path / "out").exists()


def test_another_model_is_left_alone(monkeypatch, tmp_path):
    class Connection:
        def close(self):
            pass

    monkeypatch.setattr(live_test.socket, "create_connection", lambda *a, **k: Connection())
    run = Run(tmp_path, _tools(model_info={"path": "C:/work/house.skp"}))
    process = SimpleNamespace(poll=lambda: None)
    with pytest.raises(live_test.SketchUpIsOpen, match="house.skp"):
        live_test._wait_for(run, tmp_path / "livetest_start.skp", process)


def test_the_installed_plugin_is_compared_with_the_source(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert "NOT the same" in live_test.compare_plugin("2025")
    source = live_test.Path(live_test.__file__).resolve().parents[3] / "ruby_plugin"
    target = tmp_path / "SketchUp" / "SketchUp 2025" / "SketchUp" / "Plugins"
    for file in source.rglob("*.rb"):
        copy = target / file.relative_to(source)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(file.read_bytes().replace(b"\r\n", b"\n"))
    assert live_test.compare_plugin("2025") == "the same as in the source folder"
    with copy.open("ab") as changed:
        changed.write(b"# changed")
    assert copy.name in live_test.compare_plugin("2025")


def test_the_command_says_what_was_not_tested(monkeypatch, tmp_path, capsys):
    from su_mcp_bridge.cli import sb

    monkeypatch.setattr(
        live_test.lifecycle, "installed_sketchup", lambda v: "x" if v == "2025" else None
    )
    result = {"passed": False, "results": [], "questions": [], "tools_missed": ["undo"]}
    result |= {"plugin": "the same", "report": "report.html"}
    monkeypatch.setattr(live_test, "live_test", lambda *a, **k: result)
    args = SimpleNamespace(out=str(tmp_path), version=None, keep_open=False, json=False)
    with pytest.raises(SystemExit) as stop:
        sb.cmd_livetest(args)
    assert stop.value.code == 1
    said = capsys.readouterr().out
    assert "SketchUp 2026 was not tested." in said
    assert "NOT PASSED" in said
    assert "undo" in said
