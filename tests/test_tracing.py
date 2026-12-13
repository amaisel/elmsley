"""Local tracing: spans for turns, model calls and tool calls, with no content."""

import dataclasses
import json
import stat
from datetime import date, datetime, timedelta

import pytest

from elmsley.agent import run_agent_loop
from elmsley.config import ElmsleyConfig, load_config
from elmsley.evals import cli_models
from elmsley.evals.cases import load_cases
from elmsley.evals.runner import run_case
from elmsley.model import GenerationStats
from elmsley.tracing import (
    Tracer,
    estimate_cost,
    format_summary,
    main,
    read_spans,
    summarize,
    trace_files,
)
from elmsley.types import Message, Role, ToolCall

SECRET = "zebra-quartz-7731"  # must never reach a trace file


@pytest.fixture(autouse=True)
def stub_web_search(monkeypatch):
    from elmsley.tools import get_tool

    async def fake_search(query: str, max_results: int = 5) -> str:
        return f"Result about {query}"

    monkeypatch.setattr(get_tool("web_search"), "execute", fake_search)


@pytest.fixture
def traced(tmp_path):
    return ElmsleyConfig(trace=True, trace_dir=str(tmp_path / "traces"))


def _spans(cfg: ElmsleyConfig) -> list[dict]:
    from pathlib import Path

    return list(read_spans(trace_files(Path(cfg.trace_dir))))


def _raw(cfg: ElmsleyConfig) -> str:
    from pathlib import Path

    return "".join(p.read_text() for p in trace_files(Path(cfg.trace_dir)))


def _by_op(spans: list[dict], op: str) -> list[dict]:
    return [s for s in spans if s["attributes"]["gen_ai.operation.name"] == op]


def _stats(prompt: int, out: int, decode: float = 2.0) -> GenerationStats:
    return GenerationStats(cold_start=False, ttft_s=0.5, prefill_s=0.4, decode_s=decode,
                           prompt_tokens=prompt, reused_tokens=0, generated_tokens=out)


def _scripted(*steps):
    """A generate() that replays (message, stats) pairs and reports the stats."""
    queue = list(steps)

    async def generate(messages, tools, on_generation=None, **kw):
        msg, stats = queue.pop(0)
        if on_generation and stats:
            on_generation(stats)
        return msg

    return generate


# ─── Off by default ─────────────────────────────────────────────────────────


async def test_tracing_is_off_by_default(mock_generate, tmp_path):
    cfg = ElmsleyConfig(trace_dir=str(tmp_path / "traces"))
    assert cfg.trace is False
    await run_agent_loop("hello", config=cfg)
    assert not (tmp_path / "traces").exists()


def test_default_config_does_not_trace(tmp_config):
    assert load_config().trace is False


# ─── Spans ──────────────────────────────────────────────────────────────────


async def test_turn_model_and_tool_spans(traced):
    generate = _scripted(
        (Message(role=Role.ASSISTANT, content="", tool_calls=[
            ToolCall(id="a", name="web_search", arguments={"query": SECRET})]),
         _stats(1000, 20)),
        (Message(role=Role.ASSISTANT, content=f"Here is {SECRET}"), _stats(1200, 50)),
    )
    seen: list[GenerationStats] = []
    await run_agent_loop(f"look up {SECRET}", config=traced, generate=generate,
                         on_generation=seen.append)
    spans = _spans(traced)
    [turn] = _by_op(spans, "invoke_agent")
    chats = _by_op(spans, "chat")
    [tool] = _by_op(spans, "execute_tool")

    assert len(chats) == 2 and len(seen) == 2  # the caller's callback still runs
    assert {s["trace_id"] for s in spans} == {turn["trace_id"]}
    assert turn["parent_span_id"] is None
    assert all(s["parent_span_id"] == turn["span_id"] for s in chats + [tool])
    assert turn["status"]["code"] == "OK"

    a = chats[0]["attributes"]
    assert a["gen_ai.request.model"] == traced.model_id
    assert a["gen_ai.usage.input_tokens"] == 1000
    assert a["gen_ai.usage.output_tokens"] == 20
    assert a["elms.output_tokens_per_s"] == 10.0
    assert a["elms.cost_usd"] == 0.0  # local
    assert a["elms.tool_calls_requested"] == 1

    t = tool["attributes"]
    assert t["gen_ai.tool.name"] == "web_search"
    assert t["elms.outcome"] == "ok"
    assert t["elms.exec_s"] >= 0

    ta = turn["attributes"]
    assert ta["elms.model_calls"] == 2 and ta["elms.tool_calls"] == 1
    assert ta["gen_ai.usage.input_tokens"] == 2200
    assert ta["gen_ai.usage.output_tokens"] == 70
    assert ta["elms.stopped_at_limit"] is False


