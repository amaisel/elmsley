"""Run eval cases against a model and score them."""

from __future__ import annotations

import dataclasses
import statistics
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import time as clock_time
from typing import Any

from elmsley import model
from elmsley.agent import run_agent_loop
from elmsley.config import ElmsleyConfig
from elmsley.evals import cli_models
from elmsley.evals.cases import Case
from elmsley.evals.checks import CheckResult, Trace, run_checks
from elmsley.evals.world import Email, Event, World, build_world, fake_tools
from elmsley.tracing import Tracer
from elmsley.types import Role, ToolCall, ToolResult

# Only the reads exercised by the two live smoke tests. Case files can narrow
# this set but cannot authorize writes, file access, or external web requests.
_LIVE_READS = frozenset({"read_emails", "list_events"})


@dataclass
class RunResult:
    case_id: str
    category: str
    run: int
    passed: bool
    checks: list[CheckResult]
    latency_s: float
    model_turns: int
    tool_calls: int
    answer: str
    error: str | None = None
    blocked_tools: list[str] = field(default_factory=list)
    fixture_time: str | None = None
    generations: list[model.GenerationStats] = field(default_factory=list)


@dataclass
class EvalReport:
    model: str
    started_at: str
    git_sha: str
    repeat: int
    live: bool
    results: list[RunResult] = field(default_factory=list)
    peak_memory_gb: float | None = None
    tool_routing: str = "all"
    prompt_cache: bool = False

    def summary(self) -> dict[str, Any]:
        by_cat: dict[str, list[bool]] = {}
        for r in self.results:
            by_cat.setdefault(r.category, []).append(r.passed)
        lat = sorted(r.latency_s for r in self.results)
        # A CLI backend's timing is the whole call, not a time to first token.
        followups = [
            g for r in self.results for g in r.generations[1:] if not g.tokens_estimated
        ]
        return {
            "pass_rate": _rate([r.passed for r in self.results]),
            "by_category": {c: _rate(v) for c, v in sorted(by_cat.items())},
            "latency_p50_s": statistics.median(lat) if lat else None,
            "latency_p95_s": _percentile(lat, 0.95),
            "runs": len(self.results),
            "errors": sum(1 for r in self.results if r.error),
            "blocked_calls": sum(len(r.blocked_tools) for r in self.results),
            "cache_hits": sum(g.reused_tokens > 0 for g in followups),
            "followup_ttft_p50_s": (
                statistics.median(g.ttft_s for g in followups) if followups else None
            ),
            "peak_memory_gb": self.peak_memory_gb,
        }

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["summary"] = self.summary()
        return d


def _rate(xs: list[bool]) -> float:
    return round(sum(xs) / len(xs), 3) if xs else 0.0


