"""Тесты обработчиков бота и фильтра администратора."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from concierge_bot.bot import admin, handlers
from concierge_bot.bot.filters import IsAdmin
from concierge_bot.services.conversation import AnswerResult


def _make_ctx(
    rate_allowed: bool = True,
    result: AnswerResult | None = None,
    global_allowed: bool = True,
):
    ctx = MagicMock()
    ctx.settings = SimpleNamespace(
        telegram_admin_id=123456789, max_question_length=2000
    )
    ctx.rate_limiter = MagicMock()
    ctx.rate_limiter.is_allowed = AsyncMock(return_value=rate_allowed)
    ctx.global_limiter = MagicMock()
    ctx.global_limiter.check_global = AsyncMock(return_value=global_allowed)
    ctx.conversation = MagicMock()
    ctx.conversation.process = AsyncMock(return_value=result)
    return ctx


def _make_message(text: str = "вопрос", uid: int = 1):
    message = MagicMock()
    message.from_user = SimpleNamespace(id=uid, username="user")
    message.text = text
    message.answer = AsyncMock()
    return message


def _make_bot():
    bot = MagicMock()
    bot.send_message = AsyncMock()
    return bot


class TestUserHandlers:
    """Тесты пользовательских обработчиков."""

    @pytest.mark.asyncio
    async def test_rate_limited(self):
        ctx = _make_ctx(rate_allowed=False)
        message = _make_message()
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        message.answer.assert_awaited_once()
        ctx.conversation.process.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_question_too_long_rejected(self):
        ctx = _make_ctx()
        message = _make_message(text="а" * 2001)
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        message.answer.assert_awaited_once()
        assert "слишком длинный" in message.answer.call_args[0][0]
        ctx.conversation.process.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_question_max_length_accepted(self):
        result = AnswerResult(
            answer="Ответ",
            has_context=True,
            from_cache=False,
            fallback=False,
            sources=[],
        )
        ctx = _make_ctx(result=result)
        message = _make_message(text="а" * 2000)
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        ctx.conversation.process.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_global_rate_limited(self):
        ctx = _make_ctx(global_allowed=False)
        message = _make_message()
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        message.answer.assert_awaited_once()
        assert "перегружен" in message.answer.call_args[0][0]
        ctx.conversation.process.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_successful_answer(self):
        result = AnswerResult(
            answer="Ответ",
            has_context=True,
            from_cache=False,
            fallback=False,
            sources=["doc.txt"],
        )
        ctx = _make_ctx(result=result)
        message = _make_message()
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        # Теперь ответ отправляется с parse_mode и reply_markup
        call_args, call_kwargs = message.answer.call_args
        assert "Ответ" in call_args[0]
        assert call_kwargs["parse_mode"] == "HTML"
        assert call_kwargs["reply_markup"] is not None
        bot.send_message.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_fallback_notifies_admin(self):
        result = AnswerResult(
            answer="Не знаю",
            has_context=False,
            from_cache=False,
            fallback=True,
            sources=[],
        )
        ctx = _make_ctx(result=result)
        message = _make_message()
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        call_args, call_kwargs = message.answer.call_args
        assert "Не знаю" in call_args[0]
        # Без fallback — клавиатура источников не нужна
        assert call_kwargs["reply_markup"] is None
        bot.send_message.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_error_is_handled(self):
        ctx = _make_ctx()
        ctx.conversation.process = AsyncMock(side_effect=RuntimeError("boom"))
        message = _make_message()
        bot = _make_bot()

        await handlers.handle_question(message, ctx, bot)

        message.answer.assert_awaited_once()
        bot.send_message.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_start_command(self):
        ctx = _make_ctx()
        message = _make_message()
        await handlers.cmd_start(message, ctx)
        message.answer.assert_awaited_once()


class TestAdminHandlers:
    """Тесты админ-обработчиков очистки."""

    @pytest.mark.asyncio
    async def test_clearcache(self):
        ctx = MagicMock()
        ctx.stats = MagicMock()
        ctx.stats.clear_cache = AsyncMock(return_value=5)
        ctx.database = MagicMock()
        ctx.database.log_audit = AsyncMock()
        message = _make_message()

        await admin.cmd_clearcache(message, ctx)

        message.answer.assert_awaited_once()
        ctx.database.log_audit.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_reset(self):
        ctx = MagicMock()
        ctx.stats = MagicMock()
        ctx.stats.reset_all = AsyncMock(
            return_value={
                "vector_documents": 4,
                "db": {"queries": 2, "documents": 1},
                "cache_removed": 3,
            }
        )
        ctx.database = MagicMock()
        ctx.database.log_audit = AsyncMock()
        message = _make_message()

        await admin.cmd_reset(message, ctx)

        message.answer.assert_awaited_once()
        ctx.stats.reset_all.assert_awaited_once()
        ctx.database.log_audit.assert_awaited_once()


class TestIsAdminFilter:
    """Тесты фильтра администратора."""

    @pytest.mark.asyncio
    async def test_admin_allowed(self):
        filt = IsAdmin(123)
        assert await filt(_make_message(uid=123)) is True

    @pytest.mark.asyncio
    async def test_non_admin_denied(self):
        filt = IsAdmin(123)
        assert await filt(_make_message(uid=999)) is False
