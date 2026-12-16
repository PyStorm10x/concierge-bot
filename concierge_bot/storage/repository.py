"""Асинхронный репозиторий поверх SQLAlchemy 2.0.

Все операции устойчивы к недоступности БД: ошибки логируются, но не
роняют бота (graceful degradation). Для продакшена схема управляется
через Alembic, для разработки/тестов — ``init_models``.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from concierge_bot.storage.models import AuditLog, Base, DocumentMeta, QueryLog

logger = logging.getLogger(__name__)


class Database:
    """Обёртка над async-движком SQLAlchemy."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[Any] | None = None

    def _ensure_sqlite_dir(self) -> None:
        """Создаёт каталог для файла SQLite, если его ещё нет."""
        if not self._database_url.startswith("sqlite"):
            return
        try:
            db_path = make_url(self._database_url).database
        except Exception as exc:  # pragma: no cover - некорректный URL
            logger.warning("Не удалось разобрать DATABASE_URL: %s", exc)
            return
        if not db_path or db_path == ":memory:":
            return
        parent = Path(db_path).parent
        if str(parent) not in ("", "."):
            parent.mkdir(parents=True, exist_ok=True)

    def _ensure_engine(self) -> async_sessionmaker[Any]:
        if self._session_factory is None:
            self._ensure_sqlite_dir()
            self._engine = create_async_engine(
                self._database_url,
                echo=False,
                pool_pre_ping=True,
            )
            self._session_factory = async_sessionmaker(
                self._engine, expire_on_commit=False
            )
        return self._session_factory

    async def init_models(self) -> None:
        """Создаёт таблицы (для dev/тестов; в проде — Alembic)."""
        self._ensure_engine()
        assert self._engine is not None
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("Схема БД инициализирована (create_all)")

    async def ping(self) -> None:
        """Проверка соединения с БД (для /readyz). Бросает при недоступности."""
        factory = self._ensure_engine()
        async with factory() as session:
            await session.execute(text("SELECT 1"))

    async def log_audit(
        self,
        admin_id: int,
        action: str,
        details: str = "",
        result: str = "ok",
    ) -> None:
        """Fail-safe запись в audit_log. Никогда не бросает исключение."""
        try:
            factory = self._ensure_engine()
            async with factory() as session:
                session.add(
                    AuditLog(
                        admin_id=admin_id,
                        action=action,
                        details=details[:1000],
                        result=result,
                    )
                )
                await session.commit()
        except Exception as exc:
            logger.warning("audit_log write failed: %s", exc)

    async def purge_old_queries(self, days: int) -> int:
        """Удаляет query_log старше ``days`` дней. Возвращает число строк."""
        cutoff = datetime.now(UTC) - timedelta(days=days)
        factory = self._ensure_engine()
        async with factory() as session:
            stmt = delete(QueryLog).where(QueryLog.created_at < cutoff)
            result = await session.execute(stmt)
            await session.commit()
            return int(result.rowcount or 0)

    async def dispose(self) -> None:
        """Закрывает пул соединений."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None

    async def log_query(
        self,
        user_id: str,
        question: str,
        answer: str,
        *,
        fallback: bool = False,
        from_cache: bool = False,
        sources: list[str] | None = None,
    ) -> None:
        """Сохраняет запрос пользователя в историю."""
        try:
            factory = self._ensure_engine()
            async with factory() as session:
                session.add(
                    QueryLog(
                        user_id=str(user_id),
                        question=question,
                        answer=answer,
                        fallback=fallback,
                        from_cache=from_cache,
                        sources=json.dumps(sources or [], ensure_ascii=False),
                    )
                )
                await session.commit()
        except Exception as exc:  # pragma: no cover - зависит от внешней БД
            logger.warning("Не удалось записать запрос в БД: %s", exc)

    async def upsert_document(self, source: str, doc_type: str, chunks: int) -> None:
        """Создаёт или обновляет метаданные документа."""
        try:
            factory = self._ensure_engine()
            async with factory() as session:
                result = await session.execute(
                    select(DocumentMeta).where(DocumentMeta.source == source)
                )
                meta = result.scalar_one_or_none()
                if meta is None:
                    session.add(
                        DocumentMeta(source=source, doc_type=doc_type, chunks=chunks)
                    )
                else:
                    meta.doc_type = doc_type
                    meta.chunks = chunks
                await session.commit()
        except Exception as exc:  # pragma: no cover
            logger.warning("Не удалось сохранить метаданные документа: %s", exc)

    async def list_documents(self) -> list[dict[str, Any]]:
        """Возвращает список проиндексированных документов."""
        try:
            factory = self._ensure_engine()
            async with factory() as session:
                result = await session.execute(
                    select(DocumentMeta).order_by(DocumentMeta.added_at.desc())
                )
                return [
                    {
                        "source": m.source,
                        "doc_type": m.doc_type,
                        "chunks": m.chunks,
                        "added_at": m.added_at.isoformat() if m.added_at else None,
                    }
                    for m in result.scalars().all()
                ]
        except Exception as exc:  # pragma: no cover
            logger.warning("Не удалось получить список документов: %s", exc)
            return []

    async def clear_all(self) -> dict[str, int]:
        """Удаляет всю историю запросов и метаданные документов.

        Returns:
            Словарь с числом удалённых строк: ``{"queries": N, "documents": M}``.
        """
        try:
            factory = self._ensure_engine()
            async with factory() as session:
                queries = await session.execute(delete(QueryLog))
                documents = await session.execute(delete(DocumentMeta))
                await session.commit()
        except Exception as exc:  # pragma: no cover - зависит от внешней БД
            logger.warning("Не удалось очистить БД: %s", exc)
            return {"queries": 0, "documents": 0}

        removed = {
            "queries": queries.rowcount or 0,
            "documents": documents.rowcount or 0,
        }
        logger.info(
            "БД очищена: удалено запросов=%d, документов=%d",
            removed["queries"],
            removed["documents"],
        )
        return removed

    async def get_stats(self) -> dict[str, Any]:
        """Возвращает агрегированную статистику запросов."""
        try:
            factory = self._ensure_engine()
            async with factory() as session:
                total = (
                    await session.execute(select(func.count(QueryLog.id)))
                ).scalar_one()
                fallback = (
                    await session.execute(
                        select(func.count(QueryLog.id)).where(
                            QueryLog.fallback.is_(True)
                        )
                    )
                ).scalar_one()
                cache_hits = (
                    await session.execute(
                        select(func.count(QueryLog.id)).where(
                            QueryLog.from_cache.is_(True)
                        )
                    )
                ).scalar_one()
                documents = (
                    await session.execute(select(func.count(DocumentMeta.id)))
                ).scalar_one()
        except Exception as exc:  # pragma: no cover
            logger.warning("Не удалось получить статистику из БД: %s", exc)
            return {
                "total_queries": 0,
                "fallback_count": 0,
                "fallback_rate": 0.0,
                "cache_hits": 0,
                "documents": 0,
            }

        return {
            "total_queries": int(total),
            "fallback_count": int(fallback),
            "fallback_rate": round(fallback / total * 100, 1) if total else 0.0,
            "cache_hits": int(cache_hits),
            "documents": int(documents),
        }
