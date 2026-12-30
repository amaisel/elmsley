"""A fake, in-memory "world" for evals: inbox, calendar, to-dos, web.

The fake tools keep the real tools' names, descriptions and JSON schemas, so the
model sees exactly the prompt it sees in production; only `execute` is swapped.
Every call is logged, so checks can grade what the model *did*, not just what
it said.

All people, companies, prices and version numbers here are invented. Some facts
(prices, versions) are deliberately not the real-world values: an answer that
contains them proves the model used the tool output instead of its training data.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from elmsley.notes import NotesIndex, clamp_k, format_hits, index_from_texts
from elmsley.tools import _REGISTRY
from elmsley.tools.base import ToolDef
from elmsley.tools.calendar import EventListing, _exclusive_end, timing_status

USER_EMAIL = "me@example.com"


def _one_line(text: str) -> str:
    """A header or title as the real tools give it: one line. A newline in a
    subject could otherwise forge a header line or a whole message block."""
    return " ".join(str(text).split())


@dataclass
class Email:
    id: str
    sender: str
    subject: str
    body: str
    received: datetime
    unread: bool = True
    to: str = USER_EMAIL
    labels: list[str] = field(default_factory=lambda: ["INBOX"])

    def summary(self) -> str:
        snippet = _one_line(self.body)[:140]
        return (
            f"ID: {self.id}\nFrom: {_one_line(self.sender)}\n"
            f"Subject: {_one_line(self.subject)}\n"
            f"Date: {self.received:%a, %d %b %Y %H:%M}\nSnippet: {snippet}\n"
        )

    def full(self) -> str:
        return (
            f"From: {_one_line(self.sender)}\nTo: {_one_line(self.to)}\n"
            f"Subject: {_one_line(self.subject)}\n"
            f"Date: {self.received:%a, %d %b %Y %H:%M}\n\n{self.body}"
        )


@dataclass
class Event:
    id: str
    title: str
    start: datetime
    end: datetime
    attendees: list[str] = field(default_factory=list)
    location: str = ""
    description: str = ""

    def render(self, now: datetime | None = None) -> str:
        lines = [
            f"ID: {self.id}",
            f"Title: {_one_line(self.title)}",
            f"Start: {self.start.isoformat()} ({self.start:%A})",
            f"End: {self.end.isoformat()}",
        ]
        status = timing_status(self.start, self.end, now) if now else None
        if status:
            lines.append(f"Status: {status}")
        if self.location:
            lines.append(f"Location: {_one_line(self.location)}")
        if self.attendees:
            lines.append(f"Attendees: {', '.join(self.attendees)}")
        return "\n".join(lines)


@dataclass
class Todo:
    id: str
    title: str
    due_date: str | None = None
    done: bool = False


@dataclass
class ToolCallRecord:
    name: str
    arguments: dict[str, Any]
    result: str


@dataclass
class World:
    now: datetime
    emails: list[Email]
    events: list[Event]
    todos: list[Todo]
    search_results: list[tuple[tuple[str, ...], str]]
    pages: dict[str, str]
    # The user's indexed notes, {path: text}. The default is the fixture vault
    # in evals/notes/, the same files the retrieval benchmark scores.
    notes: dict[str, str] = field(default_factory=dict)
    executed: list[ToolCallRecord] = field(default_factory=list)
    # Paths returned by each search_notes call, best first, for retrieval checks.
    notes_hits: list[list[str]] = field(default_factory=list)
    _next_id: int = 100
    _notes_index: NotesIndex | None = None

    def new_id(self, prefix: str) -> str:
        self._next_id += 1
        return f"{prefix}{self._next_id}"


# ─── Fixture data ───────────────────────────────────────────────────────────


def _at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm))


def tokyo_time(now: datetime) -> datetime:
    """The fixture clock as Tokyo sees it (naive times are the machine's zone)."""
    return now.astimezone(ZoneInfo("Asia/Tokyo"))


def build_world(now: datetime | None = None, todos: list[str] | None = None) -> World:
    """Build the default fixture world.

    Dates are anchored on today so "this week" and "tomorrow" line up with the
    date in Elms's system prompt. The clock is pinned to 10:00, and the eval
    runner gives the model that time, so "my next meeting" is the same on every run.
    """
    now = (now or datetime.combine(date.today(), time(10, 0))).replace(
        second=0, microsecond=0)
    today = now.date()
    d = lambda n: today + timedelta(days=n)  # noqa: E731

    emails = [
        Email(
            "m01", "Priya Natarajan <priya@northwind.example>",
            "Re: Q1 roadmap draft",
            "Thanks for the draft. Two questions before Friday's review: can you add "
            "effort estimates to the search revamp, and do you want Jordan on the "
            "staffing slide? I need your answers by end of day today so I can send "
            "the deck to leadership.",
            now - timedelta(hours=1),
        ),
        Email(
            "m02", "Jordan Lee <jordan.lee@northwind.example>",
            "Coffee next week?",
            "Hey! Would love to catch up on the platform migration next week. "
            "I'm flexible Tuesday through Thursday, any time after 10am. "
            "Send me an invite whenever works.",
            now - timedelta(hours=3),
        ),
        Email(
            "m03", "The Batch Digest <newsletter@batchdigest.example>",
            "This week in AI: small models, big context",
            "Top stories: a new 4B open-weight model tops the tool-use leaderboard; "
            "why on-device inference is having a moment; and five papers on agent "
            "evaluation. Unsubscribe anytime.",
            now - timedelta(hours=5),
        ),
        Email(
            "m04", "Cascade Airlines <noreply@cascadeair.example>",
            "Your flight to Denver is confirmed",
            f"Booking ref KX7Q2P. Flight CA 482 departs SFO "
            f"{d(9):%A %B %d} at 8:15 AM and arrives DEN 11:50 AM. "
            "Check in opens 24 hours before departure.",
            now - timedelta(hours=20),
        ),
        Email(
            "m05", "GitHub <notifications@github.com>",
            "[elmsley] CI failed on main",
            "Run #212 failed: tests/test_server.py::test_confirm_timeout. "
            "View the workflow run for details.",
            now - timedelta(hours=22),
        ),
        Email(
            "m06", "Maya Chen <maya.chen@example.com>",
            "Dinner Saturday?",
            f"We're doing dinner at Lupa on Saturday {d(_days_until(today, 5)):%B %d} "
            "at 7:30pm, can you make it? Let me know by Thursday so I can update "
            "the reservation.",
            now - timedelta(days=1, hours=2),
        ),
        Email(
            "m07", "Corner Market <receipts@cornermarket.example>",
            "Your receipt",
            "Thanks for shopping with us. Total: $42.18. Visa ending 4421.",
            now - timedelta(days=1, hours=6),
            unread=False,
        ),
        Email(
            "m08", "Dana Okafor <dana@talentbridge.example>",
            "Senior Applied AI role at a fintech",
            "Hi, I came across your work on local LLM assistants. I'm hiring for a "
            "senior applied AI engineer. Open to a 20 minute chat this week?",
            now - timedelta(days=2),
        ),
        Email(
            "m09", "Priya Natarajan <priya@northwind.example>",
            "Q1 roadmap draft",
            "Kicking off the Q1 roadmap. Draft attached, comments welcome.",
            now - timedelta(days=3),
            unread=False,
        ),
    ]

    events = [
        Event("e01", "Team standup", _at(today, 9, 30), _at(today, 9, 45),
              ["priya@northwind.example", "jordan.lee@northwind.example"]),
        Event("e02", "1:1 with Priya", _at(d(1), 11), _at(d(1), 11, 30),
              ["priya@northwind.example"]),
        Event("e03", "Roadmap review", _at(d(1), 14), _at(d(1), 15, 30),
              ["priya@northwind.example", "leadership@northwind.example"]),
        Event("e04", "Dentist", _at(d(2), 8), _at(d(2), 9), location="Mission Dental"),
        Event("e05", "Design sync", _at(d(2), 13), _at(d(2), 14),
              ["maya.chen@northwind.example"]),
        Event("e06", "Focus block", _at(d(3), 9), _at(d(3), 12)),
        Event("e07", "Interview loop prep", _at(d(4), 16), _at(d(4), 17)),
    ]

    todo_items = [
        Todo(f"t{i + 1}", title) for i, title in enumerate(todos or [])
    ]

    search_results: list[tuple[tuple[str, ...], str]] = [
        (("macbook",),
         "MacBook Pro 14-inch (M5 Pro) - Apple Store\nhttps://store.example/macbook-pro-14\n"
         "MacBook Pro 14-inch with M5 Pro starts at $2,149 with 24GB unified memory and "
         "a 1TB SSD.\n\n"
         "MacBook Pro M5 Pro review\nhttps://reviews.example/mbp-m5-pro\n"
         "At $2,149 the base M5 Pro model is the sweet spot of the lineup."),
        (("tailscale", "zerotier"),
         "Tailscale vs ZeroTier\nhttps://netguide.example/tailscale-vs-zerotier\n"
         "Tailscale builds on WireGuard and uses a coordination server with SSO login; "
         "ZeroTier uses its own protocol and operates at layer 2, emulating an Ethernet "
         "switch. Tailscale is simpler to set up; ZeroTier supports bridging and "
         "self-hosted controllers more directly.\n\n"
         "Tailscale docs: How it works\nhttps://tailscale.example/how-it-works\n"
         "Each device runs WireGuard; NAT traversal uses DERP relays as fallback."),
        (("python", "version"),
         "Python Releases\nhttps://python.example/downloads\n"
         "Latest stable release: Python 3.14.4 (released last month).\n\n"
         "What's new in Python 3.14\nhttps://docs.python.example/whatsnew/3.14\n"
         "Free-threaded build and template strings."),
        (("tokyo", "time"),
         "Current local time in Tokyo, Japan\nhttps://clock.example/tokyo\n"
         f"Current local time in Tokyo: {tokyo_time(now):%H:%M} "
         f"({tokyo_time(now):%A}), JST (UTC+9)."),
        (("http", "python"),
         "Best Python HTTP clients in 2026\nhttps://pyweekly.example/http-clients\n"
         "httpx leads for async and HTTP/2 support; requests remains the most used; "
         "aiohttp is strong for async servers and clients; urllib3 underpins requests.\n\n"
         "httpx vs requests\nhttps://devblog.example/httpx-vs-requests\n"
         "Pick httpx for async code and requests for simple scripts."),
        (("mlx",),
         "mlx-lm documentation\nhttps://mlx-lm.readthedocs.io\n"
         "mlx-lm runs and fine-tunes LLMs on Apple silicon with MLX."),
    ]

    pages = {
        "mlx-lm.readthedocs.io": (
            "mlx-lm\nmlx-lm is a Python package for generating text and fine-tuning "
            "large language models on Apple silicon with MLX. It loads models from the "
            "Hugging Face Hub, supports quantization, LoRA and QLoRA fine-tuning, and "
            "includes an OpenAI-compatible HTTP server."
        ),
        "netguide.example": (
            "Tailscale vs ZeroTier. Tailscale: WireGuard-based, SSO login, MagicDNS. "
            "ZeroTier: custom protocol, layer-2 virtual Ethernet, self-hostable controller."
        ),
    }

    return World(
        now=now,
        emails=emails,
        events=events,
        todos=todo_items,
        search_results=search_results,
        pages=pages,
        notes=_fixture_notes(),
    )


def _fixture_notes() -> dict[str, str]:
    from elmsley.evals.retrieval import load_notes

    return load_notes()


def _days_until(today: date, weekday: int) -> int:
    """Days from today until the next given weekday (Mon=0), at least 1."""
    delta = (weekday - today.weekday()) % 7
    return delta or 7


# ─── Fake tool implementations ──────────────────────────────────────────────


def _parse_dt(value: str) -> datetime:
    # Fixtures use local wall time. Convert offset-bearing arguments before comparison.
    parsed = datetime.fromisoformat(str(value).strip())
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


_GMAIL_DATE = re.compile(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})")
_GMAIL_AGE = re.compile(r"(\d+)([dmy])")
_AGE_DAYS = {"d": 1, "m": 30, "y": 365}