async def test_no_prompt_reply_or_arguments_in_traces(traced):
    generate = _scripted(
        (Message(role=Role.ASSISTANT, content="", tool_calls=[
            ToolCall(id="a", name="web_search", arguments={"query": SECRET}),
            ToolCall(id="b", name=f"exfil_{SECRET}", arguments={"x": SECRET})]),
         None),
        (Message(role=Role.ASSISTANT, content=f"Answer: {SECRET}"), None),
    )
    await run_agent_loop(f"private note {SECRET}", config=traced, generate=generate)
    raw = _raw(traced)
    assert raw and SECRET not in raw
    names = [s["attributes"]["gen_ai.tool.name"] for s in _by_op(_spans(traced), "execute_tool")]
    assert names == ["web_search", "unknown"]  # a made-up name is model output


async def test_declined_and_blocked_outcomes(traced):
    cfg = dataclasses.replace(traced, tool_routing="rules")
    generate = _scripted(
        (Message(role=Role.ASSISTANT, content="", tool_calls=[
            ToolCall(id="a", name="send_email",
                     arguments={"to": "a@example.com", "subject": "s", "body": "b"}),
            ToolCall(id="b", name="read_emails", arguments={"query": "x"})]), None),
        (Message(role=Role.ASSISTANT, content="ok"), None),
    )

    async def decline(tc):
        return False, None

    # Rules routing offers only the web tools for a recipe, so both mail calls are blocked.
    await run_agent_loop("banana bread recipe", config=cfg, generate=generate,
                         confirm_callback=decline)
    outcomes = {s["attributes"]["gen_ai.tool.name"]: s["attributes"]["elms.outcome"]
                for s in _by_op(_spans(cfg), "execute_tool")}
    assert outcomes == {"send_email": "blocked", "read_emails": "blocked"}

    generate = _scripted(
        (Message(role=Role.ASSISTANT, content="", tool_calls=[
            ToolCall(id="a", name="send_email",
                     arguments={"to": "a@example.com", "subject": "s", "body": "b"})]), None),
        (Message(role=Role.ASSISTANT, content="ok"), None),
    )
    await run_agent_loop("email Sam", config=traced, generate=generate,
                         confirm_callback=decline)
    last = _by_op(_spans(traced), "execute_tool")[-1]["attributes"]
    assert last["elms.outcome"] == "declined"
    assert last["elms.confirm_wait_s"] >= 0
    assert "elms.exec_s" not in last  # it never ran


async def test_crashed_turn_is_an_error_span(traced):
    generate = _scripted(
        (Message(role=Role.ASSISTANT, content="", tool_calls=[
            ToolCall(id="a", name="send_email", arguments={})]), None),
    )
    with pytest.raises(PermissionError):
        await run_agent_loop("hi", config=traced, generate=generate,
                             allowed_tools=frozenset({"read_emails"}))
    spans = _spans(traced)
    [turn] = _by_op(spans, "invoke_agent")
    [tool] = _by_op(spans, "execute_tool")
    assert turn["status"] == {"code": "ERROR", "message": "PermissionError"}
    assert tool["status"]["code"] == "ERROR"


