# Gmail & Calendar Integration Design

**Date:** 2026-04-03  
**Status:** Approved

## Overview

Replace the stub Gmail and Calendar tools with real Google API integrations. Add OAuth 2.0 auth with macOS Keychain token storage, full email operations (send, read, reply, forward, drafts, labels, attachments), full calendar operations (CRUD, attendees, recurrence, multi-calendar), and enable phi-4 thinking mode for longer reasoning chains.

## Auth Module (`src/elmsley/auth.py`)

- OAuth 2.0 via `google-auth-oauthlib`, browser-based consent flow
- Scopes: `gmail.modify`, `gmail.compose`, `calendar`, `calendar.events`
- Tokens stored in macOS Keychain via `keyring` (service: `elmsley`, username: `google-oauth-token`), serialized as JSON
- Automatic token refresh on expiry
- User supplies their own OAuth client credentials at `~/.config/elmsley/credentials.json`
- Shared helpers: `get_gmail_service()` and `get_calendar_service()` return authenticated `googleapiclient` resource objects

## Gmail Tools (`src/elmsley/tools/gmail.py`)

| Tool | Description |
|------|-------------|
| `read_emails` | Search Gmail with query string, return summaries (sender, subject, date, snippet). Paginated via `max_results`. |
| `read_email` | Fetch single email by ID — full body + attachment metadata. |
| `send_email` | Compose and send. Plain text, optional file attachments. |
| `reply_email` | Reply to message by ID, maintains thread. Optional attachments. |
| `forward_email` | Forward message by ID to new recipient. |
| `create_draft` | Create draft without sending. |
| `manage_email` | Archive, trash, delete, or modify labels on a message by ID. |
| `download_attachment` | Download attachment by message ID + attachment ID with safety checks. |

### Attachment Safety

- **MIME allowlist:** `application/pdf`, `image/*`, `text/*`, `application/vnd.openxmlformats*`, `application/vnd.ms-*`, `application/zip`
- **Blocked:** executables, scripts (`.exe`, `.sh`, `.bat`, `.js`, `.py`, etc.)
- **Size cap:** configurable, default 25MB
- **Confirmation:** download is a write action, gated by autonomy level

## Calendar Tools (`src/elmsley/tools/calendar.py`)

| Tool | Description |
|------|-------------|
| `list_events` | List events in date range, filterable by calendar ID (default: primary). Returns title, time, location, attendees, description. |
| `get_event` | Fetch single event by ID — full details. |
| `create_event` | Create event with title, start/end, description, location, attendees, recurrence (RRULE). |
| `update_event` | Update existing event by ID. Any field changeable. |
| `delete_event` | Delete event by ID. Write action — gated by autonomy. |
| `respond_to_event` | Accept, decline, or tentatively accept an invitation. |
| `list_calendars` | List all calendars the user has access to. |

All write operations gated by autonomy confirmation system.

## Model Changes (`src/elmsley/model.py`)

- **`max_tokens`**: bumped from 4096 to 8192, configurable via `ElmsleyConfig.max_tokens`
- **Thinking mode**: enable phi-4's native `<think>` blocks (remove `enable_thinking=False`)
- **Think display**: stream `<think>` blocks to CLI with dim styling (for visibility), strip from `Message.content` before feeding back into conversation

## CLI Changes (`src/elmsley/cli.py`)

- Render `<think>` blocks with dim/grey ANSI styling to distinguish reasoning from response

## Dependencies

New in `pyproject.toml`:
- `google-api-python-client`
- `google-auth-oauthlib`
- `google-auth-httplib2`
- `keyring`

## Config Additions (`ElmsleyConfig`)

- `max_tokens: int = 8192`
- `attachment_max_size_mb: int = 25`
- `credentials_path: str = "~/.config/elmsley/credentials.json"`

## Write Tools (autonomy gating)

Added to `WRITE_TOOLS` in `agent.py`:
- `send_email`, `reply_email`, `forward_email`, `manage_email`, `download_attachment`
- `create_event`, `update_event`, `delete_event`, `respond_to_event`
