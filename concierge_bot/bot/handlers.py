"""Пользовательские обработчики бота поддержки."""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from concierge_bot.app.correlation import new_correlation_id
from concierge_bot.bot.context import BotContext
from concierge_bot.bot.formatter import FormattedAnswer, format_answer

logger = logging.getLogger(__name__)

router = Router(name="user")

GREETING = (
    "Здравствуйте! Я ассистент поддержки. Задайте вопрос, и я постараюсь "
    "ответить на основе базы знаний. Если информации не найдётся — передам "
    "ваш вопрос оператору."
)

RATE_LIMIT_MESSAGE = (
    "Слишком много запросов. Пожалуйста, подождите минуту и попробуйте снова."
)

GLOBAL_RATE_LIMIT_MESSAGE = "Сервис временно перегружен. Попробуйте через минуту."


@router.message(CommandStart())
async def cmd_start(message: Message, ctx: BotContext) -> None:
    """Приветствие."""
    await message.answer(GREETING)


@router.message(Command("help"))
async def cmd_help(message: Message, ctx: BotContext) -> None:
    """Справка."""
    await message.answer(
        "Просто напишите свой вопрос обычным сообщением. "
        "Я отвечу на основе базы знаний или передам вопрос оператору."
    )


@router.message(F.text)
async def handle_question(message: Message, ctx: BotContext, bot: Bot) -> None:
    """Основной обработчик вопросов: rate limit → RAG → ответ."""
    user = message.from_user
    user_id = str(user.id) if user else "unknown"

    if not await ctx.rate_limiter.is_allowed(user_id):
        await message.answer(RATE_LIMIT_MESSAGE)
        return

    question = (message.text or "").strip()
    if not question:
        return

    if len(question) > ctx.settings.max_question_length:
        await message.answer(
            f"Вопрос слишком длинный (макс {ctx.settings.max_question_length} "
            f"символов). Пожалуйста, сократите."
        )
        return

    if not await ctx.global_limiter.check_global():
        await message.answer(GLOBAL_RATE_LIMIT_MESSAGE)
        return

    new_correlation_id()

    try:
        result = await ctx.conversation.process(user_id, question)
    except Exception as exc:  # pragma: no cover - защитная сетка
        logger.exception("Ошибка обработки вопроса: %s", exc)
        await message.answer(
            "Извините, произошла техническая ошибка. Передаю вопрос оператору."
        )
        await _notify_admin(message, ctx, bot, question)
        return

    formatted = format_answer(
        result.answer,
        sources=result.sources,
        has_context=result.has_context,
        from_cache=result.from_cache,
        fallback=result.fallback,
        answer_source=result.answer_source,
    )
    await _send_formatted(message, formatted)

    if result.fallback:
        await _notify_admin(message, ctx, bot, question)


async def _send_formatted(message: Message, formatted: FormattedAnswer) -> None:
    """Отправляет ответ; при ошибке разметки повторяет как обычный текст.

    Telegram строго валидирует HTML. Если разметку не удалось корректно
    преобразовать, сообщение всё равно дойдёт до пользователя — без
    ``parse_mode``.
    """
    try:
        await message.answer(
            formatted.text,
            parse_mode=formatted.parse_mode,
            reply_markup=formatted.keyboard,
        )
    except TelegramBadRequest as exc:
        logger.warning(
            "Не удалось отправить ответ с разметкой (%s), отправляю как текст",
            exc,
        )
        await message.answer(
            formatted.text,
            parse_mode=None,
            reply_markup=formatted.keyboard,
        )


async def _notify_admin(
    message: Message, ctx: BotContext, bot: Bot, question: str
) -> None:
    """Уведомляет оператора о вопросе, на который не нашлось ответа."""
    user = message.from_user
    username = f"@{user.username}" if user and user.username else "без username"
    user_id = user.id if user else "unknown"
    try:
        await bot.send_message(
            ctx.settings.telegram_admin_id,
            "🔔 Вопрос без ответа в базе знаний\n"
            f"От: {username} (id={user_id})\n"
            f"Вопрос: {question}",
        )
    except Exception as exc:  # pragma: no cover
        logger.warning("Не удалось уведомить оператора: %s", exc)
