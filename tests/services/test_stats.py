"""Тесты сервиса статистики админ-панели."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from concierge_bot.services.stats import StatsService


def _make_stats(vector_count=3, cache_removed=2, db_stats=None):
    conversation = MagicMock()
    conversation.get_stats = MagicMock(return_value={"total_queries": 5})

    vector_store = MagicMock()
    vector_store.count = AsyncMock(return_value=vector_count)
    vector_store.clear = AsyncMock()

    cache = MagicMock()
    cache.invalidate_all = AsyncMock(return_value=cache_removed)

    database = MagicMock()
    database.get_stats = AsyncMock(return_value=db_stats or {"total_queries": 10})
    database.clear_all = AsyncMock(return_value={"queries": 1, "documents": 1})

    return StatsService(
        conversation, vector_store, answer_cache=cache, database=database
    )


class TestStatsService:
    """Тесты сборки статистики."""

    @pytest.mark.asyncio
    async def test_admin_stats(self):
        service = _make_stats()
        stats = await service.get_admin_stats()
        assert stats["documents_in_vector_db"] == 3
        assert stats["db"]["total_queries"] == 10
        assert stats["status"] == "ok"

    @pytest.mark.asyncio
    async def test_vector_store_error_degrades(self):
        service = _make_stats()
        service._vector_store.count = AsyncMock(side_effect=RuntimeError("down"))
        stats = await service.get_admin_stats()
        assert stats["documents_in_vector_db"] == -1

    @pytest.mark.asyncio
    async def test_clear_cache(self):
        service = _make_stats(cache_removed=4)
        removed = await service.clear_cache()
        assert removed == 4

    @pytest.mark.asyncio
    async def test_clear_cache_without_cache(self):
        conversation = MagicMock()
        conversation.get_stats = MagicMock(return_value={})
        service = StatsService(conversation, MagicMock(), answer_cache=None)
        assert await service.clear_cache() == 0

    @pytest.mark.asyncio
    async def test_reset_all(self):
        service = _make_stats(vector_count=7, cache_removed=5)
        service._database.clear_all = AsyncMock(
            return_value={"queries": 3, "documents": 2}
        )

        result = await service.reset_all()

        assert result["vector_documents"] == 7
        assert result["db"] == {"queries": 3, "documents": 2}
        assert result["cache_removed"] == 5
        service._vector_store.clear.assert_awaited_once()
        service._database.clear_all.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_reset_all_keep_cache(self):
        service = _make_stats(cache_removed=9)

        result = await service.reset_all(clear_cache=False)

        assert result["cache_removed"] == 0
        service._cache.invalidate_all.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_reset_all_without_cache_and_db(self):
        conversation = MagicMock()
        conversation.get_stats = MagicMock(return_value={})
        vector_store = MagicMock()
        vector_store.count = AsyncMock(return_value=0)
        vector_store.clear = AsyncMock()
        service = StatsService(conversation, vector_store, answer_cache=None)

        result = await service.reset_all()

        assert result["db"] == {"queries": 0, "documents": 0}
        assert result["cache_removed"] == 0

    @pytest.mark.asyncio
    async def test_reset_all_vector_error_degrades(self):
        service = _make_stats()
        service._vector_store.clear = AsyncMock(side_effect=RuntimeError("down"))

        result = await service.reset_all()

        assert result["vector_documents"] == -1
