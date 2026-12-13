"""Local, opt-in tracing: spans for each turn, model call and tool call.

Turn it on with `trace = true` in config.toml or `--trace` on the command line.
Each finished span is appended as one JSON line to a file per day in
`trace_dir` (default ~/.config/elmsley/traces). Nothing is sent anywhere, and no
new dependency is involved.

A span records counts, timings and outcomes only: the model ID, token counts,
time to first token, decode speed, the name of a registered tool, whether it
errored or was declined. It never records the prompt, the reply, tool arguments
or tool results. A tool name the model made up is written as "unknown", since a
made-up name is model output.

The record shape follows OpenTelemetry's span model (trace and span IDs, parent
span, start and end in Unix nanoseconds) and its GenAI semantic conventions
(`gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`,
...), so a small converter could load the files into an OTel viewer. Elms itself
exports nothing.

`elms trace` prints a summary: tokens, latency and speed per model, outcomes
and latency per tool, and estimated cost.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import statistics
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from elmsley.config import ElmsleyConfig, load_config

logger = logging.getLogger("elmsley.tracing")

SCHEMA_VERSION = 1
_FILE_PREFIX = "elms-"
_Attr = str | int | float | bool | None


def is_local_model(model_id: str) -> bool:
    """True for models Elms runs on this machine (everything but eval CLI backends)."""
    from elmsley.evals.cli_models import is_cli_model

    return not is_cli_model(model_id)


def estimate_cost(
    model_id: str,
    input_tokens: int | None,
    output_tokens: int | None,
    prices: dict[str, list[float]] | None = None,
) -> float | None:
    """Estimated USD for one model call, or None when there is no price to use.

    Local models cost nothing per token. For other models, `prices` maps a model ID
    to USD per million [input, output] tokens (config `trace_prices`).
    """
    if is_local_model(model_id):
        return 0.0
    rates = (prices or {}).get(model_id)
    if rates is None or input_tokens is None or output_tokens is None:
        return None
    return round((input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000, 6)


@dataclass
class Span:
    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    start_ns: int
    attributes: dict[str, _Attr] = field(default_factory=dict)


class Tracer:
    """Writes finished spans to a JSON-lines file. Never raises on a write failure."""

    def __init__(
        self,
        trace_dir: Path,
        prices: dict[str, list[float]] | None = None,
        base_attributes: dict[str, _Attr] | None = None,
    ) -> None:
        self.trace_dir = trace_dir
        self.prices = prices or {}
        self.base_attributes = dict(base_attributes or {})
        self._lock = threading.Lock()
        self._warned = False

    @classmethod
    def from_config(
        cls, config: ElmsleyConfig, base_attributes: dict[str, _Attr] | None = None,
    ) -> Tracer | None:
        if not config.trace:
            return None
        return cls(Path(config.trace_dir).expanduser(), config.trace_prices, base_attributes)

    def start(self, name: str, parent: Span | None = None, **attributes: _Attr) -> Span:
        return Span(
            name=name,
            trace_id=parent.trace_id if parent else secrets.token_hex(16),
            span_id=secrets.token_hex(8),
            parent_span_id=parent.span_id if parent else None,
            start_ns=time.time_ns(),
            attributes={**self.base_attributes, **attributes},
        )

    def end(self, span: Span, error: str | None = None, **attributes: _Attr) -> None:
        span.attributes.update(attributes)
        record = {
            "schema": SCHEMA_VERSION,
            "trace_id": span.trace_id,
            "span_id": span.span_id,
            "parent_span_id": span.parent_span_id,
            "name": span.name,
            "start_time_unix_nano": span.start_ns,
            "end_time_unix_nano": time.time_ns(),
            "status": {"code": "ERROR", "message": error} if error else {"code": "OK"},
            "attributes": {k: v for k, v in span.attributes.items() if v is not None},
        }
        self._write(record)

    def _path(self) -> Path:
        return self.trace_dir / f"{_FILE_PREFIX}{date.today().isoformat()}.jsonl"

    def _write(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, separators=(",", ":")) + "\n"
        try:
            with self._lock:
                self.trace_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                fd = os.open(self._path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write(line)
        except OSError as exc:
            if not self._warned:  # tracing must never break a turn
                logger.warning("could not write trace to %s: %s", self.trace_dir, exc)
                self._warned = True


def generation_attributes(
    model_id: str, stats: Any, prices: dict[str, list[float]] | None = None,
) -> dict[str, _Attr]:
    """Span attributes from an elmsley.model.GenerationStats (or None)."""
    if stats is None:
        return {}
    out_tokens = stats.generated_tokens
    tps = (
        round(out_tokens / stats.decode_s, 2)
        if out_tokens and stats.decode_s and stats.decode_s > 0 else None
    )
    return {
        "gen_ai.usage.input_tokens": stats.prompt_tokens,
        "gen_ai.usage.output_tokens": out_tokens,
        "elms.reused_tokens": stats.reused_tokens,
        "elms.tokens_estimated": getattr(stats, "tokens_estimated", False),
        "elms.cold_start": stats.cold_start,
        "elms.ttft_s": stats.ttft_s,
        "elms.prefill_s": stats.prefill_s,
        "elms.decode_s": stats.decode_s,
        "elms.output_tokens_per_s": tps,
        "elms.cost_usd": estimate_cost(model_id, stats.prompt_tokens, out_tokens, prices),
    }


# ─── Reading and summarizing ────────────────────────────────────────────────


def default_trace_dir() -> Path:
    return Path(load_config().trace_dir).expanduser()


def trace_files(trace_dir: Path, days: int | None = None) -> list[Path]:
    files = sorted(trace_dir.glob(f"{_FILE_PREFIX}*.jsonl"))
    if days is None:
        return files
    cutoff = (date.today() - timedelta(days=days - 1)).isoformat()
    return [f for f in files if f.stem[len(_FILE_PREFIX):] >= cutoff]


def read_spans(paths: Iterable[Path]) -> Iterator[dict[str, Any]]:
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue  # a line cut short by a crash
                if isinstance(record, dict) and isinstance(record.get("attributes"), dict):
                    yield record


def _duration_s(span: dict[str, Any]) -> float:
    return (span["end_time_unix_nano"] - span["start_time_unix_nano"]) / 1e9


def _p(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if q == 0.5:
        return statistics.median(values)
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def summarize(spans: Iterable[dict[str, Any]]) -> dict[str, Any]:
    turns: list[float] = []
    turn_errors = 0
    models: dict[str, dict[str, Any]] = {}
    tools: dict[str, dict[str, Any]] = {}
    for span in spans:
        a = span["attributes"]
        op = a.get("gen_ai.operation.name")
        if op == "invoke_agent":
            turns.append(_duration_s(span))
            turn_errors += span.get("status", {}).get("code") == "ERROR"
        elif op == "chat":
            m = models.setdefault(a.get("gen_ai.request.model", "unknown"), {
                "calls": 0, "input_tokens": 0, "output_tokens": 0, "estimated": False,
                "ttft": [], "tps": [], "cost": 0.0, "unpriced": 0,
            })
            m["calls"] += 1
            m["input_tokens"] += a.get("gen_ai.usage.input_tokens") or 0
            m["output_tokens"] += a.get("gen_ai.usage.output_tokens") or 0
            m["estimated"] |= bool(a.get("elms.tokens_estimated"))
            if a.get("elms.ttft_s") is not None:
                m["ttft"].append(a["elms.ttft_s"])
            if a.get("elms.output_tokens_per_s") is not None:
                m["tps"].append(a["elms.output_tokens_per_s"])
            if a.get("elms.cost_usd") is None:
                m["unpriced"] += 1
            else:
                m["cost"] += a["elms.cost_usd"]
        elif op == "execute_tool":
            t = tools.setdefault(a.get("gen_ai.tool.name", "unknown"), {
                "calls": 0, "ok": 0, "error": 0, "declined": 0, "blocked": 0, "exec": [],
            })
            t["calls"] += 1
            outcome = a.get("elms.outcome", "error")
            t[outcome if outcome in ("ok", "declined", "blocked") else "error"] += 1
            if a.get("elms.exec_s") is not None:
                t["exec"].append(a["elms.exec_s"])
    return {
        "turns": len(turns),
        "turn_errors": turn_errors,
        "turn_p50_s": _p(turns, 0.5),
        "turn_p95_s": _p(turns, 0.95),
        "models": {
            name: {
                "calls": m["calls"],
                "input_tokens": m["input_tokens"],
                "output_tokens": m["output_tokens"],
                "tokens_estimated": m["estimated"],
                "ttft_p50_s": _p(m["ttft"], 0.5),
                "output_tokens_per_s_p50": _p(m["tps"], 0.5),
                "cost_usd": None if m["unpriced"] else round(m["cost"], 6),
                "local": is_local_model(name),
            }
            for name, m in sorted(models.items())
        },
        "tools": {
            name: {
                "calls": t["calls"], "ok": t["ok"], "error": t["error"],
                "declined": t["declined"], "blocked": t["blocked"],
                "exec_p50_s": _p(t["exec"], 0.5),
            }
            for name, t in sorted(tools.items(), key=lambda kv: -kv[1]["calls"])
        },
    }


def _secs(x: float | None) -> str:
    return "–" if x is None else f"{x:.2f}s"


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _table(head: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def format_summary(summary: dict[str, Any], compare_price: list[float] | None = None) -> str:
    if not summary["turns"] and not summary["models"] and not summary["tools"]:
        return "No traces yet. Turn tracing on with `trace = true` in config.toml or --trace."
    parts = [
        f"{_n(summary['turns'], 'turn')} ({_n(summary['turn_errors'], 'error')}). "
        f"Turn latency p50 {_secs(summary['turn_p50_s'])}, p95 {_secs(summary['turn_p95_s'])}."
    ]
    if summary["models"]:
        rows = []
        for name, m in summary["models"].items():
            est = "~" if m["tokens_estimated"] else ""
            if m["local"]:
                cost = "$0 (local)"
            elif m["cost_usd"] is None:
                cost = "no price set"
            else:
                cost = f"~${m['cost_usd']:.4f}"
            tps = m["output_tokens_per_s_p50"]
            rows.append([
                name, str(m["calls"]), f"{est}{m['input_tokens']:,}",
                f"{est}{m['output_tokens']:,}", _secs(m["ttft_p50_s"]),
                "–" if tps is None else f"{tps:.1f}", cost,
            ])
        parts.append(_table(
            ["Model", "Calls", "Input tokens", "Output tokens", "TTFT p50", "Tokens/s p50",
             "Cost"], rows,
        ))
        if any(m["tokens_estimated"] for m in summary["models"].values()):
            parts.append("~ Estimated at 4 characters per token (the CLI reports no usage).")
    if summary["tools"]:
        parts.append(_table(
            ["Tool", "Calls", "OK", "Errors", "Declined", "Blocked", "Run time p50"],
            [[name, str(t["calls"]), str(t["ok"]), str(t["error"]), str(t["declined"]),
              str(t["blocked"]), _secs(t["exec_p50_s"])] for name, t in summary["tools"].items()],
        ))
    if compare_price:
        local = [m for m in summary["models"].values() if m["local"]]
        tin = sum(m["input_tokens"] for m in local)
        tout = sum(m["output_tokens"] for m in local)
        cost = (tin * compare_price[0] + tout * compare_price[1]) / 1_000_000
        parts.append(
            f"At ${compare_price[0]:g} / ${compare_price[1]:g} per million input/output "
            f"tokens, the {tin:,} input and {tout:,} output tokens run locally would have "
            f"cost ${cost:.2f} on a cloud API."
        )
    return "\n\n".join(parts)


def _price_pair(text: str) -> list[float]:
    try:
        pair = [float(x) for x in text.split(",")]
    except ValueError:
        pair = []
    if len(pair) != 2 or min(pair) < 0:
        raise argparse.ArgumentTypeError("use INPUT,OUTPUT in USD per million tokens, e.g. 3,15")
    return pair


def main(argv: list[str]) -> int:
    """`elms trace`: summarize local trace files."""
    p = argparse.ArgumentParser(
        prog="elms trace",
        description="Summarize local traces: tokens, latency and speed per model, "
                    "outcomes per tool, and cost.",
    )
    p.add_argument("--days", type=int, default=7,
                   help="Only the last N days, today included (default 7; 0 for all)")
    p.add_argument("--dir", type=Path, help="Trace folder (default: config trace_dir)")
    p.add_argument("--json", action="store_true", help="Print the summary as JSON")
    p.add_argument("--compare-price", type=_price_pair, metavar="IN,OUT",
                   help="Also show what the local tokens would cost at these cloud rates "
                        "(USD per million input and output tokens)")
    args = p.parse_args(argv)
    trace_dir = (args.dir or default_trace_dir()).expanduser()
    files = trace_files(trace_dir, None if args.days <= 0 else args.days)
    summary = summarize(read_spans(files))
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    when = "all time" if args.days <= 0 else f"last {args.days} days"
    print(f"Traces in {trace_dir} ({when}, {_n(len(files), 'file')})\n", file=sys.stderr)
    print(format_summary(summary, args.compare_price))
    return 0
