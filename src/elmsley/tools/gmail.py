from elmsley.tools import register
from elmsley.tools.base import ToolDef


async def _send_email(to: str, subject: str, body: str) -> str:
    return f"[STUB] Email sent to {to}: {subject}"


async def _read_emails(query: str = "is:unread", max_results: int = 10) -> str:
    return f"[STUB] Found 0 emails matching: {query} (max {max_results})"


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
