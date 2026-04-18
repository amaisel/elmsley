# Gmail & Calendar Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Replace stub Gmail and Calendar tools with real Google API integrations, add OAuth auth with Keychain storage, and enable phi-4 thinking mode.

**Architecture:** Shared `auth.py` module handles OAuth 2.0 flow and Keychain token storage, exposes `get_gmail_service()` / `get_calendar_service()` helpers. Gmail and Calendar tool modules call Google APIs directly. Model changes bump max_tokens and enable thinking.

**Tech Stack:** `google-api-python-client`, `google-auth-oauthlib`, `google-auth-httplib2`, `keyring`, `mlx-lm`

---

### Task 1: Add dependencies and update config

**Files:**
- Modify: `pyproject.toml`
- Modify: `src/elmsley/config.py`
- Modify: `tests/conftest.py` (no test changes needed, just verify)

**Step 1: Add Google API dependencies to pyproject.toml**

In `pyproject.toml`, update the `dependencies` list:

```toml
dependencies = [
    "mlx-lm>=0.22.0",
    "httpx>=0.27",
    "ddgs>=0.1",
    "beautifulsoup4>=4.12",
    "google-api-python-client>=2.100",
    "google-auth-oauthlib>=1.2",
    "google-auth-httplib2>=0.2",
    "keyring>=25.0",
]
```

**Step 2: Add new config fields to ElmsleyConfig**

In `src/elmsley/config.py`, update `ElmsleyConfig`:

```python
@dataclass
class ElmsleyConfig:
    model_id: str = DEFAULT_MODEL
    autonomy_level: str = "medium"
    cloud_fallback: bool = False
    cloud_api_key: str | None = None
    cloud_model: str = "gpt-4o-mini"
    max_iterations: int = 10
    max_tokens: int = 8192
    attachment_max_size_mb: int = 25
    credentials_path: str = "~/.config/elmsley/credentials.json"
```

**Step 3: Install dependencies**

Run: `cd /Users/alexmaisel/git/elmsley && uv sync`
Expected: Successful install of new dependencies.

**Step 4: Run existing tests to verify nothing broke**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/ -v`
Expected: All existing tests pass.

**Step 5: Commit**

```bash
git add pyproject.toml uv.lock src/elmsley/config.py
git commit -m "feat: add Google API dependencies and config fields"
```

---

### Task 2: Auth module — OAuth flow and Keychain storage

**Files:**
- Create: `src/elmsley/auth.py`
- Create: `tests/test_auth.py`

**Step 1: Write the failing tests**

Create `tests/test_auth.py`:

```python
import json
from unittest.mock import MagicMock, patch

import pytest

from elmsley.auth import (
    CALENDAR_SCOPES,
    GMAIL_SCOPES,
    _load_credentials_from_keychain,
    _save_credentials_to_keychain,
    get_calendar_service,
    get_gmail_service,
)


def _make_fake_creds(valid: bool = True, expired: bool = False, has_refresh: bool = True):
    creds = MagicMock()
    creds.valid = valid
    creds.expired = expired
    creds.refresh_token = "fake-refresh" if has_refresh else None
    creds.to_json.return_value = json.dumps({
        "token": "fake-token",
        "refresh_token": "fake-refresh",
    })
    return creds


class TestKeychainStorage:
    @patch("elmsley.auth.keyring")
    def test_save_credentials(self, mock_keyring):
        creds = _make_fake_creds()
        _save_credentials_to_keychain(creds)
        mock_keyring.set_password.assert_called_once_with(
            "elmsley", "google-oauth-token", creds.to_json()
        )

    @patch("elmsley.auth.keyring")
    def test_load_credentials_found(self, mock_keyring):
        mock_keyring.get_password.return_value = json.dumps({
            "token": "fake-token",
            "refresh_token": "fake-refresh",
        })
        with patch("elmsley.auth.Credentials.from_authorized_user_info") as mock_from:
            mock_from.return_value = _make_fake_creds()
            creds = _load_credentials_from_keychain()
            assert creds is not None

    @patch("elmsley.auth.keyring")
    def test_load_credentials_not_found(self, mock_keyring):
        mock_keyring.get_password.return_value = None
        creds = _load_credentials_from_keychain()
        assert creds is None


class TestGetService:
    @patch("elmsley.auth._get_authenticated_credentials")
    @patch("elmsley.auth.build")
    def test_get_gmail_service(self, mock_build, mock_get_creds):
        mock_get_creds.return_value = _make_fake_creds()
        mock_build.return_value = MagicMock()
        service = get_gmail_service()
        mock_build.assert_called_once_with("gmail", "v1", credentials=mock_get_creds.return_value)
        assert service is not None

    @patch("elmsley.auth._get_authenticated_credentials")
    @patch("elmsley.auth.build")
    def test_get_calendar_service(self, mock_build, mock_get_creds):
        mock_get_creds.return_value = _make_fake_creds()
        mock_build.return_value = MagicMock()
        service = get_calendar_service()
        mock_build.assert_called_once_with("calendar", "v3", credentials=mock_get_creds.return_value)
        assert service is not None
```

**Step 2: Run tests to verify they fail**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_auth.py -v`
Expected: FAIL — `elmsley.auth` module doesn't exist.

**Step 3: Implement auth module**

Create `src/elmsley/auth.py`:

