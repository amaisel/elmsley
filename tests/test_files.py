"""Tests for file reading tools."""

from unittest.mock import MagicMock, patch

import pytest


class TestOcrImage:
    @pytest.mark.asyncio
    async def test_ocr_returns_extracted_text(self) -> None:
        from PIL import Image

        img = Image.new("RGB", (100, 100), color="white")

        mock_model = MagicMock()
        mock_processor = MagicMock()

        with patch(
            "elmsley.mlx_vision._load_vision_model",
            return_value=(mock_model, mock_processor),
        ):
            with patch("elmsley.mlx_vision._run_inference", return_value="Hello world"):
                from elmsley.mlx_vision import ocr_image

                result = await ocr_image(img)

        assert result == "Hello world"

    @pytest.mark.asyncio
    async def test_ocr_returns_none_on_load_failure(self) -> None:
        from PIL import Image

        img = Image.new("RGB", (100, 100), color="white")

        with patch(
            "elmsley.mlx_vision._load_vision_model",
            side_effect=Exception("model not found"),
        ):
            from elmsley.mlx_vision import ocr_image

            result = await ocr_image(img)

        assert result is None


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


class TestReadPdfText:
    @pytest.mark.asyncio
    async def test_read_pdf_via_fitz(self) -> None:
        mock_page = MagicMock()
        mock_page.get_text.return_value = (
            "Page one has enough text to pass the threshold easily here."
        )
        mock_fitz_doc = MagicMock()
        mock_fitz_doc.__iter__ = lambda self: iter([mock_page])
        mock_fitz_doc.close = MagicMock()

        mock_fitz = MagicMock()
        mock_fitz.open = MagicMock(return_value=mock_fitz_doc)

        with patch("elmsley.tools.files.fitz", mock_fitz):
            from elmsley.tools.files import _read_pdf

            result = await _read_pdf("/fake/doc.pdf")

        assert "Page one" in result
        mock_fitz.open.assert_called_once()

    @pytest.mark.asyncio
    async def test_read_pdf_fallback_pdfplumber(self) -> None:
        mock_page_1 = MagicMock()
        mock_page_1.extract_text.return_value = "Alpha beta gamma delta epsilon zeta eta theta."
        mock_pdf = MagicMock()
        mock_pdf.pages = [mock_page_1]
        mock_pdf.__enter__ = lambda s: s
        mock_pdf.__exit__ = MagicMock(return_value=False)

        with patch("elmsley.tools.files.fitz", None):
            with patch("elmsley.tools.files.pdfplumber.open", return_value=mock_pdf):
                from elmsley.tools.files import _read_pdf

                result = await _read_pdf("/fake/doc.pdf")

        assert "Alpha beta" in result

    @pytest.mark.asyncio
    async def test_read_pdf_password_protected(self) -> None:
        with patch("elmsley.tools.files.fitz", None):
            with patch(
                "elmsley.tools.files.pdfplumber.open",
                side_effect=Exception("password required"),
            ):
                from elmsley.tools.files import _read_pdf

                result = await _read_pdf("/fake/locked.pdf")

        assert "password" in result.lower()
