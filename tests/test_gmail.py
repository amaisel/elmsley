"""Tests for Gmail tools."""

import base64
from unittest.mock import MagicMock, patch

import pytest


def _mock_gmail_service() -> MagicMock:
    """Return a MagicMock wired up as a Gmail API service."""
    service = MagicMock()
    return service


class TestGetHeader:
    def test_extracts_existing_header(self) -> None:
        from elmsley.tools.gmail import _get_header

        headers = [
            {"name": "From", "value": "alice@example.com"},
            {"name": "Subject", "value": "Hello"},
        ]
        assert _get_header(headers, "From") == "alice@example.com"
        assert _get_header(headers, "Subject") == "Hello"

    def test_returns_empty_for_missing_header(self) -> None:
        from elmsley.tools.gmail import _get_header

        headers = [{"name": "From", "value": "alice@example.com"}]
        assert _get_header(headers, "To") == ""


class TestDecodeBody:
    def test_decodes_plain_text(self) -> None:
        from elmsley.tools.gmail import _decode_body

        body_text = "Hello, world!"
        encoded = base64.urlsafe_b64encode(body_text.encode()).decode()
        payload = {
            "mimeType": "text/plain",
            "body": {"data": encoded},
        }
        assert _decode_body(payload) == body_text

    def test_decodes_multipart(self) -> None:
        from elmsley.tools.gmail import _decode_body

        body_text = "Plain text body"
        encoded = base64.urlsafe_b64encode(body_text.encode()).decode()
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": encoded},
                },
                {
                    "mimeType": "text/html",
                    "body": {"data": base64.urlsafe_b64encode(b"<p>HTML</p>").decode()},
                },
            ],
        }
        assert _decode_body(payload) == body_text

    def test_falls_back_to_html(self) -> None:
        from elmsley.tools.gmail import _decode_body

        html = "<p>HTML only</p>"
        encoded = base64.urlsafe_b64encode(html.encode()).decode()
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {
                    "mimeType": "text/html",
                    "body": {"data": encoded},
                },
            ],
        }
        assert _decode_body(payload) == html


class TestListAttachments:
    def test_extracts_attachment_metadata(self) -> None:
        from elmsley.tools.gmail import _list_attachments

        payload = {
            "mimeType": "multipart/mixed",
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": base64.urlsafe_b64encode(b"body").decode()},
                },
                {
                    "filename": "report.pdf",
                    "mimeType": "application/pdf",
                    "body": {"size": 12345, "attachmentId": "att-001"},
                },
            ],
        }
        attachments = _list_attachments(payload)
        assert len(attachments) == 1
        assert attachments[0]["filename"] == "report.pdf"
        assert attachments[0]["mimeType"] == "application/pdf"
        assert attachments[0]["size"] == 12345
        assert attachments[0]["attachmentId"] == "att-001"

    def test_returns_empty_for_no_attachments(self) -> None:
        from elmsley.tools.gmail import _list_attachments

        payload = {
            "mimeType": "text/plain",
            "body": {"data": base64.urlsafe_b64encode(b"just text").decode()},
        }
        assert _list_attachments(payload) == []


class TestReadEmails:
    @pytest.mark.asyncio
    async def test_read_emails_returns_summaries(self) -> None:
        service = _mock_gmail_service()
        # Mock list() -> execute()
        service.users().messages().list().execute.return_value = {
            "messages": [{"id": "msg1"}, {"id": "msg2"}],
        }
        # Mock get() -> execute() for each message
        service.users().messages().get().execute.side_effect = [
            {
                "id": "msg1",
                "snippet": "Hey there",
                "payload": {
                    "headers": [
                        {"name": "From", "value": "alice@example.com"},
                        {"name": "Subject", "value": "Test subject"},
                        {"name": "Date", "value": "Thu, 3 Apr 2026 10:00:00 -0400"},
                    ]
                },
            },
            {
                "id": "msg2",
                "snippet": "Another email",
                "payload": {
                    "headers": [
                        {"name": "From", "value": "bob@example.com"},
                        {"name": "Subject", "value": "Second email"},
                        {"name": "Date", "value": "Thu, 3 Apr 2026 11:00:00 -0400"},
                    ]
                },
            },
        ]

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _read_emails

            result = await _read_emails(query="is:unread", max_results=10)

        assert "alice@example.com" in result
        assert "Test subject" in result
        assert "bob@example.com" in result
        assert "msg1" in result
        assert "msg2" in result

    @pytest.mark.asyncio
    async def test_read_emails_empty(self) -> None:
        service = _mock_gmail_service()
        service.users().messages().list().execute.return_value = {}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _read_emails

            result = await _read_emails(query="is:unread", max_results=10)

        assert "No emails found" in result


