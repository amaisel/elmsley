"""Compare Azure llm models on identical, entirely synthetic Elms fixtures."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
# Uncached list USD per million input and output tokens. Discounts are not assumed.
MODELS = {
    "luna": ("gpt-6-luna", 0.10, 0.50),
    "terra": ("gpt-6.1-terra", 1.00, 5.00),
    "sol": ("gpt-6.2-sol", 2.00, 10.00),
}
DEFAULT_CELLS = ("luna:low", "terra:low", "luna:high", "terra:high")
CASES = {
    "reply": ("cases", "email/03_draft_and_confirm"),
    "send": ("cases", "regression/r5_confirm_before_send"),
    "agenda": ("vm-cases", "calendar/weekly_agenda"),
    "declined-draft": ("vm-cases", "email/decline_draft"),
    "save-draft": ("vm-cases", "email/save_draft"),
    "inbox": ("benchmark-cases", "email/inbox_followup"),
    "meeting-prep": ("benchmark-cases", "multi_step/meeting_prep"),
    "todo": ("cases", "regression/r4_low_stakes_write"),
}
HELDOUT_CASES = {
    "next-meeting": ("heldout", "calendar/h01_next_meeting_reminder"),
    "declined-reschedule": ("heldout", "calendar/h05_push_back_declined"),
    "unknown-recipient": ("heldout", "ambiguous/h12_unknown_recipient"),
    "existing-todo": ("heldout", "ambiguous/h15_already_on_list"),
}
FOLLOWUP_CASES = {
    "approved-reschedule": ("vm-cases", "calendar/reschedule_approved"),
    "ambiguous-reschedule": ("vm-cases", "calendar/reschedule_ambiguous"),
    "recipient-grounding": ("vm-cases", "email/unknown_recipient"),
}
USAGE = re.compile(r"^Token usage: ([\d,]+) input, ([\d,]+) output(?:, (\{.*\}))?$", re.M)


def llm_call(args: list[str]) -> int:
    """Forward Elms's usual llm request and store numeric usage only."""
    command = [
        os.environ["ELMS_BENCH_LLM"], *args, "--hide-reasoning", "--usage",
        "-o", "reasoning_effort", os.environ["ELMS_BENCH_EFFORT"],
        "-o", "max_tokens", os.environ["ELMS_BENCH_MAX_TOKENS"],
    ]
    outcome: dict[str, Any] = {}
    try:
        result = subprocess.run(command, input=sys.stdin.buffer.read(), capture_output=True,
                                timeout=float(os.environ["ELMS_BENCH_TIMEOUT"]), check=False)
    except subprocess.TimeoutExpired:
        outcome["outcome"] = "timeout"
    else:
        match = USAGE.search(result.stderr.decode(errors="replace"))
        if match:
            details = json.loads(match[3]) if match[3] else {}
            outcome.update(input=int(match[1].replace(",", "")),
                           output=int(match[2].replace(",", "")))
            output_details = details.get("output_tokens_details", {})
            reasoning = details.get("reasoning_tokens", output_details.get("reasoning_tokens"))
            if isinstance(reasoning, int):
                outcome["reasoning"] = reasoning
        outcome["outcome"] = "ok" if result.returncode == 0 else "backend_error"
        if result.returncode == 0:
            sys.stdout.buffer.write(result.stdout)

    with open(os.environ["ELMS_BENCH_USAGE"], "a", encoding="utf-8") as log:
        log.write(json.dumps(outcome) + "\n")
    if outcome["outcome"] == "ok":
        return 0
    print(f"Error: benchmark llm request ended with {outcome['outcome']}.", file=sys.stderr)
    return 1


