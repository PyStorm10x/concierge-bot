"""Фабрика LLM-клиентов.

Создаёт нужный клиент на основе конфигурации.
"""

from __future__ import annotations

import logging

from concierge_bot.app.config import Settings
from concierge_bot.app.exceptions import LlmConnectionError
from concierge_bot.llm.base import LlmClient
from concierge_bot.llm.ollama_client import OllamaClient
from concierge_bot.llm.openai_client import OpenAiClient

logger = logging.getLogger(__name__)


def create_llm_client(settings: Settings) -> LlmClient:
    """Создаёт LLM-клиент на основе настроек.

    Args:
        settings: Настройки приложения.

    Returns:
        Инициализированный LLM-клиент.

    Raises:
        LlmConnectionError: Если не удалось создать клиент.
    """
    provider = settings.llm_provider

    if provider == "openai":
        api_key = settings.openai_api_key
        if api_key is None:
            raise LlmConnectionError(
                "LLM_PROVIDER=openai, но OPENAI_API_KEY не установлен"
            )
        logger.info("Создан LLM-клиент: OpenAI (модель=%s)", settings.openai_model)
        return OpenAiClient(
            api_key=api_key.get_secret_value(),
            model=settings.openai_model,
            base_url=settings.openai_base_url,
            retries=3,
        )

    if provider == "ollama":
        logger.info(
            "Создан LLM-клиент: Ollama (модель=%s, url=%s)",
            settings.ollama_model,
            settings.ollama_base_url,
        )
        return OllamaClient(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            timeout=settings.ollama_timeout,
            think=settings.ollama_think,
            retries=2,
        )

    raise LlmConnectionError(
        f"Неизвестный LLM_PROVIDER: {provider}. Ожидалось: openai | ollama"
    )
