"""Пайплайн индексации документов: load → chunk → embed → upsert.

Инкрементальное обновление: при повторной загрузке того же источника
старые чанки удаляются (по source) и заменяются новыми, остальная база
знаний не переиндексируется.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from concierge_bot.rag.chunking import chunk_document
from concierge_bot.rag.loaders import get_loader
from concierge_bot.rag.store_protocol import VectorStoreProtocol

logger = logging.getLogger(__name__)

# ChromaDB принимает в метаданных только скалярные значения
_SCALAR_TYPES = (str, int, float, bool)


@dataclass(frozen=True, slots=True)
class IndexingResult:
    """Результат индексации источника."""

    source: str
    doc_type: str
    chunks_indexed: int
    replaced: bool


def _sanitize_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Оставляет в метаданных только скалярные значения, совместимые с ChromaDB."""
    clean: dict[str, Any] = {}
    for key, value in metadata.items():
        if isinstance(value, _SCALAR_TYPES):
            clean[key] = value
        elif value is not None:
            clean[key] = str(value)
    return clean


class IndexingService:
    """Сервис загрузки и индексации документов в векторную БД."""

    def __init__(
        self,
        vector_store: VectorStoreProtocol,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
    ) -> None:
        self._vector_store = vector_store
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap

    async def index_source(self, source: str, replace: bool = True) -> IndexingResult:
        """Загружает, разбивает и индексирует документ по источнику.

        Args:
            source: Путь к файлу или URL.
            replace: Удалять ли прежние чанки этого источника (инкрементально).

        Returns:
            IndexingResult со статистикой.

        Raises:
            DocumentLoadError: Если не удалось загрузить источник.
        """
        loader = get_loader(source)
        document = await loader.load(source)

        chunks = chunk_document(
            document,
            chunk_size=self._chunk_size,
            chunk_overlap=self._chunk_overlap,
        )
        if not chunks:
            logger.warning("Источник '%s' не дал ни одного чанка", source)
            return IndexingResult(
                source=document.source,
                doc_type=document.doc_type,
                chunks_indexed=0,
                replaced=False,
            )

        replaced = False
        if replace:
            removed = await self._vector_store.delete_by_source(document.source)
            replaced = removed > 0

        ids = [f"{document.source}:{chunk.chunk_index}" for chunk in chunks]
        texts = [chunk.text for chunk in chunks]
        metadatas = [
            _sanitize_metadata(
                {"source": chunk.source, "doc_type": chunk.doc_type, **chunk.metadata}
            )
            for chunk in chunks
        ]

        await self._vector_store.add_documents(ids, texts, metadatas)

        logger.info(
            "Источник '%s' проиндексирован: %d чанков (replace=%s)",
            document.source,
            len(chunks),
            replaced,
        )
        return IndexingResult(
            source=document.source,
            doc_type=document.doc_type,
            chunks_indexed=len(chunks),
            replaced=replaced,
        )

    async def reindex_source(self, source: str) -> IndexingResult:
        """Полная переиндексация источника (удаление + добавление)."""
        return await self.index_source(source, replace=True)
