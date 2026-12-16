"""Общий контекст бота: внедряемые зависимости для обработчиков."""

from __future__ import annotations

from dataclasses import dataclass

from concierge_bot.app.config import Settings
from concierge_bot.llm.base import LlmClient
from concierge_bot.rag.embeddings import EmbeddingProvider
from concierge_bot.rag.indexing import IndexingService
from concierge_bot.services.cache import AnswerCache, RateLimiter
from concierge_bot.services.conversation import ConversationService
from concierge_bot.services.stats import StatsService
from concierge_bot.storage.repository import Database


@dataclass(slots=True)
class BotContext:
    """Контейнер зависимостей, передаваемый в обработчики aiogram."""

    settings: Settings
    conversation: ConversationService
    indexing: IndexingService
    stats: StatsService
    rate_limiter: RateLimiter
    global_limiter: RateLimiter
    cache: AnswerCache
    database: Database
    embedding_provider: EmbeddingProvider
    llm: LlmClient
