"""Тесты локального векторного стора (без нативных зависимостей)."""

from __future__ import annotations

import pytest

from concierge_bot.rag.local_store import LocalVectorStore, _cosine_distance


class FakeEmbedding:
    """Детерминированные эмбеддинги: длина текста + константа."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(text)), 1.0, 0.0] for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed([text]))[0]

    @property
    def dimension(self) -> int:
        return 3


def test_cosine_distance() -> None:
    assert _cosine_distance([1.0, 0.0], [1.0, 0.0]) == pytest.approx(0.0)
    assert _cosine_distance([1.0, 0.0], [0.0, 1.0]) == pytest.approx(1.0)
    assert _cosine_distance([], [1.0]) == 2.0


class TestLocalVectorStore:
    """Тесты файлового стора."""

    @pytest.mark.asyncio
    async def test_add_search_count(self, tmp_path):
        store = LocalVectorStore(
            tmp_path / "v.json", embedding_provider=FakeEmbedding()
        )
        await store.add_documents(
            ["a:0", "b:0"],
            ["aa", "bbbb"],
            [{"source": "a"}, {"source": "b"}],
        )
        assert await store.count() == 2

        results = await store.search("aa", top_k=2)
        assert len(results) == 2
        assert results[0]["id"] == "a:0"
        assert "distance" in results[0]

    @pytest.mark.asyncio
    async def test_upsert_incremental(self, tmp_path):
        store = LocalVectorStore(
            tmp_path / "v.json", embedding_provider=FakeEmbedding()
        )
        await store.add_documents(["a:0"], ["старый"], [{"source": "a"}])
        await store.add_documents(["a:0"], ["новый"], [{"source": "a"}])
        assert await store.count() == 1
        results = await store.search("новый", top_k=1)
        assert results[0]["text"] == "новый"

    @pytest.mark.asyncio
    async def test_persistence(self, tmp_path):
        path = tmp_path / "v.json"
        store = LocalVectorStore(path, embedding_provider=FakeEmbedding())
        await store.add_documents(["a:0"], ["aa"], [{"source": "a"}])

        reopened = LocalVectorStore(path, embedding_provider=FakeEmbedding())
        assert await reopened.count() == 1

    @pytest.mark.asyncio
    async def test_delete_by_source(self, tmp_path):
        store = LocalVectorStore(
            tmp_path / "v.json", embedding_provider=FakeEmbedding()
        )
        await store.add_documents(
            ["a:0", "b:0"],
            ["aa", "bb"],
            [{"source": "a"}, {"source": "b"}],
        )
        removed = await store.delete_by_source("a")
        assert removed == 1
        assert await store.count() == 1

    @pytest.mark.asyncio
    async def test_search_empty(self, tmp_path):
        store = LocalVectorStore(
            tmp_path / "v.json", embedding_provider=FakeEmbedding()
        )
        assert await store.search("q") == []

    @pytest.mark.asyncio
    async def test_clear(self, tmp_path):
        store = LocalVectorStore(
            tmp_path / "v.json", embedding_provider=FakeEmbedding()
        )
        await store.add_documents(["a:0"], ["aa"], [{"source": "a"}])
        await store.clear()
        assert await store.count() == 0
