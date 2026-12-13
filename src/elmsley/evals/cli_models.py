"""Backends that run a cloud model through its command-line tool.

These give the evals a reference point: when a frontier model also fails a case,
the case, grader or prompt is the likelier problem. Elms itself uses them only
through the opt-in model router (model_router.py), never by default.

Model IDs (`elms eval --model ...`):

- `claude` or `claude:MODEL`: Claude Code, on its own stored sign-in (a Claude plan)
- `codex` or `codex:MODEL`: Codex CLI, signed in with a ChatGPT plan
- `gemini` or `gemini:MODEL`: Gemini CLI, signed in with a Google account
- `llm:MODEL`: Simon Willison's `llm`, with whatever keys it has

Each turn sends the whole conversation as text. The model calls Elms's tools the
same way prompt-injected local models do, with `<tool_call>` blocks, and its own
tools are turned off where the CLI allows it. These send the prompt off the
machine, so evals run them only on synthetic fixture cases, never with `--live`.

Claude Code runs without ANTHROPIC_API_KEY, ANTHROPIC_BASE_URL or any CLAUDE*
variables, so it uses its own stored sign-in (the plan), not an API key or the
settings of a Claude Code session that happens to be running the eval.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from elmsley.model import _TOOL_INJECTION_PROMPT, GenerationStats, _parse_tool_calls
from elmsley.types import Message, Role

PREFIXES = ("claude", "codex", "gemini", "llm")

_CODEX_APP_BIN = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
TIMEOUT_S = 600
# As invoked here the CLIs return only text, no token usage, so traces estimate
# it from the length of the text Elms sends and receives. The CLI's own system
# prompt, tool definitions and any hidden reasoning tokens are not counted, so
# both input and output estimates are lower bounds.
CHARS_PER_TOKEN = 4

_INSTRUCTIONS = """\
You are the model behind Elms, a personal assistant. Elms's system prompt, its tools
and the conversation so far are given here. Write ONLY Elms's next message: either
one or more <tool_call> blocks, or the final reply to the user. Do not use any tools
of your own, run commands or read files; Elms's tools are the only ones that exist."""


def is_cli_model(model_id: str | None) -> bool:
    return bool(model_id) and model_id.split(":", 1)[0] in PREFIXES


def render(messages: list[Message], tools: list[dict]) -> tuple[str, str]:
    """(system, conversation) as plain text for a model with no chat template here."""
    system_parts: list[str] = []
    turns: list[str] = []
    for m in messages:
        if m.role == Role.SYSTEM:
            system_parts.append(m.content)
        elif m.role == Role.USER:
            turns.append(f"### User\n{m.content}")
        elif m.role == Role.ASSISTANT:
            calls = "\n".join(
                "<tool_call>\n"
                + json.dumps({"name": tc.name, "arguments": tc.arguments})
                + "\n</tool_call>"
                for tc in m.tool_calls
            )
            body = "\n".join(p for p in (m.content, calls) if p)
            turns.append(f"### Elms\n{body}")
        elif m.role == Role.TOOL:
            turns.append(f"### Tool result\n<tool_result>\n{m.content}\n</tool_result>")
    system = "\n\n".join(system_parts)
    if tools:
        system += _TOOL_INJECTION_PROMPT.format(schemas=json.dumps(tools, indent=2))
    conversation = "\n\n".join(turns) + "\n\n### Elms\n"
    return system, conversation


def _codex_bin() -> str:
    return os.environ.get("ELMS_CODEX_BIN") or shutil.which("codex") or _CODEX_APP_BIN


_GEMINI_TASK = "Write Elms's next message, as instructed above."


def command(model_id: str, system: str, workdir: Path,
            gemini_task: str = _GEMINI_TASK) -> tuple[list[str], bool]:
    """(argv, system_in_stdin): the command, and whether `system` must go in stdin.
    `gemini_task` is the one-line `-p` instruction Gemini's CLI needs to run headless."""
    kind, _, model = model_id.partition(":")
    if kind == "claude":
        argv = ["claude", "-p", "--tools", "", "--no-session-persistence",
                "--strict-mcp-config", "--setting-sources", "",
                "--disable-slash-commands", "--system-prompt", system]
        if model:
            argv += ["--model", model]
        return argv, False
    if kind == "codex":
        argv = [_codex_bin(), "exec", "--ephemeral", "--skip-git-repo-check",
                "--ignore-user-config", "--ignore-rules", "--sandbox", "read-only",
                "--color", "never", "-C", str(workdir),
                "-o", str(workdir / "reply.txt")]
        if model:
            argv += ["-m", model]
        return argv + ["-"], True
    if kind == "gemini":
        argv = ["gemini", "-p", gemini_task]
        if model:
            argv += ["-m", model]
        return argv, True
    if kind == "llm":
        if not model:
            raise ValueError("llm needs a model: llm:MODEL")
        return ["llm", "-m", model, "--no-log", "-s", system], False
    raise ValueError(f"Unknown CLI model {model_id!r}; use one of {', '.join(PREFIXES)}")


