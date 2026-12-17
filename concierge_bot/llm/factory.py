"""Фабрика LLM-клиентов.

GigaChat — единственный провайдер.
"""

from __future__ import annotations

from concierge_bot.app.config import Settings
from concierge_bot.llm.base import LlmClient
from concierge_bot.llm.gigachat_client import GigaChatClient


def create_llm_client(settings: Settings) -> LlmClient:
    """Создаёт LLM-клиент GigaChat на основе настроек."""
    credentials = settings.gigachat_credentials
    if credentials is None:
        raise ValueError("GIGACHAT_CREDENTIALS не установлен")
    return GigaChatClient(
        credentials=credentials.get_secret_value(),
        scope=settings.gigachat_scope,
        auth_url=settings.gigachat_auth_url,
        api_url=settings.gigachat_api_url,
        model=settings.gigachat_llm_model,
        verify_ssl=settings.gigachat_verify_ssl,
        timeout=settings.gigachat_timeout,
        circuit_breaker_threshold=settings.cb_failure_threshold,
        circuit_breaker_recovery=settings.cb_recovery_timeout,
    )
