"""Точка входа AI-ассистента поддержки.

Команды:
- ``python -m concierge_bot.main run``   — запуск Telegram-бота (по умолчанию)
- ``python -m concierge_bot.main index <url|путь> [...]`` — индексация источников
- ``python -m concierge_bot.main reset [-y] [--keep-cache]`` — очистка базы данных
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
from pathlib import Path

from concierge_bot.app.config import Settings, get_settings
from concierge_bot.app.logging_setup import configure_logging
from concierge_bot.bot.context import BotContext
from concierge_bot.bot.main import run_bot
from concierge_bot.llm.base import LlmClient
from concierge_bot.llm.factory import create_llm_client
from concierge_bot.rag.embeddings import GigaChatEmbeddingProvider
from concierge_bot.rag.indexing import IndexingService
from concierge_bot.rag.retriever import Retriever
from concierge_bot.rag.store_factory import create_vector_store
from concierge_bot.services.cache import AnswerCache, RateLimiter
from concierge_bot.services.conversation import ConversationService
from concierge_bot.services.stats import StatsService
from concierge_bot.storage.repository import Database

logger = logging.getLogger(__name__)


def build_settings() -> Settings:
    """Загружает настройки с валидацией (fail-fast)."""
    try:
        return get_settings()
    except Exception as exc:
        print(f"Некорректная конфигурация: {exc}", file=sys.stderr)
        sys.exit(1)


def _ensure_data_dirs(settings: Settings) -> None:
    """Создаёт рабочие каталоги (векторное хранилище, загрузки, ChromaDB)."""
    for directory in (
        Path(settings.vector_store_path).parent,
        Path(settings.upload_dir),
        Path(settings.chroma_path),
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover - зависит от ФС
            logger.warning("Не удалось создать каталог %s: %s", directory, exc)


def build_context(settings: Settings, llm_client: LlmClient) -> BotContext:
    """Собирает все зависимости приложения."""
    embedding_provider = GigaChatEmbeddingProvider(
        credentials=settings.gigachat_credentials.get_secret_value(),
        scope=settings.gigachat_scope,
        auth_url=settings.gigachat_auth_url,
        api_url=settings.gigachat_api_url,
        model=settings.gigachat_embedding_model,
        verify_ssl=settings.gigachat_verify_ssl,
        cb_threshold=settings.cb_failure_threshold,
        cb_recovery=settings.cb_recovery_timeout,
    )

    vector_store = create_vector_store(settings, embedding_provider)
    retriever = Retriever(
        vector_store=vector_store,
        top_k=settings.rag_top_k,
        similarity_threshold=settings.rag_similarity_threshold,
    )
    answer_cache = AnswerCache(settings.redis_url, ttl=settings.answer_cache_ttl)
    rate_limiter = RateLimiter(
        settings.redis_url,
        max_requests=settings.rate_limit_requests,
        window_seconds=settings.rate_limit_window,
    )
    global_limiter = RateLimiter(
        settings.redis_url,
        max_requests=settings.global_rate_limit_per_minute,
        window_seconds=60,
    )
    database = Database(settings.database_url)
    indexing = IndexingService(
        vector_store=vector_store,
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
    )
    conversation = ConversationService(
        llm_client=llm_client,
        retriever=retriever,
        answer_cache=answer_cache,
        database=database,
        fallback_to_llm=settings.rag_fallback_to_llm,
        min_score_for_llm=settings.rag_min_score_for_llm,
    )
    stats = StatsService(
        conversation_service=conversation,
        vector_store=vector_store,
        answer_cache=answer_cache,
        database=database,
        rate_limiter=rate_limiter,
    )

    return BotContext(
        settings=settings,
        conversation=conversation,
        indexing=indexing,
        stats=stats,
        rate_limiter=rate_limiter,
        global_limiter=global_limiter,
        cache=answer_cache,
        database=database,
        embedding_provider=embedding_provider,
        llm=llm_client,
    )


async def _run_index(ctx: BotContext, sources: list[str]) -> int:
    """Индексирует переданные источники и сохраняет метаданные."""
    exit_code = 0
    for source in sources:
        try:
            result = await ctx.indexing.index_source(source)
            await ctx.database.upsert_document(
                result.source, result.doc_type, result.chunks_indexed
            )
            print(
                f"✅ {result.source}: {result.chunks_indexed} чанков "
                f"(replace={result.replaced})"
            )
        except Exception as exc:
            logger.exception("Ошибка индексации %s: %s", source, exc)
            print(f"❌ {source}: {type(exc).__name__}", file=sys.stderr)
            exit_code = 1
    return exit_code


def _configure_console() -> None:
    """Делает вывод CLI устойчивым к непечатаемым символам.

    На Windows консоль может использовать cp1251/cp866, которые не
    кодируют эмодзи. ``errors="replace"`` предотвращает UnicodeEncodeError.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(Exception):  # pragma: no cover - окружение
            reconfigure(errors="replace")