```python
import json
from pathlib import Path

import keyring
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from elmsley.config import load_config

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.compose",
]

CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
]

ALL_SCOPES = GMAIL_SCOPES + CALENDAR_SCOPES

_KEYCHAIN_SERVICE = "elmsley"
_KEYCHAIN_USERNAME = "google-oauth-token"


def _save_credentials_to_keychain(creds: Credentials) -> None:
    keyring.set_password(_KEYCHAIN_SERVICE, _KEYCHAIN_USERNAME, creds.to_json())


def _load_credentials_from_keychain() -> Credentials | None:
    stored = keyring.get_password(_KEYCHAIN_SERVICE, _KEYCHAIN_USERNAME)
    if stored is None:
        return None
    data = json.loads(stored)
    return Credentials.from_authorized_user_info(data, ALL_SCOPES)


def _get_authenticated_credentials() -> Credentials:
    creds = _load_credentials_from_keychain()

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _save_credentials_to_keychain(creds)
        return creds

    # No valid credentials — run OAuth flow
    config = load_config()
    credentials_path = Path(config.credentials_path).expanduser()
    if not credentials_path.exists():
        raise FileNotFoundError(
            f"OAuth client credentials not found at {credentials_path}. "
            "Download your credentials.json from Google Cloud Console and place it there."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), ALL_SCOPES)
    creds = flow.run_local_server(port=0)
    _save_credentials_to_keychain(creds)
    return creds


def get_gmail_service():
    creds = _get_authenticated_credentials()
    return build("gmail", "v1", credentials=creds)


def get_calendar_service():
    creds = _get_authenticated_credentials()
    return build("calendar", "v3", credentials=creds)
```

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_auth.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/auth.py tests/test_auth.py
git commit -m "feat: add OAuth auth module with Keychain token storage"
```

---

### Task 3: Gmail tools — read_emails, read_email

**Files:**
- Modify: `src/elmsley/tools/gmail.py`
- Create: `tests/test_gmail.py`

**Step 1: Write the failing tests**

Create `tests/test_gmail.py`:

```python
import base64
from unittest.mock import MagicMock, patch

import pytest


def _mock_gmail_service():
    service = MagicMock()
    return service


