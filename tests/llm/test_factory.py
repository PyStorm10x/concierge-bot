"""Тесты фабрики LLM-клиентов."""

from __future__ import annotations

from concierge_bot.app.config import Settings
from concierge_bot.llm.factory import create_llm_client
from concierge_bot.llm.gigachat_client import GigaChatClient


class TestCreateLlmClient:
    """Тесты создания GigaChat-клиента."""

    def test_creates_gigachat(self, env_values):
        settings = Settings(_env_file=None, **env_values)
        client = create_llm_client(settings)
        assert isinstance(client, GigaChatClient)

