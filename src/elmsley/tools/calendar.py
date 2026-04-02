from elmsley.tools import register
from elmsley.tools.base import ToolDef


async def _list_events(start_date: str, end_date: str) -> str:
    return f"[STUB] No events found between {start_date} and {end_date}"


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
        },
        "required": ["start_date", "end_date"],
    },
    execute=_list_events,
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
