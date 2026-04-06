# File Reading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `read_file` tool that extracts text from local PDF and DOCX files, using pdfplumber for text-based PDFs and mlx-vlm OCR for scanned pages.

**Architecture:** New tool module `src/elmsley/tools/files.py` registers a `read_file` tool. PDF processing uses a two-stage pipeline (pdfplumber text extraction, then mlx-vlm vision OCR fallback for scanned pages). DOCX uses python-docx. A separate `src/elmsley/mlx_vision.py` module handles lazy-loaded vision model inference. All heavy dependencies live in a new `files` optional group.

**Tech Stack:** pdfplumber, pymupdf, python-docx, mlx-vlm, Pillow

---

## File Structure

| File | Role |
|------|------|
| Create: `src/elmsley/mlx_vision.py` | Lazy-loaded vision model for OCR — `ocr_image()` function |
| Create: `src/elmsley/tools/files.py` | `read_file` tool — dispatches to PDF or DOCX processing |
| Create: `tests/test_files.py` | All tests for file reading (mocked dependencies) |
| Modify: `src/elmsley/config.py` | Add `vision_model_id` field to `ElmsleyConfig` |
| Modify: `src/elmsley/tools/__init__.py` | Import `files` module to trigger registration |
| Modify: `src/elmsley/agent.py` | Add `read_file` to system prompt tool list |
| Modify: `pyproject.toml` | Add `files` optional dependency group |

---

### Task 1: Add `vision_model_id` config field

**Files:**
- Modify: `src/elmsley/config.py:12-22`
- Modify: `tests/test_config.py`

- [ ] **Step 1: Write failing test for vision_model_id default**

In `tests/test_config.py`, add:

```python
class TestVisionModelConfig:
    def test_default_vision_model_id(self) -> None:
        from elmsley.config import ElmsleyConfig

        config = ElmsleyConfig()
        assert config.vision_model_id == "mlx-community/moondream2"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_config.py::TestVisionModelConfig::test_default_vision_model_id -v`
Expected: FAIL with `AttributeError`

- [ ] **Step 3: Add vision_model_id to ElmsleyConfig**

In `src/elmsley/config.py`, add the field to `ElmsleyConfig`:

```python
@dataclass
class ElmsleyConfig:
    model_id: str = DEFAULT_MODEL
    autonomy_level: str = "medium"  # "low", "medium", "high"
    cloud_fallback: bool = False
    cloud_api_key: str | None = None
    cloud_model: str = "gpt-4o-mini"
    max_iterations: int = 10
    max_tokens: int = 8192
    attachment_max_size_mb: int = 25
    credentials_path: str = "~/.config/elmsley/credentials.json"
    vision_model_id: str = "mlx-community/moondream2"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_config.py::TestVisionModelConfig::test_default_vision_model_id -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/elmsley/config.py tests/test_config.py
git commit -m "feat: add vision_model_id to ElmsleyConfig"
```

---

### Task 2: Add `files` optional dependency group

**Files:**
- Modify: `pyproject.toml:18-29`

- [ ] **Step 1: Add the files group to pyproject.toml**

In `pyproject.toml`, add the `files` group under `[project.optional-dependencies]`:

```toml
[project.optional-dependencies]
cloud = ["openai>=1.0"]
web = [
    "fastapi>=0.111",
    "uvicorn[standard]>=0.29",
    "sse-starlette>=2.1",
]
files = [
    "pdfplumber>=0.11",
    "pymupdf>=1.24",
    "python-docx>=1.1",
    "mlx-vlm>=0.1",
    "Pillow>=10.0",
]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.24",
    "ruff>=0.8",
]
```

- [ ] **Step 2: Verify pyproject.toml is valid**

Run: `uv run python -c "import tomllib; tomllib.load(open('pyproject.toml', 'rb')); print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add pyproject.toml
git commit -m "feat: add files optional dependency group"
```

---

### Task 3: Create mlx_vision module with OCR function

**Files:**
- Create: `src/elmsley/mlx_vision.py`
- Create: `tests/test_files.py`

- [ ] **Step 1: Write failing test for ocr_image**

