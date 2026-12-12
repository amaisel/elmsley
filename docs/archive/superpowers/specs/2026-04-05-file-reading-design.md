# File Reading Design

**Date:** 2026-04-05  
**Status:** Approved

## Summary

Add a `read_file` tool that extracts text from local files (PDF and DOCX initially). PDF processing uses a two-stage pipeline: pdfplumber for text-based pages, mlx-vlm vision model OCR for scanned pages. DOCX uses python-docx. Cloud fallback is stubbed for large documents.

## Motivation

The agent can download email attachments but has no way to read them. The immediate trigger was the model hallucinating `manage_email(action='get_attachment_ids')` because it lacked a way to read a downloaded PDF. The fix to surface `attachmentId` in `read_email` output is already in place; this feature completes the workflow.

## Tool Interface

```
read_file(path: str) -> str
```

- `path`: absolute or `~/`-prefixed local path, typically from `download_attachment`
- Returns extracted text with page markers (`--- Page 1 ---`, etc.)
- Hard cap: 50,000 characters (matches `browse.py`)
- File type inferred from extension
- Supported initially: `.pdf`, `.docx`
- Autonomy: **read tool** — no confirmation required at medium autonomy (not added to the write-tools set in `agent.py`)

## PDF Processing Pipeline

Two-stage per page:

1. **Text extraction** — pdfplumber reads the page. If ≥ 50 characters extracted, use it.
2. **Vision OCR fallback** — pages below threshold are rendered to PIL images via pymupdf and passed to the MLX vision model with prompt: *"Extract all text from this document page. Return only the text, no commentary."*

Pages are processed sequentially to keep peak memory flat.

### Size handling

| Document size | `cloud_fallback` | Behavior |
|---|---|---|
| ≤ 50k chars | either | Return full text |
| > 50k chars | `False` | Return first 50k + truncation note |
| > 50k chars | `True` | Cloud model stub (raises `NotImplementedError` for now) |

Truncation note: `"Document truncated at 50,000 characters. Enable cloud fallback for full processing."`

## DOCX Processing

`python-docx` extracts paragraphs and table cells in document order. No vision step — DOCX is always structured. Same 50k cap and cloud fallback stub apply.

## Vision Model Integration

New module: `src/elmsley/mlx_vision.py`

```python
async def ocr_image(image: PIL.Image.Image) -> str: ...
```

- Default model: `mlx-community/moondream2` (~1.5GB)
- Configurable via new `ElmsleyConfig` field: `vision_model_id: str`
- Lazy-loaded on first use — no startup cost when file reading isn't needed
- Kept loaded for the session after first use
- Runs in MLX unified memory alongside the main Qwen model; no process contention
- If vision model fails to load, OCR pages are skipped with a per-page note: `"(page N: image-only, OCR unavailable)"`

## Dependencies

New `files` optional group in `pyproject.toml`:

```toml
files = [
    "pdfplumber>=0.11",
    "pymupdf>=1.24",
    "python-docx>=1.1",
    "mlx-vlm>=0.1",
    "Pillow>=10.0",
]
```

Install: `uv sync --extra files`

If the group is not installed, `read_file` raises with a hint:  
`"Install the files extra: uv sync --extra files"`

## Error Handling

| Situation | Behavior |
|---|---|
| File not found | `"File not found: {path}"` |
| Unsupported extension | `"Unsupported file type: {ext}. Supported: .pdf, .docx"` |
| `files` extra not installed | `ImportError` with install hint |
| Password-protected PDF | `"PDF is password-protected and cannot be read."` |
| Vision model unavailable | Skip OCR pages, note in output per page |
| Cloud stub hit | `"Document exceeds local processing limit. Enable cloud fallback to read in full."` |

No silent data loss — every skipped page is noted in output.

## Future Work

- Cloud fallback implementation (Claude or OpenAI vision API) for large documents
- Additional file types: `.txt`, `.csv`, `.xlsx`
- `vision_model_id` surfaced in CLI `--vision-model` flag

## Testing

Tests in `tests/test_files.py`. All external dependencies (pdfplumber, python-docx, `ocr_image`) are mocked so tests run without the `files` extra installed.

| Test | Covers |
|---|---|
| `test_read_pdf_text` | pdfplumber path, page markers |
| `test_read_pdf_scanned` | OCR path, empty pdfplumber output |
| `test_read_pdf_mixed` | Both paths in one document |
| `test_read_docx` | python-docx extraction |
| `test_read_truncation` | 50k cap, truncation note |
| `test_read_unsupported_type` | `.xlsx` error string |
| `test_read_missing_extra` | ImportError + install hint |
