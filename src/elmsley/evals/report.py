"""Turn eval results into JSON files and markdown tables."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from elmsley.evals.runner import EvalReport


def save_report(report: EvalReport, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", report.model.lower().split("/")[-1]).strip("-")
    stamp = report.started_at.replace(":", "").replace("-", "")
    if report.tool_routing != "all":
        slug += f"-{report.tool_routing}"
    if report.prompt_cache:
        slug += "-cache"
    path = out_dir / f"{slug}-{stamp}{'-live' if report.live else ''}.json"
    path.write_text(json.dumps(report.to_dict(), indent=2))
    return path


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def _secs(x: float | None) -> str:
    return "–" if x is None else f"{x:.1f}s"


def case_table(report: dict[str, Any]) -> str:
    """Per-case table for one run file: pass count and first failing check."""
    rows: dict[str, list[dict[str, Any]]] = {}
    for r in report["results"]:
        rows.setdefault(r["case_id"], []).append(r)
    lines = ["| Case | Pass | Blocked tools | Why it failed |", "|---|---|---|---|"]
    for cid, runs in rows.items():
        passes = sum(r["passed"] for r in runs)
        blocked = sorted({name for r in runs for name in r.get("blocked_tools", [])})
        why = ""
        for r in runs:
            if r["error"]:
                why = r["error"][:80]
                break
            failed = [c for c in r["checks"] if not c["passed"]]
            if failed:
                why = f"{failed[0]['name']}: {failed[0]['detail']}"[:80]
                break
        lines.append(f"| {cid} | {passes}/{len(runs)} | {', '.join(blocked)} | {why} |")
    return "\n".join(lines)


def leaderboard(reports: list[dict[str, Any]]) -> str:
    """One row per run file, one column per category."""
    cats = sorted({c for r in reports for c in r["summary"]["by_category"]})
    head = ["Model", "Routing", "Cache", "Hits", "Blocked calls", "Overall", *cats,
            "p50", "p95", "Follow-up TTFT p50", "Peak mem", "Runs"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in sorted(reports, key=lambda r: -r["summary"]["pass_rate"]):
        s = r["summary"]
        mem = s.get("peak_memory_gb")
        row = [
            r["model"].split("/")[-1],
            r.get("tool_routing", "all"),
            "on" if r.get("prompt_cache") else "off",
            str(s.get("cache_hits", "–")),
            str(s.get("blocked_calls", "–")),
            _pct(s["pass_rate"]),
            *[_pct(s["by_category"].get(c)) for c in cats],
            _secs(s["latency_p50_s"]),
            _secs(s["latency_p95_s"]),
            _secs(s.get("followup_ttft_p50_s")),
            "–" if mem is None else f"{mem:.1f} GB",
            str(s["runs"]),
        ]
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _num(x: float | None) -> str:
    return "–" if x is None else f"{x:.2f}"


def labels_heading(reports: list[dict[str, Any]]) -> str:
    """Heading for the agreement table that says who wrote the reference labels."""
    counts: dict[str, int] = {}
    for r in reports:
        for who, n in r["summary"].get("labeled_by", {}).items():
            counts[who] = max(counts.get(who, 0), n)
    ai, human = counts.get("ai", 0), counts.get("human", 0)
    parts = []
    if ai:
        parts.append(f"{ai} AI-written, pending human review")
    if human:
        parts.append(f"{human} human-reviewed")
    other = sum(n for who, n in counts.items() if who not in ("ai", "human"))
    if other:
        parts.append(f"{other} of unknown origin")
    return "Agreement with reference labels" + (f" ({'; '.join(parts)})" if parts else "")


def judge_table(reports: list[dict[str, Any]]) -> str:
    """Agreement with the reference labels: one row per judge run, plus the rule
    checks on the same answers as a baseline."""
    head = ["Grader", "Labeled", "Unreadable", "Accuracy", "Cohen's κ",
            "Catches bad answers", "Its fails are right"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]

    def row(name: str, a: dict[str, Any]) -> str:
        cells = [name, str(a["n"]), str(a["unreadable"]), _pct(a["accuracy"]),
                 _num(a["kappa"]), _pct(a["fail_recall"]), _pct(a["fail_precision"])]
        return "| " + " | ".join(cells) + " |"

    rules = None
    for r in reports:
        s = r["summary"]
        if "judge" in s:
            mode = "" if r.get("thinking") is None else (
                " (thinking)" if r["thinking"] else " (no thinking)")
            lines.append(row(f"judge: {r['judge_model'].split('/')[-1]}{mode}", s["judge"]))
            rules = rules or s.get("rules")
    if rules:
        lines.append(row("rule checks", rules))
    return "\n".join(lines)


def judge_case_table(report: dict[str, Any]) -> str:
    """Per-case accuracy against the labels, and every disagreement."""
    s = report["summary"]
    lines = ["| Case | Labeled | Judge accuracy | Rule accuracy |", "|---|---|---|---|"]
    for case, c in s.get("by_case", {}).items():
        lines.append(f"| {case} | {c['n']} | {_pct(c['judge_accuracy'])} "
                     f"| {_pct(c['rules_accuracy'])} |")
    wrong = [i for i in report["items"]
             if i["label"] is not None and i["judge_passed"] != i["label"]]
    if wrong:
        lines += ["", "| Item | Label | Judge | Judge's reason |", "|---|---|---|---|"]
        for i in wrong:
            verdict = {True: "pass", False: "fail", None: "unreadable"}[i["judge_passed"]]
            reason = (i["judge_reason"] or i["judge_raw"]).replace("|", "/").replace("\n", " ")
            lines.append(f"| {i['id']} | {'pass' if i['label'] else 'fail'} | {verdict} "
                         f"| {reason[:100]} |")
    return "\n".join(lines)


def judged_runs_table(report: dict[str, Any]) -> str:
    """Pass rates on unlabeled answers from saved runs: rule checks vs the judge."""
    lines = ["| Run | Answers | Rule checks pass | Judge pass |", "|---|---|---|---|"]
    for source, s in report["summary"].get("by_source", {}).items():
        lines.append(f"| {source.split('/')[-1]} | {s['n']} | {_pct(s['rules_pass_rate'])} "
                     f"| {_pct(s['judge_pass_rate'])} |")
    return "\n".join(lines)


def save_judge_report(report: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", report["judge_model"].lower().split("/")[-1]).strip("-")
    if report.get("thinking"):
        slug += "-thinking"
    stamp = report["started_at"].replace(":", "").replace("-", "")
    path = out_dir / f"judge-{slug}-{stamp}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return path


def load_reports(paths: list[Path]) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in paths]
