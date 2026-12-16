"""Протокол векторного хранилища.

Позволяет подменять бэкенд (ChromaDB / локальный) без изменения
retriever и indexing-пайплайна.
"""

from __future__ import annotations

from typing import Any, Protocol


class VectorStoreProtocol(Protocol):
    """Интерфейс векторного хранилища."""

    async def add_documents(
        self,
        ids: list[str],
        texts: list[str],
        metadatas: list[dict[str, Any]] | None = None,
    ) -> None:
        """Добавляет/обновляет документы (инкрементально)."""
        ...

    async def search(
        self,
        query: str,
        top_k: int = 5,
        where: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Ищет top-k ближайших чанков.

        Возвращает список словарей с полями ``text``, ``metadata``,
        ``distance`` (в пространстве Chroma cosine: ``1 - cos``, диапазон 0..2)
        и ``id``.
        """
        ...

    async def delete_by_source(self, source: str) -> int:
        """Удаляет все чанки источника. Возвращает число удалённых."""
        ...

    async def count(self) -> int:
        """Число чанков в хранилище."""
        ...

    async def clear(self) -> None:
        """Полностью очищает хранилище."""
        ...