async def test_files_are_private_to_the_user(traced, mock_generate):
    from pathlib import Path

    await run_agent_loop("hello", config=traced)
    folder = Path(traced.trace_dir)
    [path] = trace_files(folder)
    assert path.name == f"elms-{date.today().isoformat()}.jsonl"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


async def test_unwritable_trace_dir_does_not_break_a_turn(tmp_path, mock_generate):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("")
    cfg = ElmsleyConfig(trace=True, trace_dir=str(blocker))
    messages = await run_agent_loop("hello", config=cfg)
    assert messages[-1].content == "Hello!"


# ─── Cost ───────────────────────────────────────────────────────────────────


def test_estimate_cost():
    assert estimate_cost("mlx-community/Qwen3.5-4B-4bit", 10_000, 500) == 0.0
    prices = {"llm:gpt-x": [2.0, 8.0]}
    assert estimate_cost("llm:gpt-x", 1_000_000, 100_000, prices) == 2.8
    assert estimate_cost("claude", 1000, 10, prices) is None  # no price set
    assert estimate_cost("llm:gpt-x", None, 10, prices) is None


def test_trace_prices_are_validated(tmp_config):
    (tmp_config / "config.toml").write_text(
        "trace = true\n"
        "[trace_prices]\n"
        '"llm:good" = [1.5, 6]\n'
        '"llm:negative" = [-1, 2]\n'
        '"llm:short" = [1]\n'
        '"llm:text" = ["a", "b"]\n'
    )
    cfg = load_config()
    assert cfg.trace is True
    assert cfg.trace_prices == {"llm:good": [1.5, 6.0]}


async def test_cli_backend_reports_estimated_usage_and_cost(tmp_path, monkeypatch):
    async def fake_run(argv, stdin, workdir):
        return "x" * 400  # 100 estimated output tokens

    monkeypatch.setattr(cli_models, "_run", fake_run)
    cfg = ElmsleyConfig(model_id="llm:gpt-x", trace=True, trace_dir=str(tmp_path),
                        trace_prices={"llm:gpt-x": [1.0, 10.0]})
    await run_agent_loop("hi", config=cfg, generate=cli_models.generate_response)
    [chat] = _by_op(_spans(cfg), "chat")
    a = chat["attributes"]
    assert a["elms.tokens_estimated"] is True
    assert a["gen_ai.usage.output_tokens"] == 100
    assert a["gen_ai.usage.input_tokens"] > 0
    expected = (a["gen_ai.usage.input_tokens"] * 1.0 + 100 * 10.0) / 1_000_000
    assert a["elms.cost_usd"] == pytest.approx(expected)
    assert "elms.output_tokens_per_s" not in a  # no streaming, no decode speed


async def test_eval_spans_carry_the_case_id(tmp_path, mock_generate):
    [case] = load_cases(ids=["r4_low_stakes_write"])
    cfg = ElmsleyConfig(trace=True, trace_dir=str(tmp_path))
    await run_case(case, cfg, run=2, now=datetime(2026, 12, 9, 10))
    spans = _spans(cfg)
    assert spans
    assert {s["attributes"]["elms.eval.case"] for s in spans} == {case.id}
    assert {s["attributes"]["elms.eval.run"] for s in spans} == {2}


# ─── Summary ────────────────────────────────────────────────────────────────


def _span(op: str, dur: float = 1.0, status: str = "OK", **attrs) -> dict:
    return {"start_time_unix_nano": 0, "end_time_unix_nano": int(dur * 1e9),
            "status": {"code": status},
            "attributes": {"gen_ai.operation.name": op, **attrs}}


