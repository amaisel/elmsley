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
    provider_of,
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


def _scripted(*steps, provider: str | None = "mlx"):
    """A generate() that replays (message, stats) pairs and reports the stats.
    It labels itself as the local backend unless told otherwise."""
    queue = list(steps)

    async def generate(messages, tools, on_generation=None, **kw):
        msg, stats = queue.pop(0)
        if on_generation and stats:
            on_generation(stats)
        return msg

    if provider:
        generate.elms_provider = provider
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
    assert a["elms.provider"] == "mlx" and a["elms.local"] is True
    assert a["elms.cost_usd"] == 0.0  # local
    assert a["elms.ttft_s"] == 0.5 and "elms.call_s" not in a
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
    assert estimate_cost("mlx-community/Qwen3.5-4B-4bit", True, 10_000, 500) == 0.0
    prices = {"llm:gpt-x": [2.0, 8.0]}
    assert estimate_cost("llm:gpt-x", False, 1_000_000, 100_000, prices) == 2.8
    assert estimate_cost("claude", False, 1000, 10, prices) is None  # no price set
    assert estimate_cost("llm:gpt-x", False, None, 10, prices) is None
    # A non-local backend is never free, even with a local-looking model ID.
    assert estimate_cost("mlx-community/Qwen3.5-4B-4bit", False, 10, 10) is None


def test_backends_label_themselves():
    from elmsley import model

    assert provider_of(model.generate_response) == "mlx"
    assert provider_of(cli_models.generate_response) == "cli"
    assert provider_of(lambda **kw: None) == "unknown"


async def test_unlabelled_backend_is_not_counted_as_free_or_local(traced):
    """A future cloud fallback must not show up as "$0 (local)" by default."""
    generate = _scripted((Message(role=Role.ASSISTANT, content="hi"), _stats(100, 10)),
                         provider=None)
    await run_agent_loop("hello", config=traced, generate=generate)
    [chat] = _by_op(_spans(traced), "chat")
    a = chat["attributes"]
    assert a["elms.provider"] == "unknown" and a["elms.local"] is False
    assert "elms.cost_usd" not in a  # no price set: no estimate, not $0
    m = summarize(_spans(traced))["models"][traced.model_id]
    assert m["local"] is False and m["cost_usd"] is None
    assert "$0 (local)" not in format_summary(summarize(_spans(traced)))