async def _run_reset(ctx: BotContext, *, clear_cache: bool, assume_yes: bool) -> int:
    """Полностью очищает базу знаний, историю запросов и кэш ответов."""
    if not assume_yes:
        print(
            "ВНИМАНИЕ: будут удалены база знаний, история запросов и кэш.\n"
            "Продолжить? [y/N] ",
            end="",
            flush=True,
        )
        try:
            answer = input().strip().lower()
        except EOFError:
            answer = ""
        if answer not in {"y", "yes", "д", "да"}:
            print("Отменено.")
            return 1

    result = await ctx.stats.reset_all(clear_cache=clear_cache)
    db = result.get("db", {})
    print("Очистка завершена:")
    print(f"  - векторных чанков удалено: {result.get('vector_documents', 0)}")
    print(f"  - записей истории удалено: {db.get('queries', 0)}")
    print(f"  - документов удалено: {db.get('documents', 0)}")
    print(f"  - записей кэша удалено: {result.get('cache_removed', 0)}")
    return 0


async def _run_purge(ctx: BotContext) -> int:
    """Удаляет query_log старше PII_RETENTION_DAYS."""
    days = ctx.settings.pii_retention_days
    count = await ctx.database.purge_old_queries(days)
    print(f"✅ Удалено записей старше {days} дн.: {count}")
    return 0


async def _amain(args: argparse.Namespace) -> int:
    settings = build_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)

    if settings.vector_backend == "local":
        vector_db_desc = f"local({settings.vector_store_path})"
    else:
        vector_db_desc = f"ChromaDB({settings.chroma_path})"
    logger.info(
        "Запуск: LLM=GigaChat(%s), embeddings=GigaChat(%s), vector_db=%s",
        settings.gigachat_llm_model,
        settings.gigachat_embedding_model,
        vector_db_desc,
    )

    llm_client = create_llm_client(settings)
    ctx = build_context(settings, llm_client)
    _ensure_data_dirs(settings)
    await ctx.database.init_models()

    try:
        if args.command == "index":
            return await _run_index(ctx, args.sources)
        if args.command == "reset":
            return await _run_reset(
                ctx,
                clear_cache=not args.keep_cache,
                assume_yes=args.yes,
            )
        if args.command == "purge":
            return await _run_purge(ctx)
        await run_bot(ctx)
        return 0
    finally:
        await llm_client.aclose()
        await ctx.database.dispose()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="concierge-bot")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("run", help="запустить Telegram-бота (long polling)")

    index_parser = sub.add_parser("index", help="проиндексировать источники")
    index_parser.add_argument(
        "sources", nargs="+", help="URL или пути к файлам (.txt/.md/.pdf)"
    )

    reset_parser = sub.add_parser(
        "reset", help="очистить базу знаний, историю запросов и кэш"
    )
    reset_parser.add_argument(
        "-y", "--yes", action="store_true", help="не запрашивать подтверждение"
    )
    reset_parser.add_argument(
        "--keep-cache", action="store_true", help="не очищать кэш ответов"
    )

    sub.add_parser("purge", help="удалить query_log старше PII_RETENTION_DAYS")

    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "run"
    return args


def main(argv: list[str] | None = None) -> int:
    """Синхронная точка входа."""
    _configure_console()
    args = _parse_args(argv)
    try:
        return asyncio.run(_amain(args))
    except KeyboardInterrupt:
        logger.info("Остановлено пользователем")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
