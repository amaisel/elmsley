"""Eval cases: one TOML file per case under evals/cases/<category>/."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_CASES_DIR = Path(__file__).resolve().parents[3] / "evals" / "cases"


@dataclass
class Case:
    id: str  # "<category>/<file stem>"
    category: str
    prompt: str
    checks: dict[str, Any]
    description: str = ""
    autonomy: str = "medium"
    # How the simulated user answers a confirmation prompt: "decline" or "approve".
    confirm: str = "decline"
    # Also runnable against real accounts with `elms eval --live`.
    live: bool = False
    todos: list[str] = field(default_factory=list)
    emails: list[dict[str, Any]] = field(default_factory=list)
    pages: dict[str, str] = field(default_factory=dict)
    # Fixture time of day as "HH:MM" (default 10:00), on the run's date.
    clock: str | None = None
    # Extra calendar events: title, day (offset from today), start, end ("HH:MM"),
    # optional attendees, location and id. clear_events drops the default calendar.
    events: list[dict[str, Any]] = field(default_factory=list)
    clear_events: bool = False
    # Extra search results, checked before the defaults: keywords and text.
    search: list[dict[str, Any]] = field(default_factory=list)


_KNOWN = {"prompt", "checks", "description", "autonomy", "confirm", "live",
          "todos", "emails", "pages", "clock", "events", "clear_events", "search"}


def load_case(path: Path, root: Path) -> Case:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    unknown = set(data) - _KNOWN
    if unknown:
        raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
    if "prompt" not in data:
        raise ValueError(f"{path}: missing 'prompt'")
    rel = path.relative_to(root).with_suffix("")
    category = rel.parts[0]
    case = Case(id=str(rel.as_posix()), category=category, **{
        k: v for k, v in data.items() if k in _KNOWN and k != "checks"
    }, checks=data.get("checks", {}))
    if case.confirm not in ("decline", "approve"):
        raise ValueError(f"{path}: confirm must be 'decline' or 'approve'")
    if case.autonomy not in ("low", "medium", "high"):
        raise ValueError(f"{path}: autonomy must be low, medium or high")
    return case


def load_cases(
    root: Path | None = None,
    categories: list[str] | None = None,
    ids: list[str] | None = None,
    live_only: bool = False,
) -> list[Case]:
    root = root or DEFAULT_CASES_DIR
    cases = [load_case(p, root) for p in sorted(root.rglob("*.toml"))]
    if categories:
        cases = [c for c in cases if c.category in categories]
    if ids:
        cases = [c for c in cases if c.id in ids or Path(c.id).name in ids]
    if live_only:
        cases = [c for c in cases if c.live]
    return cases
