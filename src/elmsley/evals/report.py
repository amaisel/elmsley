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


def load_reports(paths: list[Path]) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in paths]
