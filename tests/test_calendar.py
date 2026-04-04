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