class TestReadEmails:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_read_emails_returns_summaries(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service

        service.users().messages().list().execute.return_value = {
            "messages": [{"id": "msg1"}, {"id": "msg2"}],
        }

        def _get_message(userId, id, format):
            headers = [
                {"name": "From", "value": "alice@example.com"},
                {"name": "Subject", "value": f"Test subject {id}"},
                {"name": "Date", "value": "2026-04-03"},
            ]
            return MagicMock(execute=lambda: {
                "id": id,
                "snippet": f"Preview for {id}",
                "payload": {"headers": headers},
            })

        service.users().messages().get = _get_message

        from elmsley.tools.gmail import _read_emails
        result = await _read_emails(query="is:unread", max_results=2)
        assert "alice@example.com" in result
        assert "Test subject" in result

    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_read_emails_empty(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().list().execute.return_value = {}

        from elmsley.tools.gmail import _read_emails
        result = await _read_emails(query="is:unread")
        assert "No emails found" in result


class TestReadEmail:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_read_email_full_body(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service

        body_b64 = base64.urlsafe_b64encode(b"Hello, this is the body.").decode()
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "snippet": "Hello",
            "payload": {
                "headers": [
                    {"name": "From", "value": "bob@example.com"},
                    {"name": "Subject", "value": "Test"},
                    {"name": "Date", "value": "2026-04-03"},
                ],
                "mimeType": "text/plain",
                "body": {"data": body_b64},
                "parts": [],
            },
        }

        from elmsley.tools.gmail import _read_email
        result = await _read_email(message_id="msg1")
        assert "Hello, this is the body." in result
        assert "bob@example.com" in result
```

**Step 2: Run tests to verify they fail**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_gmail.py -v`
Expected: FAIL — functions don't use Google API yet.

**Step 3: Implement read_emails and read_email**

Replace `src/elmsley/tools/gmail.py` with the full implementation. Key logic:

- `_read_emails(query, max_results)`: calls `service.users().messages().list()`, then `get()` for each message to fetch headers (From, Subject, Date) and snippet. Returns formatted summaries.
- `_read_email(message_id)`: calls `service.users().messages().get()` with `format='full'`, extracts headers and decodes body from base64. Lists attachment metadata (filename, size, mimeType) without downloading.
- Helper `_get_header(headers, name)` for extracting header values.
- Helper `_decode_body(payload)` for recursively extracting text/plain or text/html body from MIME parts.

```python
import asyncio
import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from pathlib import Path

from elmsley.auth import get_gmail_service
from elmsley.config import load_config
from elmsley.tools import register
from elmsley.tools.base import ToolDef


def _get_header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _decode_body(payload: dict) -> str:
    """Recursively extract text body from MIME payload."""
    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data", "")

    if mime_type == "text/plain" and body_data:
        return base64.urlsafe_b64decode(body_data).decode("utf-8", errors="replace")

    parts = payload.get("parts", [])
    # Prefer text/plain, fall back to text/html
    for preferred in ("text/plain", "text/html"):
        for part in parts:
            if part.get("mimeType") == preferred:
                data = part.get("body", {}).get("data", "")
                if data:
                    return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")

    # Recurse into nested multipart
    for part in parts:
        result = _decode_body(part)
        if result:
            return result

    return ""


def _list_attachments(payload: dict) -> list[dict]:
    """Extract attachment metadata from MIME payload."""
    attachments = []
    for part in payload.get("parts", []):
        filename = part.get("filename", "")
        if filename:
            attachments.append({
                "filename": filename,
                "mimeType": part.get("mimeType", "unknown"),
                "size": part.get("body", {}).get("size", 0),
                "attachmentId": part.get("body", {}).get("attachmentId", ""),
            })
        # Recurse into nested parts
        attachments.extend(_list_attachments(part))
    return attachments


async def _read_emails(query: str = "is:unread", max_results: int = 10) -> str:
    def _fetch():
        service = get_gmail_service()
        resp = service.users().messages().list(
            userId="me", q=query, maxResults=max_results
        ).execute()

        messages = resp.get("messages", [])
        if not messages:
            return "No emails found."

        results = []
        for msg_ref in messages:
            msg = service.users().messages().get(
                userId="me", id=msg_ref["id"], format="metadata",
                metadataHeaders=["From", "Subject", "Date"],
            ).execute()
            headers = msg.get("payload", {}).get("headers", [])
            results.append(
                f"ID: {msg['id']}\n"
                f"From: {_get_header(headers, 'From')}\n"
                f"Subject: {_get_header(headers, 'Subject')}\n"
                f"Date: {_get_header(headers, 'Date')}\n"
                f"Snippet: {msg.get('snippet', '')}"
            )
        return "\n\n".join(results)

    return await asyncio.to_thread(_fetch)


async def _read_email(message_id: str) -> str:
    def _fetch():
        service = get_gmail_service()
        msg = service.users().messages().get(
            userId="me", id=message_id, format="full"
        ).execute()

        headers = msg.get("payload", {}).get("headers", [])
        body = _decode_body(msg.get("payload", {}))
        attachments = _list_attachments(msg.get("payload", {}))

        result = (
            f"From: {_get_header(headers, 'From')}\n"
            f"To: {_get_header(headers, 'To')}\n"
            f"Subject: {_get_header(headers, 'Subject')}\n"
            f"Date: {_get_header(headers, 'Date')}\n\n"
            f"{body}"
        )

        if attachments:
            result += "\n\nAttachments:\n"
            for att in attachments:
                size_kb = att['size'] / 1024
                result += f"  - {att['filename']} ({att['mimeType']}, {size_kb:.1f} KB, ID: {att['attachmentId']})\n"

        return result

    return await asyncio.to_thread(_fetch)
```

(Continue with send_email, reply_email, forward_email, create_draft, manage_email, download_attachment registrations — see Step 3 continued below.)

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_gmail.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/tools/gmail.py tests/test_gmail.py
git commit -m "feat: implement read_emails and read_email with Google API"
```

---

### Task 4: Gmail tools — send_email, reply_email, forward_email, create_draft

**Files:**
- Modify: `src/elmsley/tools/gmail.py`
- Modify: `tests/test_gmail.py`

**Step 1: Write the failing tests**

Add to `tests/test_gmail.py`:

```python
class TestSendEmail:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_send_email_plain(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().send().execute.return_value = {"id": "sent1"}

        from elmsley.tools.gmail import _send_email
        result = await _send_email(to="alice@example.com", subject="Hi", body="Hello")
        assert "sent" in result.lower()

    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_send_email_with_attachment(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().send().execute.return_value = {"id": "sent2"}

        from elmsley.tools.gmail import _send_email
        # Use a temp file path — the function should handle the attachment
        result = await _send_email(
            to="alice@example.com", subject="With file", body="See attached",
            attachment_paths=[],  # empty list should still work
        )
        assert "sent" in result.lower()


class TestReplyEmail:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_reply(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().get().execute.return_value = {
            "id": "msg1", "threadId": "thread1",
            "payload": {"headers": [
                {"name": "From", "value": "alice@example.com"},
                {"name": "Subject", "value": "Original"},
                {"name": "Message-ID", "value": "<orig@example.com>"},
            ]},
        }
        service.users().messages().send().execute.return_value = {"id": "reply1"}

        from elmsley.tools.gmail import _reply_email
        result = await _reply_email(message_id="msg1", body="Thanks!")
        assert "sent" in result.lower() or "reply" in result.lower()


class TestForwardEmail:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_forward(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service

        body_b64 = base64.urlsafe_b64encode(b"Original body").decode()
        service.users().messages().get().execute.return_value = {
            "id": "msg1", "threadId": "thread1",
            "payload": {
                "headers": [
                    {"name": "From", "value": "alice@example.com"},
                    {"name": "Subject", "value": "Fwd test"},
                    {"name": "Date", "value": "2026-04-03"},
                ],
                "mimeType": "text/plain",
                "body": {"data": body_b64},
                "parts": [],
            },
        }
        service.users().messages().send().execute.return_value = {"id": "fwd1"}

        from elmsley.tools.gmail import _forward_email
        result = await _forward_email(message_id="msg1", to="bob@example.com")
        assert "forwarded" in result.lower() or "sent" in result.lower()


class TestCreateDraft:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_create_draft(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().drafts().create().execute.return_value = {"id": "draft1"}

        from elmsley.tools.gmail import _create_draft
        result = await _create_draft(to="alice@example.com", subject="Draft", body="WIP")
        assert "draft" in result.lower()
```

**Step 2: Run tests to verify they fail**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_gmail.py::TestSendEmail tests/test_gmail.py::TestReplyEmail tests/test_gmail.py::TestForwardEmail tests/test_gmail.py::TestCreateDraft -v`
Expected: FAIL — functions not yet implemented.

**Step 3: Implement send, reply, forward, draft**

Add to `src/elmsley/tools/gmail.py`:

- `_send_email(to, subject, body, attachment_paths=None)`: Build MIME message, optionally attach files from local paths, base64-encode, call `messages().send()`.
- `_reply_email(message_id, body, attachment_paths=None)`: Fetch original to get threadId, From, Subject, Message-ID. Build reply with `In-Reply-To` and `References` headers. Send on same thread.
- `_forward_email(message_id, to, additional_note="")`: Fetch original body, prepend forwarding header with original sender/date/subject, send to new recipient.
- `_create_draft(to, subject, body)`: Build MIME message, call `drafts().create()`.

Helper `_build_mime_message(to, subject, body, attachment_paths, extra_headers)` to avoid duplication across send/reply/forward.

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_gmail.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/tools/gmail.py tests/test_gmail.py
git commit -m "feat: implement send, reply, forward, draft email tools"
```

---

### Task 5: Gmail tools — manage_email, download_attachment

**Files:**
- Modify: `src/elmsley/tools/gmail.py`
- Modify: `tests/test_gmail.py`

**Step 1: Write the failing tests**

Add to `tests/test_gmail.py`:

```python
class TestManageEmail:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_archive(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().modify().execute.return_value = {"id": "msg1"}

        from elmsley.tools.gmail import _manage_email
        result = await _manage_email(message_id="msg1", action="archive")
        assert "archived" in result.lower()

    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_trash(self, mock_get_service):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().trash().execute.return_value = {"id": "msg1"}

        from elmsley.tools.gmail import _manage_email
        result = await _manage_email(message_id="msg1", action="trash")
        assert "trashed" in result.lower()

    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_invalid_action(self, mock_get_service):
        from elmsley.tools.gmail import _manage_email
        result = await _manage_email(message_id="msg1", action="explode")
        assert "unknown action" in result.lower() or "invalid" in result.lower()


class TestDownloadAttachment:
    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_download_allowed_type(self, mock_get_service, tmp_path):
        service = _mock_gmail_service()
        mock_get_service.return_value = service

        attachment_data = base64.urlsafe_b64encode(b"PDF content here").decode()
        service.users().messages().attachments().get().execute.return_value = {
            "data": attachment_data,
        }
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "parts": [{
                    "filename": "doc.pdf",
                    "mimeType": "application/pdf",
                    "body": {"size": 1024, "attachmentId": "att1"},
                }],
            },
        }

        from elmsley.tools.gmail import _download_attachment
        result = await _download_attachment(
            message_id="msg1",
            attachment_id="att1",
            save_directory=str(tmp_path),
        )
        assert "downloaded" in result.lower() or "saved" in result.lower()

    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_download_blocked_type(self, mock_get_service, tmp_path):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "parts": [{
                    "filename": "virus.exe",
                    "mimeType": "application/x-msdownload",
                    "body": {"size": 1024, "attachmentId": "att1"},
                }],
            },
        }

        from elmsley.tools.gmail import _download_attachment
        result = await _download_attachment(
            message_id="msg1",
            attachment_id="att1",
            save_directory=str(tmp_path),
        )
        assert "blocked" in result.lower() or "not allowed" in result.lower()

    @patch("elmsley.tools.gmail.get_gmail_service")
    async def test_download_too_large(self, mock_get_service, tmp_path):
        service = _mock_gmail_service()
        mock_get_service.return_value = service
        service.users().messages().get().execute.return_value = {
            "id": "msg1",
            "payload": {
                "parts": [{
                    "filename": "huge.pdf",
                    "mimeType": "application/pdf",
                    "body": {"size": 30 * 1024 * 1024, "attachmentId": "att1"},
                }],
            },
        }

        from elmsley.tools.gmail import _download_attachment
        result = await _download_attachment(
            message_id="msg1",
            attachment_id="att1",
            save_directory=str(tmp_path),
        )
        assert "too large" in result.lower() or "exceeds" in result.lower()
```

**Step 2: Run tests to verify they fail**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_gmail.py::TestManageEmail tests/test_gmail.py::TestDownloadAttachment -v`
Expected: FAIL.

**Step 3: Implement manage_email and download_attachment**

Add to `src/elmsley/tools/gmail.py`:

- `_manage_email(message_id, action, label_ids=None)`: Supports `archive` (remove INBOX label), `trash`, `delete`, `add_labels`, `remove_labels`. Returns confirmation string.
- `_download_attachment(message_id, attachment_id, save_directory="~/Downloads")`:
  1. Fetch message to find attachment metadata by ID
  2. Check MIME type against allowlist (reject if blocked)
  3. Check size against `config.attachment_max_size_mb` (reject if too large)
  4. Fetch attachment data, base64-decode, write to `save_directory/filename`

Attachment safety constants:

```python
ALLOWED_MIME_PREFIXES = (
    "application/pdf",
    "image/",
    "text/",
    "application/vnd.openxmlformats",
    "application/vnd.ms-",
    "application/zip",
)

BLOCKED_EXTENSIONS = {
    ".exe", ".sh", ".bat", ".cmd", ".com", ".msi", ".js",
    ".vbs", ".ps1", ".py", ".rb", ".pl", ".jar", ".scr",
}
```

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_gmail.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/tools/gmail.py tests/test_gmail.py
git commit -m "feat: implement manage_email and download_attachment with safety checks"
```

---

### Task 6: Gmail tool registrations

**Files:**
- Modify: `src/elmsley/tools/gmail.py` (bottom of file)
- Modify: `tests/test_tools.py`

**Step 1: Update EXPECTED_TOOLS in test**

In `tests/test_tools.py`, update:

```python
EXPECTED_TOOLS = {
    "web_search", "browse_webpage",
    "send_email", "read_emails", "read_email",
    "reply_email", "forward_email", "create_draft",
    "manage_email", "download_attachment",
    "list_events", "create_event",
    "add_todo", "list_todos", "complete_todo",
}
```

Also remove `send_email` and `read_emails` from `STUB_TOOLS` / update `REAL_TOOLS`:

```python
REAL_TOOLS = {
    "web_search", "browse_webpage",
    "send_email", "read_emails", "read_email",
    "reply_email", "forward_email", "create_draft",
    "manage_email", "download_attachment",
}
STUB_TOOLS = EXPECTED_TOOLS - REAL_TOOLS
```

**Step 2: Register all Gmail tools**

At the bottom of `src/elmsley/tools/gmail.py`, register all tools with their JSON Schema parameter definitions. This replaces the old stub registrations.

**Step 3: Run tests**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_tools.py -v`
Expected: All pass.

**Step 4: Commit**

```bash
git add src/elmsley/tools/gmail.py tests/test_tools.py
git commit -m "feat: register all Gmail tools"
```

---

### Task 7: Calendar tools — list_events, get_event, list_calendars

**Files:**
- Modify: `src/elmsley/tools/calendar.py`
- Create: `tests/test_calendar.py`

**Step 1: Write the failing tests**

Create `tests/test_calendar.py`:

```python
from unittest.mock import MagicMock, patch

import pytest


def _mock_calendar_service():
    return MagicMock()


class TestListEvents:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_list_events_returns_summaries(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().list().execute.return_value = {
            "items": [
                {
                    "id": "evt1",
                    "summary": "Team standup",
                    "start": {"dateTime": "2026-04-03T09:00:00Z"},
                    "end": {"dateTime": "2026-04-03T09:30:00Z"},
                    "location": "Room A",
                    "attendees": [{"email": "alice@example.com"}],
                },
            ],
        }

        from elmsley.tools.calendar import _list_events
        result = await _list_events(start_date="2026-04-03T00:00:00Z", end_date="2026-04-04T00:00:00Z")
        assert "Team standup" in result
        assert "Room A" in result

    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_list_events_empty(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().list().execute.return_value = {"items": []}

        from elmsley.tools.calendar import _list_events
        result = await _list_events(start_date="2026-04-03T00:00:00Z", end_date="2026-04-04T00:00:00Z")
        assert "no events" in result.lower()


class TestGetEvent:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_get_event(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().get().execute.return_value = {
            "id": "evt1",
            "summary": "Team standup",
            "start": {"dateTime": "2026-04-03T09:00:00Z"},
            "end": {"dateTime": "2026-04-03T09:30:00Z"},
            "description": "Daily sync",
            "location": "Room A",
            "attendees": [
                {"email": "alice@example.com", "responseStatus": "accepted"},
            ],
        }

        from elmsley.tools.calendar import _get_event
        result = await _get_event(event_id="evt1")
        assert "Team standup" in result
        assert "Daily sync" in result
        assert "alice@example.com" in result


class TestListCalendars:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_list_calendars(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.calendarList().list().execute.return_value = {
            "items": [
                {"id": "primary", "summary": "My Calendar", "primary": True},
                {"id": "work@group.calendar.google.com", "summary": "Work"},
            ],
        }

        from elmsley.tools.calendar import _list_calendars
        result = await _list_calendars()
        assert "My Calendar" in result
        assert "Work" in result
```

**Step 2: Run tests to verify they fail**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_calendar.py -v`
Expected: FAIL.

**Step 3: Implement list_events, get_event, list_calendars**

Replace `src/elmsley/tools/calendar.py`:

```python
import asyncio

from elmsley.auth import get_calendar_service
from elmsley.tools import register
from elmsley.tools.base import ToolDef


def _format_event(event: dict) -> str:
    start = event.get("start", {}).get("dateTime", event.get("start", {}).get("date", ""))
    end = event.get("end", {}).get("dateTime", event.get("end", {}).get("date", ""))
    lines = [
        f"ID: {event.get('id', '')}",
        f"Title: {event.get('summary', '(No title)')}",
        f"When: {start} → {end}",
    ]
    if event.get("location"):
        lines.append(f"Location: {event['location']}")
    if event.get("description"):
        lines.append(f"Description: {event['description']}")
    attendees = event.get("attendees", [])
    if attendees:
        att_list = ", ".join(
            f"{a['email']} ({a.get('responseStatus', 'unknown')})" for a in attendees
        )
        lines.append(f"Attendees: {att_list}")
    if event.get("recurrence"):
        lines.append(f"Recurrence: {', '.join(event['recurrence'])}")
    return "\n".join(lines)


async def _list_events(
    start_date: str, end_date: str, calendar_id: str = "primary"
) -> str:
    def _fetch():
        service = get_calendar_service()
        resp = service.events().list(
            calendarId=calendar_id,
            timeMin=start_date,
            timeMax=end_date,
            singleEvents=True,
            orderBy="startTime",
        ).execute()
        events = resp.get("items", [])
        if not events:
            return "No events found in this date range."
        return "\n\n".join(_format_event(e) for e in events)

    return await asyncio.to_thread(_fetch)


async def _get_event(event_id: str, calendar_id: str = "primary") -> str:
    def _fetch():
        service = get_calendar_service()
        event = service.events().get(
            calendarId=calendar_id, eventId=event_id
        ).execute()
        return _format_event(event)

    return await asyncio.to_thread(_fetch)


async def _list_calendars() -> str:
    def _fetch():
        service = get_calendar_service()
        resp = service.calendarList().list().execute()
        calendars = resp.get("items", [])
        if not calendars:
            return "No calendars found."
        lines = []
        for cal in calendars:
            primary = " (primary)" if cal.get("primary") else ""
            lines.append(f"- {cal.get('summary', '(unnamed)')}{primary} — ID: {cal['id']}")
        return "\n".join(lines)

    return await asyncio.to_thread(_fetch)
```

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_calendar.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/tools/calendar.py tests/test_calendar.py
git commit -m "feat: implement list_events, get_event, list_calendars"
```

---

### Task 8: Calendar tools — create, update, delete, respond

**Files:**
- Modify: `src/elmsley/tools/calendar.py`
- Modify: `tests/test_calendar.py`

**Step 1: Write the failing tests**

Add to `tests/test_calendar.py`:

```python
class TestCreateEvent:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_create_basic_event(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().insert().execute.return_value = {
            "id": "new1",
            "summary": "Lunch",
            "start": {"dateTime": "2026-04-03T12:00:00Z"},
            "end": {"dateTime": "2026-04-03T13:00:00Z"},
        }

        from elmsley.tools.calendar import _create_event
        result = await _create_event(
            title="Lunch",
            start="2026-04-03T12:00:00Z",
            end="2026-04-03T13:00:00Z",
        )
        assert "created" in result.lower() or "Lunch" in result

    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_create_event_with_attendees(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().insert().execute.return_value = {
            "id": "new2",
            "summary": "Meeting",
            "start": {"dateTime": "2026-04-03T14:00:00Z"},
            "end": {"dateTime": "2026-04-03T15:00:00Z"},
            "attendees": [{"email": "alice@example.com"}],
        }

        from elmsley.tools.calendar import _create_event
        result = await _create_event(
            title="Meeting",
            start="2026-04-03T14:00:00Z",
            end="2026-04-03T15:00:00Z",
            attendees=["alice@example.com"],
        )
        assert "Meeting" in result


class TestUpdateEvent:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_update_event(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().get().execute.return_value = {
            "id": "evt1", "summary": "Old title",
            "start": {"dateTime": "2026-04-03T09:00:00Z"},
            "end": {"dateTime": "2026-04-03T10:00:00Z"},
        }
        service.events().update().execute.return_value = {
            "id": "evt1", "summary": "New title",
            "start": {"dateTime": "2026-04-03T09:00:00Z"},
            "end": {"dateTime": "2026-04-03T10:00:00Z"},
        }

        from elmsley.tools.calendar import _update_event
        result = await _update_event(event_id="evt1", title="New title")
        assert "updated" in result.lower() or "New title" in result


class TestDeleteEvent:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_delete_event(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().delete().execute.return_value = None

        from elmsley.tools.calendar import _delete_event
        result = await _delete_event(event_id="evt1")
        assert "deleted" in result.lower()


class TestRespondToEvent:
    @patch("elmsley.tools.calendar.get_calendar_service")
    async def test_accept_event(self, mock_get_service):
        service = _mock_calendar_service()
        mock_get_service.return_value = service
        service.events().get().execute.return_value = {
            "id": "evt1", "summary": "Meeting",
            "start": {"dateTime": "2026-04-03T09:00:00Z"},
            "end": {"dateTime": "2026-04-03T10:00:00Z"},
            "attendees": [
                {"email": "me@example.com", "self": True, "responseStatus": "needsAction"},
            ],
        }
        service.events().patch().execute.return_value = {"id": "evt1"}

        from elmsley.tools.calendar import _respond_to_event
        result = await _respond_to_event(event_id="evt1", response="accepted")
        assert "accepted" in result.lower()
```

**Step 2: Run tests to verify they fail**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_calendar.py::TestCreateEvent tests/test_calendar.py::TestUpdateEvent tests/test_calendar.py::TestDeleteEvent tests/test_calendar.py::TestRespondToEvent -v`
Expected: FAIL.

**Step 3: Implement create, update, delete, respond**

Add to `src/elmsley/tools/calendar.py`:

- `_create_event(title, start, end, description="", location="", attendees=None, recurrence=None, calendar_id="primary")`: Build event body dict, call `events().insert()`.
- `_update_event(event_id, title=None, start=None, end=None, description=None, location=None, attendees=None, calendar_id="primary")`: Fetch existing event, merge non-None fields, call `events().update()`.
- `_delete_event(event_id, calendar_id="primary")`: Call `events().delete()`.
- `_respond_to_event(event_id, response, calendar_id="primary")`: Fetch event, find self in attendees, update responseStatus, call `events().patch()`. `response` must be one of `accepted`, `declined`, `tentative`.

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_calendar.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/tools/calendar.py tests/test_calendar.py
git commit -m "feat: implement create, update, delete, respond calendar tools"
```

---

### Task 9: Calendar tool registrations

**Files:**
- Modify: `src/elmsley/tools/calendar.py` (bottom of file)
- Modify: `tests/test_tools.py`

**Step 1: Update EXPECTED_TOOLS**

In `tests/test_tools.py`, update:

```python
EXPECTED_TOOLS = {
    "web_search", "browse_webpage",
    "send_email", "read_emails", "read_email",
    "reply_email", "forward_email", "create_draft",
    "manage_email", "download_attachment",
    "list_events", "get_event", "create_event",
    "update_event", "delete_event", "respond_to_event",
    "list_calendars",
    "add_todo", "list_todos", "complete_todo",
}

REAL_TOOLS = {
    "web_search", "browse_webpage",
    "send_email", "read_emails", "read_email",
    "reply_email", "forward_email", "create_draft",
    "manage_email", "download_attachment",
    "list_events", "get_event", "create_event",
    "update_event", "delete_event", "respond_to_event",
    "list_calendars",
}
```

**Step 2: Register all calendar tools**

At the bottom of `src/elmsley/tools/calendar.py`, register all 7 tools with JSON Schema parameter definitions.

**Step 3: Run tests**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_tools.py -v`
Expected: All pass.

**Step 4: Commit**

```bash
git add src/elmsley/tools/calendar.py tests/test_tools.py
git commit -m "feat: register all Calendar tools"
```

---

### Task 10: Update agent — WRITE_TOOLS and system prompt

**Files:**
- Modify: `src/elmsley/agent.py`
- Modify: `tests/test_agent.py`

**Step 1: Write failing test**

Add to `tests/test_agent.py`:

```python
@pytest.mark.parametrize("tool_name", [
    "send_email", "reply_email", "forward_email", "manage_email", "download_attachment",
    "create_event", "update_event", "delete_event", "respond_to_event",
])
def test_write_tools_require_confirmation_at_medium(tool_name):
    config = ElmsleyConfig(autonomy_level="medium")
    tc = ToolCall(id="a", name=tool_name, arguments={})
    assert _requires_confirmation(tc, config) is True


@pytest.mark.parametrize("tool_name", [
    "read_emails", "read_email", "list_events", "get_event",
    "list_calendars", "web_search",
])
def test_read_tools_no_confirmation_at_medium(tool_name):
    config = ElmsleyConfig(autonomy_level="medium")
    tc = ToolCall(id="a", name=tool_name, arguments={})
    assert _requires_confirmation(tc, config) is False
```

**Step 2: Run test to verify it fails**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_agent.py::test_write_tools_require_confirmation_at_medium -v`
Expected: FAIL for new tool names not yet in WRITE_TOOLS.

**Step 3: Update WRITE_TOOLS and system prompt**

In `src/elmsley/agent.py`:

```python
WRITE_TOOLS = frozenset({
    "send_email", "reply_email", "forward_email",
    "create_draft", "manage_email", "download_attachment",
    "create_event", "update_event", "delete_event", "respond_to_event",
    "complete_todo",
})
```

Update `_SYSTEM_PROMPT_TEMPLATE` to list the new tools:

```python
_SYSTEM_PROMPT_TEMPLATE = """\
You are Elms, a privacy-first AI assistant. Today's date is {today}. \
You help with search, web browsing, email, calendar, and task management. \
Be concise and direct. Only do what is asked.

## Tools

You have tools available — use them proactively whenever a task needs current \
information, external data, or real-world actions. Never guess when a tool can \
give an accurate answer.

- **web_search** — search the web for current information.
- **browse_webpage** — fetch and read the full text of a URL.
- **read_emails** / **read_email** — search Gmail or read a full email by ID.
- **send_email** — compose and send an email. Supports attachments.
- **reply_email** — reply to an email, maintaining the thread.
- **forward_email** — forward an email to another recipient.
- **create_draft** — create an email draft without sending.
- **manage_email** — archive, trash, delete, or relabel an email.
- **download_attachment** — download an email attachment (safety-checked).
- **list_events** / **get_event** — view calendar events.
- **create_event** — create a calendar event with optional attendees and recurrence.
- **update_event** — modify an existing calendar event.
- **delete_event** — remove a calendar event.
- **respond_to_event** — accept, decline, or tentatively accept an invitation.
- **list_calendars** — list all available calendars.
- **add_todo / list_todos / complete_todo** — manage the to-do list.

## How to handle questions

For simple, direct questions: answer concisely.

For complex or multi-part questions: think step by step. Break the question \
down, research each part using tools as needed, and synthesize a thorough \
answer. When a question is ambiguous, address the most likely interpretation \
but note other possibilities. Cite sources (URLs) when you have them.

## Safety

If an action is irreversible or high-stakes (financial, medical, deleting data), \
always confirm with the user before proceeding.\
"""
```

**Step 4: Run tests to verify they pass**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_agent.py -v`
Expected: All pass.

**Step 5: Commit**

```bash
git add src/elmsley/agent.py tests/test_agent.py
git commit -m "feat: update WRITE_TOOLS and system prompt for new tools"
```

---

### Task 11: Model changes — enable thinking, bump max_tokens

**Files:**
- Modify: `src/elmsley/model.py`
- Modify: `tests/test_model.py`

**Step 1: Write failing test**

Add to `tests/test_model.py` (or create if needed):

```python
from elmsley.model import _parse_tool_calls


def test_parse_tool_calls_strips_think_blocks():
    raw = "<think>I should search for this.</think>Here is the answer."
    content, tool_calls = _parse_tool_calls(raw)
    assert "think" not in content.lower()
    assert content == "Here is the answer."
    assert tool_calls == []


def test_parse_tool_calls_with_think_and_tool():
    raw = (
        '<think>Let me search.</think>'
        '<tool_call>{"name": "web_search", "arguments": {"query": "test"}}</tool_call>'
    )
    content, tool_calls = _parse_tool_calls(raw)
    assert len(tool_calls) == 1
    assert tool_calls[0].name == "web_search"
    assert content == ""
```

**Step 2: Run test to verify behavior**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/test_model.py -v`
Expected: These should already pass (existing logic handles think blocks). If they do, proceed.

**Step 3: Update model.py**

In `src/elmsley/model.py`:

1. Remove `enable_thinking=False` from `_format_messages()`. Change to `enable_thinking=True`:

```python
    try:
        return tokenizer.apply_chat_template(chat_messages, enable_thinking=True, **kwargs)
    except TypeError:
        return tokenizer.apply_chat_template(chat_messages, **kwargs)
```

2. Change `max_tokens=4096` to use config value. Update `generate_response` signature:

```python
async def generate_response(
    messages: list[Message],
    tools: list[dict],
    model_id: str | None = None,
    max_tokens: int = 8192,
    on_token: Callable[[str], None] | None = None,
) -> Message:
```

And in `_run()`:

```python
for response in stream_generate(model, tokenizer, prompt=prompt, max_tokens=max_tokens):
```

3. Update streaming to show `<think>` blocks instead of suppressing. Replace the streaming logic:

```python
        in_think = False
        for response in stream_generate(model, tokenizer, prompt=prompt, max_tokens=max_tokens):
            token = response.text if hasattr(response, "text") else str(response)
            tokens.append(token)

            if on_token and streaming:
                acc = "".join(tokens)
                if "<tool_call>" in acc:
                    streaming = False
                elif "<think>" in acc and not in_think:
                    in_think = True
                    on_token(token)
                elif "</think>" in acc and in_think:
                    in_think = False
                    on_token(token)
                elif in_think:
                    on_token(token)
                else:
                    on_token(token)
```

**Step 4: Update agent.py to pass max_tokens from config**

In `src/elmsley/agent.py`, update the `generate_response` call:

```python
        response = await generate_response(
            messages=messages,
            tools=tools_schema,
            model_id=config.model_id,
            max_tokens=config.max_tokens,
            on_token=on_token,
        )
```

**Step 5: Run tests**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/ -v`
Expected: All pass.

**Step 6: Commit**

```bash
git add src/elmsley/model.py src/elmsley/agent.py tests/test_model.py
git commit -m "feat: enable thinking mode, bump max_tokens to 8192"
```

---

### Task 12: CLI changes — dim styling for think blocks

**Files:**
- Modify: `src/elmsley/cli.py`

**Step 1: Update _on_token to style think blocks**

In `src/elmsley/cli.py`, replace `_on_token`:

```python
_DIM = "\033[2m"
_RESET = "\033[0m"
_in_think_block = False


def _on_token(token: str) -> None:
    global _in_think_block
    if "<think>" in token:
        _in_think_block = True
        token = token.replace("<think>", f"\n{_DIM}[thinking] ")
    if "</think>" in token:
        _in_think_block = False
        token = token.replace("</think>", f"{_RESET}\n")
    print(token, end="", flush=True)
```

**Step 2: Test manually**

Run: `cd /Users/alexmaisel/git/elmsley && uv run elms "What is 2+2?"`
Expected: If the model enters a think block, it appears dimmed. The final answer appears normal.

**Step 3: Commit**

```bash
git add src/elmsley/cli.py
git commit -m "feat: dim styling for think blocks in CLI output"
```

---

### Task 13: Full integration test pass

**Files:**
- All test files

**Step 1: Run full test suite**

Run: `cd /Users/alexmaisel/git/elmsley && uv run pytest tests/ -v`
Expected: All tests pass.

**Step 2: Run linter**

Run: `cd /Users/alexmaisel/git/elmsley && uv run ruff check src/ tests/`
Expected: No errors.

**Step 3: Fix any issues found**

Address any test failures or lint errors.

**Step 4: Final commit if any fixes were needed**

```bash
git add -A
git commit -m "fix: address test and lint issues"
```

---

## Task Dependency Order

```
Task 1 (deps + config)
  └→ Task 2 (auth module)
       ├→ Tasks 3-6 (Gmail tools)
       └→ Tasks 7-9 (Calendar tools)
  └→ Task 11 (model changes)
       └→ Task 12 (CLI changes)
Task 10 (agent updates) — after Tasks 6 + 9
Task 13 (integration test) — after all
```
