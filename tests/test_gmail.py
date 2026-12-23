"""Tests for Gmail tools."""

import base64
from pathlib import Path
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


class TestManageEmail:
    @pytest.mark.asyncio
    async def test_archive(self) -> None:
        service = _mock_gmail_service()
        service.users().messages().modify().execute.return_value = {"id": "msg1"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _manage_email

            result = await _manage_email(message_id="msg1", action="archive")

        assert "archived" in result.lower()

    @pytest.mark.asyncio
    async def test_trash(self) -> None:
        service = _mock_gmail_service()
        service.users().messages().trash().execute.return_value = {"id": "msg1"}

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _manage_email

            result = await _manage_email(message_id="msg1", action="trash")

        assert "trashed" in result.lower()

    @pytest.mark.asyncio
    async def test_labels_reach_gmail_as_a_flat_list(self) -> None:
        service = _mock_gmail_service()
        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _manage_email

            await _manage_email("msg1", "add_labels", '["Label_1", "starred"]')
            modify = service.users().messages().modify
            assert modify.call_args.kwargs["body"] == {"addLabelIds": ["Label_1", "STARRED"]}
            modify.reset_mock()
            with pytest.raises(ValueError):
                await _manage_email("msg1", "add_labels", {"id": "TRASH"})
            modify.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_action(self) -> None:
        with patch("elmsley.tools.gmail.get_gmail_service", return_value=_mock_gmail_service()):
            from elmsley.tools.gmail import _manage_email

            result = await _manage_email(message_id="msg1", action="explode")

        assert "unknown action" in result.lower() or "invalid" in result.lower()


def _message_with(filename: str, mime: str, size: int = 1024) -> dict:
    return {
        "id": "msg1",
        "payload": {
            "mimeType": "multipart/mixed",
            "parts": [{"filename": filename, "mimeType": mime,
                       "body": {"size": size, "attachmentId": "att-x"}}],
        },
    }


class TestDownloadAttachment:
    @pytest.fixture(autouse=True)
    def attachment_dir(self, tmp_path: Path):
        """Downloads are confined to config.attachment_dir; point it here."""
        from elmsley.config import ElmsleyConfig

        with patch(
            "elmsley.tools.gmail.load_config",
            return_value=ElmsleyConfig(attachment_dir=str(tmp_path)),
        ):
            yield tmp_path

    async def _download(self, filename: str, mime: str, save_directory: str) -> str:
        service = _mock_gmail_service()
        service.users().messages().get().execute.return_value = _message_with(filename, mime)
        service.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"new").decode(),
        }
        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _download_attachment

            return await _download_attachment(
                message_id="msg1", attachment_id="att-x", save_directory=save_directory,
            )

    @pytest.mark.asyncio
    async def test_refuses_a_folder_outside_attachment_dir(self, tmp_path: Path) -> None:
        """A planted instruction could pick ~/Library/LaunchAgents."""
        outside = tmp_path.parent / "LaunchAgents"
        result = await self._download("report.pdf", "application/pdf", str(outside))
        assert "blocked" in result.lower()
        assert not outside.exists()

    @pytest.mark.asyncio
    async def test_never_overwrites_an_existing_file(self, tmp_path: Path) -> None:
        (tmp_path / "report.pdf").write_bytes(b"mine")
        result = await self._download("report.pdf", "application/pdf", str(tmp_path))
        assert (tmp_path / "report.pdf").read_bytes() == b"mine"
        assert (tmp_path / "report (1).pdf").read_bytes() == b"new"
        assert "report (1).pdf" in result

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("filename", "mime"), [
        ("open-me.command", "text/plain"),
        ("agent.plist", "text/xml"),
        ("Setup.pkg", "application/vnd.ms-installer"),
        ("drawing.svg", "image/svg+xml"),
        ("page.html", "text/html"),
        ("noextension", "text/plain"),
    ])
    async def test_only_known_safe_extensions(self, tmp_path: Path, filename, mime) -> None:
        result = await self._download(filename, mime, str(tmp_path))
        assert "blocked" in result.lower()
        assert not (tmp_path / filename).exists()

    @pytest.mark.asyncio
    async def test_download_allowed_type(self, tmp_path: Path) -> None:
        service = _mock_gmail_service()
        # Mock get() returning msg with PDF attachment metadata
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "mimeType": "multipart/mixed",
                "parts": [
                    {
                        "mimeType": "text/plain",
                        "body": {"data": base64.urlsafe_b64encode(b"body").decode()},
                    },
                    {
                        "filename": "report.pdf",
                        "mimeType": "application/pdf",
                        "body": {"size": 1024, "attachmentId": "att-001"},
                    },
                ],
            },
        }
        # Mock attachments().get() returning base64 data
        file_content = b"fake pdf content"
        encoded_data = base64.urlsafe_b64encode(file_content).decode()
        service.users().messages().attachments().get().execute.return_value = {
            "data": encoded_data,
        }

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _download_attachment

            result = await _download_attachment(
                message_id="msg1",
                attachment_id="att-001",
                save_directory=str(tmp_path),
            )

        assert "downloaded" in result.lower()
        assert (tmp_path / "report.pdf").exists()
        assert (tmp_path / "report.pdf").read_bytes() == file_content

    @pytest.mark.asyncio
    async def test_download_blocked_type(self, tmp_path: Path) -> None:
        service = _mock_gmail_service()
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "mimeType": "multipart/mixed",
                "parts": [
                    {
                        "filename": "malware.exe",
                        "mimeType": "application/x-msdownload",
                        "body": {"size": 1024, "attachmentId": "att-bad"},
                    },
                ],
            },
        }

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _download_attachment

            result = await _download_attachment(
                message_id="msg1",
                attachment_id="att-bad",
                save_directory=str(tmp_path),
            )

        assert "blocked" in result.lower()
        assert not (tmp_path / "malware.exe").exists()

    @pytest.mark.asyncio
    async def test_download_too_large(self, tmp_path: Path) -> None:
        service = _mock_gmail_service()
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "mimeType": "multipart/mixed",
                "parts": [
                    {
                        "filename": "huge.pdf",
                        "mimeType": "application/pdf",
                        "body": {"size": 30 * 1024 * 1024, "attachmentId": "att-big"},
                    },
                ],
            },
        }

        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _download_attachment

            result = await _download_attachment(
                message_id="msg1",
                attachment_id="att-big",
                save_directory=str(tmp_path),
            )

        assert "too large" in result.lower() or "exceeds" in result.lower()


