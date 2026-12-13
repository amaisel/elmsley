"""search_notes: read-only search over the user's opt-in local notes index.

The tool never builds or changes the index; only `elms index` does, when the
user runs it. With no index, it says how to turn notes search on.
"""

import asyncio

from elmsley.notes import DEFAULT_K, clamp_k, format_hits, index_available, search_index
from elmsley.tools import register
from elmsley.tools.base import ToolDef

NOTES_OFF = (
    "Notes search is off: no notes folder has been indexed. "
    "The user can turn it on by running: elms index --notes-dir <folder>"
)


async def _search_notes(query: str, max_results: int = DEFAULT_K) -> str:
    try:
        hits = await asyncio.to_thread(search_index, str(query or ""), clamp_k(max_results))
    except FileNotFoundError:
        return NOTES_OFF
    return format_hits(hits)


register(ToolDef(
    name="search_notes",
    description=(
        "Search the user's own local notes (Markdown and text files they chose to "
        "index) by keywords. Returns the best-matching passages with file paths. "
        "Use the distinctive words likely to appear in the note."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Keywords to look for in the notes"},
            "max_results": {
                "type": "integer",
                "description": "How many notes to return (default 5, at most 10)",
            },
        },
        "required": ["query"],
    },
    execute=_search_notes,
    # No index, no tool: a user who never opted in pays nothing in prompt length.
    available=index_available,
))
