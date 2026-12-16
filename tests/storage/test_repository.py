"""Тесты репозитория БД (SQLite через aiosqlite)."""

from __future__ import annotations

import pytest
import pytest_asyncio

from concierge_bot.storage.repository import Database


@pytest_asyncio.fixture
async def database(tmp_path):
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    await db.init_models()
    yield db
    await db.dispose()


class TestDatabase:
    """Тесты логирования запросов и метаданных документов."""

    @pytest.mark.asyncio
    async def test_log_query_and_stats(self, database):
        await database.log_query("u1", "вопрос 1", "ответ 1")
        await database.log_query("u2", "вопрос 2", "ответ 2", fallback=True)

        stats = await database.get_stats()
        assert stats["total_queries"] == 2
        assert stats["fallback_count"] == 1
        assert stats["fallback_rate"] == 50.0

    @pytest.mark.asyncio
    async def test_cache_hits_counted(self, database):
        await database.log_query("u1", "q", "a", from_cache=True)
        stats = await database.get_stats()
        assert stats["cache_hits"] == 1

    @pytest.mark.asyncio
    async def test_upsert_document_updates(self, database):
        await database.upsert_document("doc.txt", "text", 5)
        await database.upsert_document("doc.txt", "text", 7)

        documents = await database.list_documents()
        assert len(documents) == 1
        assert documents[0]["chunks"] == 7
        assert documents[0]["doc_type"] == "text"

    @pytest.mark.asyncio
    async def test_clear_all(self, database):
        await database.log_query("u1", "q1", "a1")
        await database.log_query("u2", "q2", "a2", fallback=True)
        await database.upsert_document("doc.txt", "text", 3)

        removed = await database.clear_all()

        assert removed == {"queries": 2, "documents": 1}
        assert await database.list_documents() == []
        stats = await database.get_stats()
        assert stats["total_queries"] == 0
        assert stats["documents"] == 0

    @pytest.mark.asyncio
    async def test_creates_sqlite_directory(self, tmp_path):
        """Каталог для файла SQLite создаётся автоматически."""
        nested = tmp_path / "nested" / "deep"
        db = Database(f"sqlite+aiosqlite:///{nested / 'x.db'}")
        await db.init_models()
        assert (nested / "x.db").exists()
        await db.dispose()

    @pytest.mark.asyncio
    async def test_log_audit_writes_row(self, database):
        await database.log_audit(123456789012, "reset", "details", "ok")

        from sqlalchemy import select

        from concierge_bot.storage.models import AuditLog

        factory = database._ensure_engine()
        async with factory() as session:
            rows = (await session.execute(select(AuditLog))).scalars().all()
        assert len(rows) == 1
        assert rows[0].admin_id == 123456789012
        assert rows[0].action == "reset"
        assert rows[0].result == "ok"

    @pytest.mark.asyncio
    async def test_log_audit_is_fail_safe(self, database):
        """Ошибка записи в audit_log не бросает исключение."""
        database._ensure_engine = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
        await database.log_audit(1, "reset", "", "ok")

    @pytest.mark.asyncio
    async def test_purge_old_queries(self, database):
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import select

        from concierge_bot.storage.models import QueryLog

        factory = database._ensure_engine()
        async with factory() as session:
            old = QueryLog(
                user_id="u1",
                question="old",
                answer="a",
                created_at=datetime.now(UTC) - timedelta(days=100),
            )
            fresh = QueryLog(
                user_id="u2",
                question="fresh",
                answer="a",
                created_at=datetime.now(UTC) - timedelta(days=1),
            )
            session.add_all([old, fresh])
            await session.commit()

        removed = await database.purge_old_queries(90)

        assert removed == 1
        async with factory() as session:
            remaining = (await session.execute(select(QueryLog))).scalars().all()
        assert [r.question for r in remaining] == ["fresh"]

    @pytest.mark.asyncio
    async def test_stats_without_tables_degrades(self, tmp_path):
        """Без таблиц get_stats не падает, а возвращает нули."""
        db = Database(f"sqlite+aiosqlite:///{tmp_path / 'empty.db'}")
        stats = await db.get_stats()
        assert stats["total_queries"] == 0
        assert stats["fallback_rate"] == 0.0
        await db.dispose()
