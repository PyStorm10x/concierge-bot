"""Сервис статистики и админ-панели.

Собирает метрики для администратора:
- Количество запросов и долю fallback (in-memory + из БД)
- Размер базы знаний (векторная БД)
- Статус кэша
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from concierge_bot.rag.store_protocol import VectorStoreProtocol
    from concierge_bot.services.cache import AnswerCache, RateLimiter
    from concierge_bot.services.conversation import ConversationService
    from concierge_bot.storage.repository import Database

logger = logging.getLogger(__name__)


class StatsService:
    """Сервис сбора статистики для админ-панели."""

    def __init__(
        self,
        conversation_service: ConversationService,
        vector_store: VectorStoreProtocol,
        answer_cache: AnswerCache | None = None,
        database: Database | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._conversation = conversation_service
        self._vector_store = vector_store
        self._cache = answer_cache
        self._database = database
        self._rate_limiter = rate_limiter

    async def get_admin_stats(self) -> dict[str, Any]:
        """Возвращает полную статистику для админ-панели."""
        stats: dict[str, Any] = dict(self._conversation.get_stats())

        try:
            stats["documents_in_vector_db"] = await self._vector_store.count()
        except Exception as exc:
            logger.warning("Не удалось получить размер векторной БД: %s", exc)
            stats["documents_in_vector_db"] = -1

        if self._database is not None:
            try:
                db_stats = await self._database.get_stats()
                stats["db"] = db_stats
            except Exception as exc:
                logger.warning("Не удалось получить статистику из БД: %s", exc)

        stats["rate_limiter_degraded"] = bool(
            self._rate_limiter is not None and self._rate_limiter.is_degraded()
        )
        stats["status"] = "ok"
        return stats

    async def clear_cache(self) -> int:
        """Очищает кэш ответов.

        Returns:
            Количество удалённых записей.
        """
        if self._cache is None:
            return 0
        return await self._cache.invalidate_all()

    async def reset_all(self, *, clear_cache: bool = True) -> dict[str, Any]:
        """Полностью очищает базу знаний, историю запросов и (опц.) кэш.

        Удаляет все чанки из векторного хранилища, все записи истории
        запросов и метаданных документов в БД, а также кэш ответов.

        Args:
            clear_cache: Очищать ли кэш ответов (Redis).

        Returns:
            Сводка: сколько чанков/строк/записей кэша удалено.
        """
        result: dict[str, Any] = {}

        try:
            result["vector_documents"] = await self._vector_store.count()
            await self._vector_store.clear()
        except Exception as exc:
            logger.warning("Не удалось очистить векторную БД: %s", exc)
            result["vector_documents"] = -1

        if self._database is not None:
            result["db"] = await self._database.clear_all()
        else:
            result["db"] = {"queries": 0, "documents": 0}

        if clear_cache and self._cache is not None:
            result["cache_removed"] = await self._cache.invalidate_all()
        else:
            result["cache_removed"] = 0

        return result
