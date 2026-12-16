"""Retriever: поиск релевантных чанков с порогом отсечения.

Ключевая защита от галлюцинаций:
- Если максимальное similarity ниже threshold → ответа нет в базе
- LLM получает только чанки, прошедшие порог
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from concierge_bot.rag.store_protocol import VectorStoreProtocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """Чанк, найденный при поиске."""

    text: str
    source: str
    distance: float  # расстояние (0 = идентично, 2 = максимально далеко)
    similarity: float  # 1 - distance/2 (0..1)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    """Результат поиска."""

    chunks: list[RetrievedChunk]
    has_answer: bool  # True если max(similarity) >= threshold

    @property
    def context(self) -> str:
        """Контекст для промпта LLM (объединённые чанки)."""
        if not self.chunks:
            return ""
        return "\n\n---\n\n".join(
            f"[{i + 1}] {chunk.text}" for i, chunk in enumerate(self.chunks)
        )

    @property
    def sources(self) -> list[str]:
        """Уникальные источники найденных чанков."""
        seen: list[str] = []
        for chunk in self.chunks:
            if chunk.source and chunk.source not in seen:
                seen.append(chunk.source)
        return seen


class Retriever:
    """Поиск релевантных чанков с защитой от галлюцинаций."""

    def __init__(
        self,
        vector_store: VectorStoreProtocol,
        top_k: int = 5,
        similarity_threshold: float = 0.7,
    ) -> None:
        """
        Args:
            vector_store: Обёртка над ChromaDB.
            top_k: Максимальное количество искомых чанков.
            similarity_threshold: Минимальное similarity для возврата ответа.
        """
        self._vector_store = vector_store
        self._top_k = top_k
        self._threshold = similarity_threshold

    async def retrieve(self, query: str) -> RetrievalResult:
        """Ищет релевантные чанки для запроса.

        Args:
            query: Запрос пользователя.

        Returns:
            RetrievalResult с чанками и флагом has_answer.
        """
        results = await self._vector_store.search(query=query, top_k=self._top_k)

        if not results:
            logger.info("Ничего не найдено для запроса: %s", query[:100])
            return RetrievalResult(chunks=[], has_answer=False)

        # ChromaDB distance (cosine): 0 = идентично, 2 = максимально далеко
        # similarity = 1 - distance/2
        chunks: list[RetrievedChunk] = []
        for result in results:
            distance = result["distance"]
            similarity = max(0.0, min(1.0, 1.0 - distance / 2.0))
            metadata = result.get("metadata") or {}
            chunks.append(
                RetrievedChunk(
                    text=result["text"],
                    source=metadata.get("source", ""),
                    distance=distance,
                    similarity=similarity,
                    metadata=metadata,
                )
            )

        max_similarity = max(c.similarity for c in chunks)
        has_answer = max_similarity >= self._threshold

        if not has_answer:
            logger.info(
                "Similarity %.3f ниже порога %.3f для запроса: %s",
                max_similarity,
                self._threshold,
                query[:100],
            )

        return RetrievalResult(chunks=chunks, has_answer=has_answer)

    def update_threshold(self, threshold: float) -> None:
        """Обновляет порог similarity."""
        self._threshold = threshold
        logger.info("Порог similarity обновлён: %.3f", threshold)
