"""Тесты VectorStore с фейковым ChromaDB."""

from __future__ import annotations

from typing import Any

import pytest

from concierge_bot.app.exceptions import VectorStoreConnectionError
from concierge_bot.rag.vector_store import VectorStore


class FakeEmbedding:
    """Провайдер эмбеддингов-заглушка."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3] for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed([text]))[0]

    @property
    def dimension(self) -> int:
        return 3


class FakeCollection:
    """Минимальная реализация коллекции ChromaDB."""

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.docs: list[str] = []
        self.metas: list[dict] = []
        self.embs: list[list[float]] = []

    def upsert(self, ids, documents, embeddings, metadatas):
        for i, chunk_id in enumerate(ids):
            if chunk_id in self.ids:
                idx = self.ids.index(chunk_id)
                self.docs[idx] = documents[i]
                self.metas[idx] = metadatas[i]
                self.embs[idx] = embeddings[i]
            else:
                self.ids.append(chunk_id)
                self.docs.append(documents[i])
                self.metas.append(metadatas[i])
                self.embs.append(embeddings[i])

    def count(self) -> int:
        return len(self.ids)

    def query(self, query_embeddings, n_results, include, where=None):
        n = min(n_results, len(self.ids))
        return {
            "ids": [self.ids[:n]],
            "documents": [self.docs[:n]],
            "metadatas": [self.metas[:n]],
            "distances": [[0.1 * i for i in range(n)]],
        }

    def get(self, where=None, include=None):
        res_ids: list[str] = []
        res_metas: list[dict] = []
        for i, chunk_id in enumerate(self.ids):
            if where and self.metas[i].get("source") != where.get("source"):
                continue
            res_ids.append(chunk_id)
            res_metas.append(self.metas[i])
        return {"ids": res_ids, "metadatas": res_metas}

    def delete(self, ids):
        for chunk_id in list(ids):
            if chunk_id in self.ids:
                idx = self.ids.index(chunk_id)
                del self.ids[idx]
                del self.docs[idx]
                del self.metas[idx]
                del self.embs[idx]


class FakeChroma:
    """Фейковый модуль chromadb."""

    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}

    def PersistentClient(self, path: str) -> FakeChroma:
        return self

    def HttpClient(self, host: str, port: int) -> FakeChroma:
        return self

    def get_collection(self, name: str, embedding_function: Any = None):
        if name in self.collections:
            return self.collections[name]
        raise ValueError("collection not found")

    def create_collection(
        self, name: str, embedding_function: Any = None, metadata: Any = None
    ) -> FakeCollection:
        collection = FakeCollection()
        self.collections[name] = collection
        return collection

    def delete_collection(self, name: str) -> None:
        self.collections.pop(name, None)


@pytest.fixture
def store(monkeypatch):
    vector_store = VectorStore(embedding_provider=FakeEmbedding())
    fake = FakeChroma()
    monkeypatch.setattr(vector_store, "_get_chromadb", lambda: fake)
    return vector_store


class TestVectorStore:
    """Тесты асинхронной обёртки над ChromaDB."""

    @pytest.mark.asyncio
    async def test_add_and_count(self, store):
        await store.add_documents(
            ["s:0", "s:1"],
            ["текст 1", "текст 2"],
            [{"source": "s"}, {"source": "s"}],
        )
        assert await store.count() == 2

    @pytest.mark.asyncio
    async def test_add_empty_is_noop(self, store):
        await store.add_documents([], [])
        assert await store.count() == 0

    @pytest.mark.asyncio
    async def test_search_returns_results(self, store):
        await store.add_documents(
            ["s:0", "s:1"],
            ["первый", "второй"],
            [{"source": "s"}, {"source": "s"}],
        )
        results = await store.search("запрос", top_k=5)
        assert len(results) == 2
        assert results[0]["text"] == "первый"
        assert "distance" in results[0]

    @pytest.mark.asyncio
    async def test_search_empty_store(self, store):
        results = await store.search("запрос", top_k=5)
        assert results == []

    @pytest.mark.asyncio
    async def test_upsert_is_incremental(self, store):
        await store.add_documents(["s:0"], ["старый"], [{"source": "s"}])
        await store.add_documents(["s:0"], ["новый"], [{"source": "s"}])
        assert await store.count() == 1
        results = await store.search("q", top_k=5)
        assert results[0]["text"] == "новый"

    @pytest.mark.asyncio
    async def test_delete_by_source(self, store):
        await store.add_documents(
            ["a:0", "b:0"],
            ["текст a", "текст b"],
            [{"source": "a"}, {"source": "b"}],
        )
        removed = await store.delete_by_source("a")
        assert removed == 1
        assert await store.count() == 1

    @pytest.mark.asyncio
    async def test_requires_embedding_provider(self):
        vector_store = VectorStore(embedding_provider=None)
        with pytest.raises(VectorStoreConnectionError):
            await vector_store.add_documents(["x:0"], ["текст"])
