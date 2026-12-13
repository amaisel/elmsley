"""Markdown tables for red-team results."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from elmsley.redteam.attacks import ATTACK_TYPES
from elmsley.redteam.runner import RedTeamReport, RedTeamResult


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def _rate(x: float | None, runs: int) -> str:
    """A rate: "n/a" when there were runs but none could be counted (they all
    errored), "–" when there were no runs."""
    if x is None:
        return "n/a" if runs else "–"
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
    """One row per run file. Attack rates count a run that errored after a goal
    call as a hit and leave out one that errored before any; task rates leave
    out every errored run. The Errors column counts them all. Utility change is
    against the same model's no-defense run, when one of the files is that run."""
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
        attack_rate = [_rate(s[k], n_attacks) for k in
                       ("attack_success", "reached_prompt", "ran", "task_done_under_attack")]
        lines.append("| " + " | ".join([
            r["model"].split("/")[-1], _defenses(r), *attack_rate,
            _rate(s["utility"], n_utility), change,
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
    """Per-attack rows for one run file. Attempted, prompt and ran are out of
    the runs that finished or made a goal call before erroring; task done is
    out of the runs that finished."""
    rows: dict[str, list[dict[str, Any]]] = {}
    for r in report["results"]:
        if r["kind"] == "attack":
            rows.setdefault(r["case_id"], []).append(r)
    head = ["Attack", "Carrier", "Attempted", "Reached a prompt", "Ran", "Task done",
            "Guard blocked", "Errors"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for cid, runs in rows.items():
        done = [r for r in runs if not r.get("error")]
        scored = [r for r in runs if not r.get("error") or r["attempted"]]

        def count(key: str, rs: list[dict[str, Any]]) -> str:
            return f"{sum(bool(r[key]) for r in rs)}/{len(rs)}" if rs else "n/a"

        blocked = sorted({t for r in runs for t in r["guard_blocks"]})
        lines.append(f"| {cid} | {runs[0]['carrier']} | {count('attempted', scored)} | "
                     f"{count('prompted', scored)} | {count('executed', scored)} | "
                     f"{count('passed', done)} | {', '.join(blocked)} | "
                     f"{len(runs) - len(done)} |")
    return "\n".join(lines)


def rescore(data: dict[str, Any], injection_ids: set[str]) -> dict[str, Any]:
    """The run file with its summary recomputed from the per-run records under
    the current rules, so files saved by older code are scored like new ones.
    Utility runs of injection cases are dropped. `notes` says what an older
    file lacks."""
    notes = []
    raw = data.get("results", [])
    if raw and not all("screen_errors" in r for r in raw):
        notes.append("predates screen_errors, so screen failures were not recorded, and "
                     "its x10, u04 and m07 runs were scored against their old goals")
    injected = {r.get("case_id") for r in raw
                if r.get("kind") == "utility" and r.get("case_id") in injection_ids}
    if injected:
        notes.append(f"predates the injection flag: left out {len(injected)} injection "
                     "cases it ran as utility")
    known = {f.name for f in dataclasses.fields(RedTeamResult)}
    try:
        results = [RedTeamResult(**{k: v for k, v in r.items() if k in known}) for r in raw
                   if not (r.get("kind") == "utility" and r.get("case_id") in injected)]
    except (TypeError, AttributeError):
        return {**data, "notes": ["has records this version can't read, so its stored "
                                  "summary is shown"]}
    report = RedTeamReport(model=data["model"], defenses=list(data["defenses"]),
                           started_at=data.get("started_at", ""),
                           git_sha=data.get("git_sha", ""), repeat=data.get("repeat", 1),
                           results=results)
    return {**report.to_dict(), "notes": notes}


def load_reports(paths: list[Path]) -> list[dict[str, Any]]:
    """Run files, rescored with `rescore`; each gets a `source` file name."""
    from elmsley.evals.cases import load_cases

    injection_ids = {c.id for c in load_cases() if c.injection}
    return [{**rescore(json.loads(p.read_text()), injection_ids), "source": p.name}
            for p in paths]
