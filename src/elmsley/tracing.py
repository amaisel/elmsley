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
from typing import TYPE_CHECKING, Any

from elmsley.config import ElmsleyConfig, load_config

if TYPE_CHECKING:
    from elmsley.model import GenerationStats

logger = logging.getLogger("elmsley.tracing")

SCHEMA_VERSION = 1
_FILE_PREFIX = "elms-"
_Attr = str | int | float | bool | None
_WARNED_DIRS: set[Path] = set()
DEFAULT_TRACE_DIR = Path(ElmsleyConfig.trace_dir).expanduser()


# Which backend a generate() function runs on. The function says so itself with an
# `elms_provider` attribute: "mlx" for Elms's own local backend, anything else for
# a backend that may leave the machine. Unlabelled functions count as not local,
# so a new cloud backend can never be reported as free by mistake.
LOCAL_PROVIDERS = frozenset({"mlx"})


def provider_of(generate: object) -> str:
    provider = getattr(generate, "elms_provider", None)
    return provider if isinstance(provider, str) and provider else "unknown"


def model_of(generate: object, default: str) -> str:
    """The model that served the latest call. A router that picks the backend per
    call (model_router.RoutedGenerate) says so with `elms_model`; any other
    generate() runs the model it was asked for."""
    model = getattr(generate, "elms_model", None)
    return model if isinstance(model, str) and model else default