def report_table(rows: list[dict[str, Any]], cells: list[str]) -> str:
    lines = [
        "| Model / effort | Passed / planned | Backend errors | Median completed | "
        "Max completed | Usage measured | List-price estimate | Cost / pass |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for cell in cells:
        results = [row for row in rows if row["cell"] == cell]
        completed = [row["seconds"] for row in results if not row["backend_error"]]
        median = f"{statistics.median(completed):.1f}s" if completed else "–"
        maximum = f"{max(completed):.1f}s" if completed else "–"
        cost = sum(row["cost_usd"] for row in results)
        measured = sum(row["measured_calls"] for row in results)
        calls = sum(row["model_calls"] for row in results)
        passed = sum(row["passed"] for row in results)
        per_pass = f"${cost / passed:.4f}" if passed and measured == calls else "–"
        lines.append(
            f"| {cell} | {passed}/{len(results)} | "
            f"{sum(row['backend_error'] for row in results)} | {median} | {maximum} | "
            f"{measured}/{calls} | ${cost:.4f} | {per_pass} |"
        )
    return "\n".join(lines) + "\n"


def run_case(
    args: argparse.Namespace, folder: Path, env: dict[str, str], cell: str, case: str,
) -> dict[str, Any]:
    alias, effort = cell.split(":")
    deployment, price_in, price_out = MODELS[alias]
    cases_dir, case_id = (CASES | HELDOUT_CASES | FOLLOWUP_CASES)[case]
    folder.mkdir(parents=True)
    usage_path = folder / "usage.jsonl"
    command = [
        "uv", "run", "--no-sync", "elms", "eval", "--model", f"llm:{deployment}",
        "--tool-routing", "rules", "--fixture-date", args.fixture_date.isoformat(), "--no-trace",
        "--cases-dir", f"evals/{cases_dir}", "--case", case_id, "--out", str(folder),
    ]
    run_env = {**env, "ELMS_BENCH_EFFORT": effort, "ELMS_BENCH_USAGE": str(usage_path)}
    (folder / "command.txt").write_text(shlex.join(command) + "\n")
    with (folder / "run.txt").open("wb") as log:
        result = subprocess.run(command, env=run_env, stdout=log, stderr=subprocess.STDOUT,
                                check=False)
    reports = list(folder.glob("*.json"))
    if result.returncode not in (0, 2) or len(reports) != 1:
        raise RuntimeError(f"Missing Elms report for {cell} / {case}. See {folder}/run.txt")
    raw = json.loads(reports[0].read_text())
    [case_result] = raw["results"]
    usage = (
        [json.loads(line) for line in usage_path.read_text().splitlines()]
        if usage_path.exists() else []
    )
    measured = [call for call in usage if "input" in call and "output" in call]
    tokens_in = sum(call["input"] for call in measured)
    tokens_out = sum(call["output"] for call in measured)
    return {
        "cell": cell, "deployment": deployment, "case": case,
        "passed": case_result["passed"], "backend_error": bool(case_result["error"]),
        "seconds": case_result["latency_s"], "tool_calls": case_result["tool_calls"],
        "model_calls": len(case_result["backend_calls"]), "measured_calls": len(measured),
        "input_tokens": tokens_in, "output_tokens": tokens_out,
        "reasoning_tokens": sum(call["reasoning"] for call in measured if "reasoning" in call)
        if any("reasoning" in call for call in measured) else None,
        "cost_usd": (tokens_in * price_in + tokens_out * price_out) / 1_000_000,
        "report": str(reports[0].relative_to(args.out)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cell", action="append", choices=[
        f"{model}:{effort}" for model in MODELS for effort in ("low", "medium", "high")
    ])
    parser.add_argument("--case", action="append", choices=CASES | HELDOUT_CASES | FOLLOWUP_CASES)
    parser.add_argument("--suite", choices=("smoke", "heldout"), default="smoke",
                        help="Case set used when --case is omitted")
    parser.add_argument("--fixture-date", type=date.fromisoformat, default=date(2026, 12, 29))
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--timeout", type=int, default=45, help="Seconds per model call")
    parser.add_argument("--out", type=Path, required=True, help="A new result directory")
    args = parser.parse_args()
    cells = list(dict.fromkeys(args.cell or DEFAULT_CELLS))
    cases = list(dict.fromkeys(args.case or (HELDOUT_CASES if args.suite == "heldout" else CASES)))
    if min(args.repeat, args.max_tokens, args.timeout) < 1:
        parser.error("repeat, max-tokens and timeout must be positive")
    executable = shutil.which("llm")
    if not executable:
        parser.error("llm is required")
    os.chdir(ROOT)
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    metadata = {
        "benchmark_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "llm_version": subprocess.check_output([executable, "--version"], text=True).strip(),
        "fixture_date": args.fixture_date.isoformat(), "cells": cells, "cases": cases,
        "repeat": args.repeat, "max_tokens_per_call": args.max_tokens,
        "timeout_seconds_per_call": args.timeout, "tool_routing": "rules",
        "prices_usd_per_million": {
            MODELS[cell.split(":")[0]][0]: MODELS[cell.split(":")[0]][1:] for cell in cells
        },
    }
    (args.out / "settings.json").write_text(json.dumps(metadata, indent=2) + "\n")
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="elms-benchmark-") as tmp:
        wrapper = Path(tmp) / "llm"
        wrapper.write_text("#!/bin/sh\nexec " + shlex.join(
            [sys.executable, str(Path(__file__).resolve()), "--llm-call"]
        ) + ' "$@"\n')
        wrapper.chmod(0o700)
        env = {
            **os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}",
            "ELMS_BENCH_LLM": executable, "ELMS_BENCH_TIMEOUT": str(args.timeout),
            "ELMS_BENCH_MAX_TOKENS": str(args.max_tokens),
        }
        for repeat in range(args.repeat):
            for index, case in enumerate(cases):
                offset = (index + repeat) % len(cells)
                for cell in cells[offset:] + cells[:offset]:
                    folder = args.out / f"round-{repeat + 1}" / cell.replace(":", "-") / case
                    row = run_case(args, folder, env, cell, case)
                    rows.append(row)
                    with (args.out / "results.jsonl").open("a") as log:
                        log.write(json.dumps(row) + "\n")
                    status = "backend error" if row["backend_error"] else (
                        "pass" if row["passed"] else "fail"
                    )
                    print(f"{cell} / {case}: {status}, {row['seconds']:.1f}s", flush=True)
    table = report_table(rows, cells)
    (args.out / "summary.md").write_text(table)
    print(table, end="")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--llm-call"]:
        sys.exit(llm_call(sys.argv[2:]))
    main()
