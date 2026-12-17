"""Конфигурация приложения на основе переменных окружения.

LLM — GigaChat; эмбеддинги — локальные (fastembed) или GigaChat (опция).
"""

from __future__ import annotations

import base64
import binascii
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Константы для валидации
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class Settings(BaseSettings):
    """Настройки приложения из переменных окружения и .env.

    Fail-fast валидация: отсутствующий токен роняет процесс на старте.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Telegram ──────────────────────────────────────────────────
    telegram_token: SecretStr
    telegram_admin_id: int = Field(
        description="Telegram ID администратора для панели управления"
    )

    # ── Эмбеддинги ────────────────────────────────────────────────
    # local — fastembed (по умолчанию), gigachat — облачный API.
    embedding_provider: Literal["local", "gigachat"] = "local"
    embedding_model: str = "intfloat/multilingual-e5-large"
    embedding_dim: int = Field(default=1024, ge=1)

    # ── GigaChat (LLM; опционально эмбеддинги) ────────────────────
    # base64(client_id:secret) — копируется из личного кабинета GigaChat.
    gigachat_credentials: SecretStr | None = None
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_auth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    gigachat_api_url: str = "https://gigachat.devices.sberbank.ru/api/v1"
    gigachat_llm_model: str = "GigaChat"
    gigachat_embedding_model: str = "Embeddings"
    gigachat_verify_ssl: bool = True
    gigachat_timeout: float = Field(default=60.0, gt=0, le=300)

    # Circuit breaker
    cb_failure_threshold: int = Field(default=3, ge=1)
    cb_recovery_timeout: float = Field(default=600.0, gt=0)  # 10 минут

    # ── Vector DB ─────────────────────────────────────────────────
    # Если chroma_host задан — используется ChromaDB по HTTP (сервис в compose),
    # иначе — встроенный PersistentClient по пути chroma_path.
    chroma_path: Path = Path("./data/chroma")
    chroma_host: str | None = None
    chroma_port: int = 8000
    # Бэкенд векторного хранилища: local (без нативных зависимостей) | chroma
    vector_backend: Literal["chroma", "local"] = "local"
    vector_store_path: Path = Path("./data/local_vectors.json")
    upload_dir: Path = Path("./data/uploads")
    max_upload_size_mb: int = Field(default=20, ge=1, le=200)
    allowed_extensions: str = ".txt,.md,.pdf"

    # ── RAG ───────────────────────────────────────────────────────
    rag_top_k: int = Field(default=5, ge=1, le=20)
    rag_similarity_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    rag_chunk_size: int = Field(default=500, ge=100)
    rag_chunk_overlap: int = Field(default=50, ge=0)
    # Если база знаний не даёт уверенного ответа — отвечать свободно через LLM
    # (общими знаниями модели) вместо передачи оператору. true/false.
    rag_fallback_to_llm: bool = True
    # Нижний порог схожести (0..1): если лучший чанк ниже него, контекст не
    # используется вовсе (свободный ответ LLM). Между этим порогом и
    # rag_similarity_threshold ответ даётся по базе, но с оговоркой.
    rag_min_score_for_llm: float = Field(default=0.45, ge=0.0, le=1.0)

    # ── Database ──────────────────────────────────────────────────
    database_url: str = Field(
        default="sqlite+aiosqlite:///./data/concierge_bot.db",
        description="URL базы данных (PostgreSQL для продакшена)",
    )

    # ── Redis ─────────────────────────────────────────────────────
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="URL Redis для кэширования ответов и rate limiting",
    )
    answer_cache_ttl: int = Field(default=3600, ge=60, le=86400)  # 1 час по умолчанию

    # ── Logging ───────────────────────────────────────────────────
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = True

    # ── Rate limiting ─────────────────────────────────────────────
    rate_limit_requests: int = Field(default=10, ge=1)
    rate_limit_window: int = Field(default=60, ge=10)  # секунд
    global_rate_limit_per_minute: int = Field(default=120, ge=1)
    max_question_length: int = Field(default=2000, ge=50, le=10000)

    # ── PII retention ─────────────────────────────────────────────
    pii_retention_days: int = Field(default=90, ge=1, le=3650)

    @field_validator("telegram_admin_id", mode="before")
    @classmethod
    def _normalize_admin_id(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("TELEGRAM_ADMIN_ID должен быть целым числом")
        if isinstance(value, str):
            text = value.strip()
            if text and text.lstrip("-").isdigit():
                return int(text)
            raise ValueError("TELEGRAM_ADMIN_ID должен быть целым числом")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_provider_keys(self) -> Settings:
        """Проверяет формат GIGACHAT_CREDENTIALS: base64(client_id:secret).

        Учётные данные необязательны для локальных эмбеддингов (команда
        ``index``), но обязательны при ``EMBEDDING_PROVIDER=gigachat``.
        """
        if self.gigachat_credentials is None:
            if self.embedding_provider == "gigachat":
                raise ValueError(
                    "EMBEDDING_PROVIDER=gigachat, но GIGACHAT_CREDENTIALS не установлен"
                )
            return self
        raw = self.gigachat_credentials.get_secret_value().strip()
        try:
            decoded = base64.b64decode(raw, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
            raise ValueError(
                "GIGACHAT_CREDENTIALS must be base64(client_id:secret)"
            ) from exc
        if ":" not in decoded:
            raise ValueError("GIGACHAT_CREDENTIALS must be base64(client_id:secret)")
        return self


@lru_cache
def get_settings() -> Settings:
    """Возвращает единственный экземпляр настроек (кэшированный)."""
    return Settings()  # type: ignore[call-arg]
