"""Gmail tools for reading and sending email."""

import asyncio
import base64
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from elmsley.auth import get_gmail_service
from elmsley.tools import register
from elmsley.tools.base import ToolDef


def _get_header(headers: list[dict[str, str]], name: str) -> str:
    """Extract a header value from Gmail's headers list."""
    for h in headers:
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _decode_body(payload: dict[str, Any]) -> str:
    """Recursively extract text/plain (preferred) or text/html body from MIME payload."""
    mime_type = payload.get("mimeType", "")

    # Direct body (non-multipart)
    if not mime_type.startswith("multipart/"):
        data = payload.get("body", {}).get("data", "")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
        return ""

    # Multipart — recurse into parts, prefer text/plain over text/html
    parts = payload.get("parts", [])
    plain_text = ""
    html_text = ""

    for part in parts:
        part_mime = part.get("mimeType", "")
        if part_mime == "text/plain":
            plain_text = _decode_body(part)
        elif part_mime == "text/html":
            html_text = _decode_body(part)
        elif part_mime.startswith("multipart/"):
            # Recurse into nested multipart
            result = _decode_body(part)
            if result:
                plain_text = plain_text or result

    return plain_text or html_text


def _list_attachments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract attachment metadata from MIME parts."""
    attachments: list[dict[str, Any]] = []
    parts = payload.get("parts", [])

    for part in parts:
        filename = part.get("filename", "")
        if filename:
            body = part.get("body", {})
            attachments.append({
                "filename": filename,
                "mimeType": part.get("mimeType", ""),
                "size": body.get("size", 0),
                "attachmentId": body.get("attachmentId", ""),
            })
        # Recurse into nested multipart parts
        if part.get("parts"):
            attachments.extend(_list_attachments(part))

    return attachments


def _build_mime_message(
    to: str,
    subject: str,
    body: str,
    attachment_paths: list[str] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build a MIME message and return the raw base64url-encoded message dict for the API."""
    if attachment_paths:
        msg = MIMEMultipart()
        msg.attach(MIMEText(body, "plain"))
        for file_path in attachment_paths:
            path = Path(file_path)
            part = MIMEBase("application", "octet-stream")
            part.set_payload(path.read_bytes())
            encoders.encode_base64(part)
            part.add_header(
                "Content-Disposition", f'attachment; filename="{path.name}"'
            )
            msg.attach(part)
    else:
        msg = MIMEText(body, "plain")

    msg["To"] = to
    msg["Subject"] = subject

    if extra_headers:
        for key, value in extra_headers.items():
            msg[key] = value

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    return {"raw": raw}


async def _send_email(
    to: str,
    subject: str,
    body: str,
    attachment_paths: list[str] | None = None,
) -> str:
    """Send an email via Gmail."""
    service = get_gmail_service()

    def _do_send() -> str:
        raw_msg = _build_mime_message(to, subject, body, attachment_paths)
        result = service.users().messages().send(
            userId="me", body=raw_msg,
        ).execute()
        return f"Email sent successfully. Message ID: {result['id']}"

    return await asyncio.to_thread(_do_send)


async def _reply_email(
    message_id: str,
    body: str,
    attachment_paths: list[str] | None = None,
) -> str:
    """Reply to an email, maintaining the thread."""
    service = get_gmail_service()

    def _do_reply() -> str:
        original = service.users().messages().get(
            userId="me", id=message_id, format="metadata",
            metadataHeaders=["From", "Subject", "Message-ID"],
        ).execute()

        headers = original.get("payload", {}).get("headers", [])
        reply_to = _get_header(headers, "From")
        subject = _get_header(headers, "Subject")
        orig_msg_id = _get_header(headers, "Message-ID")
        thread_id = original.get("threadId", "")

        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"

        extra_headers: dict[str, str] = {}
        if orig_msg_id:
            extra_headers["In-Reply-To"] = orig_msg_id
            extra_headers["References"] = orig_msg_id

        raw_msg = _build_mime_message(
            reply_to, subject, body, attachment_paths, extra_headers,
        )
        if thread_id:
            raw_msg["threadId"] = thread_id

        result = service.users().messages().send(
            userId="me", body=raw_msg,
        ).execute()
        return f"Reply sent successfully. Message ID: {result['id']}"

    return await asyncio.to_thread(_do_reply)


async def _forward_email(
    message_id: str,
    to: str,
    additional_note: str = "",
) -> str:
    """Forward an email to another recipient."""
    service = get_gmail_service()

    def _do_forward() -> str:
        original = service.users().messages().get(
            userId="me", id=message_id, format="full",
        ).execute()

        payload = original.get("payload", {})
        headers = payload.get("headers", [])
        orig_from = _get_header(headers, "From")
        orig_date = _get_header(headers, "Date")
        orig_subject = _get_header(headers, "Subject")
        orig_body = _decode_body(payload)

        fwd_header = (
            "---------- Forwarded message ----------\n"
            f"From: {orig_from}\n"
            f"Date: {orig_date}\n"
            f"Subject: {orig_subject}\n\n"
        )

        full_body = ""
        if additional_note:
            full_body += additional_note + "\n\n"
        full_body += fwd_header + orig_body

        subject = orig_subject
        if not subject.lower().startswith("fwd:"):
            subject = f"Fwd: {subject}"

        raw_msg = _build_mime_message(to, subject, full_body)
        result = service.users().messages().send(
            userId="me", body=raw_msg,
        ).execute()
        return f"Email forwarded successfully. Message ID: {result['id']}"

    return await asyncio.to_thread(_do_forward)


