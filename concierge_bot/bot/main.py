"""Сборка и запуск Telegram-бота (aiogram 3, long polling)."""

from __future__ import annotations

import asyncio
import logging
import signal

from aiogram import Bot, Dispatcher

from concierge_bot.bot import admin, handlers
from concierge_bot.bot.context import BotContext
from concierge_bot.bot.filters import IsAdmin

logger = logging.getLogger(__name__)


def create_dispatcher(ctx: BotContext) -> Dispatcher:
    """Создаёт Dispatcher, внедряет контекст и регистрирует роутеры.

    Контекст доступен в обработчиках как аргумент ``ctx`` (workflow data).
    """
    dp = Dispatcher()
    dp["ctx"] = ctx

    # Админ-роутер доступен только администратору
    admin.router.message.filter(IsAdmin(ctx.settings.telegram_admin_id))

    dp.include_router(admin.router)
    dp.include_router(handlers.router)
    return dp


def _install_signal_handlers(stop_event: asyncio.Event) -> None:
    """Ставит обработчики SIGINT/SIGTERM (где поддерживается)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError, ValueError):
            # Windows и некоторые среды не поддерживают add_signal_handler
            logger.debug("Сигнал %s недоступен на этой платформе", sig_name)


async def run_bot(ctx: BotContext) -> None:
    """Запускает polling и корректно завершается по сигналу."""
    bot = Bot(token=ctx.settings.telegram_token.get_secret_value())
    dp = create_dispatcher(ctx)
    # aiogram подставляет bot в обработчики как аргумент `bot`.
    dp["bot"] = bot

    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event)

    polling_task = asyncio.create_task(dp.start_polling(bot))
    stop_task = asyncio.create_task(stop_event.wait())

    logger.info("Бот запущен (long polling)")

    try:
        done, pending = await asyncio.wait(
            {polling_task, stop_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if stop_task in done:
            logger.info("Получен сигнал завершения, останавливаем polling")
            await dp.stop_polling()
        for task in pending:
            task.cancel()
    finally:
        await bot.session.close()
        logger.info("Бот остановлен")