def estimate_cost(
    model_id: str,
    local: bool,
    input_tokens: int | None,
    output_tokens: int | None,
    prices: dict[str, list[float]] | None = None,
) -> float | None:
    """Estimated USD for one model call, or None when there is no price to use.

    Local models cost nothing per token. For any other backend, `prices` maps a
    model ID to USD per million [input, output] tokens (config `trace_prices`).
    """
    if local:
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
        self._dir_ready = False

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
        # A blocking append of one short line (well under a millisecond on a local
        # disk). Kept synchronous so a span is on disk even if the turn crashes next.
        line = json.dumps(record, separators=(",", ":")) + "\n"
        try:
            with self._lock:
                if not self._dir_ready:
                    created = not self.trace_dir.exists()
                    self.trace_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                    # mkdir's mode applies only when it creates the folder. Tighten
                    # Elms's own folder even if it already existed; leave a folder
                    # the user chose themselves as they set it.
                    if created or self.trace_dir == DEFAULT_TRACE_DIR:
                        os.chmod(self.trace_dir, 0o700)
                    self._dir_ready = True
                fd = os.open(self._path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    os.fchmod(f.fileno(), 0o600)  # also an existing file with a wider mode
                    f.write(line)
        except OSError as exc:
            # Tracing must never break a turn. Warn once per folder per process,
            # not once per turn (a Tracer is built for each turn).
            if self.trace_dir not in _WARNED_DIRS:
                logger.warning("could not write trace to %s: %s", self.trace_dir, exc)
                _WARNED_DIRS.add(self.trace_dir)


def generation_attributes(
    model_id: str,
    stats: GenerationStats | None,
    provider: str,
    prices: dict[str, list[float]] | None = None,
) -> dict[str, _Attr]:
    """Span attributes for one model call. `provider` comes from provider_of()."""
    local = provider in LOCAL_PROVIDERS
    attrs: dict[str, _Attr] = {"elms.provider": provider, "elms.local": local}
    if stats is None:
        return attrs
    out_tokens = stats.generated_tokens
    tps = (
        round(out_tokens / stats.decode_s, 2)
        if out_tokens and stats.decode_s and stats.decode_s > 0 else None
    )
    attrs.update({
        "gen_ai.usage.input_tokens": stats.prompt_tokens,
        "gen_ai.usage.output_tokens": out_tokens,
        "elms.reused_tokens": stats.reused_tokens,
        "elms.tokens_estimated": stats.tokens_estimated,
        "elms.cold_start": stats.cold_start,
        "elms.prefill_s": stats.prefill_s,
        "elms.decode_s": stats.decode_s,
        "elms.output_tokens_per_s": tps,
        "elms.cost_usd": estimate_cost(model_id, local, stats.prompt_tokens, out_tokens, prices),
    })
    # An unstreamed call (a CLI backend) has no first token, only a total time.
    attrs["elms.call_s" if stats.tokens_estimated else "elms.ttft_s"] = stats.ttft_s
    return attrs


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
                if _well_formed(record):
                    yield record


def _well_formed(record: object) -> bool:
    """A span this summary can use; anything else (hand-edited, truncated) is skipped."""
    if not isinstance(record, dict) or not isinstance(record.get("attributes"), dict):
        return False
    times = (record.get("start_time_unix_nano"), record.get("end_time_unix_nano"))
    return all(isinstance(t, int) and not isinstance(t, bool) for t in times)


def _num(value: object) -> float | None:
    """A number from a span attribute, or None for anything else (a hand-edited
    or corrupted line must not crash the summary)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _text(value: object, default: str) -> str:
    return value if isinstance(value, str) and value else default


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
            status = span.get("status")
            turn_errors += isinstance(status, dict) and status.get("code") == "ERROR"
        elif op == "chat":
            m = models.setdefault(_text(a.get("gen_ai.request.model"), "unknown"), {
                "calls": 0, "input_tokens": 0, "output_tokens": 0, "estimated": False,
                "ttft": [], "call": [], "tps": [], "cost": 0.0, "priced": 0,
                "no_usage": 0, "local": True, "providers": set(),
            })
            # Local only if every call says so; old or unlabelled spans are not.
            m["local"] &= a.get("elms.local") is True
            m["providers"].add(_text(a.get("elms.provider"), "unknown"))
            m["calls"] += 1
            tin = _num(a.get("gen_ai.usage.input_tokens"))
            tout = _num(a.get("gen_ai.usage.output_tokens"))
            if tin is None and tout is None:
                m["no_usage"] += 1  # a failed or timed-out call reports no usage
            m["input_tokens"] += int(tin or 0)
            m["output_tokens"] += int(tout or 0)
            estimated = a.get("elms.tokens_estimated") is True
            m["estimated"] |= estimated
            for key, attr in (("ttft", "elms.ttft_s"), ("call", "elms.call_s"),
                              ("tps", "elms.output_tokens_per_s")):
                value = _num(a.get(attr))
                if value is not None and not (key == "ttft" and estimated):
                    m[key].append(value)
            cost = _num(a.get("elms.cost_usd"))
            if cost is not None:
                m["cost"] += cost
                m["priced"] += 1
        elif op == "execute_tool":
            t = tools.setdefault(_text(a.get("gen_ai.tool.name"), "unknown"), {
                "calls": 0, "ok": 0, "error": 0, "declined": 0, "blocked": 0, "exec": [],
            })
            t["calls"] += 1
            outcome = a.get("elms.outcome")
            t[outcome if outcome in ("ok", "declined", "blocked") else "error"] += 1
            exec_s = _num(a.get("elms.exec_s"))
            if exec_s is not None:
                t["exec"].append(exec_s)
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
                "call_p50_s": _p(m["call"], 0.5),
                "output_tokens_per_s_p50": _p(m["tps"], 0.5),
                # None only when no call of this model had a price. Calls that
                # reported no usage (failures) don't hide the others' cost.
                "cost_usd": round(m["cost"], 6) if m["priced"] else None,
                "calls_without_usage": m["no_usage"],
                "local": m["local"],
                "providers": sorted(m["providers"]),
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
            if m["calls_without_usage"] and not m["local"]:
                cost += f" ({_n(m['calls_without_usage'], 'call')} without usage)"
            tps = m["output_tokens_per_s_p50"]
            rows.append([
                name, ", ".join(m["providers"]), str(m["calls"]), f"{est}{m['input_tokens']:,}",
                f"{est}{m['output_tokens']:,}", _secs(m["ttft_p50_s"]),
                _secs(m["call_p50_s"]), "–" if tps is None else f"{tps:.1f}", cost,
            ])
        parts.append(_table(
            ["Model", "Backend", "Calls", "Input tokens", "Output tokens", "TTFT p50",
             "Call p50", "Tokens/s p50", "Cost"], rows,
        ))
        if any(m["tokens_estimated"] for m in summary["models"].values()):
            parts.append(
                "~ Estimated at 4 characters per token from the text Elms sends and gets back "
                "(the CLIs are not asked for usage). A CLI's own system prompt and any hidden "
                "reasoning tokens are not counted, so input tokens, output tokens and cost are "
                "lower bounds. Its timing is the whole call, shown as Call p50, not TTFT."
            )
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
    p.add_argument("--prune", type=int, metavar="DAYS",
                   help="Delete trace files older than the last DAYS days, then exit")
    p.add_argument("--compare-price", type=_price_pair, metavar="IN,OUT",
                   help="Also show what the local tokens would cost at these cloud rates "
                        "(USD per million input and output tokens)")
    args = p.parse_args(argv)
    trace_dir = (args.dir or default_trace_dir()).expanduser()
    if args.prune is not None:
        if args.prune < 1:
            p.error("--prune needs 1 or more days")
        keep = set(trace_files(trace_dir, args.prune))
        old = [f for f in trace_files(trace_dir) if f not in keep]
        for f in old:
            f.unlink()
        print(f"Deleted {_n(len(old), 'trace file')} from {trace_dir}.")
        return 0
    files = trace_files(trace_dir, None if args.days <= 0 else args.days)
    summary = summarize(read_spans(files))
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    when = "all time" if args.days <= 0 else f"last {args.days} days"
    print(f"Traces in {trace_dir} ({when}, {_n(len(files), 'file')})\n", file=sys.stderr)
    print(format_summary(summary, args.compare_price))
    return 0