class TestReadEmail:
    @pytest.mark.asyncio
    async def test_read_email_full_body(self) -> None:
        service = _mock_gmail_service()
        body_text = "This is the email body content."
        encoded_body = base64.urlsafe_b64encode(body_text.encode()).decode()

        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": "alice@example.com"},
                    {"name": "To", "value": "me@example.com"},
                    {"name": "Subject", "value": "Important message"},
                    {"name": "Date", "value": "Thu, 3 Apr 2026 10:00:00 -0400"},
                ],
                "body": {"data": encoded_body},
            },
        }

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _read_email

            result = await _read_email(message_id="msg1")

        assert "alice@example.com" in result
        assert body_text in result
        assert "Important message" in result


class TestSendEmail:
    @pytest.mark.asyncio
    async def test_send_email_plain(self) -> None:
        service = _mock_gmail_service()
        service.users().messages().send().execute.return_value = {"id": "sent1"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _send_email

            result = await _send_email(
                to="bob@example.com", subject="Hi Bob", body="Hello!"
            )

        assert "sent" in result.lower()

    @pytest.mark.asyncio
    async def test_send_email_with_empty_attachments(self) -> None:
        service = _mock_gmail_service()
        service.users().messages().send().execute.return_value = {"id": "sent2"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _send_email

            result = await _send_email(
                to="bob@example.com",
                subject="Hi Bob",
                body="Hello!",
                attachment_paths=[],
            )

        assert "sent" in result.lower()


class TestReplyEmail:
    @pytest.mark.asyncio
    async def test_reply(self) -> None:
        service = _mock_gmail_service()
        # Mock get() for fetching the original message
        service.users().messages().get().execute.return_value = {
            "id": "orig1",
            "threadId": "thread1",
            "payload": {
                "headers": [
                    {"name": "From", "value": "alice@example.com"},
                    {"name": "Subject", "value": "Original subject"},
                    {"name": "Message-ID", "value": "<orig1@mail.example.com>"},
                ],
            },
        }
        # Mock send()
        service.users().messages().send().execute.return_value = {"id": "reply1"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _reply_email

            result = await _reply_email(message_id="orig1", body="Thanks, Alice!")

        assert "sent" in result.lower() or "reply" in result.lower()


class TestForwardEmail:
    @pytest.mark.asyncio
    async def test_forward(self) -> None:
        service = _mock_gmail_service()
        body_text = "Original body text"
        encoded_body = base64.urlsafe_b64encode(body_text.encode()).decode()

        service.users().messages().get().execute.return_value = {
            "id": "orig1",
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": "alice@example.com"},
                    {"name": "Subject", "value": "Some topic"},
                    {"name": "Date", "value": "Thu, 3 Apr 2026 10:00:00 -0400"},
                ],
                "body": {"data": encoded_body},
            },
        }
        service.users().messages().send().execute.return_value = {"id": "fwd1"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _forward_email

            result = await _forward_email(
                message_id="orig1", to="charlie@example.com"
            )

        assert "forwarded" in result.lower() or "sent" in result.lower()


class TestCreateDraft:
    @pytest.mark.asyncio
    async def test_create_draft(self) -> None:
        service = _mock_gmail_service()
        service.users().drafts().create().execute.return_value = {"id": "draft1"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _create_draft

            result = await _create_draft(
                to="bob@example.com", subject="Draft subject", body="Draft body"
            )

        assert "draft" in result.lower()
