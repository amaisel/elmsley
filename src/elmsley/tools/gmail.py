"""Gmail tools for reading and sending email."""

import asyncio
import base64
import json
import re
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from elmsley.auth import get_gmail_service
from elmsley.config import load_config
from elmsley.tools import register
from elmsley.tools.base import ToolDef

ALLOWED_MIME_PREFIXES = (
    "application/pdf",
    "image/",
    "text/",
    "application/vnd.openxmlformats",
    "application/vnd.ms-",
    "application/zip",
)

# Downloads must have one of these extensions. An allowlist, because a
# blocklist kept missing things: on macOS a .command runs on double-click and a
# .plist in ~/Library/LaunchAgents runs at login. No .html or .svg either:
# opened locally, both can run script.
ALLOWED_EXTENSIONS = frozenset({
    ".pdf", ".txt", ".csv", ".md", ".rtf", ".ics", ".vcf",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".tif", ".tiff", ".bmp",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip",
})


_SYSTEM_LABELS = frozenset({
    "INBOX", "SPAM", "TRASH", "UNREAD", "STARRED", "IMPORTANT", "SENT", "DRAFT",
})


def normalize_label_ids(value: Any, _depth: int = 0) -> list[str]:
    """A flat list of label IDs from whatever shape the model wrote.

    The approval check and the Gmail call both use this, so what was checked is
    what is sent. Raises ValueError for anything it can't read for certain.
    """
    if value is None:
        return []
    if _depth > 5:
        raise ValueError("label_ids is nested too deeply")
    if isinstance(value, (list, tuple)):
        return [label for item in value
                for label in normalize_label_ids("" if item is None else item, _depth + 1)]
    if not isinstance(value, str):
        raise ValueError("label_ids must be a list of label IDs")
    text = value.strip()
    if text[:1] in ("[", '"'):
        try:
            decoded = json.loads(text)
        except (ValueError, RecursionError):
            raise ValueError("label_ids is not valid JSON") from None
        return normalize_label_ids(decoded, _depth + 1)
    if "," in text:
        return [label for part in text.split(",")
                for label in normalize_label_ids(part, _depth + 1)]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError(f"not a label ID: {text!r}")
    return [text.upper() if text.upper() in _SYSTEM_LABELS else text]


def _get_header(headers: list[dict[str, str]], name: str) -> str:
    """Extract a header value from Gmail's headers list, on one line.

    A decoded header (an RFC 2047 encoded word) can hold a newline, which would
    let a subject forge header lines in the text the model reads, or add
    headers to a reply. Runs of whitespace become one space.
    """
    for h in headers:
        if h["name"].lower() == name.lower():
            return " ".join(str(h["value"]).split())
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


class AttachmentNotAllowedError(ValueError):
    """An attachment path points outside the configured attachment folder."""


def _resolve_attachment(file_path: str) -> Path:
    """Resolve an attachment path, refusing anything outside ``attachment_dir``."""
    root = Path(load_config().attachment_dir).expanduser().resolve()
    path = Path(file_path).expanduser().resolve()
    if not path.is_relative_to(root):
        raise AttachmentNotAllowedError(
            f"Refusing to attach {file_path}: only files inside {root} can be attached "
            "(set attachment_dir in config.toml to change this)."
        )
    if not path.is_file():
        raise AttachmentNotAllowedError(f"Attachment not found: {file_path}")
    return path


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
            path = _resolve_attachment(file_path)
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
            snippet = " ".join(msg.get("snippet", "").split())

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
                result += (
                    f"  - {att['filename']} ({att['mimeType']}, "
                    f"{att['size']} bytes, id={att['attachmentId']})\n"
                )

        return result

    return await asyncio.to_thread(_fetch)


async def _manage_email(
    message_id: str,
    action: str,
    label_ids: list[str] | None = None,
) -> str:
    """Manage an email: archive, trash, add/remove labels.

    No permanent delete: that needs Gmail's full-access scope, which Elms
    does not request (gmail.modify excludes it), and Trash is recoverable.
    """
    if action in ("add_labels", "remove_labels"):
        label_ids = normalize_label_ids(label_ids)
    service = get_gmail_service()

    def _do_manage() -> str:
        if action == "archive":
            service.users().messages().modify(
                userId="me", id=message_id, body={"removeLabelIds": ["INBOX"]},
            ).execute()
            return f"Email {message_id} archived."
        elif action == "trash":
            service.users().messages().trash(
                userId="me", id=message_id,
            ).execute()
            return f"Email {message_id} trashed."
        elif action == "add_labels":
            service.users().messages().modify(
                userId="me", id=message_id, body={"addLabelIds": label_ids},
            ).execute()
            return f"Email {message_id} labels added: {label_ids}"
        elif action == "remove_labels":
            service.users().messages().modify(
                userId="me", id=message_id, body={"removeLabelIds": label_ids},
            ).execute()
            return f"Email {message_id} labels removed: {label_ids}"
        else:
            return (
                f"Unknown action: {action}. "
                "Supported: archive, trash, add_labels, remove_labels"
            )

    return await asyncio.to_thread(_do_manage)