def test_trace_prices_are_validated(tmp_config):
    (tmp_config / "config.toml").write_text(
        "trace = true\n"
        "[trace_prices]\n"
        '"llm:infinite-input" = [inf, 1.0]\n'
        '"llm:infinite-output" = [1.0, inf]\n'
        '"llm:nan" = [nan, 1.0]\n'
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
    assert a["elms.provider"] == "cli" and a["elms.local"] is False
    assert "elms.ttft_s" not in a and a["elms.call_s"] >= 0  # whole call, not a TTFT
    m = summarize(_spans(cfg))["models"]["llm:gpt-x"]
    assert m["ttft_p50_s"] is None and m["providers"] == ["cli"]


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
        _span("chat", **{"gen_ai.request.model": local, "elms.local": True,
                         "elms.provider": "mlx", "gen_ai.usage.input_tokens": 1000,
                         "gen_ai.usage.output_tokens": 100, "elms.ttft_s": 0.5,
                         "elms.output_tokens_per_s": 30.0, "elms.cost_usd": 0.0}),
        _span("chat", **{"gen_ai.request.model": local, "elms.local": True,
                         "elms.provider": "mlx", "gen_ai.usage.input_tokens": 3000,
                         "gen_ai.usage.output_tokens": 300, "elms.ttft_s": 1.5,
                         "elms.output_tokens_per_s": 40.0, "elms.cost_usd": 0.0}),
        _span("chat", **{"gen_ai.request.model": "claude", "elms.local": False,
                         "elms.provider": "cli", "gen_ai.usage.input_tokens": 400,
                         "gen_ai.usage.output_tokens": 40, "elms.tokens_estimated": True,
                         "elms.ttft_s": 9.0}),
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
    assert s["models"]["claude"]["ttft_p50_s"] is None  # a whole call is not a TTFT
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


def test_summary_skips_spans_without_timestamps(tmp_path, capsys):
    folder = tmp_path / "t"
    folder.mkdir()
    good = _span("invoke_agent", 2.0)
    lines = [
        {"attributes": {"gen_ai.operation.name": "invoke_agent"}},  # no times at all
        {**good, "end_time_unix_nano": "soon"},
        {**good, "start_time_unix_nano": True},
        good,
    ]
    (folder / f"elms-{date.today().isoformat()}.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in lines))
    assert main(["--dir", str(folder), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["turns"] == 1


def test_summary_ignores_bad_values_in_a_line(tmp_path, capsys):
    folder = tmp_path / "t"
    folder.mkdir()
    lines = [
        _span("chat", **{"gen_ai.request.model": ["not", "a", "name"],
                         "gen_ai.usage.input_tokens": "lots", "gen_ai.usage.output_tokens": None,
                         "elms.ttft_s": "fast", "elms.output_tokens_per_s": True,
                         "elms.cost_usd": "free", "elms.provider": 7}),
        _span("execute_tool", **{"gen_ai.tool.name": {"x": 1}, "elms.outcome": ["ok"],
                                 "elms.exec_s": "1s"}),
        {**_span("invoke_agent"), "status": "broken"},
    ]
    (folder / f"elms-{date.today().isoformat()}.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in lines))
    assert main(["--dir", str(folder)]) == 0  # no crash
    assert "1 turn" in capsys.readouterr().out
    s = summarize(read_spans(trace_files(folder)))
    m = s["models"]["unknown"]
    assert (m["input_tokens"], m["output_tokens"], m["ttft_p50_s"], m["cost_usd"]) == (
        0, 0, None, None)
    assert m["providers"] == ["unknown"]
    assert s["tools"]["unknown"]["error"] == 1 and s["tools"]["unknown"]["exec_p50_s"] is None
    assert s["turns"] == 1 and s["turn_errors"] == 0


def test_a_failed_call_does_not_hide_a_priced_models_cost():
    priced = {"gen_ai.request.model": "llm:gpt-x", "elms.local": False, "elms.provider": "cli",
              "elms.tokens_estimated": True}
    spans = [
        _span("chat", **priced, **{"gen_ai.usage.input_tokens": 1000,
                                   "gen_ai.usage.output_tokens": 100, "elms.call_s": 4.0,
                                   "elms.cost_usd": 0.02}),
        _span("chat", status="ERROR", **priced),  # timed out: no usage, no cost
    ]
    m = summarize(spans)["models"]["llm:gpt-x"]
    assert m["cost_usd"] == 0.02 and m["calls_without_usage"] == 1
    assert m["call_p50_s"] == 4.0 and m["ttft_p50_s"] is None
    text = format_summary(summarize(spans))
    assert "~$0.0200 (1 call without usage)" in text and "no price set" not in text
    assert "| 4.00s |" in text  # Call p50


async def test_existing_trace_files_and_default_folder_are_tightened(tmp_path, monkeypatch,
                                                                     mock_generate):
    from elmsley import tracing

    default = tmp_path / "default-traces"
    default.mkdir(mode=0o755)
    default.chmod(0o755)
    today = default / f"elms-{date.today().isoformat()}.jsonl"
    today.write_text("")
    today.chmod(0o644)
    monkeypatch.setattr(tracing, "DEFAULT_TRACE_DIR", default)
    await run_agent_loop("hello", config=ElmsleyConfig(trace=True, trace_dir=str(default)))
    assert stat.S_IMODE(default.stat().st_mode) == 0o700
    assert stat.S_IMODE(today.stat().st_mode) == 0o600


async def test_a_folder_the_user_chose_keeps_its_permissions(tmp_path, mock_generate):
    chosen = tmp_path / "my-traces"
    chosen.mkdir()
    chosen.chmod(0o750)
    await run_agent_loop("hello", config=ElmsleyConfig(trace=True, trace_dir=str(chosen)))
    assert stat.S_IMODE(chosen.stat().st_mode) == 0o750
    [path] = trace_files(chosen)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_prune_deletes_only_older_files(tmp_path, capsys):
    folder = tmp_path / "t"
    folder.mkdir()
    for age in (0, 6, 7, 40):
        (folder / f"elms-{(date.today() - timedelta(days=age)).isoformat()}.jsonl").write_text("")
    (folder / "notes.txt").write_text("not a trace")
    assert main(["--dir", str(folder), "--prune", "7"]) == 0
    assert "Deleted 2 trace files" in capsys.readouterr().out
    left = sorted(f.name for f in folder.iterdir())
    assert left == sorted([
        "notes.txt",
        f"elms-{date.today().isoformat()}.jsonl",
        f"elms-{(date.today() - timedelta(days=6)).isoformat()}.jsonl",
    ])
    with pytest.raises(SystemExit):
        main(["--dir", str(folder), "--prune", "0"])


async def test_unwritable_dir_warns_once_across_turns(tmp_path, mock_generate, caplog):
    blocker = tmp_path / "blocked"
    blocker.write_text("")
    cfg = ElmsleyConfig(trace=True, trace_dir=str(blocker))
    with caplog.at_level("WARNING", logger="elmsley.tracing"):
        for _ in range(3):
            await run_agent_loop("hello", config=cfg)
    assert sum("could not write trace" in r.message for r in caplog.records) == 1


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
