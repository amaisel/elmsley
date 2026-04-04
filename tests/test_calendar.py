"""Tests for Calendar tools."""

from unittest.mock import MagicMock, patch

import pytest


def _mock_calendar_service() -> MagicMock:
    """Return a MagicMock wired up as a Google Calendar API service."""
    return MagicMock()


class TestListEvents:
    @pytest.mark.asyncio
    async def test_list_events_returns_summaries(self) -> None:
        service = _mock_calendar_service()
        service.events().list().execute.return_value = {
            "items": [
                {
                    "id": "evt1",
                    "summary": "Team standup",
                    "start": {"dateTime": "2026-04-03T09:00:00-04:00"},
                    "end": {"dateTime": "2026-04-03T09:30:00-04:00"},
                    "location": "Room A",
                },
            ],
        }

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _list_events

            result = await _list_events(
                start_date="2026-04-03T00:00:00Z",
                end_date="2026-04-04T00:00:00Z",
            )

        assert "Team standup" in result
        assert "Room A" in result

    @pytest.mark.asyncio
    async def test_list_events_empty(self) -> None:
        service = _mock_calendar_service()
        service.events().list().execute.return_value = {"items": []}

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _list_events

            result = await _list_events(
                start_date="2026-04-03T00:00:00Z",
                end_date="2026-04-04T00:00:00Z",
            )

        assert "no events" in result.lower()


class TestGetEvent:
    @pytest.mark.asyncio
    async def test_get_event(self) -> None:
        service = _mock_calendar_service()
        service.events().get().execute.return_value = {
            "id": "evt1",
            "summary": "Design review",
            "start": {"dateTime": "2026-04-03T14:00:00-04:00"},
            "end": {"dateTime": "2026-04-03T15:00:00-04:00"},
            "description": "Review Q2 designs",
            "attendees": [
                {"email": "alice@example.com", "responseStatus": "accepted"},
                {"email": "bob@example.com", "responseStatus": "tentative"},
            ],
        }

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _get_event

            result = await _get_event(event_id="evt1")

        assert "Design review" in result
        assert "Review Q2 designs" in result
        assert "alice@example.com" in result
        assert "accepted" in result
        assert "bob@example.com" in result
        assert "tentative" in result


class TestListCalendars:
    @pytest.mark.asyncio
    async def test_list_calendars(self) -> None:
        service = _mock_calendar_service()
        service.calendarList().list().execute.return_value = {
            "items": [
                {"summary": "Work", "id": "work@group.calendar.google.com", "primary": True},
                {"summary": "Personal", "id": "personal@gmail.com"},
            ],
        }

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _list_calendars

            result = await _list_calendars()

        assert "Work" in result
        assert "Personal" in result


SAMPLE_EVENT = {
    "id": "evt1",
    "summary": "Lunch meeting",
    "start": {"dateTime": "2026-04-03T12:00:00-04:00"},
    "end": {"dateTime": "2026-04-03T13:00:00-04:00"},
}


class TestCreateEvent:
    @pytest.mark.asyncio
    async def test_create_basic_event(self) -> None:
        service = _mock_calendar_service()
        service.events().insert().execute.return_value = SAMPLE_EVENT

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _create_event

            result = await _create_event(
                title="Lunch meeting",
                start="2026-04-03T12:00:00-04:00",
                end="2026-04-03T13:00:00-04:00",
            )

        assert "Lunch meeting" in result
        assert "created" in result.lower()

    @pytest.mark.asyncio
    async def test_create_event_with_attendees(self) -> None:
        service = _mock_calendar_service()
        event_with_attendees = {
            **SAMPLE_EVENT,
            "attendees": [{"email": "alice@example.com", "responseStatus": "needsAction"}],
        }
        service.events().insert().execute.return_value = event_with_attendees

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _create_event

            result = await _create_event(
                title="Lunch meeting",
                start="2026-04-03T12:00:00-04:00",
                end="2026-04-03T13:00:00-04:00",
                attendees=["alice@example.com"],
            )

        assert "Lunch meeting" in result
        assert "created" in result.lower()


class TestUpdateEvent:
    @pytest.mark.asyncio
    async def test_update_event(self) -> None:
        service = _mock_calendar_service()
        service.events().get().execute.return_value = {**SAMPLE_EVENT}
        updated = {**SAMPLE_EVENT, "summary": "Updated meeting"}
        service.events().update().execute.return_value = updated

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _update_event

            result = await _update_event(event_id="evt1", title="Updated meeting")

        assert "updated" in result.lower()


class TestDeleteEvent:
    @pytest.mark.asyncio
    async def test_delete_event(self) -> None:
        service = _mock_calendar_service()
        service.events().delete().execute.return_value = None

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _delete_event

            result = await _delete_event(event_id="evt1")

        assert "deleted" in result.lower()


class TestRespondToEvent:
    @pytest.mark.asyncio
    async def test_accept_event(self) -> None:
        service = _mock_calendar_service()
        event_with_self = {
            **SAMPLE_EVENT,
            "attendees": [
                {"email": "me@example.com", "self": True, "responseStatus": "needsAction"},
                {"email": "other@example.com", "responseStatus": "accepted"},
            ],
        }
        service.events().get().execute.return_value = event_with_self
        service.events().patch().execute.return_value = event_with_self

        with patch("elmsley.tools.calendar.get_calendar_service", return_value=service):
            from elmsley.tools.calendar import _respond_to_event

            result = await _respond_to_event(event_id="evt1", response="accepted")

        assert "accepted" in result.lower()
