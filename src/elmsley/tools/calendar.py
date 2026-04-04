import asyncio
from typing import Any

from elmsley.auth import get_calendar_service
from elmsley.tools import register
from elmsley.tools.base import ToolDef


def _format_event(event: dict[str, Any]) -> str:
    """Format a Calendar API event dict into a readable string."""
    lines: list[str] = []

    lines.append(f"ID: {event.get('id', 'N/A')}")
    lines.append(f"Title: {event.get('summary', '(no title)')}")

    # Start/end — handle both dateTime and date (all-day) formats
    start = event.get("start", {})
    end = event.get("end", {})
    start_str = start.get("dateTime") or start.get("date", "N/A")
    end_str = end.get("dateTime") or end.get("date", "N/A")
    lines.append(f"When: {start_str} -> {end_str}")

    if event.get("location"):
        lines.append(f"Location: {event['location']}")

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


def _list_events_sync(
    start_date: str, end_date: str, calendar_id: str = "primary"
) -> str:
    service = get_calendar_service()
    result = (
        service.events()
        .list(
            calendarId=calendar_id,
            timeMin=start_date,
            timeMax=end_date,
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    items = result.get("items", [])
    if not items:
        return "No events found in this date range."
    return "\n\n".join(_format_event(e) for e in items)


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


async def _create_event(
    title: str, start: str, end: str, description: str = ""
) -> str:
    return f"[STUB] Event created: {title} ({start} to {end})"


register(ToolDef(
    name="list_events",
    description="List events from Google Calendar within a date range.",
    parameters={
        "type": "object",
        "properties": {
            "start_date": {"type": "string", "description": "Start date (ISO 8601)"},
            "end_date": {"type": "string", "description": "End date (ISO 8601)"},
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
    description="Create a new event on Google Calendar.",
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Event title"},
            "start": {"type": "string", "description": "Start datetime (ISO 8601)"},
            "end": {"type": "string", "description": "End datetime (ISO 8601)"},
            "description": {"type": "string", "description": "Event description", "default": ""},
        },
        "required": ["title", "start", "end"],
    },
    execute=_create_event,
))
