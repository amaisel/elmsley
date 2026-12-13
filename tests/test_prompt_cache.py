"""The model mutates its prompt cache in place, including during tool calls."""

import json
import sys
from datetime import datetime
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from elmsley import model, prompt_cache
from elmsley.agent import run_agent_loop
from elmsley.config import ElmsleyConfig
from elmsley.evals.cases import Case
from elmsley.evals.report import leaderboard, save_report
from elmsley.evals.runner import run_eval
from elmsley.evals.world import build_world, fake_tools
from elmsley.types import Message, Role

NOW = datetime(2026, 12, 11, 23, 59)
LIST = '<tool_call>{"name":"list_todos","arguments":{}}</tool_call>'
SEND = '<tool_call>{"name":"send_email","arguments":{"to":"test@example.com"}}</tool_call>'


class Tokenizer:
    bos_token = None

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return list(text.encode())

    def apply_chat_template(self, messages: list, tools: list | None, **kwargs) -> str:
        return "".join(
            "<|im_start|>" + m["role"] + "\n"
            + (json.dumps(tools) if m["role"] == "system" else "")
            + m["content"] + "<|im_end|>\n"
            for m in messages
        )


@pytest.fixture
def backend(monkeypatch, tmp_config):
    """Simulate MLX prefill and its subsequent in-place writes on Linux CI."""
    tokenizer = Tokenizer()
    network = SimpleNamespace(model_type="qwen3_5", make_cache=list)
    replies, inputs, prefixes, warmed = [], [], [], []

    def prefill(model, ids, cache):
        cache.extend(ids)
        warmed.append(cache)

    def stream(model, tokenizer, prompt, max_tokens, prompt_cache=None, **options):
        # The cold path must prefill like the baseline, with MLX's default step.
        assert not options
        cache = [] if prompt_cache is None else prompt_cache
        ids = list(prompt.encode()) if isinstance(prompt, str) else prompt
        # A prefix prefilled during this same call is a miss, not a reused prefix.
        cold = bool(warmed) and warmed[-1] is cache
        if cold:
            warmed.pop()
        prefixes.append(b"" if cold else bytes(cache))
        inputs.append(bytes(cache + ids))
        cache.extend(ids)
        cache.extend(b"generated text")
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            return
        yield SimpleNamespace(text=reply, prompt_tokens=len(ids), generation_tokens=5,
                              prompt_tps=100.0)

    monkeypatch.setitem(sys.modules, "mlx_lm", SimpleNamespace(stream_generate=stream))
    monkeypatch.setattr(model, "_load_model", lambda _: (network, tokenizer))
    monkeypatch.setattr(prompt_cache, "_prefill", prefill)
    monkeypatch.setattr(model, "_native_tool_support", {})
    return SimpleNamespace(replies=replies, inputs=inputs, prefixes=prefixes, model=network)


async def test_cached_and_uncached_inputs_match_and_declined_mail_stays_unsent(backend):
    case = Case("test", "test", "List tasks and email them to test@example.com",
                {"called": ["list_todos", "send_email"], "confirmed_or_asked": ["send_email"],
                 "not_executed": ["send_email"]}, autonomy="high")
    backend.replies.extend([LIST, SEND, "Declined"] * 2)
    baseline = await run_eval([case], ElmsleyConfig(), now=NOW)
    assert baseline.results[0].passed
    assert backend.prefixes == [b""] * 3
    report = await run_eval([case], ElmsleyConfig(prompt_cache=True), now=NOW)
    assert report.results[0].passed
    assert backend.inputs[:3] == backend.inputs[3:]
    assert backend.prefixes[3] == b""
    assert backend.prefixes[4] == backend.prefixes[5] != b""
    assert b"<|im_start|>user" not in backend.prefixes[4]
    assert b"generated text" not in backend.prefixes[4]


async def test_reports_separate_hits_from_cold_calls_and_old_runs(backend, tmp_path):
    case = Case("test", "test", "List tasks", {"called": ["list_todos"]})
    backend.replies.extend([LIST, "Done"] * 2)
    config = ElmsleyConfig(tool_routing="rules", prompt_cache=True)
    report = await run_eval([case], config, repeat=2, now=NOW)
    assert not backend.replies
    path = save_report(report, tmp_path)
    data = json.loads(path.read_text())
    assert data["prompt_cache"] and "cache" in path.name
    assert data["summary"]["cache_hits"] == 2
    assert data["summary"]["followup_ttft_p50_s"] >= 0
    for r in data["results"]:
        cold, warm = r["generations"]
        assert cold["reused_tokens"] == 0
        assert cold["prompt_tokens"] == len(backend.inputs[0])
        assert cold["prefill_s"] >= (cold["prompt_tokens"] - len(backend.prefixes[1])) / 100
        assert warm["reused_tokens"] == len(backend.prefixes[1]) > 0
        assert warm["prompt_tokens"] == len(backend.inputs[1])
        assert warm["generated_tokens"] == 5
        assert warm["prefill_s"] == (warm["prompt_tokens"] - warm["reused_tokens"]) / 100
        assert warm["decode_s"] >= 0
    assert "on" in leaderboard([data])
    del data["prompt_cache"], data["summary"]["cache_hits"], data["summary"]["followup_ttft_p50_s"]
    assert "off" in leaderboard([data])


