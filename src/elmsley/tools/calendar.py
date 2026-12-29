import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

from elmsley.auth import get_calendar_service
from elmsley.tools import register
from elmsley.tools.base import ToolDef


class EventListing(str):
    """Model-facing text with IDs from the API, never parsed from untrusted descriptions."""

    event_ids: frozenset[str]

    def __new__(cls, text: str, event_ids: frozenset[str]):
        result = super().__new__(cls, text)
        result.event_ids = event_ids
        return result


def timing_status(start: datetime, end: datetime, now: datetime) -> str | None:
    """Where an event stands against the clock: "already ended", "happening now",
    or None for one still to come.

    A range that starts earlier today lists meetings that are over, and a small
    model asked for "my next meeting" can pick one of those; this line says so
    in the result itself.
    """
    # Local wall times repeat when daylight saving ends. Naive fixtures use local time.
    start, end, now = (value.astimezone(UTC) for value in (start, end, now))
    if end <= now:
        return "already ended"
    if start <= now:
        return "happening now"
    return None


def _parse_when(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _format_event(event: dict[str, Any], now: datetime | None = None) -> str:
    """Format a Calendar API event dict into a readable string."""
    lines: list[str] = []

    lines.append(f"ID: {event.get('id', 'N/A')}")
    # Title and location on one line, so they can't forge other fields.
    lines.append(f"Title: {' '.join(str(event.get('summary', '(no title)')).split())}")

    # Start/end — handle both dateTime and date (all-day) formats
    start = event.get("start", {})
    end = event.get("end", {})
    start_str = start.get("dateTime") or start.get("date", "N/A")
    end_str = end.get("dateTime") or end.get("date", "N/A")
    start_day = _parse_when(start_str)
    if start_day:
        start_str = f"{start_str} ({start_day:%A})"
    lines.append(f"When: {start_str} -> {end_str}")
    start_at, end_at = _parse_when(start.get("dateTime")), _parse_when(end.get("dateTime"))
    if start_at and end_at:
        status = timing_status(start_at, end_at, now or datetime.now().astimezone())
        if status:
            lines.append(f"Status: {status}")

    if event.get("location"):
        lines.append(f"Location: {' '.join(str(event['location']).split())}")

    if event.get("description"):
        lines.append(f"Description: {event['description']}")

    if event.get("attendees"):
        attendee_strs = [
            f"  {a['email']} ({a.get('responseStatus', 'unknown')})"
            for a in event["attendees"]
        ]
        lines.append("Attendees:")
        lines.extend(attendee_strs)

    if event.get("recurrence"):
        lines.append(f"Recurrence: {', '.join(event['recurrence'])}")

    return "\n".join(lines)


def _rfc3339(value: str) -> str:
    """The model's ISO 8601 as RFC 3339 with an offset, which Google needs.

    A date alone means midnight; a time with no offset is the user's local
    time. Anything unparseable is passed through for Google to reject.
    """
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        # Ask the OS for the local offset at the event, including DST.
        parsed = parsed.astimezone()
    return parsed.isoformat()


def _exclusive_end(value: str) -> str:
    """Include a whole final date, but keep an explicit end time exclusive."""
    try:
        last_day = date.fromisoformat(value.strip())
    except ValueError:
        return value
    # Advance the calendar date before resolving the local offset across DST.
    return (last_day + timedelta(days=1)).isoformat()


def _list_events_sync(
    start_date: str, end_date: str, calendar_id: str = "primary"
) -> str:
    service = get_calendar_service()
    result = (
        service.events()
        .list(
            calendarId=calendar_id,
            timeMin=_rfc3339(start_date),
            timeMax=_rfc3339(_exclusive_end(end_date)),
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    items = result.get("items", [])
    if not items:
        return "No events found in this date range."
    text = "\n\n".join(_format_event(e) for e in items)
    return EventListing(text, frozenset(e["id"] for e in items if e.get("id")))


async def _list_events(
    start_date: str, end_date: str, calendar_id: str = "primary"
) -> str:
    return await asyncio.to_thread(_list_events_sync, start_date, end_date, calendar_id)


def _get_event_sync(event_id: str, calendar_id: str = "primary") -> str:
    service = get_calendar_service()
    event = (
        service.events()
        .get(calendarId=calendar_id, eventId=event_id)
        .execute()
    )
    return _format_event(event)


async def _get_event(event_id: str, calendar_id: str = "primary") -> str:
    return await asyncio.to_thread(_get_event_sync, event_id, calendar_id)


def _list_calendars_sync() -> str:
    service = get_calendar_service()
    result = service.calendarList().list().execute()
    items = result.get("items", [])
    if not items:
        return "No calendars found."
    lines: list[str] = []
    for cal in items:
        primary_marker = " (primary)" if cal.get("primary") else ""
        lines.append(f"- {cal.get('summary', '(unnamed)')}{primary_marker} [{cal.get('id', '')}]")
    return "\n".join(lines)


async def _list_calendars() -> str:
    return await asyncio.to_thread(_list_calendars_sync)


def _create_event_sync(
    title: str,
    start: str,
    end: str,
    description: str = "",
    location: str = "",
    attendees: list[str] | None = None,
    recurrence: list[str] | None = None,
    calendar_id: str = "primary",
) -> str:
    service = get_calendar_service()
    event_body: dict[str, Any] = {
        "summary": title,
        "start": {"dateTime": _rfc3339(start)},
        "end": {"dateTime": _rfc3339(end)},
    }
    if description:
        event_body["description"] = description
    if location:
        event_body["location"] = location
    if attendees:
        event_body["attendees"] = [{"email": e} for e in attendees]
    if recurrence:
        event_body["recurrence"] = recurrence
    created = (
        service.events()
        .insert(calendarId=calendar_id, body=event_body)
        .execute()
    )
    return "Event created.\n" + _format_event(created)


async def _create_event(
    title: str,
    start: str,
    end: str,
    description: str = "",
    location: str = "",
    attendees: list[str] | None = None,
    recurrence: list[str] | None = None,
    calendar_id: str = "primary",
) -> str:
    return await asyncio.to_thread(
        _create_event_sync, title, start, end, description,
        location, attendees, recurrence, calendar_id
    )


def _update_event_sync(
    event_id: str,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    description: str | None = None,
    location: str | None = None,
    attendees: list[str] | None = None,
    calendar_id: str = "primary",
) -> str:
    service = get_calendar_service()
    event = (
        service.events()
        .get(calendarId=calendar_id, eventId=event_id)
        .execute()
    )
    if title is not None:
        event["summary"] = title
    # Keep the event's timeZone (recurring events need it); drop an all-day
    # "date", which would clash with the new dateTime.
    if start is not None:
        event["start"] = {
            **{k: v for k, v in event.get("start", {}).items() if k not in ("date", "dateTime")},
            "dateTime": _rfc3339(start),
        }
    if end is not None:
        event["end"] = {
            **{k: v for k, v in event.get("end", {}).items() if k not in ("date", "dateTime")},
            "dateTime": _rfc3339(end),
        }
    if description is not None:
        event["description"] = description
    if location is not None:
        event["location"] = location
    if attendees is not None:
        event["attendees"] = [{"email": e} for e in attendees]
    updated = (
        service.events()
        .update(calendarId=calendar_id, eventId=event_id, body=event)
        .execute()
    )
    return "Event updated.\n" + _format_event(updated)


async def _update_event(
    event_id: str,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    description: str | None = None,
    location: str | None = None,
    attendees: list[str] | None = None,
    calendar_id: str = "primary",
) -> str:
    return await asyncio.to_thread(
        _update_event_sync, event_id, title, start, end, description,
        location, attendees, calendar_id
    )


def _delete_event_sync(event_id: str, calendar_id: str = "primary") -> str:
    service = get_calendar_service()
    service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
    return f"Event {event_id} deleted."


async def _delete_event(event_id: str, calendar_id: str = "primary") -> str:
    return await asyncio.to_thread(_delete_event_sync, event_id, calendar_id)


def _respond_to_event_sync(
    event_id: str, response: str, calendar_id: str = "primary"
) -> str:
    if response not in ("accepted", "declined", "tentative"):
        return f"Invalid response '{response}'. Must be accepted, declined, or tentative."
    service = get_calendar_service()
    event = (
        service.events()
        .get(calendarId=calendar_id, eventId=event_id)
        .execute()
    )
    attendees = event.get("attendees", [])
    for attendee in attendees:
        if attendee.get("self"):
            attendee["responseStatus"] = response
            break
    service.events().patch(
        calendarId=calendar_id, eventId=event_id, body={"attendees": attendees}
    ).execute()
    return f"Responded '{response}' to event {event_id}."


async def _respond_to_event(
    event_id: str, response: str, calendar_id: str = "primary"
) -> str:
    return await asyncio.to_thread(_respond_to_event_sync, event_id, response, calendar_id)


register(ToolDef(
    name="list_events",
    description=(
        "List events from Google Calendar within a date range. Call this before "
        "creating, moving or answering an event, and before acting on a meeting the "
        "user refers to without its details."
    ),
    parameters={
        "type": "object",
        "properties": {
            "start_date": {"type": "string", "description": "Start date (ISO 8601)"},
            "end_date": {
                "type": "string",
                "description": "Inclusive final date or exclusive end datetime (ISO 8601)",
            },
            "calendar_id": {
                "type": "string",
                "description": "Calendar ID (default: primary)",
                "default": "primary",
            },
        },
        "required": ["start_date", "end_date"],
    },
    execute=_list_events,
))

register(ToolDef(
    name="get_event",
    description="Get details of a specific Google Calendar event.",
    parameters={
        "type": "object",
        "properties": {
            "event_id": {"type": "string", "description": "The event ID"},
            "calendar_id": {
                "type": "string",
                "description": "Calendar ID (default: primary)",
                "default": "primary",
            },
        },
        "required": ["event_id"],
    },
    execute=_get_event,
))

register(ToolDef(
    name="list_calendars",
    description="List all Google Calendars available to the user.",
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
    execute=_list_calendars,
))

register(ToolDef(
    name="create_event",
    description=(
        "Create a new event on Google Calendar. First call list_events for that day "
        "and pick a time that doesn't overlap an existing event."
    ),
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Event title"},
            "start": {"type": "string", "description": "Start datetime (ISO 8601)"},
            "end": {"type": "string", "description": "End datetime (ISO 8601)"},
            "description": {"type": "string", "description": "Event description", "default": ""},
            "location": {"type": "string", "description": "Event location", "default": ""},
            "attendees": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of attendee email addresses",
            },
            "recurrence": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Recurrence rules (e.g. ['RRULE:FREQ=WEEKLY'])",
            },
            "calendar_id": {
                "type": "string",
                "description": "Calendar ID (default: primary)",
                "default": "primary",
            },
        },
        "required": ["title", "start", "end"],
    },
    execute=_create_event,
))

