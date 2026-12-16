"""Общий контекст бота: внедряемые зависимости для обработчиков."""

from __future__ import annotations

from dataclasses import dataclass

from support_bot.app.config import Settings
from support_bot.rag.embeddings import EmbeddingProvider
from support_bot.rag.indexing import IndexingService
from support_bot.services.cache import AnswerCache, RateLimiter
from support_bot.services.conversation import ConversationService
from support_bot.services.stats import StatsService
from support_bot.storage.repository import Database


@dataclass(slots=True)
class BotContext:
    """Контейнер зависимостей, передаваемый в обработчики aiogram."""

    settings: Settings
    conversation: ConversationService
    indexing: IndexingService
    stats: StatsService
    rate_limiter: RateLimiter
    cache: AnswerCache
    database: Database
    embedding_provider: EmbeddingProvider