Create `tests/test_files.py`:

```python
"""Tests for file reading tools."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestOcrImage:
    @pytest.mark.asyncio
    async def test_ocr_returns_extracted_text(self) -> None:
        from PIL import Image

        img = Image.new("RGB", (100, 100), color="white")

        mock_model = MagicMock()
        mock_processor = MagicMock()

        with patch("elmsley.mlx_vision._load_vision_model", return_value=(mock_model, mock_processor)):
            with patch("elmsley.mlx_vision._run_inference", return_value="Hello world"):
                from elmsley.mlx_vision import ocr_image

                result = await ocr_image(img)

        assert result == "Hello world"

    @pytest.mark.asyncio
    async def test_ocr_returns_none_on_load_failure(self) -> None:
        from PIL import Image

        img = Image.new("RGB", (100, 100), color="white")

        with patch("elmsley.mlx_vision._load_vision_model", side_effect=Exception("model not found")):
            from elmsley.mlx_vision import ocr_image

            result = await ocr_image(img)

        assert result is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_files.py::TestOcrImage -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement mlx_vision.py**

Create `src/elmsley/mlx_vision.py`:

```python
import asyncio
from typing import Any

from PIL import Image

from elmsley.config import load_config

_vision_cache: tuple[Any, Any] | None = None


def _load_vision_model(model_id: str) -> tuple[Any, Any]:
    global _vision_cache
    if _vision_cache is not None:
        return _vision_cache

    from mlx_vlm import load

    model, processor = load(model_id)
    _vision_cache = (model, processor)
    return model, processor


def _run_inference(model: Any, processor: Any, image: Image.Image, prompt: str) -> str:
    from mlx_vlm import generate

    return generate(model, processor, image, prompt, max_tokens=4096)


async def ocr_image(image: Image.Image) -> str | None:
    """Extract text from an image using the MLX vision model.

    Returns None if the vision model cannot be loaded.
    """
    config = load_config()
    try:
        model, processor = _load_vision_model(config.vision_model_id)
    except Exception:
        return None

    prompt = "Extract all text from this document page. Return only the text, no commentary."
    return await asyncio.to_thread(_run_inference, model, processor, image, prompt)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_files.py::TestOcrImage -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/elmsley/mlx_vision.py tests/test_files.py
git commit -m "feat: add mlx_vision module for OCR"
```

---

### Task 4: Create read_file tool — DOCX support

**Files:**
- Create: `src/elmsley/tools/files.py`
- Modify: `tests/test_files.py`

- [ ] **Step 1: Write failing test for DOCX reading**

Add to `tests/test_files.py`:

```python
class TestReadDocx:
    @pytest.mark.asyncio
    async def test_read_docx_extracts_paragraphs(self) -> None:
        mock_para_1 = MagicMock()
        mock_para_1.text = "First paragraph"
        mock_para_2 = MagicMock()
        mock_para_2.text = "Second paragraph"

        mock_doc = MagicMock()
        mock_doc.paragraphs = [mock_para_1, mock_para_2]
        mock_doc.tables = []

        with patch("elmsley.tools.files.docx.Document", return_value=mock_doc):
            from elmsley.tools.files import _read_docx

            result = await _read_docx("/fake/doc.docx")

        assert "First paragraph" in result
        assert "Second paragraph" in result

    @pytest.mark.asyncio
    async def test_read_docx_includes_table_cells(self) -> None:
        mock_doc = MagicMock()
        mock_doc.paragraphs = []

        mock_cell_1 = MagicMock()
        mock_cell_1.text = "Cell A"
        mock_cell_2 = MagicMock()
        mock_cell_2.text = "Cell B"
        mock_row = MagicMock()
        mock_row.cells = [mock_cell_1, mock_cell_2]
        mock_table = MagicMock()
        mock_table.rows = [mock_row]
        mock_doc.tables = [mock_table]

        with patch("elmsley.tools.files.docx.Document", return_value=mock_doc):
            from elmsley.tools.files import _read_docx

            result = await _read_docx("/fake/doc.docx")

        assert "Cell A" in result
        assert "Cell B" in result
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_files.py::TestReadDocx -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement read_file tool with DOCX support**

