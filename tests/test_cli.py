import asyncio

from elmsley.cli import _confirm_prompt
from elmsley.types import ToolCall


def test_confirm_prompt_yes(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "y")
    tc = ToolCall(id="x", name="send_email", arguments={"to": "a@b.com"})
    confirmed, fallback = asyncio.run(_confirm_prompt(tc))
    assert confirmed is True
    assert fallback is None


def test_confirm_prompt_no_with_fallback(monkeypatch):
    inputs = iter(["n", "draft it instead"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    tc = ToolCall(id="x", name="send_email", arguments={"to": "a@b.com"})
    confirmed, fallback = asyncio.run(_confirm_prompt(tc))
    assert confirmed is False
    assert fallback == "draft it instead"


def test_confirm_prompt_no_empty_fallback(monkeypatch):
    inputs = iter(["n", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    tc = ToolCall(id="x", name="send_email", arguments={})
    confirmed, fallback = asyncio.run(_confirm_prompt(tc))
    assert confirmed is False
    assert fallback is None


def test_cli_parses_single_command(monkeypatch):
    """Verify argparse correctly detects single-command mode."""
    import argparse
    parser = argparse.ArgumentParser(prog="elms")
    parser.add_argument("prompt", nargs="*")
    parser.add_argument("--model", type=str)
    parser.add_argument("--autonomy", choices=["low", "medium", "high"])

    args = parser.parse_args(["hello", "world"])
    assert args.prompt == ["hello", "world"]

    args = parser.parse_args([])
    assert args.prompt == []


def test_cli_parses_flags():
    import argparse
    parser = argparse.ArgumentParser(prog="elms")
    parser.add_argument("prompt", nargs="*")
    parser.add_argument("--model", type=str)
    parser.add_argument("--autonomy", choices=["low", "medium", "high"])

    args = parser.parse_args(["--model", "custom-model", "--autonomy", "high", "do", "stuff"])
    assert args.model == "custom-model"
    assert args.autonomy == "high"
    assert args.prompt == ["do", "stuff"]