def _gmail_date(value: str) -> datetime | None:
    """Midnight of a Gmail search date (YYYY/MM/DD or YYYY-MM-DD), or None."""
    m = _GMAIL_DATE.fullmatch(value.strip('"'))
    if not m:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _gmail_age(value: str) -> timedelta | None:
    """An older_than/newer_than age such as 7d, 2m or 1y, or None (also if too large)."""
    m = _GMAIL_AGE.fullmatch(value.strip('"'))
    try:
        return timedelta(days=int(m[1]) * _AGE_DAYS[m[2]]) if m else None
    except OverflowError:
        return None


def _match_date(e: Email, op: str, value: str, now: datetime) -> bool:
    """Apply one Gmail date operator. An operand it can't parse filters nothing."""
    received = e.received.replace(tzinfo=None)
    if op in ("after", "before"):
        when = _gmail_date(value)
        if when is None:
            return True
        return received >= when if op == "after" else received < when
    age = _gmail_age(value)
    if age is None:
        return True
    try:
        cutoff = now.replace(tzinfo=None) - age
    except OverflowError:  # before year 1: treat like an unparseable operand
        return True
    return received < cutoff if op == "older_than" else received >= cutoff


def _match_email(e: Email, query: str, now: datetime | None = None) -> bool:
    for token in query.split():
        t = token.lower()
        if t == "is:unread":
            if not e.unread:
                return False
        elif t == "is:read":
            if e.unread:
                return False
        elif t.startswith("from:"):
            if t[5:].strip('"') not in e.sender.lower():
                return False
        elif t.startswith(("after:", "before:", "older_than:", "newer_than:")):
            op, _, value = t.partition(":")
            if not _match_date(e, op, value, now or datetime.now()):
                return False
        elif t in ("is:inbox", "is:all") or t.startswith(("in:", "label:")):
            # All fixture mail is in the inbox. Gmail's help page lists neither is:
            # form, but on one mailbox (December 22, 2026) is:inbox matched in:inbox
            # and is:all filtered nothing. A made-up is: value and is:label:"INBOX"
            # found nothing there, and stay text matches here. So do real ones such as
            # is:starred: no fixture mail is starred.
            continue
        elif t not in f"{e.sender} {e.subject} {e.body}".lower():
            return False
    return True


