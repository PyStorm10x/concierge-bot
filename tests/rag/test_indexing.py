"""Тесты indexing-пайплайна."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from concierge_bot.rag.indexing import IndexingService


def _make_store(removed: int = 0) -> MagicMock:
    store = MagicMock()
    store.delete_by_source = AsyncMock(return_value=removed)
    store.add_documents = AsyncMock()
    return store


class TestIndexingService:
    """Тесты load → chunk → upsert."""

    @pytest.mark.asyncio
    async def test_index_source_indexes_chunks(self, tmp_path):
        path = tmp_path / "doc.txt"
        path.write_text("Абзац номер один. " * 60, encoding="utf-8")
        store = _make_store()
        service = IndexingService(store, chunk_size=100, chunk_overlap=10)

        result = await service.index_source(str(path))

        assert result.chunks_indexed >= 1
        assert result.doc_type == "text"
        assert result.source == str(path)
        store.add_documents.assert_awaited_once()
        ids = store.add_documents.await_args.args[0]
        assert ids[0].startswith(str(path))

    @pytest.mark.asyncio
    async def test_replace_deletes_previous(self, tmp_path):
        path = tmp_path / "doc.txt"
        path.write_text("Текст документа. " * 30, encoding="utf-8")
        store = _make_store(removed=3)
        service = IndexingService(store, chunk_size=100, chunk_overlap=10)

        result = await service.index_source(str(path), replace=True)

        assert result.replaced is True
        store.delete_by_source.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_empty_document_no_chunks(self, tmp_path):
        path = tmp_path / "empty.txt"
        path.write_text("   ", encoding="utf-8")
        store = _make_store()
        service = IndexingService(store)

        result = await service.index_source(str(path))

        assert result.chunks_indexed == 0
        store.add_documents.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_metadata_is_sanitized(self, tmp_path):
        path = tmp_path / "doc.txt"
        path.write_text("Текст. " * 50, encoding="utf-8")
        store = _make_store()
        service = IndexingService(store, chunk_size=100, chunk_overlap=10)

        await service.index_source(str(path))

        metadatas = store.add_documents.await_args.args[2]
        for meta in metadatas:
            for value in meta.values():
                assert isinstance(value, str | int | float | bool)
