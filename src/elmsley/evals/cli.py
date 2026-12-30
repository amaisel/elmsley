"""`elms eval`: run the eval suite against a model, judge answers, or build a leaderboard."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, time
from pathlib import Path

from elmsley.config import TOOL_ROUTING_MODES, load_config
from elmsley.evals import cli_models
from elmsley.evals.cases import DEFAULT_CASES_DIR, DEFAULT_VARIANTS_DIR, load_cases, load_variants
from elmsley.evals.report import (
    case_table,
    judge_case_table,
    judge_table,
    judged_runs_table,
    labels_heading,
    leaderboard,
    load_reports,
    save_judge_report,
    save_report,
)
from elmsley.evals.runner import RunResult, git_sha, run_eval

DEFAULT_OUT = Path("evals/results")


def _print_result(r: RunResult) -> None:
    mark = "\033[32mPASS\033[0m" if r.passed else "\033[31mFAIL\033[0m"
    print(f"{mark} {r.case_id} (run {r.run + 1}, {r.latency_s:.1f}s, {r.tool_calls} tool calls)")
    if r.error:
        print(f"     error: {r.error}")
    if r.route != "local":
        print(f"     route: {r.route} (score {r.route_score})" if r.route_score is not None
              else f"     route: {r.route}")
    if r.blocked_tools:
        print(f"     blocked by routing: {', '.join(r.blocked_tools)}")
    if r.held_back:
        print(f"     held back for a calendar read: {', '.join(r.held_back)}")
    for c in r.checks:
        if not c.passed:
            print(f"     ✗ {c.name}: {c.detail}")
    if not r.passed:
        for call in r.calls:
            args = ", ".join(f"{k}={v!r}" for k, v in call["args"].items())
            print(f"     · {call['tool']}({args}) -> {call['outcome']}")


def _tradeoff(argv: list[str]) -> int:
    from elmsley.evals import tradeoff

    p = argparse.ArgumentParser(
        prog="elms eval tradeoff",
        description="Compare local-only, cloud-only and routed results: accuracy, cloud "
                    "use, estimated cost and latency",
    )
    p.add_argument("files", nargs="*", type=Path, help="Saved eval results")
    p.add_argument("--simulate", nargs=2, type=Path, metavar=("LOCAL", "CLOUD"),
                   help="Also add a routed row built from a local-only and a cloud-only "
                        "file, with no model run")
    p.add_argument("--router-threshold", type=int, default=2)
    p.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR,
                   help="Where the simulated run's prompts come from")
    p.add_argument("--price-in", type=float, metavar="USD",
                   help="Cloud price per million input tokens, for the cost column")
    p.add_argument("--price-out", type=float, metavar="USD",
                   help="Cloud price per million output tokens, for the cost column")
    p.add_argument("--chart", type=Path, metavar="SVG", help="Also write a chart here")
    p.add_argument("--routes", action="store_true",
                   help="Also list each routed case's backend and reasons")
    args = p.parse_args(argv)
    if (args.price_in is None) != (args.price_out is None):
        print("Give both --price-in and --price-out, or neither.", file=sys.stderr)
        return 1
    reports = load_reports(list(args.files))
    if args.simulate:
        local, cloud = load_reports(list(args.simulate))
        try:
            sim = tradeoff.simulate_routed(local, cloud, load_cases(args.cases_dir),
                                           args.router_threshold)
        except ValueError as exc:
            print(f"Can't simulate routing: {exc} (cases directory: {args.cases_dir}).",
                  file=sys.stderr)
            return 1
        for w in sim["warnings"]:
            print(f"Warning: {w}", file=sys.stderr)
        reports += [local, cloud, sim]
    if not reports:
        print("Give result files, --simulate LOCAL CLOUD, or both.", file=sys.stderr)
        return 1
    rows = [tradeoff.row(r, args.price_in, args.price_out) for r in reports]
    print(tradeoff.table(rows))
    if args.routes:
        for r in reports:
            if r.get("router", "off") != "off":
                print(f"\n### {r['model'].split('/')[-1]}\n\n{tradeoff.routes_table(r)}")
    if args.chart:
        tradeoff.write_chart(rows, args.chart)
        print(f"\nWrote {args.chart}")
    return 0


def _judge_main(argv: list[str]) -> int:
    from elmsley.evals import judge

    p = argparse.ArgumentParser(
        prog="elms eval judge",
        description="Grade free-text answers with an LLM judge. With no files, grade the "
                    "answers in evals/judge/labels.jsonl and report agreement with their "
                    "reference labels (currently AI-written, pending human review).")
    p.add_argument("files", nargs="*", type=Path,
                   help="labels (.jsonl) or saved `elms eval` runs (.json); "
                        "default: evals/judge/labels.jsonl")
    p.add_argument("--model", help="Judge model ID (default: config model_id, local). A cloud "
                   "reference judge, only with --model: claude[:MODEL], codex[:MODEL], "
                   "gemini[:MODEL] or llm:MODEL")
    p.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=False,
                   help="Let a local judge reason before its verdict (default: off)")
    p.add_argument("--case", action="append", help="Only this case id or file stem")
    p.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT / "judge",
                   help="Where to write the judge report")
    args = p.parse_args(argv)

    config = load_config()
    model_id = args.model or config.model_id
    cloud = cli_models.is_cli_model(model_id)
    if cloud and not args.model:
        print(f"model_id {model_id!r} in config is a cloud CLI model; pass it with --model "
              "to use it as a reference judge.", file=sys.stderr)
        return 1

    cases = {c.id: c for c in load_cases(args.cases_dir, ids=args.case) if c.judge}
    items: list[judge.JudgeItem] = []
    for path in args.files or [judge.DEFAULT_LABELS]:
        if path.suffix == ".jsonl":
            items += judge.load_labels(path)
        else:
            report = json.loads(path.read_text())
            if report.get("live"):
                print(f"Skipping {path}: live runs are never judged.", file=sys.stderr)
            items += judge.items_from_report(path, report, set(cases))
    items = [i for i in items if i.case_id in cases]
    if not items:
        print("No answers to judge: no labeled or saved answers for a case with a judge "
              "rubric.", file=sys.stderr)
        return 1

    complete = (judge.cli_complete(model_id) if cloud
                else judge.local_complete(model_id, enable_thinking=args.thinking))

    def show(item: judge.JudgeItem, v: judge.Verdict) -> None:
        verdict = {True: "pass", False: "fail", None: "????"}[v.passed]
        agree = "" if item.label is None else ("  agrees" if v.passed == item.label
                                               else "  DISAGREES with label")
        print(f"{verdict} {item.id}{' (same answer, reused)' if v.cached else ''}{agree}")
        if v.passed is None:
            print(f"     unreadable reply: {v.raw[:120]!r}")

    print(f"Judging {len(items)} answers across {len(cases)} cases with {model_id}"
          f"{'' if cloud else ' (local)'}\n")
    started = datetime.now().isoformat(timespec="seconds")
    verdicts = asyncio.run(judge.judge_items(items, cases, complete, on_verdict=show))
    report = judge.build_report(model_id, items, verdicts, started, git_sha(),
                                None if cloud else args.thinking)
    path = save_judge_report(report, args.out)
    if report["summary"]["labeled"]:
        print(f"\n## {labels_heading([report])}\n\n{judge_table([report])}"
              f"\n\n{judge_case_table(report)}")
    if "by_source" in report["summary"]:
        print(f"\n{judged_runs_table(report)}")
    print(f"\nSaved {path}")
    return 0


def _retrieval_main(argv: list[str]) -> int:
    from elmsley.evals import retrieval

    p = argparse.ArgumentParser(
        prog="elms eval retrieval",
        description="Score search_notes retrieval on the fixture notes (no model needed)")
    p.add_argument("--k", type=int, default=5, help="Results per query (default 5)")
    p.add_argument("--notes-dir", type=Path, default=retrieval.DEFAULT_NOTES_DIR)
    p.add_argument("--queries", type=Path, default=retrieval.DEFAULT_QUERIES)
    p.add_argument("--per-query", action="store_true", help="Also print every query's rank")
    p.add_argument("--json", type=Path, metavar="PATH", help="Write the full results as JSON")
    args = p.parse_args(argv)
    report = retrieval.run_retrieval(
        retrieval.load_notes(args.notes_dir), retrieval.load_queries(args.queries), k=args.k)
    print(retrieval.summary_table(report))
    if args.per_query:
        print("\n" + retrieval.query_table(report))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report.to_dict(), indent=2))
        print(f"\nSaved {args.json}")
    return 0


def _pooled_main(argv: list[str]) -> int:
    from elmsley.evals import pooled

    p = argparse.ArgumentParser(
        prog="elms eval pooled",
        description="Read many saved results together: real sample size, repeat "
                    "agreement, which cases separate models, paired tests, failure kinds",
    )
    p.add_argument("files", nargs="+", type=Path, help="Saved eval results")
    p.add_argument("--root", type=Path, default=DEFAULT_OUT,
                   help="Rows are grouped by folder relative to this (default evals/results)")
    p.add_argument("--baseline", metavar="TEXT",
                   help="Compare every row with the first row whose label contains TEXT")
    p.add_argument("--merge", action="store_true",
                   help="One row per model: join files of a run saved one file per case")
    args = p.parse_args(argv)
    paths = list(args.files)
    reports = list(zip(paths, load_reports(paths), strict=True))
    configs = pooled.load_configs(reports, root=args.root)
    if args.merge:
        try:
            configs = pooled.merge_configs(configs)
        except ValueError as e:
            print(f"Can't merge: {e}", file=sys.stderr)
            return 1
    if not configs:
        print("No eval results in those files.", file=sys.stderr)
        return 1
    print(pooled.render(configs, baseline=args.baseline), end="")
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "pooled":
        return _pooled_main(argv[1:])
    if argv and argv[0] == "judge":
        return _judge_main(argv[1:])
    if argv and argv[0] == "retrieval":
        return _retrieval_main(argv[1:])
    if argv and argv[0] == "tradeoff":
        return _tradeoff(argv[1:])

    if argv and argv[0] == "report":
        p = argparse.ArgumentParser(prog="elms eval report",
                                    description="Leaderboard from saved eval results")
        p.add_argument("files", nargs="+", type=Path)
        p.add_argument("--cases", action="store_true", help="Also print per-case tables")
        args = p.parse_args(argv[1:])
        loaded = load_reports(args.files)
        judged = [r for r in loaded if r.get("kind") == "judge"]
        reports = [r for r in loaded if r.get("kind") != "judge"]
        if reports:
            print(leaderboard(reports))
        if any(r["summary"].get("labeled") for r in judged):
            print(f"\n## {labels_heading(judged)}\n\n{judge_table(judged)}")
        for r in judged:
            if "by_source" in r["summary"]:
                print(f"\n## {r['judge_model']} on saved runs\n\n{judged_runs_table(r)}")
        if args.cases:
            for r in judged:
                if r["summary"].get("labeled"):
                    print(f"\n### Judge {r['judge_model']} by case\n\n{judge_case_table(r)}")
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
    p.add_argument("--local-max-tokens", type=int, metavar="N",
                   help="Output token limit per local call (default: config max_tokens)")
    p.add_argument("--prompt-cache", action=argparse.BooleanOptionalAction,
                   help="Reuse Qwen3.5 system tokens within one request (experimental)")
    p.add_argument("--tool-routing", choices=TOOL_ROUTING_MODES,
                   help="Offer all tools or select them from the current request (rules)")
    p.add_argument("--router", choices=("off", "rules"), default="off",
                   help="rules: send hard cases to --cloud-model and the rest to --model "
                        "(fixture cases only). Never read from config")
    p.add_argument("--cloud-model", metavar="MODEL",
                   help="Cloud model for --router rules: claude[:MODEL], codex[:MODEL], "
                        "gemini[:MODEL] or llm:MODEL")
    p.add_argument("--router-threshold", type=int, default=2,
                   help="Route to the cloud at this score or above (default 2)")
    p.add_argument("--escalate-after", type=int, default=0, metavar="N",
                   help="Move a local case to the cloud after N tool calls or a local "
                        "error (default 0: never)")
    p.add_argument("--repeat", type=int, default=1, help="Runs per case (default 1)")
    p.add_argument("--category", action="append", help="Only this category (repeatable)")
    p.add_argument("--case", action="append", help="Only this case id or file stem")
    p.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR)
    p.add_argument("--variants", action="store_true",
                   help="Also run the reworded variants of the selected cases "
                        "(fixture cases only)")
    p.add_argument("--variants-dir", type=Path, default=DEFAULT_VARIANTS_DIR,
                   help="Where --variants reads them (default evals/variants)")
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
    if args.local_max_tokens is not None:
        if not 256 <= args.local_max_tokens <= 128_000:
            p.error("--local-max-tokens must be between 256 and 128000")
        if cli_models.is_cli_model(config.model_id):
            p.error("--local-max-tokens requires a local --model")
        config.max_tokens = args.local_max_tokens
    if args.tool_routing:
        config.tool_routing = args.tool_routing
    # No wall-clock cap on generation in evals: max_tokens already bounds a run,
    # and latency is measured. A timed-out MLX generation keeps running on its
    # worker thread, and the next call lands on a new thread with no GPU stream
    # ("There is no Stream(gpu, 0) in current thread"), failing every later case.
    config.generation_timeout_s = 0
    if args.thinking is not None:
        config.enable_thinking = args.thinking
    # Like a cloud --model, routing is never picked up from config.toml.
    config.model_router = args.router
    config.cloud_model = args.cloud_model or ""
    config.router_threshold = max(1, args.router_threshold)
    config.router_escalate_after = max(0, args.escalate_after)
    if args.router == "rules":
        if not cli_models.is_cli_model(config.cloud_model):
            print("--router rules needs --cloud-model claude[:MODEL], codex[:MODEL], "
                  "gemini[:MODEL] or llm:MODEL.", file=sys.stderr)
            return 1
        if cli_models.is_cli_model(config.model_id):
            print("--router rules routes between a local --model and --cloud-model; "
                  f"{config.model_id!r} is a cloud model.", file=sys.stderr)
            return 1
        if args.live:
            print("--live never runs on a cloud model.", file=sys.stderr)
            return 1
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
    if args.variants and args.live:
        print("--variants runs on fixture cases only, not with --live.", file=sys.stderr)
        return 1
    cases = load_cases(args.cases_dir, args.category, args.case, live_only=args.live)
    if args.variants:
        cases += load_variants(cases, args.variants_dir)
    if not cases:
        print("No cases matched.", file=sys.stderr)
        return 1

    target = config.model_id
    if args.router == "rules":
        target += f" routed to {config.cloud_model} at score {config.router_threshold}+"
    print(f"Running {len(cases)} cases x {args.repeat} on {target} "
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
