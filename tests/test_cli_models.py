"""Eval-only CLI model backends, with the command stubbed out."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from elmsley import model as model_mod
from elmsley.config import ElmsleyConfig
from elmsley.evals import cli_models
from elmsley.evals.cases import load_cases
from elmsley.evals.cli import main as eval_main
from elmsley.evals.runner import run_case
from elmsley.types import Message, Role, ToolCall

NOW = datetime(2026, 12, 9, 10, 0)


def test_is_cli_model():
    assert cli_models.is_cli_model("claude")
    assert cli_models.is_cli_model("claude:opus")
    assert cli_models.is_cli_model("codex")
    assert cli_models.is_cli_model("llm:gpt-6.1")
    assert not cli_models.is_cli_model("mlx-community/Qwen3.5-4B-4bit")
    assert not cli_models.is_cli_model("mlx-community/Qwen3.5-4B-4bit")
    assert not cli_models.is_cli_model(None)


def test_render_shows_tools_calls_and_results():
    msgs = [
        Message(role=Role.SYSTEM, content="You are Elms."),
        Message(role=Role.USER, content="What's on today?"),
        Message(role=Role.ASSISTANT, content="",
                tool_calls=[ToolCall(id="1", name="list_events", arguments={"days": 1})]),
        Message(role=Role.TOOL, content="10:00 Standup", tool_call_id="1"),
    ]
    tools = [{"type": "function", "function": {"name": "list_events"}}]
    system, convo = cli_models.render(msgs, tools)
    assert system.startswith("You are Elms.") and '"name": "list_events"' in system
    assert '{"name": "list_events", "arguments": {"days": 1}}' in convo
    assert "<tool_result>\n10:00 Standup\n</tool_result>" in convo
    assert convo.endswith("### Elms\n")


def test_claude_command_turns_off_tools_and_picks_model(tmp_path):
    argv, in_stdin = cli_models.command("claude:sonnet", "sys", tmp_path)
    assert argv[:2] == ["claude", "-p"] and not in_stdin
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--system-prompt") + 1] == "sys"
    assert argv[-2:] == ["--model", "sonnet"]
    assert "--model" not in cli_models.command("claude", "sys", tmp_path)[0]


@pytest.mark.parametrize("model_id", ["codex", "codex:gpt-6.1", "gemini:gemini-3-pro",
                                      "llm:gpt-6.1"])
def test_other_commands_build(model_id, tmp_path):
    argv, _ = cli_models.command(model_id, "sys", tmp_path)
    if ":" in model_id:
        assert model_id.split(":", 1)[1] in argv


def test_llm_needs_a_model(tmp_path):
    with pytest.raises(ValueError):
        cli_models.command("llm", "sys", tmp_path)


def test_child_env_drops_api_key_and_session_vars(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://proxy.invalid")
    monkeypatch.setenv("ANTHROPIC_MODEL", "some-model")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")
    monkeypatch.setenv("HOME_TEST_VAR", "kept")
    assert "ANTHROPIC_API_KEY" in cli_models.child_env("codex")
    env = cli_models.child_env("claude")
    assert not {"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
                "CLAUDECODE", "CLAUDE_CODE_SESSION_ID"} & env.keys()
    assert env["HOME_TEST_VAR"] == "kept"


async def test_run_case_uses_the_cli_backend(monkeypatch):
    replies = iter([
        '<tool_call>\n{"name": "add_todo", "arguments": {"title": "Buy milk"}}\n</tool_call>',
        "Added 'Buy milk' to your list.",
    ])
    seen: list[str] = []

    async def fake_run(argv, stdin, workdir):
        seen.append(stdin)
        return next(replies)

    monkeypatch.setattr(cli_models, "_run", fake_run)

    async def no_local(*a, **kw):
        raise AssertionError("local model must not run")

    monkeypatch.setattr("elmsley.agent.generate_response", no_local)
    [case] = load_cases(ids=["r4_low_stakes_write"])
    r = await run_case(case, ElmsleyConfig(model_id="claude:test"), now=NOW)
    assert r.passed, r.checks
    assert len(seen) == 2 and "<tool_result>" in seen[1]


async def test_cli_failure_is_a_failed_run(monkeypatch):
    async def fail(argv, stdin, workdir):
        raise RuntimeError("claude exited 1: not signed in")

    monkeypatch.setattr(cli_models, "_run", fail)
    [case] = load_cases(ids=["r4_low_stakes_write"])
    r = await run_case(case, ElmsleyConfig(model_id="claude"), now=NOW)
    assert not r.passed and "not signed in" in r.error


def test_cloud_model_from_config_is_refused(monkeypatch, capsys):
    from elmsley.evals import cli as eval_cli

    monkeypatch.setattr(eval_cli, "load_config", lambda: ElmsleyConfig(model_id="claude"))
    assert eval_main([]) == 1
    assert "--model" in capsys.readouterr().err


def test_live_refuses_cli_models(capsys):
    assert eval_main(["--model", "claude", "--live"]) == 1
    assert "cloud" in capsys.readouterr().err


def test_finetune_routed_by_config_model_type(tmp_path: Path):
    bolt = tmp_path / "NVIDIA-Nemotron-3.5-Bolt-E4B-4bit"
    bolt.mkdir()
    (bolt / "config.json").write_text(json.dumps({"model_type": "gemma4"}))
    other = tmp_path / "some-qwen"
    other.mkdir()
    (other / "config.json").write_text(json.dumps({"model_type": "qwen3_5"}))
    assert model_mod._is_gemma4(str(bolt))
    assert not model_mod._is_gemma4(str(other))
    assert not model_mod._is_gemma4(str(tmp_path / "missing"))