async def _create_draft(to: str, subject: str, body: str) -> str:
    """Create a draft email in Gmail."""
    service = get_gmail_service()

    def _do_create() -> str:
        raw_msg = _build_mime_message(to, subject, body)
        result = service.users().drafts().create(
            userId="me", body={"message": raw_msg},
        ).execute()
        return f"Draft created successfully. Draft ID: {result['id']}"

    return await asyncio.to_thread(_do_create)


async def _read_emails(query: str = "is:unread", max_results: int = 10) -> str:
    """Search and list email summaries from Gmail."""
    service = get_gmail_service()

    def _fetch() -> str:
        resp = service.users().messages().list(
            userId="me", q=query, maxResults=max_results,
        ).execute()

        messages = resp.get("messages", [])
        if not messages:
            return "No emails found."

        lines: list[str] = []
        for msg_stub in messages:
            msg = service.users().messages().get(
                userId="me",
                id=msg_stub["id"],
                format="metadata",
                metadataHeaders=["From", "Subject", "Date"],
            ).execute()

            headers = msg.get("payload", {}).get("headers", [])
            from_val = _get_header(headers, "From")
            subject_val = _get_header(headers, "Subject")
            date_val = _get_header(headers, "Date")
            snippet = msg.get("snippet", "")

            lines.append(
                f"ID: {msg['id']}\n"
                f"From: {from_val}\n"
                f"Subject: {subject_val}\n"
                f"Date: {date_val}\n"
                f"Snippet: {snippet}\n"
            )

        return "\n".join(lines)

    return await asyncio.to_thread(_fetch)


async def _read_email(message_id: str) -> str:
    """Read a single email in full."""
    service = get_gmail_service()

    def _fetch() -> str:
        msg = service.users().messages().get(
            userId="me", id=message_id, format="full",
        ).execute()

        payload = msg.get("payload", {})
        headers = payload.get("headers", [])

        from_val = _get_header(headers, "From")
        to_val = _get_header(headers, "To")
        subject_val = _get_header(headers, "Subject")
        date_val = _get_header(headers, "Date")
        body = _decode_body(payload)
        attachments = _list_attachments(payload)

        result = (
            f"From: {from_val}\n"
            f"To: {to_val}\n"
            f"Subject: {subject_val}\n"
            f"Date: {date_val}\n"
            f"\n{body}"
        )

        if attachments:
            result += "\n\nAttachments:\n"
            for att in attachments:
                result += f"  - {att['filename']} ({att['mimeType']}, {att['size']} bytes)\n"

        return result

    return await asyncio.to_thread(_fetch)


register(ToolDef(
    name="send_email",
    description="Send an email via Gmail.",
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "Recipient email address"},
            "subject": {"type": "string", "description": "Email subject line"},
            "body": {"type": "string", "description": "Email body text"},
            "attachment_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of file paths to attach",
            },
        },
        "required": ["to", "subject", "body"],
    },
    execute=_send_email,
))

register(ToolDef(
    name="reply_email",
    description="Reply to an email, maintaining the conversation thread.",
    parameters={
        "type": "object",
        "properties": {
            "message_id": {
                "type": "string",
                "description": "The Gmail message ID to reply to",
            },
            "body": {"type": "string", "description": "Reply body text"},
            "attachment_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of file paths to attach",
            },
        },
        "required": ["message_id", "body"],
    },
    execute=_reply_email,
))

register(ToolDef(
    name="forward_email",
    description="Forward an email to another recipient.",
    parameters={
        "type": "object",
        "properties": {
            "message_id": {
                "type": "string",
                "description": "The Gmail message ID to forward",
            },
            "to": {"type": "string", "description": "Recipient email address"},
            "additional_note": {
                "type": "string",
                "description": "Optional note to prepend above the forwarded message",
            },
        },
        "required": ["message_id", "to"],
    },
    execute=_forward_email,
))

register(ToolDef(
    name="create_draft",
    description="Create a draft email in Gmail.",
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "Recipient email address"},
            "subject": {"type": "string", "description": "Email subject line"},
            "body": {"type": "string", "description": "Email body text"},
        },
        "required": ["to", "subject", "body"],
    },
    execute=_create_draft,
))

register(ToolDef(
    name="read_emails",
    description="Search and read emails from Gmail.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Gmail search query (e.g., 'is:unread', 'from:alice')",
                "default": "is:unread",
            },
            "max_results": {
                "type": "integer",
                "description": "Maximum number of emails to return",
                "default": 10,
            },
        },
    },
    execute=_read_emails,
))

register(ToolDef(
    name="read_email",
    description="Read a single email by message ID, returning full headers, body, and attachment info.",
    parameters={
        "type": "object",
        "properties": {
            "message_id": {
                "type": "string",
                "description": "The Gmail message ID to read",
            },
        },
        "required": ["message_id"],
    },
    execute=_read_email,
))
