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

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None  # type: ignore[assignment]

from elmsley.tools import register
from elmsley.tools.base import ToolDef

_MAX_CHARS = 50_000
_TRUNCATION_NOTE = (
    "Document truncated at 50,000 characters. Enable cloud_fallback for full processing "
    "(large-file path only; does not switch MLX to the cloud)."
)


def _check_files_extra() -> None:
    """Raise ImportError with install hint if files dependencies are missing."""
    if docx is None:
        raise ImportError("Install the files extra: uv sync --extra files")
    if fitz is None and pdfplumber is None:
        raise ImportError("Install the files extra: uv sync --extra files")


def _truncate(text: str, cloud_fallback: bool = False) -> str:
    if len(text) <= _MAX_CHARS:
        return text
    if cloud_fallback:
        raise NotImplementedError(
            "Document exceeds local processing limit. "
            "cloud_fallback is not implemented for full document reads."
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


def _extract_pdf_sync(path: str) -> str:
    if fitz is not None:
        doc = fitz.open(path)
        try:
            return "\n".join(page.get_text() for page in doc)
        finally:
            doc.close()
    if pdfplumber is not None:
        with pdfplumber.open(path) as pdf:
            return "\n".join((page.extract_text() or "") for page in pdf.pages)
    raise ImportError("Install the files extra: uv sync --extra files")


async def _read_pdf(path: str, cloud_fallback: bool = False) -> str:
    try:
        text = await asyncio.to_thread(_extract_pdf_sync, path)
    except Exception as exc:
        return f"Could not read PDF: {exc}"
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
