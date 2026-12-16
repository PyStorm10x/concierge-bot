"""Доменные исключения RAG-ассистента."""

from __future__ import annotations


class RagAssistantError(Exception):
    """Базовое исключение приложения."""


# ── LLM ──────────────────────────────────────────────────────────


class LlmError(RagAssistantError):
    """Ошибка при вызове LLM."""


class LlmConnectionError(LlmError):
    """Не удалось подключиться к LLM API."""


class LlmRateLimitError(LlmError):
    """Превышен лимит запросов к LLM API."""


class LlmResponseError(LlmError):
    """LLM вернул некорректный ответ."""


class CircuitOpenError(RagAssistantError):
    """Circuit breaker открыт — вызов LLM заблокирован."""


class GigaChatAuthError(RagAssistantError):
    """Не удалось получить OAuth-токен GigaChat."""


# ── Embeddings ───────────────────────────────────────────────────


class EmbeddingError(RagAssistantError):
    """Ошибка при получении эмбеддингов."""


class EmbeddingProviderError(EmbeddingError):
    """Ошибка провайдера эмбеддингов."""


# ── Vector DB ────────────────────────────────────────────────────


class VectorStoreError(RagAssistantError):
    """Ошибка векторной БД."""


class VectorStoreConnectionError(VectorStoreError):
    """Не удалось подключиться к векторной БД."""


# ── Document Loading ─────────────────────────────────────────────


class DocumentLoadError(RagAssistantError):
    """Ошибка загрузки документа."""


class DocumentParseError(DocumentLoadError):
    """Ошибка парсинга документа."""


# ── Telegram ─────────────────────────────────────────────────────


class TelegramError(RagAssistantError):
    """Ошибка при отправке сообщения в Telegram."""


class TelegramRateLimitError(TelegramError):
    """Превышен лимит Telegram API (Flooding)."""


# ── Redis ────────────────────────────────────────────────────────


class RedisError(RagAssistantError):
    """Ошибка при работе с Redis."""
