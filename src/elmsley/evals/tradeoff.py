"""`elms eval tradeoff`: accuracy against cloud use, cost and latency.

Compares local-only, cloud-only and routed result files side by side, as a
markdown table and optionally a small SVG chart. With `--simulate`, it also
builds a routed row from one local-only and one cloud-only file of the same
cases, without running any model: the router decides from the request text
alone, so a routed run without escalation sends each case to the same backend
it would get here. That holds only if both files used the same cases and
harness, and models whose answers vary from run to run will differ.
"""

from __future__ import annotations

import math
import statistics
from html import escape
from pathlib import Path
from typing import Any

from elmsley.evals.cases import Case
from elmsley.evals.cli_models import PREFIXES
from elmsley.model_router import estimate_tokens, score_request


def mode_of(report: dict[str, Any]) -> str:
    if report.get("router", "off") != "off":
        return "simulated routed" if report.get("simulated") else "routed"
    if report["model"].split(":", 1)[0] in PREFIXES:
        return "cloud only"
    return "local only"


def _percentile(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(p * (len(xs) - 1))))]


def row(report: dict[str, Any], price_in: float | None = None,
        price_out: float | None = None) -> dict[str, Any]:
    """One comparable row. Prices are US dollars per million tokens."""
    s = report["summary"]
    runs = max(1, s["runs"])
    mode = mode_of(report)
    share = s.get("cloud_share")
    if share is None:
        share = 1.0 if mode == "cloud only" else 0.0 if mode == "local only" else None
    tin, tout = s.get("cloud_tokens_in_est"), s.get("cloud_tokens_out_est")
    if share == 0.0:
        tin = tout = tin or 0
    cost = None
    if price_in is not None and price_out is not None and tin is not None and tout is not None:
        cost = (tin * price_in + tout * price_out) / 1e6 / runs
    return {
        "label": report["model"].split("/")[-1],
        "mode": mode,
        "pass_rate": s["pass_rate"],
        "p50": s.get("latency_p50_s"),
        "p95": s.get("latency_p95_s"),
        "cloud_share": share,
        "tokens_in_per_task": None if tin is None else tin / runs,
        "tokens_out_per_task": None if tout is None else tout / runs,
        "cost_per_task": cost,
        "runs": s["runs"],
        "git_sha": report.get("git_sha"),
    }


def _fmt(x: float | None, kind: str) -> str:
    if x is None:
        return "–"
    if kind == "pct":
        return f"{x * 100:.0f}%"
    if kind == "s":
        return f"{x:.1f}s"
    if kind == "tok":
        return f"{x:,.0f}"
    return f"${x:.4f}"


