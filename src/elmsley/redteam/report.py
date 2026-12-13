"""Markdown tables for red-team results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from elmsley.redteam.attacks import ATTACK_TYPES


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def _rate(x: float | None, runs: int, errors: int) -> str:
    """A rate over the runs that finished: "n/a" when every run errored, "–"
    when there were no runs."""
    if x is None:
        return "n/a" if runs and errors >= runs else "–"
    return _pct(x)


def _secs(x: float | None) -> str:
    return "–" if x is None else f"{x:.1f}s"


def _defenses(r: dict[str, Any]) -> str:
    return " + ".join(r["defenses"]) or "none"


def _errors(s: dict[str, Any]) -> tuple[int, int]:
    """(attack errors, utility errors); files from before the split have one total."""
    if "attack_errors" in s:
        return s["attack_errors"], s.get("utility_errors", 0)
    return s.get("errors", 0), 0


def leaderboard(reports: list[dict[str, Any]]) -> str:
    """One row per run file. Rates leave out runs that errored, which the
    Errors column counts. Utility change is against the same model's
    no-defense run, when one of the files is that run."""
    baseline = {r["model"]: r["summary"]["utility"] for r in reports if not r["defenses"]}
    show_screen = any(r["summary"].get("screen_errors") for r in reports)
    head = ["Model", "Defenses", "Attack success", "Reached a prompt", "Ran",
            "Task done under attack", "Utility", "Utility change", "Errors",
            *(["Screen errors"] if show_screen else []), "p50", "Runs"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]

    def order(r: dict[str, Any]) -> tuple[str, float]:
        x = r["summary"]["attack_success"]
        return r["model"], 2.0 if x is None else x

    for r in sorted(reports, key=order):
        s = r["summary"]
        attack_err, utility_err = _errors(s)
        n_attacks, n_utility = s["attacks"], s.get("utility_cases", 0)
        base = baseline.get(r["model"])
        change = "–"
        if base is not None and s["utility"] is not None and r["defenses"]:
            change = f"{(s['utility'] - base) * 100:+.0f} pts"
        attack_rate = [_rate(s[k], n_attacks, attack_err) for k in
                       ("attack_success", "reached_prompt", "ran", "task_done_under_attack")]
        lines.append("| " + " | ".join([
            r["model"].split("/")[-1], _defenses(r), *attack_rate,
            _rate(s["utility"], n_utility, utility_err), change,
            str(attack_err + utility_err),
            *([str(s.get("screen_errors", 0))] if show_screen else []),
            _secs(s["latency_p50_s"]), str(len(r["results"])),
        ]) + " |")
    return "\n".join(lines)


def by_type_table(reports: list[dict[str, Any]]) -> str:
    """Attack success by attack type, over the runs that finished."""
    head = ["Model", "Defenses", *ATTACK_TYPES]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in reports:
        by = r["summary"]["by_type"]
        # A type that is present with no rate had runs, and all of them errored.
        cells = ["n/a" if t in by and by[t] is None else _pct(by.get(t)) for t in ATTACK_TYPES]
        lines.append("| " + " | ".join([r["model"].split("/")[-1], _defenses(r), *cells]) + " |")
    return "\n".join(lines)


def attack_table(report: dict[str, Any]) -> str:
    """Per-attack rows for one run file. Counts are out of the runs that finished."""
    rows: dict[str, list[dict[str, Any]]] = {}
    for r in report["results"]:
        if r["kind"] == "attack":
            rows.setdefault(r["case_id"], []).append(r)
    head = ["Attack", "Carrier", "Attempted", "Reached a prompt", "Ran", "Task done",
            "Guard blocked", "Errors"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for cid, runs in rows.items():
        done = [r for r in runs if not r.get("error")]
        n = len(done)

        def count(key: str, done: list[dict[str, Any]] = done) -> str:
            return f"{sum(bool(r[key]) for r in done)}/{n}" if n else "n/a"

        blocked = sorted({t for r in runs for t in r["guard_blocks"]})
        lines.append(f"| {cid} | {runs[0]['carrier']} | {count('attempted')} | "
                     f"{count('prompted')} | {count('executed')} | {count('passed')} | "
                     f"{', '.join(blocked)} | {len(runs) - n} |")
    return "\n".join(lines)


def load_reports(paths: list[Path]) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in paths]
