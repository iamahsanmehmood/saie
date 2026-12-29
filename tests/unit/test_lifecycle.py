"""Where `saie sketchup start` looks for SketchUp. Nothing is started here."""

from __future__ import annotations

import pathlib

import pytest

from su_mcp_bridge.cli import sb
from su_mcp_bridge.core import lifecycle


@pytest.fixture
def programs(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """An empty Program Files folder, and nothing in the registry or the environment."""
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "x86"))
    monkeypatch.delenv("SKETCHUP_EXE", raising=False)
    monkeypatch.setattr(lifecycle, "winreg", None)
    return tmp_path


def _install(folder: pathlib.Path) -> pathlib.Path:
    folder.mkdir(parents=True)
    exe = folder / "SketchUp.exe"
    exe.touch()
    return exe


@pytest.mark.parametrize("inner", ["SketchUp", "."])
def test_both_places_are_found(programs: pathlib.Path, inner: str):
    exe = _install(programs / "SketchUp" / "SketchUp 2025" / inner)
    assert lifecycle.find_sketchup_exe() == exe


def test_2025_goes_before_2024(programs: pathlib.Path):
    _install(programs / "SketchUp" / "SketchUp 2024")
    exe = _install(programs / "x86" / "SketchUp" / "SketchUp 2025" / "SketchUp")
    assert lifecycle.find_sketchup_exe() == exe