async def _download_attachment(
    message_id: str,
    attachment_id: str,
    save_directory: str = "",
) -> str:
    """Download an email attachment with safety checks."""
    service = get_gmail_service()

    def _do_download() -> str:
        # Fetch the message to find attachment metadata
        msg = service.users().messages().get(
            userId="me", id=message_id, format="full",
        ).execute()

        payload = msg.get("payload", {})
        attachments = _list_attachments(payload)

        # Find the attachment matching the given ID
        target = None
        for att in attachments:
            if att["attachmentId"] == attachment_id:
                target = att
                break

        if target is None:
            return f"Attachment {attachment_id} not found in message {message_id}."

        filename = target["filename"]
        mime_type = target["mimeType"]
        size = target["size"]

        # Keep only the final path component of the sender-chosen filename, so a
        # name like "../../.zshrc" cannot escape save_directory. Every check below
        # runs on this name, the one actually written to disk.
        safe_name = Path(filename.replace("\\", "/")).name
        if not safe_name or safe_name in (".", ".."):
            return f"Blocked: attachment filename {filename!r} is not a valid file name."

        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            return f"Blocked: file extension '{ext or '(none)'}' is not on the allowed list."

        # Check MIME type against allowed prefixes
        if not any(mime_type.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES):
            return f"Blocked: MIME type '{mime_type}' is not in the allowed list."

        # The folder is chosen by the model, so it must sit inside the
        # configured attachment_dir: otherwise a planted instruction could
        # write into ~/Library/LaunchAgents or over a dotfile.
        config = load_config()
        root = Path(config.attachment_dir).expanduser().resolve()
        folder = Path(save_directory or config.attachment_dir).expanduser().resolve()
        if not folder.is_relative_to(root):
            return f"Blocked: attachments can only be saved inside {root}, not {folder}."

        max_size = config.attachment_max_size_mb * 1024 * 1024
        if size > max_size:
            return (
                f"Too large: attachment is {size} bytes, "
                f"exceeds limit of {max_size} bytes ({config.attachment_max_size_mb} MB)."
            )

        # Fetch the attachment data
        att_data = service.users().messages().attachments().get(
            userId="me", messageId=message_id, id=attachment_id,
        ).execute()

        data = base64.urlsafe_b64decode(att_data["data"])

        # Write to disk, never over an existing file: "report.pdf" becomes
        # "report (1).pdf". Exclusive create, so a file that appears between
        # the check and the write is not clobbered either.
        folder.mkdir(parents=True, exist_ok=True)
        stem, n = Path(safe_name).stem, 0
        while True:
            save_path = folder / (safe_name if n == 0 else f"{stem} ({n}){ext}")
            try:
                with open(save_path, "xb") as f:
                    f.write(data)
                break
            except FileExistsError:
                n += 1

        return f"Downloaded {save_path.name} to {save_path}"

    return await asyncio.to_thread(_do_download)


register(ToolDef(
    name="manage_email",
    description="Manage an email: archive, trash, or modify labels.",
    parameters={
        "type": "object",
        "properties": {
            "message_id": {
                "type": "string",
                "description": "The Gmail message ID to manage",
            },
            "action": {
                "type": "string",
                "description": (
                    "Action to perform. Supported: archive, trash, "
                    "add_labels, remove_labels"
                ),
            },
            "label_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Label IDs for add_labels/remove_labels actions",
            },
        },
        "required": ["message_id", "action"],
    },
    execute=_manage_email,
))

register(ToolDef(
    name="download_attachment",
    description="Download an email attachment to a local directory.",
    parameters={
        "type": "object",
        "properties": {
            "message_id": {
                "type": "string",
                "description": "The Gmail message ID containing the attachment",
            },
            "attachment_id": {
                "type": "string",
                "description": "The attachment ID to download",
            },
            "save_directory": {
                "type": "string",
                "description": (
                    "Folder to save the attachment to; must be inside the "
                    "configured attachment folder (default ~/Downloads)"
                ),
            },
        },
        "required": ["message_id", "attachment_id"],
    },
    execute=_download_attachment,
))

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
                "description": (
                    "Optional list of file paths to attach. Only files inside the "
                    "configured attachment folder (default ~/Downloads) are allowed."
                ),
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
                "description": (
                    "Optional list of file paths to attach. Only files inside the "
                    "configured attachment folder (default ~/Downloads) are allowed."
                ),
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
    description="Search and read emails from Gmail. Use plain sender names or addresses "
                "without wildcards. If no messages match, try a broader query.",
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
    description="Read a single email by message ID, returning full headers, body, and attachments.",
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
