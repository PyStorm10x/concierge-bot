"""Тесты загрузчиков документов."""

from __future__ import annotations

import pytest

from concierge_bot.app.exceptions import DocumentLoadError
from concierge_bot.rag.loaders import PdfLoader, TextLoader, UrlLoader, get_loader


class TestTextLoader:
    """Тесты текстового загрузчика."""

    @pytest.mark.asyncio
    async def test_loads_text_file(self, tmp_path):
        path = tmp_path / "doc.txt"
        path.write_text("Привет, мир!", encoding="utf-8")
        document = await TextLoader().load(str(path))
        assert document.content == "Привет, мир!"
        assert document.doc_type == "text"
        assert document.metadata["filename"] == "doc.txt"

    @pytest.mark.asyncio
    async def test_missing_file_raises(self, tmp_path):
        with pytest.raises(DocumentLoadError):
            await TextLoader().load(str(tmp_path / "nope.txt"))


class TestPdfLoader:
    """Тесты PDF-загрузчика."""

    @pytest.mark.asyncio
    async def test_missing_file_raises(self, tmp_path):
        with pytest.raises(DocumentLoadError):
            await PdfLoader().load(str(tmp_path / "nope.pdf"))


class TestGetLoader:
    """Тесты выбора загрузчика по источнику."""

    def test_text_extensions(self):
        assert isinstance(get_loader("a.txt"), TextLoader)
        assert isinstance(get_loader("a.md"), TextLoader)

    def test_pdf_extension(self):
        assert isinstance(get_loader("a.pdf"), PdfLoader)

    def test_url(self):
        assert isinstance(get_loader("https://example.com/doc"), UrlLoader)
        assert isinstance(get_loader("http://example.com/doc"), UrlLoader)

    def test_unknown_extension_defaults_to_text(self):
        assert isinstance(get_loader("a.unknown"), TextLoader)
