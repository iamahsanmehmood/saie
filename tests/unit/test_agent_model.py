"""Which model `saie agent` uses, and what it says when the model cannot answer."""

from __future__ import annotations

import importlib
import json
import pathlib
import re
import sys
import types
from collections.abc import Iterator
from typing import Any

import pytest

from su_mcp_bridge.core import config as config_mod

ROOT = pathlib.Path(__file__).parents[2]
AGENT = "su_mcp_bridge.api_agent.agent"
DEFAULT = config_mod.AgentsConfig.default_anthropic_model


class NotFoundError(Exception):
    pass


def _block(kind: str, **fields: Any) -> types.SimpleNamespace:
    return types.SimpleNamespace(type=kind, **fields)


@pytest.fixture
def agent_mod(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> Iterator[Any]:
    """The agent with a stand-in for the anthropic package, which the tests do not need."""
    sdk = types.ModuleType("anthropic")
    sdk.NotFoundError = NotFoundError
    sdk.asked = []
    sdk.answers = []

    class Anthropic:
        def __init__(self, api_key: str):
            self.api_key = api_key
            self.messages = self

        def create(self, **request: Any) -> Any:
            sdk.asked.append({**request, "messages": list(request["messages"])})
            answer = sdk.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return types.SimpleNamespace(stop_reason=answer[0], content=answer[1])

    sdk.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.delitem(sys.modules, AGENT, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from the environment")
    monkeypatch.setenv("SAIE_CONFIG", str(tmp_path / "saie.toml"))
    (tmp_path / "saie.toml").write_text("", encoding="utf-8")
    config_mod.get_config(reload=True)
    module = importlib.import_module(AGENT)
    module.sdk = sdk
    yield module
    monkeypatch.undo()
    sys.modules.pop(AGENT, None)
    config_mod.get_config(reload=True)


def _setting(tmp_path: pathlib.Path, name: str) -> None:
    text = f'[agents]\ndefault_anthropic_model = "{name}"\n'
    (tmp_path / "saie.toml").write_text(text, encoding="utf-8")
    config_mod.get_config(reload=True)


def test_the_model_is_a_setting(
    agent_mod: Any, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    assert agent_mod.BuilderAgent(verbose=False).model == DEFAULT
    _setting(tmp_path, "from-the-file")
    assert agent_mod.BuilderAgent(verbose=False).model == "from-the-file"
    assert agent_mod.BuilderAgent(model="given", verbose=False).model == "given"
    monkeypatch.setenv("SAIE_AGENTS_DEFAULT_ANTHROPIC_MODEL", "from-the-environment")
    config_mod.get_config(reload=True)
    assert agent_mod.BuilderAgent(verbose=False).model == "from-the-environment"


def test_the_old_default_in_a_copied_file(
    agent_mod: Any, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
):
    old = "claude-sonnet-4-5-20250929"
    _setting(tmp_path, old)
    assert agent_mod.BuilderAgent(verbose=False).model == DEFAULT
    assert old in capsys.readouterr().out
    # Named on purpose, it is used
    assert agent_mod.BuilderAgent(model=old, verbose=False).model == old


def test_the_same_default_everywhere():
    for path in ("saie.toml", "ruby_plugin/su_mcp_bridge/config.rb", "docs/CONFIGURATION.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        assert re.findall(r"default_anthropic_model\W+(?:string\W+)?(claude-[\w-]+)", text) == [
            DEFAULT
        ], path


def test_a_given_key_is_used(agent_mod: Any):
    assert agent_mod.BuilderAgent(api_key="given", verbose=False).client.api_key == "given"
    assert agent_mod.BuilderAgent(verbose=False).client.api_key == "from the environment"


def test_a_model_that_does_not_exist(
    agent_mod: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from su_mcp_bridge.cli import sb

    agent_mod.sdk.answers = [NotFoundError("404")]
    monkeypatch.setattr("sys.argv", ["saie", "agent", "-m", "claude-gone", "Build a wall"])
    with pytest.raises(SystemExit) as stop:
        sb.main()
    assert stop.value.code == 1
    said = capsys.readouterr().err
    assert "claude-gone" in said and "default_anthropic_model" in said


@pytest.mark.parametrize(
    ("reason", "words"),
    [("max_tokens", "cut off"), ("refusal", "declined"), ("something_new", "something_new")],
)
def test_an_answer_that_ends_early_says_so(agent_mod: Any, reason: str, words: str):
    agent_mod.sdk.answers = [(reason, [_block("text", text="The wall")])]
    said = agent_mod.BuilderAgent(verbose=False).chat("Build a wall")
    assert said.startswith("The wall") and words in said


def test_tools_run_and_thinking_goes_back_unchanged(
    agent_mod: Any, monkeypatch: pytest.MonkeyPatch
):
    """Current models refuse a conversation in which their thinking was changed or left out."""
    turn = [
        _block("thinking", thinking="", signature="s"),
        _block("tool_use", id="t1", name="scene_summary", input={}),
    ]
    agent_mod.sdk.answers = [("tool_use", turn), ("end_turn", [_block("text", text="Done.")])]
    agent = agent_mod.BuilderAgent(verbose=False)
    monkeypatch.setattr(agent, "_execute_tool", lambda name, _input: json.dumps({"ran": name}))
    assert agent.chat("What is there?") == "Done."
    first, second = agent_mod.sdk.asked
    assert first["max_tokens"] >= 16_000
    assert second["messages"][1]["content"] is turn
    assert second["messages"][2]["content"][0]["tool_use_id"] == "t1"
    assert {k: v for k, v in first.items() if k != "messages"} == {
        k: v for k, v in second.items() if k != "messages"
    }
