"""Experimental English intent rules for restricting a single user turn."""

import re

WEB_TOOLS = frozenset({"web_search", "browse_webpage"})
_CALENDAR_LOOKUP = frozenset({"list_events", "get_event", "list_calendars"})
_URL = re.compile(r"https?://\S+")
_SHIFT_DURATION = (
    r"(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|half an?) (?:hours?|minutes?|days?)"
)
_TIMED_SHIFT = re.compile(
    r"(?:please )?(?:can you |could you |would you )?(?:push|move|bring) "
    r"(?P<target>[^.!?]{1,100}?) "
    rf"(?:(?P<direction>back|forward|up|later|earlier) (?:by )?{_SHIFT_DURATION}"
    rf"|{_SHIFT_DURATION} (?:later|earlier))"
    r"(?:,? please)?[.!?]?"
)
_EVENT_TARGET = re.compile(r"\b(?:meetings?|events?|appointments?|calls?|reviews?)\b")
_OTHER_TARGET = re.compile(
    r"\b(?:reminders?|to[ -]?dos?|tasks?|deadlines?|e-?mails?|drafts?|and|or|then)\b"
)


def _match_timed_calendar_shift(request: str) -> re.Match[str] | None:
    shift = _TIMED_SHIFT.fullmatch(" ".join(request.casefold().split()))
    if shift:
        target = shift["target"]
        if _EVENT_TARGET.search(target) and not _OTHER_TARGET.search(target):
            return shift
    return None


def is_timed_calendar_shift(request: str) -> bool:
    """Recognize a standalone timed move of a named calendar item."""
    return _match_timed_calendar_shift(request) is not None


def is_calendar_push_back(request: str) -> bool:
    """Recognize a calendar shift using the wording "back" before a duration."""
    shift = _match_timed_calendar_shift(request)
    return shift is not None and shift["direction"] == "back"


def route_tools(user_input: str) -> frozenset[str]:
    """Select capabilities from the request alone, before any model or tool output.

    A URL is a web signal. Words in its host, path or query aren't instructions.
    Unrecognized requests get no tools, so a follow-up can clarify the intent.
    """
    text, urls = _URL.subn(" ", user_input.casefold())
    text = " ".join(text.split())
    if not urls and is_timed_calendar_shift(text):
        return _CALENDAR_LOOKUP | {"update_event"}
    tools: set[str] = set()

    def mentions(pattern: str) -> bool:
        return re.search(rf"\b(?:{pattern})\b", text) is not None

    web = bool(urls) or mentions(r"web|websites?|online|research|browse|internet")
    if web:
        tools.update(WEB_TOOLS)

    mail = mentions(r"e-?mails?|gmail|inbox|mail|attachments?|reply to|forward (?:it|this|that)")
    if mail:
        compose = mentions(r"send|compose|e-?mail (?:me|to)|and e-?mail|^e-?mail")
        draft = mentions("draft")
        if compose:
            tools.add("send_email")
        if draft:
            tools.add("create_draft")
        # Composing a new message alone doesn't require opening the inbox.
        read_mail = mentions(r"my (?:inbox|e-?mails?|mail)|unread|reply to|forward (?:it|this)")
        if read_mail or not (web or compose or draft):
            tools.update({"read_emails", "read_email"})
        if mentions("reply|respond"):
            tools.add("reply_email")
        if mentions("forward"):
            tools.add("forward_email")
        if mentions(r"archive|trash|delete|label|mark .{0,40}(?:read|unread)|move"):
            tools.add("manage_email")
        if mentions("download|save") and mentions("attachments?"):
            tools.add("download_attachment")

    calendar = mentions(
        r"calendars?|agenda|events?|appointments?|schedule|reschedule|"
        r"invites?|invitations?|availability|am i free|block (?:out |off )?(?:\d+|time)|"
        r"what do i have (?:on|today|tomorrow|this|next)"
    )
    explicit_calendar = mentions(r"my (?:calendar|agenda|meetings?)|next meeting|schedule (?:a|an)")
    if explicit_calendar or (not web and (calendar or (not mail and mentions("meetings?")))):
        tools.update(_CALENDAR_LOOKUP)
        if mentions(
            r"schedule (?:a|an|the|my)|book|block|(?:add|create|put) (?:a |an |the )?"
            r"(?:event|meeting|appointment)|(?:add|put) .{0,40}(?:to|on) (?:my )?calendar"
        ):
            tools.add("create_event")
        if mentions("reschedule|move|edit|change|update|rename"):
            tools.add("update_event")
        if mentions("delete|cancel|remove"):
            tools.add("delete_event")
        if mentions("accept|decline|respond|rsvp"):
            tools.add("respond_to_event")

    if mentions(r"to[ -]?dos?|tasks?|reminders?|remind me|my list"):
        tools.add("list_todos")
        if mentions("add|create|put|set|remind|remember"):
            tools.add("add_todo")
        if mentions("complete|completed|done|finish|check off"):
            tools.add("complete_todo")

    if mentions(r"pdf|docx|word document|local file") and (not web or mentions("local|file")):
        tools.add("read_file")

    if mentions(
        r"(?:my|in|from) (?:\w+ )?notes|notes (?:folder|vault)|my (?:notebook|journal)|"
        r"(?:my )?obsidian vault|"
        # Past tense only: "jot this down" asks to save a note, not to search.
        r"wrote (?:it |that |this )?down|written down|jotted (?:it |that |this )?down|"
        r"did i (?:jot|write) (?:\w+ ){0,3}down"
    ):
        tools.add("search_notes")

    # "Search my inbox" and "my latest meeting" are private lookups.
    if not tools and mentions(
        r"search|look up|latest|current|right now|news|weather|prices?|compare|differences?"
    ):
        tools.update(WEB_TOOLS)
    return frozenset(tools)
