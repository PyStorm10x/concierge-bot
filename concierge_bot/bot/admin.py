"""Админ-панель бота: загрузка документов, статистика, очистка кэша.

Все обработчики защищены фильтром IsAdmin (устанавливается в create_dispatcher).
"""

from __future__ import annotations

import logging
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import Message

from concierge_bot.bot.context import BotContext
from concierge_bot.bot.validation import validate_upload

logger = logging.getLogger(__name__)

router = Router(name="admin")

ADMIN_HELP = (
    "Админ-команды:\n"
    "/stats — статистика запросов и базы знаний\n"
    "/documents — список проиндексированных документов\n"
    "/index <url|путь> — проиндексировать источник\n"
    "/reindex — переиндексировать все документы из БД\n"
    "/clearcache — очистить кэш ответов\n"
    "/reset — очистить базу знаний, историю запросов и кэш\n"
    "Отправьте файл (.txt/.md/.pdf) — он будет проиндексирован."
)


@router.message(Command("admin"))
async def cmd_admin(message: Message, ctx: BotContext) -> None:
    """Показать список админ-команд."""
    await message.answer(ADMIN_HELP)


@router.message(Command("stats"))
async def cmd_stats(message: Message, ctx: BotContext) -> None:
    """Статистика запросов, режимов ответа и базы знаний."""
    stats = await ctx.stats.get_admin_stats()
    db = stats.get("db", {})
    lines = [
        "📊 Статистика",
        f"Запросов (сессия): {stats.get('total_queries', 0)}",
        f"• ответов по базе: {stats.get('kb_answers', 0)} "
        f"(с оговоркой: {stats.get('kb_weak_answers', 0)})",
        f"• свободных ответов ИИ: {stats.get('llm_answers', 0)}",
        f"• передано оператору: {stats.get('operator_fallbacks', 0)}",
        f"Кэш-хиты (сессия): {stats.get('cache_hits', 0)}",
        f"Документов в векторной БД: {stats.get('documents_in_vector_db', -1)}",
    ]
    if db:
        lines.append(
            f"Всего запросов в БД: {db.get('total_queries', 0)} "
            f"(fallback {db.get('fallback_rate', 0.0)}%)"
        )
    if stats.get("rate_limiter_degraded"):
        lines.append("⚠️ Rate limiter: DEGRADED (Redis недоступен)")
    await message.answer("\n".join(lines))


@router.message(Command("documents"))
async def cmd_documents(message: Message, ctx: BotContext) -> None:
    """Список проиндексированных документов."""
    documents = await ctx.database.list_documents()
    if not documents:
        await message.answer("База знаний пуста.")
        return
    lines = ["📚 Документы в базе знаний:"]
    for doc in documents:
        lines.append(f"• {doc['source']} — {doc['chunks']} чанков ({doc['doc_type']})")
    await message.answer("\n".join(lines))


@router.message(Command("clearcache"))
async def cmd_clearcache(message: Message, ctx: BotContext) -> None:
    """Очистка кэша ответов."""
    admin_id = message.from_user.id if message.from_user else 0
    try:
        removed = await ctx.stats.clear_cache()
    except Exception as exc:
        await ctx.database.log_audit(
            admin_id, "clearcache", f"{type(exc).__name__}: {exc}"[:1000], "error"
        )
        logger.exception("clearcache failed: %s", exc)
        await message.answer("❌ Ошибка при очистке кэша. Детали в логах.")
        return
    await ctx.database.log_audit(admin_id, "clearcache", "", "ok")
    await message.answer(f"🧹 Кэш очищен. Удалено записей: {removed}")


@router.message(Command("reset"))
async def cmd_reset(message: Message, ctx: BotContext) -> None:
    """Полная очистка базы знаний, истории запросов и кэша."""
    admin_id = message.from_user.id if message.from_user else 0
    try:
        result = await ctx.stats.reset_all()
    except Exception as exc:
        await ctx.database.log_audit(
            admin_id, "reset", f"{type(exc).__name__}: {exc}"[:1000], "error"
        )
        logger.exception("reset failed: %s", exc)
        await message.answer("❌ Ошибка при очистке. Детали в логах.")
        return
    await ctx.database.log_audit(admin_id, "reset", "", "ok")
    db = result.get("db", {})
    await message.answer(
        "🧹 Очистка завершена:\n"
        f"• векторных чанков удалено: {result.get('vector_documents', 0)}\n"
        f"• записей истории удалено: {db.get('queries', 0)}\n"
        f"• документов удалено: {db.get('documents', 0)}\n"
        f"• записей кэша удалено: {result.get('cache_removed', 0)}"
    )


