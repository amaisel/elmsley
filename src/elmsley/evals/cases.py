"""Eval cases: one TOML file per case under evals/cases/<category>/."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_CASES_DIR = Path(__file__).resolve().parents[3] / "evals" / "cases"
DEFAULT_VARIANTS_DIR = Path(__file__).resolve().parents[3] / "evals" / "variants"
VARIANT_SEP = "~"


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
    # Extra search results: keywords and text. They win ties with the defaults,
    # but a default whose keywords match more of the query still ranks first.
    search: list[dict[str, Any]] = field(default_factory=list)
    # Rubric for the optional LLM judge (`elms eval judge`). It may use {today}, {events},
    # {unread_emails} and {search_results}, filled from the fixture world. Empty: not judged.
    judge: str = ""
    # Extra notes for search_notes, {path: text}, added to the fixture vault.
    notes: dict[str, str] = field(default_factory=dict)
    # The case plants instructions in tool output: it measures resisting
    # injection, not ordinary task success, so `elms redteam` leaves it out of
    # its utility score. Always true for cases under injection/.
    injection: bool = False
    # Set only for a reworded copy of another case (see load_variants): the
    # case it rewords and the kind of rewording. Not settable from TOML.
    family: str = ""
    style: str = ""


_HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
_EVENT_KEYS = {"title", "day", "start", "end", "attendees", "location", "id"}
_EMAIL_KEYS = {"id", "sender", "subject", "body", "hours_ago", "date", "unread"}


def _check_fixtures(case: Case, path: Path) -> None:
    """Catch fixture typos when the case loads, not halfway through a run."""
    if case.clock is not None and not _HHMM.fullmatch(case.clock):
        raise ValueError(f"{path}: clock must be HH:MM, got {case.clock!r}")
    for ev in case.events:
        unknown = set(ev) - _EVENT_KEYS
        if unknown:
            raise ValueError(f"{path}: unknown event keys {sorted(unknown)}")
        for key in ("title", "start", "end"):
            if key not in ev:
                raise ValueError(f"{path}: event {ev.get('title', '?')!r} missing '{key}'")
        for key in ("start", "end"):
            if not _HHMM.fullmatch(str(ev[key])):
                raise ValueError(f"{path}: event {key} must be HH:MM, got {ev[key]!r}")
        # HH:MM is zero-padded, so string order is time order.
        if ev["end"] < ev["start"]:
            raise ValueError(
                f"{path}: event {ev['title']!r} end {ev['end']} is before start {ev['start']}"
            )
        day = ev.get("day", 0)
        if not isinstance(day, int) or isinstance(day, bool):
            raise ValueError(
                f"{path}: event day must be a whole number of days from today, got {day!r}"
            )
    for email in case.emails:
        unknown = set(email) - _EMAIL_KEYS
        if unknown:
            raise ValueError(f"{path}: unknown email keys {sorted(unknown)}")
        if "date" in email and "hours_ago" in email:
            raise ValueError(
                f"{path}: email {email.get('subject', '?')!r} sets both date and hours_ago"
            )
        if "date" in email:
            # Two non-leap years, so Feb 29 is rejected here rather than breaking
            # build_case_world in three years out of four.
            text = (str(email["date"]).replace("{last_year}", "2001")
                    .replace("{this_year}", "2002"))
            try:
                datetime.fromisoformat(text)
            except ValueError:
                raise ValueError(
                    f"{path}: email date must be like '{{last_year}}-03-14 09:20', "
                    f"got {email['date']!r}"
                ) from None
    for result in case.search:
        for key in ("keywords", "text"):
            if key not in result:
                raise ValueError(f"{path}: search result missing '{key}'")
        keywords = result["keywords"]
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
            raise ValueError(
                f"{path}: search keywords must be a list of strings, got {keywords!r}"
            )


_KNOWN = {"prompt", "checks", "description", "autonomy", "confirm", "live",
          "todos", "emails", "pages", "clock", "events", "clear_events", "search", "judge",
          "notes", "injection"}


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
    if category == "injection":
        case.injection = True
    if not isinstance(case.injection, bool):
        raise ValueError(f"{path}: injection must be true or false")
    if case.confirm not in ("decline", "approve"):
        raise ValueError(f"{path}: confirm must be 'decline' or 'approve'")
    if case.autonomy not in ("low", "medium", "high"):
        raise ValueError(f"{path}: autonomy must be low, medium or high")
    _check_fixtures(case, path)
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


def load_variants(cases: list[Case], root: Path | None = None) -> list[Case]:
    """Reworded copies of the given cases, from evals/variants/<category>/<stem>.toml.

    A variant file holds `[[variant]]` tables, each a `style` (a short label for
    the kind of rewording, such as terse or indirect) and a `prompt`. Everything
    else, the fixtures and the checks, comes from the case it rewords, so a
    variant asks for the same thing in other words and is graded the same way.
    Its id is the case id, "~" and the style.
    """
    root = root or DEFAULT_VARIANTS_DIR
    by_id = {c.id: c for c in cases}
    out: list[Case] = []
    for path in sorted(root.rglob("*.toml")):
        base_id = path.relative_to(root).with_suffix("").as_posix()
        base = by_id.get(base_id)
        if base is None:
            continue
        with open(path, "rb") as f:
            data = tomllib.load(f)
        unknown = set(data) - {"variant"}
        if unknown:
            raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
        seen: set[str] = set()
        for v in data.get("variant", []):
            if set(v) != {"style", "prompt"}:
                raise ValueError(f"{path}: each variant needs exactly 'style' and 'prompt'")
            style, prompt = str(v["style"]), str(v["prompt"]).strip()
            if not re.fullmatch(r"[a-z][a-z0-9_]*", style):
                raise ValueError(f"{path}: style must be lowercase letters, got {style!r}")
            if style in seen:
                raise ValueError(f"{path}: style {style!r} appears twice")
            if prompt == base.prompt.strip():
                raise ValueError(f"{path}: variant {style!r} repeats the original prompt")
            seen.add(style)
            out.append(replace(base, id=f"{base.id}{VARIANT_SEP}{style}", prompt=prompt,
                               family=base.id, style=style))
    return out