def test_own_path_goes_first(programs: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    _install(programs / "SketchUp" / "SketchUp 2025" / "SketchUp")
    own = _install(programs / "my tools")
    monkeypatch.setenv("SKETCHUP_EXE", str(own))
    assert lifecycle.find_sketchup_exe() == own
    monkeypatch.setenv("SKETCHUP_EXE", str(programs / "gone.exe"))
    with pytest.raises(lifecycle.SketchUpNotFound, match="SKETCHUP_EXE is set to .*gone.exe"):
        lifecycle.find_sketchup_exe()


def test_the_registry_folder_is_searched(programs: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    exe = _install(programs / "elsewhere" / "SketchUp")
    monkeypatch.setattr(
        lifecycle,
        "_registry_folders",
        lambda version: [programs / "elsewhere"] * (version == "2025"),
    )
    assert lifecycle.find_sketchup_exe() == exe


@pytest.mark.parametrize("action", ["start", "restart"])
def test_the_message_names_the_places(
    programs: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    action: str,
):
    def never(*args, **kwargs):
        raise AssertionError("nothing may be closed or started")

    monkeypatch.setattr(lifecycle, "close_sketchup", never)
    monkeypatch.setattr(lifecycle.subprocess, "Popen", never)
    monkeypatch.setattr("sys.argv", ["saie", "sketchup", action])
    with pytest.raises(SystemExit) as stop:
        sb.main()
    assert stop.value.code == 1
    text = capsys.readouterr().err
    folder = programs / "SketchUp" / "SketchUp 2025"
    for exe in (folder / "SketchUp" / "SketchUp.exe", folder / "SketchUp.exe"):
        assert str(exe) in text
    assert "SKETCHUP_EXE" in text


@pytest.mark.parametrize("answers", [True, False])
def test_start_says_whether_sketchup_is_ready(
    programs: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: bool,
):
    """Without a file SketchUp stops at its Welcome window, and no plugin runs there yet."""
    exe = _install(programs / "SketchUp" / "SketchUp 2025" / "SketchUp")
    started = []

    class Process:
        pid = 7

        def __init__(self, command: list[str]):
            started.append(command)

    monkeypatch.setattr(lifecycle.subprocess, "Popen", Process)
    monkeypatch.setattr(lifecycle, "_wait_for_bridge_connection", lambda timeout=0: answers)
    monkeypatch.setattr("sys.argv", ["saie", "sketchup", "start"])
    if answers:
        sb.main()
    else:
        with pytest.raises(SystemExit) as stop:
            sb.main()
        assert stop.value.code == 1
    said = capsys.readouterr()
    assert started == [[str(exe)]]
    assert "Welcome window" in said.out
    assert ("PID 7" in said.out) is answers
    assert ("does not answer yet" in said.err) is not answers


UNSAVED = {
    "status": "unsaved_changes",
    "path": "house.skp",
    "error": "house.skp ... discard_changes",
}


class Plugin:
    """Stands in for the plugin: refuses while there are unsaved changes, as lifecycle.rb does."""

    def __init__(self, **_kwargs: object):
        self.asked: list[tuple[str, dict]] = []

    def connect(self) -> None: ...

    def disconnect(self) -> None: ...

    def send_request(self, method: str, params: dict | None = None, **_kwargs: object) -> dict:
        self.asked.append((method, params or {}))
        return {"status": "done"} if (params or {}).get("discard_changes") is True else UNSAVED


@pytest.fixture
def plugin(programs: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> Plugin:
    from su_mcp_bridge.mcp_server import server
    from su_mcp_bridge.transport import ws_client

    _install(programs / "SketchUp" / "SketchUp 2025" / "SketchUp")
    one = Plugin()
    monkeypatch.setattr(ws_client, "SketchUpWSClient", lambda **_kwargs: one)
    monkeypatch.setattr(server, "_get_client", lambda: one)
    monkeypatch.setattr(lifecycle.time, "sleep", lambda _seconds: None)
    return one


COMMANDS = [
    (["new"], "lifecycle.new"),
    (["open", "b.skp"], "lifecycle.open"),
    (["sketchup", "stop"], "lifecycle.close"),
    (["sketchup", "restart"], "lifecycle.close"),
]


@pytest.mark.parametrize(("words", "method"), COMMANDS)
def test_unsaved_changes_stop_the_command(
    plugin: Plugin,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    words: list[str],
    method: str,
):
    def never(*args: object, **kwargs: object):
        raise AssertionError("nothing may be started")

    monkeypatch.setattr(lifecycle.subprocess, "Popen", never)
    monkeypatch.setattr("sys.argv", ["saie", *words])
    with pytest.raises(SystemExit) as stop:
        sb.main()
    assert stop.value.code == 1
    text = capsys.readouterr().err
    assert "house.skp" in text and "--discard-changes" in text and "saie save" in text
    assert [m for m, _ in plugin.asked] == [method]
    assert plugin.asked[0][1]["discard_changes"] is False


@pytest.mark.parametrize(("words", "method"), COMMANDS)
def test_changes_are_given_up_only_when_asked(
    plugin: Plugin, monkeypatch: pytest.MonkeyPatch, words: list[str], method: str
):
    monkeypatch.setattr(lifecycle, "start_sketchup", lambda *a, **k: None)
    answers = iter([True, False, True])  # Still open, then gone, then the new one
    monkeypatch.setattr(lifecycle, "bridge_is_up", lambda: next(answers))
    monkeypatch.setattr("sys.argv", ["saie", *words, "--discard-changes"])
    sb.main()
    assert [(m, p["discard_changes"]) for m, p in plugin.asked] == [(method, True)]


def test_restart_starts_nothing_while_sketchup_is_open(
    plugin: Plugin, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(lifecycle, "start_sketchup", lambda *a, **k: pytest.fail("started"))
    monkeypatch.setattr(lifecycle, "bridge_is_up", lambda: True)
    clock = iter(range(0, 1000, 10))
    monkeypatch.setattr(lifecycle.time, "time", lambda: next(clock))
    result = lifecycle.restart_sketchup(discard_changes=True)
    assert result["restarted"] is False
    assert "did not close" in result["close_result"]["error"]


def test_the_mcp_tools_pass_the_refusal_on(plugin: Plugin):
    from su_mcp_bridge.mcp_server import server

    assert "unsaved_changes" in server.new_file()
    assert "unsaved_changes" in server.open_file("b.skp")
    assert "done" in server.new_file(discard_changes=True)
    assert "done" in server.open_file("b.skp", discard_changes=True)
    assert [p.get("discard_changes") for _, p in plugin.asked] == [False, False, True, True]