def child_env(kind: str = "claude") -> dict[str, str]:
    """For Claude Code: the environment without API-key or parent-session overrides."""
    if kind != "claude":
        return dict(os.environ)
    return {
        k: v for k, v in os.environ.items()
        if not k.startswith(("ANTHROPIC_", "CLAUDE"))
    }


async def _run(argv: list[str], stdin: str, workdir: Path) -> str:
    name = Path(argv[0]).name
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=workdir, env=child_env(name),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode()), TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode != 0:
        # Keep the message, not a stack trace: "session expired" is what matters.
        lines = [ln.strip() for ln in (err or out).decode(errors="replace").splitlines()]
        lines = [ln for ln in lines if ln and not ln.startswith("at ")]
        errors = [ln for ln in lines if "error" in ln.lower()] or lines
        raise RuntimeError(f"{name} exited {proc.returncode}: {' | '.join(errors[-3:])[:500]}")
    return out.decode(errors="replace")


async def generate_response(
    messages: list[Message],
    tools: list[dict],
    model_id: str | None = None,
    on_token: Callable[[str], None] | None = None,
    on_generation: Callable[[GenerationStats], None] | None = None,
    **_: Any,
) -> Message:
    """Drop-in for elmsley.model.generate_response, for CLI model IDs."""
    assert model_id and is_cli_model(model_id)
    started = time.perf_counter()
    system, conversation = render(messages, tools)
    with tempfile.TemporaryDirectory(prefix="elms-eval-") as tmp:
        workdir = Path(tmp)
        try:
            argv, system_in_stdin = command(model_id, system, workdir)
            stdin = (
                f"{_INSTRUCTIONS}\n\n## Elms's system prompt\n\n{system}\n\n"
                f"## Conversation\n\n{conversation}"
                if system_in_stdin
                else f"{_INSTRUCTIONS}\n\n## Conversation\n\n{conversation}"
            )
            raw = await _run(argv, stdin, workdir)
            reply = workdir / "reply.txt"
            if reply.is_file():  # codex writes only its last message here
                raw = reply.read_text()
        except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
            return Message(role=Role.ASSISTANT,
                           content=f"[Error: model generation failed: {exc}]", tool_calls=[])
    content, tool_calls = _parse_tool_calls(raw)
    if on_generation:
        # No streaming, so there is no first token: ttft_s carries the whole call,
        # which tracing records as elms.call_s because tokens_estimated is set.
        on_generation(GenerationStats(
            cold_start=False,
            ttft_s=round(time.perf_counter() - started, 4),
            prefill_s=None,
            decode_s=0.0,
            prompt_tokens=math.ceil(len(system + conversation) / CHARS_PER_TOKEN),
            reused_tokens=0,
            generated_tokens=math.ceil(len(raw) / CHARS_PER_TOKEN),
            tokens_estimated=True,
        ))
    if on_token and content:
        on_token(content)
    return Message(role=Role.ASSISTANT, content=content, tool_calls=tool_calls)


# Tells tracing this backend leaves the machine (see elmsley.tracing.provider_of).
generate_response.elms_provider = "cli"  # type: ignore[attr-defined]


async def complete(model_id: str, system: str, prompt: str) -> str:
    """One plain completion: `system` as the system prompt and `prompt` as the user's
    message, with no Elms framing. Used by the eval judge as a cloud reference."""
    if not is_cli_model(model_id):
        raise ValueError(f"Not a CLI model: {model_id!r}")
    with tempfile.TemporaryDirectory(prefix="elms-judge-") as tmp:
        workdir = Path(tmp)
        argv, system_in_stdin = command(
            model_id, system, workdir,
            gemini_task="Grade the answer as instructed above. Reply with the JSON line only.")
        stdin = f"{system}\n\n{prompt}" if system_in_stdin else prompt
        raw = await _run(argv, stdin, workdir)
        reply = workdir / "reply.txt"
        if reply.is_file():  # codex writes only its last message here
            raw = reply.read_text()
    return raw
