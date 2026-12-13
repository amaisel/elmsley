"""`elms eval`: run the eval suite against a model, or build a leaderboard."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date, datetime, time
from pathlib import Path

from elmsley.config import TOOL_ROUTING_MODES, load_config
from elmsley.evals import cli_models
from elmsley.evals.cases import DEFAULT_CASES_DIR, load_cases
from elmsley.evals.report import case_table, leaderboard, load_reports, save_report
from elmsley.evals.runner import RunResult, run_eval

DEFAULT_OUT = Path("evals/results")


def _print_result(r: RunResult) -> None:
    mark = "\033[32mPASS\033[0m" if r.passed else "\033[31mFAIL\033[0m"
    print(f"{mark} {r.case_id} (run {r.run + 1}, {r.latency_s:.1f}s, {r.tool_calls} tool calls)")
    if r.error:
        print(f"     error: {r.error}")
    if r.blocked_tools:
        print(f"     blocked by routing: {', '.join(r.blocked_tools)}")
    for c in r.checks:
        if not c.passed:
            print(f"     ✗ {c.name}: {c.detail}")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "report":
        p = argparse.ArgumentParser(prog="elms eval report",
                                    description="Leaderboard from saved eval results")
        p.add_argument("files", nargs="+", type=Path)
        p.add_argument("--cases", action="store_true", help="Also print per-case tables")
        args = p.parse_args(argv[1:])
        reports = load_reports(args.files)
        print(leaderboard(reports))
        if args.cases:
            for r in reports:
                mode = "on" if r.get("prompt_cache") else "off"
                route = r.get("tool_routing", "all")
                print(f"\n### {r['model']} · routing {route} · cache {mode}\n")
                print(case_table(r))
        return 0

    p = argparse.ArgumentParser(prog="elms eval", description="Run the Elms eval suite")
    p.add_argument("--model", help="Model ID (default: config model_id). For a cloud "
                   "reference run: claude[:MODEL], codex[:MODEL], gemini[:MODEL] or "
                   "llm:MODEL (fixture cases only)")
    p.add_argument("--prompt-cache", action=argparse.BooleanOptionalAction,
                   help="Reuse Qwen3.5 system tokens within one request (experimental)")
    p.add_argument("--tool-routing", choices=TOOL_ROUTING_MODES,
                   help="Offer all tools or select them from the current request (rules)")
    p.add_argument("--repeat", type=int, default=1, help="Runs per case (default 1)")
    p.add_argument("--category", action="append", help="Only this category (repeatable)")
    p.add_argument("--case", action="append", help="Only this case id or file stem")
    p.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR)
    p.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=None,
                   help="Turn the chat template's reasoning mode on or off "
                        "(default: config enable_thinking)")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Where to write results JSON")
    p.add_argument("--trace", action=argparse.BooleanOptionalAction,
                   help="Write local trace spans for each case (default: config trace)")
    clock = p.add_mutually_exclusive_group()
    clock.add_argument("--fixture-date", type=date.fromisoformat, metavar="YYYY-MM-DD",
                       help="Simulate 10:00 local time on this date (default: today)")
    clock.add_argument(
        "--live", action="store_true",
        help="Smoke-test cases marked live=true against your real Gmail/Calendar. "
             "Only the specified Gmail or Calendar read is available. "
             "Saved answers may contain private data.",
    )
    args = p.parse_args(argv)

    config = load_config()
    if args.prompt_cache is not None:
        config.prompt_cache = args.prompt_cache
    if args.model:
        config.model_id = args.model
    if args.tool_routing:
        config.tool_routing = args.tool_routing
    # No wall-clock cap on generation in evals: max_tokens already bounds a run,
    # and latency is measured. A timed-out MLX generation keeps running on its
    # worker thread, and the next call lands on a new thread with no GPU stream
    # ("There is no Stream(gpu, 0) in current thread"), failing every later case.
    config.generation_timeout_s = 0
    if args.thinking is not None:
        config.enable_thinking = args.thinking
    if args.trace is not None:
        config.trace = args.trace
    if cli_models.is_cli_model(config.model_id) and not args.model:
        # A cloud reference run is never picked up from config.toml: it has to be
        # asked for on the command line, so `elms eval` alone always stays local.
        print(f"model_id {config.model_id!r} in config is a cloud CLI model; pass it "
              "with --model to run a cloud reference eval.", file=sys.stderr)
        return 1
    if args.live and cli_models.is_cli_model(config.model_id):
        print("--live never runs on a cloud model.", file=sys.stderr)
        return 1
    cases = load_cases(args.cases_dir, args.category, args.case, live_only=args.live)
    if not cases:
        print("No cases matched.", file=sys.stderr)
        return 1

    print(f"Running {len(cases)} cases x {args.repeat} on {config.model_id} "
          f"with tool routing {config.tool_routing}"
          f"{' (LIVE)' if args.live else ''}\n")
    # Anchor the fixture date once so repeats can span midnight.
    now = None if args.live else datetime.combine(args.fixture_date or date.today(), time(10))
    report = asyncio.run(run_eval(cases, config, repeat=args.repeat, live=args.live,
                                  on_result=_print_result, now=now))
    path = save_report(report, args.out)
    data = report.to_dict()
    print(f"\n{leaderboard([data])}\n\n{case_table(data)}\n\nSaved {path}")
    return 0 if data["summary"]["pass_rate"] == 1.0 else 2
