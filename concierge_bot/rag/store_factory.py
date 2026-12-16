"""Фабрика векторного хранилища.

Выбирает бэкенд по настройке ``VECTOR_BACKEND``:
- ``local``  — лёгкий файловый стор без нативных зависимостей (по умолчанию);
- ``chroma`` — ChromaDB (встроенная или по HTTP).
"""

from __future__ import annotations

import logging
from pathlib import Path

from concierge_bot.app.config import Settings
from concierge_bot.rag.embeddings import EmbeddingProvider
from concierge_bot.rag.local_store import LocalVectorStore
from concierge_bot.rag.store_protocol import VectorStoreProtocol

logger = logging.getLogger(__name__)


def create_vector_store(
    settings: Settings,
    embedding_provider: EmbeddingProvider,
) -> VectorStoreProtocol:
    """Создаёт векторное хранилище согласно конфигурации."""
    if settings.vector_backend == "chroma":
        from concierge_bot.rag.vector_store import VectorStore

        logger.info(
            "Векторное хранилище: ChromaDB (%s)",
            settings.chroma_host or settings.chroma_path,
        )
        return VectorStore(
            persist_directory=str(settings.chroma_path),
            embedding_provider=embedding_provider,
            host=settings.chroma_host,
            port=settings.chroma_port,
        )

    logger.info("Векторное хранилище: локальное (%s)", settings.vector_store_path)
    return LocalVectorStore(
        persist_path=Path(settings.vector_store_path),
        embedding_provider=embedding_provider,
    )
