"""Gmail tools for reading and sending email."""

import asyncio
import base64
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


async def _send_email(to: str, subject: str, body: str) -> str:
    return f"[STUB] Email sent to {to}: {subject}"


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
        },
        "required": ["to", "subject", "body"],
    },
    execute=_send_email,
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