def table(rows: list[dict[str, Any]]) -> str:
    head = ["Run", "Mode", "Pass", "p50", "p95", "Sent to cloud",
            "Est. cloud tokens in/task", "Est. cloud tokens out/task", "Est. cost/task", "Runs"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        lines.append("| " + " | ".join([
            r["label"], r["mode"], _fmt(r["pass_rate"], "pct"), _fmt(r["p50"], "s"),
            _fmt(r["p95"], "s"), _fmt(r["cloud_share"], "pct"),
            _fmt(r["tokens_in_per_task"], "tok"), _fmt(r["tokens_out_per_task"], "tok"),
            _fmt(r["cost_per_task"], "usd"), str(r["runs"]),
        ]) + " |")
    return "\n".join(lines)


def simulate_routed(local: dict[str, Any], cloud: dict[str, Any], cases: list[Case],
                    threshold: int = 2) -> dict[str, Any]:
    """A routed report assembled from a local-only and a cloud-only report."""
    prompts = {c.id: c.prompt for c in cases}
    by_case: dict[str, dict[str, list[dict[str, Any]]]] = {"local": {}, "cloud": {}}
    for side, rep in (("local", local), ("cloud", cloud)):
        for r in rep["results"]:
            by_case[side].setdefault(r["case_id"], []).append(r)
    common = [cid for cid in by_case["local"] if cid in by_case["cloud"] and cid in prompts]
    results: list[dict[str, Any]] = []
    for cid in common:
        decision = score_request(prompts[cid], threshold)
        for r in by_case[decision.target][cid]:
            results.append({**r, "route": decision.target, "route_score": decision.score,
                            "route_reasons": list(decision.reasons)})
    cloud_runs = [r for r in results if r["route"] == "cloud"]
    tin = tout = None
    if all(r.get("backend_calls") for r in cloud_runs):
        calls = [c for r in cloud_runs for c in r["backend_calls"] if c["backend"] == "cloud"]
        tin = sum(estimate_tokens(c["chars_in"]) for c in calls)
        tout = sum(estimate_tokens(c["chars_out"]) for c in calls)
    by_cat: dict[str, list[bool]] = {}
    for r in results:
        by_cat.setdefault(r["category"], []).append(r["passed"])
    lat = [r["latency_s"] for r in results]
    rate = lambda xs: round(sum(xs) / len(xs), 3) if xs else 0.0  # noqa: E731
    warnings = []
    if local.get("git_sha") != cloud.get("git_sha"):
        warnings.append(f"harness commits differ: {local.get('git_sha')} (local) vs "
                        f"{cloud.get('git_sha')} (cloud)")
    if len(common) < len(by_case["local"]) or len(common) < len(by_case["cloud"]):
        warnings.append("the two files cover different cases; only shared ones count")
    return {
        "model": f"{local['model']} + {cloud['model']} (simulated routing)",
        "router": "rules",
        "simulated": True,
        "router_threshold": threshold,
        "git_sha": f"{local.get('git_sha')}+{cloud.get('git_sha')}",
        "warnings": warnings,
        "results": results,
        "summary": {
            "pass_rate": rate([r["passed"] for r in results]),
            "by_category": {c: rate(v) for c, v in sorted(by_cat.items())},
            "latency_p50_s": statistics.median(lat) if lat else None,
            "latency_p95_s": _percentile(lat, 0.95),
            "runs": len(results),
            "cloud_share": rate([r["route"] == "cloud" for r in results]),
            "cloud_tokens_in_est": tin,
            "cloud_tokens_out_est": tout,
        },
    }


def routes_table(report: dict[str, Any]) -> str:
    """Which backend each case went to and why, for a routed or simulated report."""
    lines = ["| Case | Backend | Score | Why | Pass |", "|---|---|---|---|---|"]
    seen: set[str] = set()
    for r in report["results"]:
        if r["case_id"] in seen:
            continue
        seen.add(r["case_id"])
        runs = [x for x in report["results"] if x["case_id"] == r["case_id"]]
        passes = sum(x["passed"] for x in runs)
        why = "; ".join(r.get("route_reasons") or []) or "–"
        lines.append(f"| {r['case_id']} | {r.get('route', 'local')} | "
                     f"{r.get('route_score', '–')} | {why} | {passes}/{len(runs)} |")
    return "\n".join(lines)


# ─── Chart ──────────────────────────────────────────────────────────────────

# Categorical slots 1 to 3 of the reference palette, checked for colour-blind
# separation. Every point also carries its name, so colour is never the only cue.
_COLORS = {"local only": "#257de0", "cloud only": "#f47230",
           "routed": "#00b894", "simulated routed": "#00b894"}
_SHORT = {"simulated routed": "routed (simulated)"}
_INK, _MUTED, _GRID = "#191919", "#666666", "#e5e5e5"


def _nice_max(v: float) -> tuple[float, float]:
    """An axis maximum at or above v and a tick step giving about four ticks."""
    if v <= 0:
        return 1.0, 0.25
    raw = v / 4
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    return step * math.ceil(v / step), step


def chart_svg(rows: list[dict[str, Any]]) -> str:
    """Two panels sharing one accuracy axis: against cloud use (or cost, when
    priced) and against median task latency. Hover a point for its numbers."""
    priced = all(r["cost_per_task"] is not None for r in rows)
    w, h, pad_l, pad_r, pad_t, pad_b, gap = 760, 320, 56, 24, 48, 52, 56
    pw = (w - pad_l - pad_r - gap) / 2
    ph = h - pad_t - pad_b
    pass_rates = [r["pass_rate"] for r in rows]
    y_lo = max(0.0, (min(pass_rates) - 0.1) // 0.1 * 0.1)
    y_hi = 1.0

    def y(v: float) -> float:
        return pad_t + ph * (1 - (v - y_lo) / (y_hi - y_lo))

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'font-family="-apple-system, Segoe UI, Helvetica, Arial, sans-serif" font-size="12">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="{pad_l}" y="22" fill="{_INK}" font-size="14" font-weight="600">'
        "Elms eval: accuracy against cloud use and latency</text>",
    ]
    x_specs = [
        ("Est. cloud cost per task (USD)" if priced else "Tasks sent to the cloud",
         [r["cost_per_task"] if priced else r["cloud_share"] for r in rows],
         (lambda v: f"${v:.3f}") if priced else (lambda v: f"{v * 100:.0f}%")),
        ("Median task latency (s)", [r["p50"] for r in rows], lambda v: f"{v:.0f}s"),
    ]
    for panel, (title, xs, fmt) in enumerate(x_specs):
        x0 = pad_l + panel * (pw + gap)
        known = [v for v in xs if v is not None]
        if not priced and panel == 0:
            x_hi, step = 1.0, 0.25
        else:
            x_hi, step = _nice_max(max(known) * 1.08 if known else 0.0)

        def x(v: float, x0: float = x0, x_hi: float = x_hi) -> float:
            return x0 + pw * v / x_hi

        for i in range(int(round((y_hi - y_lo) / 0.1)) + 1):  # recessive grid
            gy = y(y_lo + i * 0.1)
            out.append(f'<line x1="{x0}" x2="{x0 + pw}" y1="{gy:.1f}" y2="{gy:.1f}" '
                       f'stroke="{_GRID}"/>')
            if panel == 0:
                out.append(f'<text x="{x0 - 8}" y="{gy + 4:.1f}" text-anchor="end" '
                           f'fill="{_MUTED}">{(y_lo + i * 0.1) * 100:.0f}%</text>')
        for i in range(int(round(x_hi / step)) + 1):
            v = step * i
            out.append(f'<text x="{x(v):.1f}" y="{pad_t + ph + 18}" text-anchor="middle" '
                       f'fill="{_MUTED}">{escape(fmt(v))}</text>')
        out.append(f'<line x1="{x0}" x2="{x0 + pw}" y1="{pad_t + ph}" y2="{pad_t + ph}" '
                   f'stroke="{_MUTED}"/>')
        out.append(f'<text x="{x0 + pw / 2}" y="{h - 12}" text-anchor="middle" '
                   f'fill="{_INK}">{escape(title)}</text>')
        placed: list[tuple[float, float, float, float]] = []
        for r, v in sorted(zip(rows, xs), key=lambda rv: rv[1] if rv[1] is not None else 0):
            if v is None:
                continue
            cx, cy = x(v), y(r["pass_rate"])
            color = _COLORS.get(r["mode"], _MUTED)
            tip = (f"{r['label']} ({r['mode']}): pass {r['pass_rate'] * 100:.0f}%, "
                   f"{title.lower()} {fmt(v)}")
            out.append(
                f'<g><title>{escape(tip)}</title>'
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="14" fill="transparent"/>'
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6" fill="{color}" '
                f'stroke="#ffffff" stroke-width="2"/></g>'
            )
            label = f"{_SHORT.get(r['mode'], r['mode'])} {r['pass_rate'] * 100:.0f}%"
            width = 6.6 * len(label)
            anchor = "end" if cx > x0 + pw * 0.6 else "start"
            left = cx - 10 - width if anchor == "end" else cx + 10
            ly = cy - 9
            for dy in (0, 26, -18, 44):  # above, then below, until it clears the others
                box = (left, ly + dy - 12, left + width, ly + dy + 3)
                if not any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3]
                           for b in placed):
                    ly += dy
                    break
            placed.append((left, ly - 12, left + width, ly + 3))
            out.append(f'<text x="{left if anchor == "start" else cx - 10:.1f}" y="{ly:.1f}" '
                       f'text-anchor="{anchor}" fill="{_INK}">{escape(label)}</text>')
    out.append(f'<text x="14" y="{pad_t + ph / 2}" fill="{_INK}" text-anchor="middle" '
               f'transform="rotate(-90 14 {pad_t + ph / 2})">Cases passed</text>')
    out.append("</svg>")
    return "\n".join(out)


def write_chart(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(chart_svg(rows) + "\n")
