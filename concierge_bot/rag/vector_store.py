"""Асинхронная обёртка над ChromaDB для хранения и поиска эмбеддингов.

Поддерживает:
- Инкрементальное добавление документов (upsert, без переиндексации всего)
- Поиск по косинусному сходству
- Удаление по source (для обновления базы знаний)

ChromaDB предоставляет только синхронный API, поэтому все вызовы
выполняются в отдельном потоке через ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from concierge_bot.app.exceptions import (
    VectorStoreConnectionError,
    VectorStoreError,
)
from concierge_bot.rag.embeddings import EmbeddingProvider

logger = logging.getLogger(__name__)

_COLLECTION_NAME = "documents"


class VectorStore:
    """Асинхронная обёртка над ChromaDB."""

    def __init__(
        self,
        persist_directory: str = "./data/chroma",
        embedding_provider: EmbeddingProvider | None = None,
        host: str | None = None,
        port: int = 8000,
    ) -> None:
        self._persist_directory = persist_directory
        self._embedding_provider = embedding_provider
        self._host = host
        self._port = port
        self._collection: Any = None
        self._chromadb: Any = None
        self._client: Any = None

    def _get_chromadb(self) -> Any:
        """Ленивый импорт chromadb."""
        if self._chromadb is None:
            try:
                import chromadb
            except ImportError as exc:
                raise VectorStoreConnectionError(
                    "chromadb не установлен. Установите: pip install chromadb"
                ) from exc
            self._chromadb = chromadb
        return self._chromadb

    def _ensure_collection(self) -> Any:
        """Инициализирует collection при первом использовании (синхронно)."""
        if self._collection is not None:
            return self._collection

        chromadb = self._get_chromadb()
        if self._host:
            self._client = chromadb.HttpClient(host=self._host, port=self._port)
            logger.info("ChromaDB: HTTP-клиент %s:%s", self._host, self._port)
        else:
            self._client = chromadb.PersistentClient(path=self._persist_directory)

        try:
            self._collection = self._client.get_collection(
                name=_COLLECTION_NAME,
                embedding_function=None,  # используем собственный провайдер
            )
        except Exception:
            self._collection = self._client.create_collection(
                name=_COLLECTION_NAME,
                embedding_function=None,
                metadata={"hnsw:space": "cosine"},
            )

        logger.info("ChromaDB collection '%s' готова", _COLLECTION_NAME)
        return self._collection

    def _require_embedding_provider(self) -> EmbeddingProvider:
        if self._embedding_provider is None:
            raise VectorStoreConnectionError(
                "EmbeddingProvider не задан для VectorStore"
            )
        return self._embedding_provider

    async def add_documents(
        self,
        ids: list[str],
        texts: list[str],
        metadatas: list[dict[str, Any]] | None = None,
    ) -> None:
        """Добавляет/обновляет документы в векторной БД (инкрементально).

        Args:
            ids: Уникальные ID чанков (например, "source:chunk_index").
            texts: Тексты чанков.
            metadatas: Метаданные для каждого чанка.
        """
        if not texts:
            return

        provider = self._require_embedding_provider()
        collection = await asyncio.to_thread(self._ensure_collection)

        embeddings = await provider.embed(texts)

        try:
            await asyncio.to_thread(
                collection.upsert,
                ids=ids,
                documents=texts,
                embeddings=embeddings,
                metadatas=metadatas or [{} for _ in texts],
            )
        except Exception as exc:
            if "dimension" in str(exc).lower():
                raise VectorStoreError(
                    "Размерность эмбеддингов изменилась: модель изменилась, "
                    "выполните /reindex"
                ) from exc
            raise

        total = await asyncio.to_thread(collection.count)
        logger.info("Добавлено %d документов в ChromaDB (всего: %d)", len(texts), total)

    async def search(
        self,
        query: str,
        top_k: int = 5,
        where: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Ищет похожие чанки по косинусному сходству.

        Args:
            query: Запрос для поиска.
            top_k: Количество результатов.
            where: Фильтр по метаданным.

        Returns:
            Список результатов с полями: text, metadata, distance, id.
        """
        provider = self._require_embedding_provider()
        collection = await asyncio.to_thread(self._ensure_collection)

        count = await asyncio.to_thread(collection.count)
        if count == 0:
            return []

        query_embedding = await provider.embed_query(query)

        kwargs: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": min(top_k, count),
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = where

        results = await asyncio.to_thread(lambda: collection.query(**kwargs))

        output: list[dict[str, Any]] = []
        ids = results.get("ids", [[]])[0]
        documents = results.get("documents", [[]])[0]
        metadatas = (results.get("metadatas") or [[]])[0]
        distances = results.get("distances", [[]])[0]

        for i, chunk_id in enumerate(ids):
            output.append(
                {
                    "text": documents[i],
                    "metadata": metadatas[i] if i < len(metadatas) else {},
                    "distance": distances[i],
                    "id": chunk_id,
                }
            )

        return output

    async def delete_by_source(self, source: str) -> int:
        """Удаляет все документы с указанным источником.

        Returns:
            Количество удалённых документов.
        """
        collection = await asyncio.to_thread(self._ensure_collection)

        all_data = await asyncio.to_thread(
            collection.get,
            where={"source": source},
            include=["metadatas"],
        )

        ids = all_data.get("ids") or []
        metadatas = all_data.get("metadatas") or []

        ids_to_delete = [
            ids[idx]
            for idx, meta in enumerate(metadatas)
            if meta and meta.get("source") == source
        ]
        # Если фильтр по метаданным не сработал — удаляем по полученным id
        if not ids_to_delete:
            ids_to_delete = list(ids)

        if ids_to_delete:
            await asyncio.to_thread(collection.delete, ids=ids_to_delete)
            logger.info("Удалено %d документов из '%s'", len(ids_to_delete), source)

        return len(ids_to_delete)

    async def count(self) -> int:
        """Возвращает количество документов в хранилище."""
        collection = await asyncio.to_thread(self._ensure_collection)
        return int(await asyncio.to_thread(collection.count))

    async def clear(self) -> None:
        """Очищает всю коллекцию."""
        self._get_chromadb()
        await asyncio.to_thread(self._ensure_collection)
        try:
            await asyncio.to_thread(self._client.delete_collection, _COLLECTION_NAME)
        except Exception as exc:
            logger.debug("delete_collection: %s", exc)
        self._collection = await asyncio.to_thread(
            self._client.create_collection,
            _COLLECTION_NAME,
            embedding_function=None,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info("ChromaDB collection очищена")
