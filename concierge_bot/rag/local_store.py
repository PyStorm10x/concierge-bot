"""Локальный векторный стор без нативных зависимостей.

Хранит чанки и эмбеддинги в JSON-файле, поиск выполняет косинусным
сходством на чистом Python. Используется по умолчанию для разработки,
чтобы не требовать компиляции ``chroma-hnswlib`` (проблема на Windows
без установленных MSVC C++ Build Tools).

Совместим с :class:`~concierge_bot.rag.store_protocol.VectorStoreProtocol`:
``distance`` возвращается в пространстве Chroma cosine (``1 - cos``, 0..2),
поэтому порог similarity в retriever работает одинаково для обоих бэкендов.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from pathlib import Path
from typing import Any

from concierge_bot.app.exceptions import VectorStoreError
from concierge_bot.rag.embeddings import EmbeddingProvider

logger = logging.getLogger(__name__)


def _cosine_distance(a: list[float], b: list[float]) -> float:
    """Косинусное расстояние ``1 - cos`` (диапазон 0..2)."""
    if not a or not b or len(a) != len(b):
        return 2.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 2.0
    cosine = dot / (norm_a * norm_b)
    return 1.0 - cosine


class LocalVectorStore:
    """Простой файловый векторный стор (JSON + чистый Python)."""

    def __init__(
        self,
        persist_path: str | Path,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> None:
        self._path = Path(persist_path)
        self._embedding_provider = embedding_provider
        self._records: dict[str, dict[str, Any]] = {}
        self._loaded = False

    def _require_provider(self) -> EmbeddingProvider:
        if self._embedding_provider is None:
            raise RuntimeError("EmbeddingProvider не задан для LocalVectorStore")
        return self._embedding_provider

    def _load(self) -> None:
        if self._loaded:
            return
        if self._path.exists():
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._records = {record["id"]: record for record in data}
            except Exception as exc:  # pragma: no cover - повреждённый файл
                logger.warning("Не удалось прочитать локальный стор: %s", exc)
                self._records = {}
        self._loaded = True

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = list(self._records.values())
        self._path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    async def add_documents(
        self,
        ids: list[str],
        texts: list[str],
        metadatas: list[dict[str, Any]] | None = None,
    ) -> None:
        if not texts:
            return
        provider = self._require_provider()
        await asyncio.to_thread(self._load)
        embeddings = await provider.embed(texts)
        if self._records and embeddings:
            existing_dim = len(next(iter(self._records.values()))["embedding"])
            new_dim = len(embeddings[0])
            if existing_dim != new_dim:
                raise VectorStoreError(
                    f"Размерность эмбеддингов изменилась ({existing_dim} → "
                    f"{new_dim}): модель изменилась, выполните /reindex"
                )
        metas = metadatas or [{} for _ in texts]

        for i, chunk_id in enumerate(ids):
            self._records[chunk_id] = {
                "id": chunk_id,
                "text": texts[i],
                "metadata": metas[i],
                "embedding": embeddings[i],
            }

        await asyncio.to_thread(self._save)
        logger.info(
            "Добавлено %d документов в локальный стор (всего: %d)",
            len(texts),
            len(self._records),
        )

    async def search(
        self,
        query: str,
        top_k: int = 5,
        where: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        provider = self._require_provider()
        await asyncio.to_thread(self._load)
        if not self._records:
            return []

        query_embedding = await provider.embed_query(query)

        scored: list[tuple[float, dict[str, Any]]] = []
        for record in self._records.values():
            if where and record["metadata"].get("source") != where.get("source"):
                continue
            distance = _cosine_distance(query_embedding, record["embedding"])
            scored.append((distance, record))

        scored.sort(key=lambda item: item[0])
        return [
            {
                "text": record["text"],
                "metadata": record["metadata"],
                "distance": distance,
                "id": record["id"],
            }
            for distance, record in scored[:top_k]
        ]

    async def delete_by_source(self, source: str) -> int:
        await asyncio.to_thread(self._load)
        to_delete = [
            record_id
            for record_id, record in self._records.items()
            if record["metadata"].get("source") == source
        ]
        for record_id in to_delete:
            del self._records[record_id]
        if to_delete:
            await asyncio.to_thread(self._save)
        return len(to_delete)

    async def count(self) -> int:
        await asyncio.to_thread(self._load)
        return len(self._records)

    async def clear(self) -> None:
        self._records = {}
        self._loaded = True
        await asyncio.to_thread(self._save)