@router.message(Command("index"))
async def cmd_index(message: Message, ctx: BotContext) -> None:
    """Индексация источника: /index <url|путь>."""
    admin_id = message.from_user.id if message.from_user else 0
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /index <url|путь>")
        return
    source = parts[1].strip()
    await message.answer(f"⏳ Индексирую: {source}")
    try:
        result = await ctx.indexing.index_source(source)
    except Exception as exc:
        await ctx.database.log_audit(
            admin_id, "index", f"{source}: {type(exc).__name__}: {exc}"[:1000], "error"
        )
        logger.exception("Ошибка индексации %s: %s", source, exc)
        await message.answer("❌ Не удалось проиндексировать. Детали в логах.")
        return
    await ctx.database.log_audit(admin_id, "index", source, "ok")
    await ctx.database.upsert_document(
        result.source, result.doc_type, result.chunks_indexed
    )
    await message.answer(
        f"✅ Готово: {result.chunks_indexed} чанков (replace={result.replaced})"
    )


@router.message(Command("reindex"))
async def cmd_reindex(message: Message, ctx: BotContext) -> None:
    """Переиндексация всех документов, известных БД."""
    admin_id = message.from_user.id if message.from_user else 0
    documents = await ctx.database.list_documents()
    if not documents:
        await message.answer("Нет документов для переиндексации.")
        return
    await message.answer(f"⏳ Переиндексирую {len(documents)} документ(ов)...")
    ok, failed = 0, 0
    errors: list[str] = []
    for doc in documents:
        try:
            result = await ctx.indexing.index_source(doc["source"], replace=True)
            await ctx.database.upsert_document(
                result.source, result.doc_type, result.chunks_indexed
            )
            ok += 1
        except Exception as exc:
            logger.warning("Не удалось переиндексировать %s: %s", doc["source"], exc)
            errors.append(f"{doc['source']}: {type(exc).__name__}")
            failed += 1
    audit_result = "ok" if failed == 0 else "error"
    await ctx.database.log_audit(
        admin_id,
        "reindex",
        f"ok={ok}, failed={failed}; " + "; ".join(errors)[:1000],
        audit_result,
    )
    await message.answer(f"✅ Переиндексация завершена: ok={ok}, ошибок={failed}")


@router.message(F.document)
async def handle_document(message: Message, ctx: BotContext, bot: Bot) -> None:
    """Загрузка и индексация файла (.txt/.md/.pdf)."""
    admin_id = message.from_user.id if message.from_user else 0
    document = message.document
    if document is None or document.file_name is None:
        return

    err = validate_upload(
        document.file_name,
        document.file_size,
        document.mime_type,
        ctx.settings.max_upload_size_mb,
    )
    if err:
        await message.answer(f"❌ {err}")
        return

    upload_dir = Path(ctx.settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    destination = upload_dir / Path(document.file_name).name

    try:
        await bot.download(document, destination=destination)
    except Exception as exc:
        await ctx.database.log_audit(
            admin_id,
            "upload",
            f"{destination.name}: {type(exc).__name__}"[:1000],
            "error",
        )
        logger.exception("Ошибка скачивания файла: %s", exc)
        await message.answer("❌ Не удалось скачать файл. Детали в логах.")
        return

    await message.answer(f"⏳ Индексирую файл: {destination.name}")
    try:
        result = await ctx.indexing.index_source(str(destination))
    except Exception as exc:
        await ctx.database.log_audit(
            admin_id,
            "upload",
            f"{destination.name}: {type(exc).__name__}: {exc}"[:1000],
            "error",
        )
        logger.exception("Ошибка индексации файла: %s", exc)
        await message.answer("❌ Не удалось проиндексировать. Детали в логах.")
        return

    await ctx.database.log_audit(admin_id, "upload", destination.name, "ok")
    await ctx.database.upsert_document(
        result.source, result.doc_type, result.chunks_indexed
    )
    await message.answer(f"✅ Файл проиндексирован: {result.chunks_indexed} чанков")