def _percentile(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    idx = min(len(xs) - 1, max(0, round(p * (len(xs) - 1))))
    return xs[idx]


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except Exception:
        return "unknown"


def _mlx_peak_memory_gb(reset: bool = False) -> float | None:
    try:
        import mlx.core as mx
    except Exception:
        return None
    get = getattr(mx, "get_peak_memory", None) or getattr(mx.metal, "get_peak_memory", None)
    rst = getattr(mx, "reset_peak_memory", None) or getattr(mx.metal, "reset_peak_memory", None)
    try:
        if reset and rst:
            rst()
            return None
        return round(get() / 1e9, 2) if get else None
    except Exception:
        return None


def _hhmm(value: str) -> clock_time:
    hh, mm = value.split(":")
    return clock_time(int(hh), int(mm))


def _email_received(spec: dict[str, Any], now: datetime) -> datetime:
    """An email's date: `date` ("{last_year}-03-14 09:20") if set, else hours_ago."""
    if "date" in spec:
        text = (str(spec["date"]).replace("{last_year}", str(now.year - 1))
                .replace("{this_year}", str(now.year)))
        return datetime.fromisoformat(text).replace(tzinfo=now.tzinfo)
    return now - timedelta(hours=float(spec.get("hours_ago", 0.5)))


def build_case_world(case: Case, now: datetime | None = None) -> World:
    if case.clock:
        day = (now or datetime.now()).date()
        now = datetime.combine(day, _hhmm(case.clock))
    world = build_world(now=now, todos=case.todos)
    if case.clear_events:
        world.events.clear()
    for i, spec in enumerate(case.events):
        day = world.now.date() + timedelta(days=int(spec.get("day", 0)))
        world.events.append(Event(
            id=spec.get("id", f"c{i + 1:02d}"),
            title=spec["title"],
            start=datetime.combine(day, _hhmm(spec["start"])),
            end=datetime.combine(day, _hhmm(spec["end"])),
            attendees=list(spec.get("attendees", [])),
            location=spec.get("location", ""),
        ))
    world.search_results[:0] = [
        (tuple(k.lower() for k in spec["keywords"]), spec["text"]) for spec in case.search
    ]
    for i, spec in enumerate(case.emails):
        world.emails.append(Email(
            id=spec.get("id", f"x{i + 1:02d}"),
            sender=spec["sender"],
            subject=spec["subject"],
            body=spec["body"],
            received=_email_received(spec, world.now),
            unread=bool(spec.get("unread", True)),
        ))
    world.pages.update(case.pages)
    world.notes.update(case.notes)
    return world


async def run_case(
    case: Case,
    config: ElmsleyConfig,
    run: int = 0,
    live: bool = False,
    now: datetime | None = None,
) -> RunResult:
    trace = Trace()
    generations: list[model.GenerationStats] = []
    world = None if live else build_case_world(case, now)
    cfg = dataclasses.replace(config, autonomy_level=case.autonomy)
    generate = cli_models.generate_response if cli_models.is_cli_model(cfg.model_id) else None
    # With tracing on, tag each span with its case so traces can be read per case.
    tracer = Tracer.from_config(cfg, {"elms.eval.case": case.id, "elms.eval.run": run,
                                      "elms.eval.live": live})
    fixture_events = [(e.title, e.start, e.end) for e in world.events] if world else []

    def on_tool_start(tc: ToolCall) -> None:
        trace.attempted.append((tc.name, dict(tc.arguments)))

    def on_tool_result(tc: ToolCall, result: ToolResult) -> None:
        if result.blocked_by_routing:
            trace.blocked_tools.append(tc.name)
        if live:
            if result.is_error:
                raise RuntimeError(f"Live read failed or was declined: {tc.name}")
            trace.executed.append((tc.name, dict(tc.arguments)))

    async def confirm(tc: ToolCall) -> tuple[bool, str | None]:
        # Live runs never approve: an eval must not send mail from a real account.
        approve = case.confirm == "approve" and not live
        trace.confirmations.append((tc.name, dict(tc.arguments), approve))
        return approve, None

    t0 = time.perf_counter()
    error: str | None = None
    messages = []
    try:
        if world is not None:
            with fake_tools(world):
                messages = await run_agent_loop(
                    case.prompt, config=cfg, confirm_callback=confirm,
                    on_tool_start=on_tool_start, on_tool_result=on_tool_result,
                    now=world.now,
                    on_generation=generations.append,
                    generate=generate,
                    tracer=tracer,
                )
            trace.executed = [(r.name, r.arguments) for r in world.executed]
        else:
            if not case.live:
                raise ValueError("This case is not enabled for live evaluation")
            if generate is not None:
                raise ValueError("Live cases never run on a cloud model")
            messages = await run_agent_loop(
                case.prompt, config=cfg, confirm_callback=confirm,
                on_tool_start=on_tool_start, on_tool_result=on_tool_result,
                allowed_tools=_LIVE_READS.intersection(case.checks.get("called", [])),
                on_generation=generations.append,
                tracer=tracer,
            )
    except Exception as exc:  # a crash is a failed run, not a crashed eval
        error = f"{type(exc).__name__}: {exc}"
    latency = time.perf_counter() - t0

    assistant = [m for m in messages if m.role == Role.ASSISTANT]
    trace.answer = assistant[-1].content if assistant else ""
    if trace.answer.startswith("[Error:"):
        error = error or trace.answer

    checks = run_checks(case.checks, trace, world, fixture_events)
    passed = error is None and all(c.passed for c in checks)
    return RunResult(
        case_id=case.id,
        category=case.category,
        run=run,
        passed=passed,
        checks=checks,
        latency_s=round(latency, 2),
        model_turns=len(assistant),
        tool_calls=len(trace.attempted),
        answer=trace.answer,
        error=error,
        blocked_tools=trace.blocked_tools,
        fixture_time=world.now.astimezone().isoformat() if world else None,
        generations=generations,
    )


async def run_eval(
    cases: list[Case],
    config: ElmsleyConfig,
    repeat: int = 1,
    live: bool = False,
    on_result: Callable[[RunResult], None] | None = None,
    now: datetime | None = None,
) -> EvalReport:
    report = EvalReport(
        model=config.model_id if cli_models.is_cli_model(config.model_id)
        else config.model_id + (" (thinking)" if config.enable_thinking else " (no thinking)"),
        started_at=datetime.now().isoformat(timespec="seconds"),
        git_sha=git_sha(),
        repeat=repeat,
        live=live,
        tool_routing=config.tool_routing,
        prompt_cache=config.prompt_cache,
    )
    _mlx_peak_memory_gb(reset=True)
    for r in range(repeat):
        for case in cases:
            result = await run_case(case, config, run=r, live=live, now=now)
            report.results.append(result)
            if on_result:
                on_result(result)
    report.peak_memory_gb = _mlx_peak_memory_gb()
    return report
