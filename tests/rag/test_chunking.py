"""Тесты чанкинга документов."""

from __future__ import annotations

from concierge_bot.rag.chunking import chunk_document
from concierge_bot.rag.loaders import Document


class TestChunking:
    """Тесты разбивки на чанки."""

    def test_small_document_single_chunk(self):
        """Документ меньше chunk_size → один чанк."""
        doc = Document(content="Короткий текст.", source="test.txt", doc_type="text")
        chunks = chunk_document(doc, chunk_size=500, chunk_overlap=50)
        assert len(chunks) == 1
        assert chunks[0].text == "Короткий текст."
        assert chunks[0].chunk_index == 0

    def test_large_document_multiple_chunks(self):
        """Большой документ → несколько чанков."""
        paragraphs = [f"Абзац номер {i}. " * 50 for i in range(10)]
        content = "\n\n".join(paragraphs)
        doc = Document(content=content, source="large.txt", doc_type="text")
        chunks = chunk_document(doc, chunk_size=200, chunk_overlap=20)
        assert len(chunks) > 1
        for chunk in chunks:
            assert 0 < len(chunk.text) < len(content)

    def test_empty_document(self):
        """Пустой документ → пустой список."""
        doc = Document(content="", source="empty.txt", doc_type="text")
        chunks = chunk_document(doc, chunk_size=500, chunk_overlap=50)
        assert chunks == []

    def test_chunk_metadata_preserved(self):
        """Метаданные документа передаются в чанки."""
        doc = Document(
            content="Текст",
            source="test.pdf",
            doc_type="pdf",
            metadata={"filename": "test.pdf", "pages": 10},
        )
        chunks = chunk_document(doc, chunk_size=500, chunk_overlap=50)
        assert len(chunks) == 1
        assert chunks[0].metadata["filename"] == "test.pdf"
        assert chunks[0].doc_type == "pdf"

    def test_overlap_between_chunks(self):
        """Соседние чанки различаются (перекрытие не дублирует их полностью)."""
        paragraphs = [f"Абзац {i}. " * 30 for i in range(5)]
        content = "\n\n".join(paragraphs)
        doc = Document(content=content, source="overlap.txt", doc_type="text")
        chunks = chunk_document(doc, chunk_size=150, chunk_overlap=30)
        assert len(chunks) >= 2
        assert chunks[0].text != chunks[1].text

    def test_chunk_index_increments(self):
        """chunk_index увеличивается для каждого чанка."""
        paragraphs = [f"Параграф {i}. " * 20 for i in range(5)]
        content = "\n\n".join(paragraphs)
        doc = Document(content=content, source="index.txt", doc_type="text")
        chunks = chunk_document(doc, chunk_size=100, chunk_overlap=10)
        for i, chunk in enumerate(chunks):
            assert chunk.chunk_index == i

    def test_exact_chunk_size(self):
        """Документ ровно chunk_size → один чанк."""
        content = "A" * 100
        doc = Document(content=content, source="exact.txt", doc_type="text")
        chunks = chunk_document(doc, chunk_size=100, chunk_overlap=0)
        assert len(chunks) == 1
        assert len(chunks[0].text) == 100