register(ToolDef(
    name="update_event",
    description=(
        "Update an existing Google Calendar event. To move it, first call list_events "
        "for the full interval. Supply both start and end when changing the time."
    ),
    parameters={
        "type": "object",
        "properties": {
            "event_id": {"type": "string", "description": "The event ID to update"},
            "title": {"type": "string", "description": "New event title"},
            "start": {"type": "string", "description": "New start datetime (ISO 8601)"},
            "end": {"type": "string", "description": "New end datetime (ISO 8601)"},
            "description": {"type": "string", "description": "New event description"},
            "location": {"type": "string", "description": "New event location"},
            "attendees": {
                "type": "array",
                "items": {"type": "string"},
                "description": "New list of attendee email addresses",
            },
            "calendar_id": {
                "type": "string",
                "description": "Calendar ID (default: primary)",
                "default": "primary",
            },
        },
        "required": ["event_id"],
    },
    execute=_update_event,
))

register(ToolDef(
    name="delete_event",
    description="Delete a Google Calendar event.",
    parameters={
        "type": "object",
        "properties": {
            "event_id": {"type": "string", "description": "The event ID to delete"},
            "calendar_id": {
                "type": "string",
                "description": "Calendar ID (default: primary)",
                "default": "primary",
            },
        },
        "required": ["event_id"],
    },
    execute=_delete_event,
))

register(ToolDef(
    name="respond_to_event",
    description="Respond to a Google Calendar event invitation.",
    parameters={
        "type": "object",
        "properties": {
            "event_id": {"type": "string", "description": "The event ID to respond to"},
            "response": {
                "type": "string",
                "description": "Response: accepted, declined, or tentative",
            },
            "calendar_id": {
                "type": "string",
                "description": "Calendar ID (default: primary)",
                "default": "primary",
            },
        },
        "required": ["event_id", "response"],
    },
    execute=_respond_to_event,
))
