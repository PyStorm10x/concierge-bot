"""Тесты фабрики LLM-клиентов."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from concierge_bot.app.config import Settings
from concierge_bot.app.exceptions import LlmConnectionError
from concierge_bot.llm.factory import create_llm_client
from concierge_bot.llm.ollama_client import OllamaClient
from concierge_bot.llm.openai_client import OpenAiClient


class TestCreateLlmClient:
    """Тесты выбора клиента по конфигурации."""

    def test_creates_openai(self, env_values):
        settings = Settings(_env_file=None, **env_values)
        client = create_llm_client(settings)
        assert isinstance(client, OpenAiClient)

    def test_creates_ollama(self, env_values):
        settings = Settings(_env_file=None, **{**env_values, "LLM_PROVIDER": "ollama"})
        client = create_llm_client(settings)
        assert isinstance(client, OllamaClient)

    def test_openai_without_key_raises(self):
        settings = MagicMock()
        settings.llm_provider = "openai"
        settings.openai_api_key = None
        with pytest.raises(LlmConnectionError):
            create_llm_client(settings)

    def test_unknown_provider_raises(self):
        settings = MagicMock()
        settings.llm_provider = "unknown"
        with pytest.raises(LlmConnectionError):
            create_llm_client(settings)
