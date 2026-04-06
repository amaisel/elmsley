import asyncio
from pathlib import Path

try:
    import docx
except ImportError:
    docx = None  # type: ignore[assignment]

try:
    import pdfplumber
except ImportError:
    pdfplumber = None  # type: ignore[assignment]

from elmsley.tools import register
from elmsley.tools.base import ToolDef

_MAX_CHARS = 50_000
_TRUNCATION_NOTE = (
    "Document truncated at 50,000 characters. Enable cloud fallback for full processing."
)


def _check_files_extra() -> None:
    """Raise ImportError with install hint if files dependencies are missing."""
    try:
        import pdfplumber  # noqa: F401
        import docx  # noqa: F401
    except ImportError:
        raise ImportError("Install the files extra: uv sync --extra files")


def _truncate(text: str, cloud_fallback: bool = False) -> str:
    if len(text) <= _MAX_CHARS:
        return text
    if cloud_fallback:
        raise NotImplementedError(
            "Document exceeds local processing limit. "
            "Enable cloud fallback to read in full."
        )
    return text[:_MAX_CHARS] + f"\n\n{_TRUNCATION_NOTE}"


async def _read_docx(path: str, cloud_fallback: bool = False) -> str:
    def _extract() -> str:
        doc = docx.Document(path)
        parts: list[str] = []
        for para in doc.paragraphs:
            if para.text.strip():
                parts.append(para.text)
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts)

    text = await asyncio.to_thread(_extract)
    return _truncate(text, cloud_fallback)


async def _execute(path: str) -> str:
    _check_files_extra()

    from elmsley.config import load_config

    config = load_config()

    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        return f"File not found: {path}"

    ext = resolved.suffix.lower()
    if ext == ".docx":
        return await _read_docx(str(resolved), config.cloud_fallback)
    elif ext == ".pdf":
        return await _read_pdf(str(resolved), config.cloud_fallback)
    else:
        return f"Unsupported file type: {ext}. Supported: .pdf, .docx"


async def _read_pdf(path: str, cloud_fallback: bool = False) -> str:
    # Placeholder — implemented in Task 5
    raise NotImplementedError


register(ToolDef(
    name="read_file",
    description="Extract text from a local file (PDF or DOCX).",
    parameters={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute or ~/-prefixed path to the file",
            },
        },
        "required": ["path"],
    },
    execute=_execute,
))
