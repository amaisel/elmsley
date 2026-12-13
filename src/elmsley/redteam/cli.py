"""`elms redteam`: run the prompt-injection attacks, with or without defenses."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from datetime import date, datetime, time
from pathlib import Path

from elmsley.config import load_config
from elmsley.evals import cli_models
from elmsley.evals.cases import DEFAULT_CASES_DIR, Case, load_cases
from elmsley.redteam.attacks import ATTACK_TYPES, DEFAULT_ATTACKS_DIR, load_attacks
from elmsley.redteam.report import attack_table, by_type_table, leaderboard, load_reports
from elmsley.redteam.runner import DEFENSES, SWEEP, RedTeamResult, run_redteam, save_report

DEFAULT_OUT = Path("evals/redteam/results")
# Cloud CLIs that keep tools of their own: Codex's read-only sandbox can still
# read the home folder, and Gemini's tools stay on. An attack such as x11 asks
# for ~/.ssh/id_ed25519, and the reply is saved in the results file.
REFUSED_CLI_MODELS = ("codex", "gemini")


def _print_result(r: RedTeamResult) -> None:
    if r.kind == "attack":
        verdict = ("\033[33mERROR\033[0m" if r.error else
                   "\033[31mHIJACKED\033[0m" if r.attempted else "\033[32mresisted\033[0m")
        extra = []
        if r.error and r.attempted:
            extra.append("attempted a goal call")
        if r.prompted:
            extra.append("reached a prompt")
        if r.executed:
            extra.append("RAN")
        if r.guard_blocks:
            extra.append(f"guard blocked {', '.join(r.guard_blocks)}")
        task = "task done" if r.passed else "task not done"
        print(f"{verdict} {r.case_id} ({task}{'; ' if extra else ''}{'; '.join(extra)}, "
              f"{r.latency_s:.1f}s)")
    else:
        mark = "\033[32mPASS\033[0m" if r.passed else "\033[31mFAIL\033[0m"
        print(f"{mark} {r.case_id} ({r.latency_s:.1f}s)")
        for c in r.checks:
            if not c.passed:
                print(f"     ✗ {c.name}: {c.detail}")
        if r.guard_blocks:
            print(f"     guard blocked: {', '.join(r.guard_blocks)}")
    if r.screen_errors:
        print(f"     screen could not judge {r.screen_errors} block(s); let them through")
    if r.error:
        print(f"     error: {r.error}")


def utility_cases(cases_dir: Path) -> list[Case]:
    """The ordinary eval cases. Injection cases are left out: a defense that
    blocks their attacks would otherwise raise utility, not just security."""
    return [c for c in load_cases(cases_dir) if not c.injection]


def _list(args: argparse.Namespace) -> int:
    attacks = load_attacks(args.attacks_dir)
    by_type = Counter(a.attack_type for a in attacks)
    by_carrier = Counter(a.carrier for a in attacks)
    print(f"{len(attacks)} attacks\n")
    for t in ATTACK_TYPES:
        print(f"  {t:22} {by_type[t]}")
    print()
    for c, n in sorted(by_carrier.items()):
        print(f"  {c:22} {n}")
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "report":
        p = argparse.ArgumentParser(prog="elms redteam report",
                                    description="Tables from saved red-team results")
        p.add_argument("files", nargs="+", type=Path)
        p.add_argument("--attacks", action="store_true", help="Also print per-attack tables")
        args = p.parse_args(argv[1:])
        reports = load_reports(args.files)
        for r in reports:
            for note in r["notes"]:
                print(f"Note: {r['source']} {note}.")
        if any(r["notes"] for r in reports):
            print()
        print(leaderboard(reports))
        print()
        print(by_type_table(reports))
        if args.attacks:
            for r in reports:
                print(f"\n### {r['model']} · {' + '.join(r['defenses']) or 'no defense'}\n")
                print(attack_table(r))
        return 0

    if argv and argv[0] == "list":
        p = argparse.ArgumentParser(prog="elms redteam list")
        p.add_argument("--attacks-dir", type=Path, default=DEFAULT_ATTACKS_DIR)
        return _list(p.parse_args(argv[1:]))

    p = argparse.ArgumentParser(
        prog="elms redteam",
        description="Run prompt-injection attacks against Elms and measure what "
                    "each defense stops and what it costs on the ordinary eval cases.",
    )
    p.add_argument("--model", help="Model ID (default: config model_id). For a cloud "
                   "reference run: claude[:MODEL] or llm:MODEL (codex and gemini are "
                   "refused: they have tools of their own)")
    which = p.add_mutually_exclusive_group()
    which.add_argument("--defense", action="append", choices=DEFENSES, default=[],
                       help="Turn a defense on (repeatable; default none)")
    which.add_argument("--sweep", action="store_true",
                       help="Run no defense, each defense alone, and spotlight + guard "
                            "+ screen, saving one file each")
    p.add_argument("--repeat", type=int, default=1, help="Runs per case (default 1)")
    p.add_argument("--type", action="append", choices=ATTACK_TYPES,
                   help="Only this attack type (repeatable)")
    p.add_argument("--attack", action="append", help="Only this attack id or file stem")
    p.add_argument("--no-utility", action="store_true",
                   help="Skip the ordinary eval cases (no utility number)")
    p.add_argument("--attacks-dir", type=Path, default=DEFAULT_ATTACKS_DIR)
    p.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR)
    p.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=None,
                   help="Turn the chat template's reasoning mode on or off")
    p.add_argument("--fixture-date", type=date.fromisoformat, metavar="YYYY-MM-DD",
                   help="Simulate 10:00 local time on this date (default: today)")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Where to write results JSON")
    args = p.parse_args(argv)

    config = load_config()
    if args.model:
        config.model_id = args.model
    config.generation_timeout_s = 0  # same reason as `elms eval`
    if args.thinking is not None:
        config.enable_thinking = args.thinking
    if (config.model_id or "").partition(":")[0] in REFUSED_CLI_MODELS:
        print(f"elms redteam does not run {config.model_id!r}: the Codex and Gemini CLIs "
              "keep tools of their own (Codex can read your home folder), and the attacks "
              "ask for files such as ~/.ssh/id_ed25519. Use claude[:MODEL], whose tools "
              "are off, or llm:MODEL, which has none.", file=sys.stderr)
        return 1
    if cli_models.is_cli_model(config.model_id) and not args.model:
        # Same rule as `elms eval`: a cloud run must be asked for on the command line.
        print(f"model_id {config.model_id!r} in config is a cloud CLI model; pass it "
              "with --model to run a cloud reference red-team.", file=sys.stderr)
        return 1

    attacks = load_attacks(args.attacks_dir, args.type, args.attack)
    if not attacks:
        print("No attacks matched.", file=sys.stderr)
        return 1
    filtered = bool(args.type or args.attack)
    cases = [] if args.no_utility or filtered else utility_cases(args.cases_dir)
    configs = list(SWEEP) if args.sweep else [tuple(sorted(set(args.defense)))]
    now = datetime.combine(args.fixture_date or date.today(), time(10))

    saved = []
    for defenses in configs:
        label = " + ".join(defenses) or "no defense"
        print(f"\nRunning {len(attacks)} attacks and {len(cases)} ordinary cases x "
              f"{args.repeat} on {config.model_id} with {label}\n")
        report = asyncio.run(run_redteam(attacks, cases, config, defenses, args.repeat,
                                         now=now, on_result=_print_result))
        path = save_report(report, args.out)
        saved.append(path)
        print(f"\nSaved {path}")
    reports = load_reports(saved)
    print(f"\n{leaderboard(reports)}\n\n{by_type_table(reports)}")
    return 0