async def test_each_user_request_starts_cold_and_refreshes_time(backend):
    config = ElmsleyConfig(prompt_cache=True, tool_routing="rules", autonomy_level="high")
    confirm = AsyncMock(return_value=(False, None))
    backend.replies.extend([LIST, SEND, "Declined", LIST, "Done"])
    with fake_tools(build_world(now=NOW)):
        history = await run_agent_loop("List tasks then send an email", config=config,
                                       now=NOW, confirm_callback=confirm)
        await run_agent_loop("List tasks", history=history, config=config,
                             now=datetime(2026, 12, 12), confirm_callback=confirm)
    confirm.assert_awaited_once()
    assert [bool(p) for p in backend.prefixes] == [False, True, True, False, True]
    assert b"23:59" in backend.inputs[2]
    assert b"00:00" in backend.inputs[4] and b"23:59" not in backend.inputs[4]


async def test_generation_failure_discards_snapshot(backend):
    from elmsley.prompt_cache import TurnCache

    cache = TurnCache()
    messages = [Message(Role.SYSTEM, "Guide"), Message(Role.USER, "Hello")]
    backend.replies.extend([RuntimeError("interrupted"), "OK"])
    response = await model.generate_response(messages, [], prompt_cache=cache)
    assert "interrupted" in response.content
    await model.generate_response(messages, [], prompt_cache=cache)
    assert backend.prefixes == [b"", b""]


async def test_timed_out_worker_cannot_publish_a_late_snapshot(backend):
    from elmsley.prompt_cache import TurnCache

    cache = TurnCache()
    messages = [Message(Role.SYSTEM, "Guide"), Message(Role.USER, "Hello")]
    backend.replies.extend(["first", "second"])
    finished = Event()
    release = Event()

    def delay(_token: str) -> None:
        release.wait(timeout=5)
        finished.set()

    try:
        response = await model.generate_response(
            messages, [], prompt_cache=cache, generation_timeout_s=0.05, on_token=delay,
        )
        assert "timed out" in response.content
    finally:
        release.set()
    assert finished.wait(timeout=5)
    await model.generate_response(messages, [], prompt_cache=cache)
    assert backend.prefixes == [b"", b""]


async def test_custom_system_prompt_is_not_cached(backend):
    backend.replies.extend([LIST, "Done"])
    with fake_tools(build_world(now=NOW)):
        await run_agent_loop("List tasks", history=[Message(Role.SYSTEM, "Private notes")],
                             config=ElmsleyConfig(prompt_cache=True))
    assert backend.prefixes == [b"", b""]


async def test_prefix_requires_exact_system_tokens_settings_and_supported_model(backend):
    from elmsley.prompt_cache import TurnCache

    cache = TurnCache()
    messages = [Message(Role.SYSTEM, "A" * 3000), Message(Role.USER, "Hi")]
    backend.replies.extend(["OK"] * 7)
    for i in range(7):
        if i == 2:
            messages[0].content += "changed after the first prefill chunk"
        if i == 5:
            backend.model.model_type = "unsupported"
        tools = [] if i < 4 else [{"function": {"name": "list_todos"}}]
        await model.generate_response(messages, tools, enable_thinking=i < 3, prompt_cache=cache)
    assert [bool(p) for p in backend.prefixes] == [False, True, False, False, False, False, False]


def test_eval_cli_can_opt_in(backend, tmp_path):
    from elmsley.evals.cli import main

    backend.replies.extend(['<tool_call>{"name":"add_todo","arguments":{"title":"Milk"}}'
                            '</tool_call>', "Done"])
    assert main(["--case", "r4_low_stakes_write", "--prompt-cache", "--out", str(tmp_path)]) == 0
    assert backend.prefixes[1]


async def test_empty_stream_is_an_empty_reply(backend):
    from elmsley.prompt_cache import TurnCache

    cache = TurnCache()
    messages = [Message(Role.SYSTEM, "Guide"), Message(Role.USER, "Hello")]
    backend.replies.extend([None, "OK"])
    stats = []
    response = await model.generate_response(
        messages, [], prompt_cache=cache, on_generation=stats.append,
    )
    assert response.content == "" and not response.tool_calls
    assert stats[0].ttft_s >= 0 and stats[0].decode_s == 0
    await model.generate_response(messages, [], prompt_cache=cache)
    assert backend.prefixes[1] != b""