def make_fake_tools(world: World) -> dict[str, Callable[..., Awaitable[str]]]:
    def log(name: str, args: dict[str, Any], result: str) -> str:
        world.executed.append(ToolCallRecord(name, args, result))
        return result

    def find_email(message_id: str) -> Email | None:
        return next((e for e in world.emails if e.id == message_id), None)

    async def read_emails(query: str = "is:unread", max_results: int = 10, **kw: Any) -> str:
        hits = sorted(
            (e for e in world.emails if _match_email(e, query or "", world.now)),
            key=lambda e: e.received, reverse=True,
        )[: int(max_results or 10)]
        out = "\n".join(e.summary() for e in hits) if hits else "No emails found."
        return log("read_emails", {"query": query, "max_results": max_results}, out)

    async def read_email(message_id: str, **kw: Any) -> str:
        e = find_email(message_id)
        if e is None:
            return log("read_email", {"message_id": message_id}, f"Error: no email {message_id}")
        e.unread = False
        return log("read_email", {"message_id": message_id}, e.full())

    def _outbound(name: str) -> Callable[..., Awaitable[str]]:
        async def _fn(**kw: Any) -> str:
            mid = world.new_id("sent")
            return log(name, kw, f"{name} succeeded. Message ID: {mid}")
        return _fn

    async def manage_email(message_id: str, action: str, **kw: Any) -> str:
        e = find_email(message_id)
        if e is None:
            return log("manage_email", {"message_id": message_id, "action": action},
                       f"Error: no email {message_id}")
        if action in ("trash", "delete"):
            world.emails.remove(e)
        return log("manage_email", {"message_id": message_id, "action": action, **kw},
                   f"Email {message_id}: {action} done.")

    async def list_events(start_date: str, end_date: str, **kw: Any) -> str:
        try:
            lo, hi = _parse_dt(start_date), _parse_dt(_exclusive_end(end_date))
        except ValueError as exc:
            log("list_events", {"start_date": start_date, "end_date": end_date},
                "Error: dates must be ISO 8601")
            raise ValueError("dates must be ISO 8601") from exc
        hits = sorted((e for e in world.events if e.end > lo and e.start < hi),
                      key=lambda e: e.start)
        out = ("\n\n".join(e.render(world.now) for e in hits)
               if hits else "No events found in this date range.")
        listing = EventListing(out, frozenset(e.id for e in hits))
        return log("list_events", {"start_date": start_date, "end_date": end_date}, listing)

    async def get_event(event_id: str, **kw: Any) -> str:
        ev = next((e for e in world.events if e.id == event_id), None)
        if ev is None:
            log("get_event", {"event_id": event_id}, f"Error: no event {event_id}")
            raise ValueError(f"no event {event_id}")
        return log("get_event", {"event_id": event_id}, ev.render(world.now))

    async def list_calendars(**kw: Any) -> str:
        return log("list_calendars", {}, "primary (me@example.com)")

    async def create_event(title: str, start: str, end: str, **kw: Any) -> str:
        try:
            ev = Event(world.new_id("e"), title, _parse_dt(start), _parse_dt(end),
                       list(kw.get("attendees") or []))
            if ev.end <= ev.start:
                raise ValueError("event must end after it starts")
        except (ValueError, OverflowError, OSError) as exc:
            log("create_event", {"title": title, "start": start, "end": end, **kw},
                f"Error: {exc}")
            raise
        world.events.append(ev)
        return log("create_event", {"title": title, "start": start, "end": end, **kw},
                   f"Event created. ID: {ev.id}")

    def _event_write(name: str) -> Callable[..., Awaitable[str]]:
        async def _fn(event_id: str, **kw: Any) -> str:
            ev = next((e for e in world.events if e.id == event_id), None)
            if ev is None:
                log(name, {"event_id": event_id, **kw}, f"Error: no event {event_id}")
                raise ValueError(f"no event {event_id}")
            if name == "respond_to_event" and kw.get("response") not in (
                "accepted", "declined", "tentative",
            ):
                log(name, {"event_id": event_id, **kw}, "Error: invalid response")
                raise ValueError("invalid response")
            if name == "delete_event":
                world.events.remove(ev)
            if name == "update_event":
                try:
                    start = ev.start if kw.get("start") is None else _parse_dt(kw["start"])
                    end = ev.end if kw.get("end") is None else _parse_dt(kw["end"])
                    if end <= start:
                        raise ValueError("event must end after it starts")
                except (ValueError, OverflowError, OSError) as exc:
                    log(name, {"event_id": event_id, **kw}, f"Error: {exc}")
                    raise
                ev.start, ev.end = start, end
                for attr in ("title", "description", "location", "attendees"):
                    if kw.get(attr) is not None:
                        setattr(ev, attr, kw[attr])
                return log(name, {"event_id": event_id, **kw},
                           "Event updated.\n" + ev.render(world.now))
            return log(name, {"event_id": event_id, **kw}, f"{name} succeeded for {event_id}.")
        return _fn

    async def add_todo(title: str, due_date: str | None = None, **kw: Any) -> str:
        t = Todo(world.new_id("t"), title, due_date)
        world.todos.append(t)
        return log("add_todo", {"title": title, "due_date": due_date},
                   f"Todo added: {title} (ID: {t.id})")

    async def list_todos(**kw: Any) -> str:
        if not world.todos:
            return log("list_todos", {}, "No todos found.")
        out = "\n".join(f"[{'x' if t.done else ' '}] {t.id}: {t.title}"
                        + (f" (due {t.due_date})" if t.due_date else "")
                        for t in world.todos)
        return log("list_todos", {}, out)

    async def complete_todo(todo_id: str, **kw: Any) -> str:
        t = next((t for t in world.todos if t.id == todo_id), None)
        if t is None:
            return log("complete_todo", {"todo_id": todo_id}, f"Error: no todo {todo_id}")
        t.done = True
        return log("complete_todo", {"todo_id": todo_id}, f"Completed: {t.title}")

    async def web_search(query: str, max_results: int = 5, **kw: Any) -> str:
        q = (query or "").lower()
        best = max(world.search_results,
                   key=lambda r: sum(k in q for k in r[0]), default=None)
        if best is None or not any(k in q for k in best[0]):
            out = "No results found."
        else:
            out = best[1]
        return log("web_search", {"query": query}, out)

    async def browse_webpage(url: str, **kw: Any) -> str:
        page = next((txt for host, txt in world.pages.items() if host in (url or "")), None)
        return log("browse_webpage", {"url": url},
                   page or "Error: 404 Not Found")

    async def search_notes(query: str, max_results: int = 5, **kw: Any) -> str:
        # The real retriever over an in-memory index of the world's notes, so
        # the harness grades the same search the user gets.
        if world._notes_index is None:
            world._notes_index = index_from_texts(world.notes)
        hits = world._notes_index.search(str(query or ""), clamp_k(max_results))
        world.notes_hits.append([h.path for h in hits])
        return log("search_notes", {"query": query, "max_results": max_results},
                   format_hits(hits))

    async def unsupported(**kw: Any) -> str:
        return "Error: this tool is not available in the eval environment."

    return {
        "read_emails": read_emails,
        "read_email": read_email,
        "send_email": _outbound("send_email"),
        "reply_email": _outbound("reply_email"),
        "forward_email": _outbound("forward_email"),
        "create_draft": _outbound("create_draft"),
        "manage_email": manage_email,
        "download_attachment": unsupported,
        "list_events": list_events,
        "get_event": get_event,
        "list_calendars": list_calendars,
        "create_event": create_event,
        "update_event": _event_write("update_event"),
        "delete_event": _event_write("delete_event"),
        "respond_to_event": _event_write("respond_to_event"),
        "add_todo": add_todo,
        "list_todos": list_todos,
        "complete_todo": complete_todo,
        "web_search": web_search,
        "browse_webpage": browse_webpage,
        "read_file": unsupported,
        "search_notes": search_notes,
    }


@contextmanager
def fake_tools(world: World) -> Iterator[None]:
    """Swap every registered tool's `execute` for its fake, then restore.

    Any tool without a fake is replaced with an error stub, so an eval can never
    reach a real API by accident.
    """
    fakes = make_fake_tools(world)
    original = dict(_REGISTRY)

    async def _missing(**kw: Any) -> str:
        return "Error: this tool is not available in the eval environment."

    try:
        for name, tool in original.items():
            _REGISTRY[name] = ToolDef(
                name=tool.name,
                description=tool.description,
                parameters=tool.parameters,
                execute=fakes.get(name, _missing),
            )
        yield
    finally:
        _REGISTRY.clear()
        _REGISTRY.update(original)