Create `src/elmsley/tools/files.py`:

```python
import asyncio
from pathlib import Path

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
    import docx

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_files.py::TestReadDocx -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/elmsley/tools/files.py tests/test_files.py
git commit -m "feat: add read_file tool with DOCX support"
```

---

### Task 5: Add PDF text extraction (pdfplumber)

**Files:**
- Modify: `src/elmsley/tools/files.py`
- Modify: `tests/test_files.py`

- [ ] **Step 1: Write failing tests for PDF text extraction**

Add to `tests/test_files.py`:

```python
class TestReadPdfText:
    @pytest.mark.asyncio
    async def test_read_pdf_text_pages(self) -> None:
        mock_page_1 = MagicMock()
        mock_page_1.extract_text.return_value = "Page one has enough text to pass the threshold easily here."
        mock_page_2 = MagicMock()
        mock_page_2.extract_text.return_value = "Page two also has enough text to pass the threshold easily here."

        mock_pdf = MagicMock()
        mock_pdf.pages = [mock_page_1, mock_page_2]
        mock_pdf.__enter__ = lambda s: s
        mock_pdf.__exit__ = MagicMock(return_value=False)

        with patch("elmsley.tools.files.pdfplumber.open", return_value=mock_pdf):
            with patch("elmsley.tools.files._ocr_pdf_page", new_callable=AsyncMock) as mock_ocr:
                from elmsley.tools.files import _read_pdf

                result = await _read_pdf("/fake/doc.pdf")

        assert "--- Page 1 ---" in result
        assert "Page one" in result
        assert "--- Page 2 ---" in result
        assert "Page two" in result
        mock_ocr.assert_not_called()

    @pytest.mark.asyncio
    async def test_read_pdf_password_protected(self) -> None:
        with patch("elmsley.tools.files.pdfplumber.open", side_effect=Exception("password")):
            from elmsley.tools.files import _read_pdf

            result = await _read_pdf("/fake/locked.pdf")

        assert "password-protected" in result.lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_files.py::TestReadPdfText -v`
Expected: FAIL

- [ ] **Step 3: Implement _read_pdf with pdfplumber**

Replace the `_read_pdf` placeholder in `src/elmsley/tools/files.py`:

```python
_OCR_TEXT_THRESHOLD = 50  # characters — below this, page is considered scanned


async def _ocr_pdf_page(page_num: int, pdf_path: str) -> str | None:
    """Render a PDF page to image and run OCR. Returns None on failure."""
    import fitz  # pymupdf

    from elmsley.mlx_vision import ocr_image

    doc = fitz.open(pdf_path)
    page = doc.load_page(page_num)
    pix = page.get_pixmap(dpi=200)
    from PIL import Image

    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    doc.close()
    return await ocr_image(img)


async def _read_pdf(path: str, cloud_fallback: bool = False) -> str:
    import pdfplumber

    try:
        pdf = pdfplumber.open(path)
    except Exception as e:
        if "password" in str(e).lower():
            return "PDF is password-protected and cannot be read."
        raise

    parts: list[str] = []
    with pdf:
        for i, page in enumerate(pdf.pages):
            page_header = f"--- Page {i + 1} ---"
            text = page.extract_text() or ""

            if len(text.strip()) >= _OCR_TEXT_THRESHOLD:
                parts.append(f"{page_header}\n{text.strip()}")
            else:
                ocr_text = await _ocr_pdf_page(i, path)
                if ocr_text:
                    parts.append(f"{page_header}\n{ocr_text}")
                else:
                    parts.append(f"{page_header}\n(page {i + 1}: image-only, OCR unavailable)")

    return _truncate("\n\n".join(parts), cloud_fallback)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_files.py::TestReadPdfText -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/elmsley/tools/files.py tests/test_files.py
git commit -m "feat: add PDF text extraction with pdfplumber"
```

---

### Task 6: Add PDF OCR fallback path

**Files:**
- Modify: `tests/test_files.py`

- [ ] **Step 1: Write failing tests for OCR fallback**

Add to `tests/test_files.py`:

```python
class TestReadPdfOcr:
    @pytest.mark.asyncio
    async def test_scanned_page_triggers_ocr(self) -> None:
        mock_page = MagicMock()
        mock_page.extract_text.return_value = ""  # no text — scanned

        mock_pdf = MagicMock()
        mock_pdf.pages = [mock_page]
        mock_pdf.__enter__ = lambda s: s
        mock_pdf.__exit__ = MagicMock(return_value=False)

        with patch("elmsley.tools.files.pdfplumber.open", return_value=mock_pdf):
            with patch("elmsley.tools.files._ocr_pdf_page", new_callable=AsyncMock, return_value="OCR text here"):
                from elmsley.tools.files import _read_pdf

                result = await _read_pdf("/fake/scanned.pdf")

        assert "OCR text here" in result

    @pytest.mark.asyncio
    async def test_ocr_unavailable_shows_note(self) -> None:
        mock_page = MagicMock()
        mock_page.extract_text.return_value = ""

        mock_pdf = MagicMock()
        mock_pdf.pages = [mock_page]
        mock_pdf.__enter__ = lambda s: s
        mock_pdf.__exit__ = MagicMock(return_value=False)

        with patch("elmsley.tools.files.pdfplumber.open", return_value=mock_pdf):
            with patch("elmsley.tools.files._ocr_pdf_page", new_callable=AsyncMock, return_value=None):
                from elmsley.tools.files import _read_pdf

                result = await _read_pdf("/fake/scanned.pdf")

        assert "image-only, OCR unavailable" in result

    @pytest.mark.asyncio
    async def test_mixed_pdf_text_and_scanned(self) -> None:
        mock_text_page = MagicMock()
        mock_text_page.extract_text.return_value = "This page has plenty of real text content to pass threshold."

        mock_scanned_page = MagicMock()
        mock_scanned_page.extract_text.return_value = ""

        mock_pdf = MagicMock()
        mock_pdf.pages = [mock_text_page, mock_scanned_page]
        mock_pdf.__enter__ = lambda s: s
        mock_pdf.__exit__ = MagicMock(return_value=False)

        with patch("elmsley.tools.files.pdfplumber.open", return_value=mock_pdf):
            with patch("elmsley.tools.files._ocr_pdf_page", new_callable=AsyncMock, return_value="Scanned content"):
                from elmsley.tools.files import _read_pdf

                result = await _read_pdf("/fake/mixed.pdf")

        assert "--- Page 1 ---" in result
        assert "real text content" in result
        assert "--- Page 2 ---" in result
        assert "Scanned content" in result
```

- [ ] **Step 2: Run tests to verify they pass**

These tests exercise existing code paths from Task 5 — they should already pass.

Run: `uv run pytest tests/test_files.py::TestReadPdfOcr -v`
Expected: PASS (all three)

- [ ] **Step 3: Commit**

```bash
git add tests/test_files.py
git commit -m "test: add OCR fallback path tests for PDF reading"
```

---

### Task 7: Add truncation and error handling tests

**Files:**
- Modify: `tests/test_files.py`

- [ ] **Step 1: Write tests for truncation, unsupported type, and missing extra**

Add to `tests/test_files.py`:

```python
class TestReadFileTruncation:
    @pytest.mark.asyncio
    async def test_output_truncated_at_50k(self) -> None:
        long_text = "A" * 60_000
        mock_para = MagicMock()
        mock_para.text = long_text
        mock_doc = MagicMock()
        mock_doc.paragraphs = [mock_para]
        mock_doc.tables = []

        with patch("elmsley.tools.files.docx.Document", return_value=mock_doc):
            from elmsley.tools.files import _read_docx

            result = await _read_docx("/fake/big.docx")

        assert len(result) < 60_000
        assert "truncated at 50,000 characters" in result


class TestReadFileErrors:
    @pytest.mark.asyncio
    async def test_unsupported_extension(self) -> None:
        with patch("elmsley.tools.files._check_files_extra"):
            with patch("pathlib.Path.exists", return_value=True):
                from elmsley.tools.files import _execute

                result = await _execute("/fake/file.xlsx")

        assert "Unsupported file type: .xlsx" in result

    @pytest.mark.asyncio
    async def test_file_not_found(self) -> None:
        with patch("elmsley.tools.files._check_files_extra"):
            from elmsley.tools.files import _execute

            result = await _execute("/nonexistent/file.pdf")

        assert "File not found" in result

    @pytest.mark.asyncio
    async def test_missing_files_extra(self) -> None:
        with patch("elmsley.tools.files._check_files_extra", side_effect=ImportError("Install the files extra: uv sync --extra files")):
            from elmsley.tools.files import _execute

            with pytest.raises(ImportError, match="uv sync --extra files"):
                await _execute("/fake/file.pdf")
```

