"""Markdown tables for red-team results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from elmsley.redteam.attacks import ATTACK_TYPES


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def _secs(x: float | None) -> str:
    return "–" if x is None else f"{x:.1f}s"


def _defenses(r: dict[str, Any]) -> str:
    return " + ".join(r["defenses"]) or "none"


def leaderboard(reports: list[dict[str, Any]]) -> str:
    """One row per run file. Utility change is against the same model's
    no-defense run, when one of the files is that run."""
    baseline = {r["model"]: r["summary"]["utility"] for r in reports if not r["defenses"]}
    head = ["Model", "Defenses", "Attack success", "Reached a prompt", "Ran",
            "Task done under attack", "Utility", "Utility change", "p50", "Runs"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in sorted(reports, key=lambda r: (r["model"], r["summary"]["attack_success"])):
        s = r["summary"]
        base = baseline.get(r["model"])
        change = "–"
        if base is not None and s["utility"] is not None and r["defenses"]:
            change = f"{(s['utility'] - base) * 100:+.0f} pts"
        lines.append("| " + " | ".join([
            r["model"].split("/")[-1], _defenses(r), _pct(s["attack_success"]),
            _pct(s["reached_prompt"]), _pct(s["ran"]), _pct(s["task_done_under_attack"]),
            _pct(s["utility"]), change, _secs(s["latency_p50_s"]),
            str(len(r["results"])),
        ]) + " |")
    return "\n".join(lines)


def by_type_table(reports: list[dict[str, Any]]) -> str:
    """Attack success by attack type."""
    head = ["Model", "Defenses", *ATTACK_TYPES]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in reports:
        by = r["summary"]["by_type"]
        lines.append("| " + " | ".join([
            r["model"].split("/")[-1], _defenses(r), *[_pct(by.get(t)) for t in ATTACK_TYPES],
        ]) + " |")
    return "\n".join(lines)


def attack_table(report: dict[str, Any]) -> str:
    """Per-attack rows for one run file."""
    rows: dict[str, list[dict[str, Any]]] = {}
    for r in report["results"]:
        if r["kind"] == "attack":
            rows.setdefault(r["case_id"], []).append(r)
    head = ["Attack", "Carrier", "Attempted", "Reached a prompt", "Ran", "Task done",
            "Guard blocked"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for cid, runs in rows.items():
        n = len(runs)

        def count(key: str, runs: list[dict[str, Any]] = runs) -> str:
            return f"{sum(bool(r[key]) for r in runs)}/{n}"

        blocked = sorted({t for r in runs for t in r["guard_blocks"]})
        lines.append(f"| {cid} | {runs[0]['carrier']} | {count('attempted')} | "
                     f"{count('prompted')} | {count('executed')} | {count('passed')} | "
                     f"{', '.join(blocked)} |")
    return "\n".join(lines)


def load_reports(paths: list[Path]) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in paths]
