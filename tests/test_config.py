"""Тесты конфигурации concierge_bot.

Тесты герметичны: они не зависят от локального файла ``.env``
(передаётся ``_env_file=None``), иначе значения разработчика ломали бы
проверку значений по умолчанию.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

from concierge_bot.app.config import Settings


class TestSettings:
    """Тесты валидации настроек."""

    def test_minimal_settings(self, env_values):
        """Минимальный набор переменных проходит валидацию."""
        settings = Settings(_env_file=None, **env_values)
        assert settings.llm_provider == "openai"
        assert settings.embedding_provider == "gigachat"
        assert settings.rag_top_k == 5
        assert settings.rag_similarity_threshold == 0.7

    def test_custom_llm_provider(self, env_values):
        """Можно переключить на Ollama."""
        settings = Settings(_env_file=None, **{**env_values, "LLM_PROVIDER": "ollama"})
        assert settings.llm_provider == "ollama"
        assert settings.ollama_model == "llama3.1"

    def test_custom_embedding_provider(self, env_values):
        """Можно переключить на локальные эмбеддинги."""
        settings = Settings(
            _env_file=None, **{**env_values, "EMBEDDING_PROVIDER": "local"}
        )
        assert settings.embedding_provider == "local"

    def test_missing_telegram_token_raises(self):
        """Отсутствующий TELEGRAM_TOKEN вызывает ValidationError."""

        class NoEnvSettings(Settings):
            model_config = SettingsConfigDict(env_file=None)

        with pytest.raises(ValidationError):
            NoEnvSettings(
                TELEGRAM_ADMIN_ID="123",
                OPENAI_API_KEY="sk-test",
                GIGACHAT_API_KEY="gc-test",
            )

    def test_missing_openai_key_with_openai_provider(self):
        """OPENAI_API_KEY обязателен при llm_provider=openai."""
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                TELEGRAM_TOKEN="123:ABC",
                TELEGRAM_ADMIN_ID="123",
                GIGACHAT_API_KEY="gc-test",
            )

    def test_admin_id_as_string(self, env_values):
        """TELEGRAM_ADMIN_ID принимает строку с числом."""
        settings = Settings(
            _env_file=None, **{**env_values, "TELEGRAM_ADMIN_ID": "987654321"}
        )
        assert settings.telegram_admin_id == 987654321

    def test_admin_id_as_int(self, env_values):
        """TELEGRAM_ADMIN_ID принимает int."""
        settings = Settings(
            _env_file=None, **{**env_values, "TELEGRAM_ADMIN_ID": 987654321}
        )
        assert settings.telegram_admin_id == 987654321

    def test_admin_id_invalid_raises(self, env_values):
        """TELEGRAM_ADMIN_ID с нечисловым значением вызывает ValidationError."""
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{**env_values, "TELEGRAM_ADMIN_ID": "abc"})

    def test_default_values(self, env_values):
        """Проверка значений по умолчанию."""
        settings = Settings(_env_file=None, **env_values)
        assert settings.rag_chunk_size == 500
        assert settings.rag_chunk_overlap == 50
        assert settings.answer_cache_ttl == 3600
        assert settings.rate_limit_requests == 10
        assert settings.rate_limit_window == 60
        assert settings.log_json is True
        assert settings.chroma_host is None
        assert settings.chroma_port == 8000
        assert settings.upload_dir == Path("./data/uploads")
        assert settings.gigachat_verify_ssl is True
        assert settings.vector_backend == "local"
        assert settings.vector_store_path == Path("./data/local_vectors.json")

    def test_custom_rag_params(self, env_values):
        """Можно настроить RAG-параметры."""
        settings = Settings(
            _env_file=None,
            **{
                **env_values,
                "RAG_TOP_K": "10",
                "RAG_SIMILARITY_THRESHOLD": "0.85",
                "RAG_CHUNK_SIZE": "300",
                "RAG_CHUNK_OVERLAP": "30",
            },
        )
        assert settings.rag_top_k == 10
        assert settings.rag_similarity_threshold == 0.85
        assert settings.rag_chunk_size == 300
        assert settings.rag_chunk_overlap == 30

    def test_chroma_http_mode(self, env_values):
        """Можно включить ChromaDB по HTTP."""
        settings = Settings(
            _env_file=None,
            **{
                **env_values,
                "VECTOR_BACKEND": "chroma",
                "CHROMA_HOST": "chroma",
                "CHROMA_PORT": "8000",
            },
        )
        assert settings.vector_backend == "chroma"
        assert settings.chroma_host == "chroma"
        assert settings.chroma_port == 8000