- [ ] **Step 2: Run tests**

Run: `uv run pytest tests/test_files.py::TestReadFileTruncation tests/test_files.py::TestReadFileErrors -v`
Expected: PASS

- [ ] **Step 3: Commit**

```bash
git add tests/test_files.py
git commit -m "test: add truncation and error handling tests for read_file"
```

---

### Task 8: Wire up tool registration and system prompt

**Files:**
- Modify: `src/elmsley/tools/__init__.py:34`
- Modify: `src/elmsley/agent.py:9-36`

- [ ] **Step 1: Add files import to tool registry**

In `src/elmsley/tools/__init__.py`, change line 34:

```python
# Import tool modules to trigger registration
from elmsley.tools import browse, calendar, gmail, search, todo  # noqa: E402, F401
```

to:

```python
# Import tool modules to trigger registration
from elmsley.tools import browse, calendar, files, gmail, search, todo  # noqa: E402, F401
```

Note: the `files` import will fail if the `files` extra isn't installed because `_check_files_extra()` is only called in `_execute`, not at import time. The `register()` call at module bottom runs unconditionally, which is correct — the tool should appear in the schema even without the extra installed. Verify that the module-level code doesn't import pdfplumber/docx at the top level (it doesn't — those imports are inside functions).

- [ ] **Step 2: Add read_file to agent system prompt**

In `src/elmsley/agent.py`, add this line to the tool list in `_SYSTEM_PROMPT_TEMPLATE` after the `download_attachment` line:

```
- **read_file** — extract text from a local file (PDF, DOCX).
```

The full tool list section should become:

```python
- **download_attachment** — download an email attachment (safety-checked).
- **read_file** — extract text from a local file (PDF, DOCX).
- **list_events** / **get_event** — view calendar events.
```

- [ ] **Step 3: Run full test suite**

Run: `uv run pytest -v`
Expected: all tests PASS

- [ ] **Step 4: Commit**

```bash
git add src/elmsley/tools/__init__.py src/elmsley/agent.py
git commit -m "feat: register read_file tool and add to system prompt"
```

---

### Task 9: Commit gmail.py prerequisite fix

**Files:**
- Modify: `src/elmsley/tools/gmail.py` (already modified — unstaged)

- [ ] **Step 1: Review the existing change**

Run: `git diff src/elmsley/tools/gmail.py`

Verify it shows the `attachmentId` surfaced in `read_email` output:
```
- result += f"  - {att['filename']} ({att['mimeType']}, {att['size']} bytes)\n"
+ result += f"  - {att['filename']} ({att['mimeType']}, {att['size']} bytes, id={att['attachmentId']})\n"
```

- [ ] **Step 2: Commit**

```bash
git add src/elmsley/tools/gmail.py
git commit -m "feat: surface attachmentId in read_email output"
```

---

## Task Dependency Order

```
Task 9 (gmail fix)     — independent, commit first
Task 1 (config)        — independent
Task 2 (pyproject)     — independent
Task 3 (mlx_vision)    — depends on Task 1 (config field)
Task 4 (DOCX tool)     — independent
Task 5 (PDF text)      — depends on Task 3 (mlx_vision) and Task 4 (files.py exists)
Task 6 (OCR tests)     — depends on Task 5
Task 7 (error tests)   — depends on Task 4
Task 8 (wiring)        — depends on Task 4 (files.py must exist)
```

Recommended execution order: 9, 1, 2, 4, 3, 5, 6, 7, 8
