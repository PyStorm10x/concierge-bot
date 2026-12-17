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
        assert settings.rag_top_k == 5
        assert settings.rag_similarity_threshold == 0.7

    def test_missing_telegram_token_raises(self):
        """Отсутствующий TELEGRAM_TOKEN вызывает ValidationError."""

        class NoEnvSettings(Settings):
            model_config = SettingsConfigDict(env_file=None)

        with pytest.raises(ValidationError):
            NoEnvSettings(
                TELEGRAM_ADMIN_ID="123",
                GIGACHAT_CREDENTIALS="Y2xpZW50LWlkOmNsaWVudC1zZWNyZXQ=",
            )

    def test_missing_credentials_allowed_for_local_embeddings(self, env_values):
        """GIGACHAT_CREDENTIALS необязателен для локальных эмбеддингов."""
        values = dict(env_values)
        values.pop("GIGACHAT_CREDENTIALS")
        settings = Settings(_env_file=None, **values)
        assert settings.embedding_provider == "local"
        assert settings.gigachat_credentials is None

    def test_missing_credentials_raises_for_gigachat_embeddings(self, env_values):
        """GIGACHAT_CREDENTIALS обязателен при EMBEDDING_PROVIDER=gigachat."""
        values = dict(env_values)
        values.pop("GIGACHAT_CREDENTIALS")
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                **{**values, "EMBEDDING_PROVIDER": "gigachat"},
            )

    def test_invalid_credentials_not_base64_raises(self, env_values):
        """GIGACHAT_CREDENTIALS должен быть валидным base64."""
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                **{**env_values, "GIGACHAT_CREDENTIALS": "not-base64!!!"},
            )

    def test_credentials_without_colon_raises(self, env_values):
        """Декодированные credentials должны содержать ':'."""
        raw = "Y2xpZW50LWlkLXNlY3JldA=="  # base64("client-id-secret")
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                **{**env_values, "GIGACHAT_CREDENTIALS": raw},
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
        assert settings.global_rate_limit_per_minute == 120
        assert settings.log_json is True
        assert settings.chroma_host is None
        assert settings.chroma_port == 8000
        assert settings.upload_dir == Path("./data/uploads")
        assert settings.gigachat_verify_ssl is True
        assert settings.gigachat_scope == "GIGACHAT_API_PERS"
        assert settings.gigachat_llm_model == "GigaChat"
        assert settings.gigachat_embedding_model == "Embeddings"
        assert settings.gigachat_timeout == 60.0
        assert settings.cb_failure_threshold == 3
        assert settings.cb_recovery_timeout == 600.0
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