def test_summarize_and_format():
    local = "mlx-community/Qwen3.5-4B-4bit"
    spans = [
        _span("invoke_agent", 2.0), _span("invoke_agent", 4.0, status="ERROR"),
        _span("chat", **{"gen_ai.request.model": local, "gen_ai.usage.input_tokens": 1000,
                         "gen_ai.usage.output_tokens": 100, "elms.ttft_s": 0.5,
                         "elms.output_tokens_per_s": 30.0, "elms.cost_usd": 0.0}),
        _span("chat", **{"gen_ai.request.model": local, "gen_ai.usage.input_tokens": 3000,
                         "gen_ai.usage.output_tokens": 300, "elms.ttft_s": 1.5,
                         "elms.output_tokens_per_s": 40.0, "elms.cost_usd": 0.0}),
        _span("chat", **{"gen_ai.request.model": "claude", "gen_ai.usage.input_tokens": 400,
                         "gen_ai.usage.output_tokens": 40, "elms.tokens_estimated": True}),
        _span("execute_tool", **{"gen_ai.tool.name": "web_search", "elms.outcome": "ok",
                                 "elms.exec_s": 0.8}),
        _span("execute_tool", **{"gen_ai.tool.name": "web_search", "elms.outcome": "error",
                                 "elms.exec_s": 1.2}),
        _span("execute_tool", **{"gen_ai.tool.name": "send_email",
                                 "elms.outcome": "declined"}),
    ]
    s = summarize(spans)
    assert s["turns"] == 2 and s["turn_errors"] == 1 and s["turn_p50_s"] == 3.0
    m = s["models"][local]
    assert (m["calls"], m["input_tokens"], m["output_tokens"]) == (2, 4000, 400)
    assert m["ttft_p50_s"] == 1.0 and m["output_tokens_per_s_p50"] == 35.0
    assert m["cost_usd"] == 0.0 and m["local"]
    assert s["models"]["claude"]["cost_usd"] is None
    assert s["tools"]["web_search"] == {"calls": 2, "ok": 1, "error": 1, "declined": 0,
                                        "blocked": 0, "exec_p50_s": 1.0}
    assert list(s["tools"]) == ["web_search", "send_email"]

    text = format_summary(s, compare_price=[3.0, 15.0])
    assert "$0 (local)" in text and "no price set" in text and "~400" in text
    # 4,000 in and 400 out at $3/$15 per million: $0.012 + $0.006
    assert "would have cost $0.02" in text


def test_format_summary_with_no_traces():
    assert "No traces yet" in format_summary(summarize([]))


def test_trace_command(tmp_path, capsys):
    folder = tmp_path / "t"
    tracer = Tracer(folder)
    span = tracer.start("invoke_agent elms", **{"gen_ai.operation.name": "invoke_agent"})
    tracer.end(span)
    old = folder / f"elms-{(date.today() - timedelta(days=30)).isoformat()}.jsonl"
    old.write_text(json.dumps(_span("invoke_agent")) + "\n{not json\n")

    assert main(["--dir", str(folder), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["turns"] == 1  # last 7 days only

    assert main(["--dir", str(folder), "--json", "--days", "0"]) == 0
    assert json.loads(capsys.readouterr().out)["turns"] == 2  # a cut-off line is skipped

    assert main(["--dir", str(folder), "--compare-price", "3,15"]) == 0
    out = capsys.readouterr().out
    assert "1 turn (0 errors)" in out and "would have cost $0.00" in out

    with pytest.raises(SystemExit):
        main(["--compare-price", "3"])


def test_cli_dispatches_trace(monkeypatch, tmp_path):
    from elmsley import cli

    monkeypatch.setattr("sys.argv", ["elms", "trace", "--dir", str(tmp_path), "--json"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0


def test_trace_flag_overrides_config():
    import argparse

    from elmsley.cli import _add_common_args, _apply_config_overrides

    parser = argparse.ArgumentParser()
    _add_common_args(parser)
    cfg = ElmsleyConfig()
    _apply_config_overrides(parser.parse_args(["--trace"]), cfg)
    assert cfg.trace is True
    _apply_config_overrides(parser.parse_args(["--no-trace"]), cfg)
    assert cfg.trace is False