class TestAttachmentFolder:
    """Outgoing attachments must come from inside config.attachment_dir."""

    def _config(self, root: Path):
        from elmsley.config import ElmsleyConfig

        return ElmsleyConfig(attachment_dir=str(root))

    def test_file_inside_folder_is_attached(self, tmp_path: Path) -> None:
        from elmsley.tools.gmail import _build_mime_message

        (tmp_path / "report.pdf").write_bytes(b"pdf")
        with patch("elmsley.tools.gmail.load_config", return_value=self._config(tmp_path)):
            raw = _build_mime_message("a@example.com", "s", "b", [str(tmp_path / "report.pdf")])
        decoded = base64.urlsafe_b64decode(raw["raw"]).decode()
        assert 'filename="report.pdf"' in decoded

    @pytest.mark.parametrize("make_path", [
        lambda root, outside: outside / "id_rsa",
        lambda root, outside: root / ".." / outside.name / "id_rsa",
    ], ids=["outside", "dotdot-escape"])
    def test_file_outside_folder_is_refused(self, tmp_path: Path, make_path) -> None:
        from elmsley.tools.gmail import AttachmentNotAllowedError, _build_mime_message

        root = tmp_path / "attach"
        outside = tmp_path / "secrets"
        root.mkdir()
        outside.mkdir()
        (outside / "id_rsa").write_text("PRIVATE KEY")
        with patch("elmsley.tools.gmail.load_config", return_value=self._config(root)):
            with pytest.raises(AttachmentNotAllowedError):
                _build_mime_message("a@example.com", "s", "b", [str(make_path(root, outside))])

    def test_symlink_out_of_folder_is_refused(self, tmp_path: Path) -> None:
        from elmsley.tools.gmail import AttachmentNotAllowedError, _build_mime_message

        root = tmp_path / "attach"
        root.mkdir()
        secret = tmp_path / "secret.txt"
        secret.write_text("x")
        (root / "innocent.pdf").symlink_to(secret)
        with patch("elmsley.tools.gmail.load_config", return_value=self._config(root)):
            with pytest.raises(AttachmentNotAllowedError):
                _build_mime_message("a@example.com", "s", "b", [str(root / "innocent.pdf")])


class TestDownloadFilenameSanitized:
    @pytest.fixture(autouse=True)
    def attachment_dir(self, tmp_path: Path):
        from elmsley.config import ElmsleyConfig

        with patch(
            "elmsley.tools.gmail.load_config",
            return_value=ElmsleyConfig(attachment_dir=str(tmp_path)),
        ):
            yield tmp_path

    @pytest.mark.asyncio
    async def test_path_traversal_filename_stays_in_save_directory(self, tmp_path: Path) -> None:
        service = _mock_gmail_service()
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "mimeType": "multipart/mixed",
                "parts": [{
                    "filename": "../../evil.txt",
                    "mimeType": "text/plain",
                    "body": {"size": 4, "attachmentId": "att-1"},
                }],
            },
        }
        service.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"evil").decode(),
        }
        save_dir = tmp_path / "a" / "b"
        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _download_attachment

            result = await _download_attachment("msg1", "att-1", save_directory=str(save_dir))

        assert (save_dir / "evil.txt").read_bytes() == b"evil"
        assert not (tmp_path / "evil.txt").exists()
        assert "evil.txt" in result


    @pytest.mark.asyncio
    async def test_trailing_backslash_cannot_smuggle_blocked_extension(
        self, tmp_path: Path,
    ) -> None:
        """'payload.sh\\' normalizes to 'payload.sh'; the extension check must see that."""
        service = _mock_gmail_service()
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "mimeType": "multipart/mixed",
                "parts": [{
                    "filename": "payload.sh\\",
                    "mimeType": "text/plain",
                    "body": {"size": 4, "attachmentId": "att-1"},
                }],
            },
        }
        service.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"echo").decode(),
        }
        with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
            from elmsley.tools.gmail import _download_attachment

            result = await _download_attachment("msg1", "att-1", save_directory=str(tmp_path))

        assert result.startswith("Blocked")
        assert not (tmp_path / "payload.sh").exists()


@pytest.mark.asyncio
async def test_permanent_delete_is_not_offered() -> None:
    """users.messages.delete needs the full mail.google.com scope, which Elms
    doesn't request, so "delete" could only ever fail with a 403."""
    service = _mock_gmail_service()
    with patch("elmsley.tools.gmail.get_gmail_service", return_value=service):
        from elmsley.tools.gmail import _manage_email

        result = await _manage_email(message_id="msg1", action="delete")
    assert "unknown action" in result.lower()
    service.users().messages().delete.assert_not_called()
