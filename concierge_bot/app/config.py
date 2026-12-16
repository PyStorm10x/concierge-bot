"""Конфигурация приложения на основе переменных окружения.

Поддерживает переключение между:
- LLM: OpenAI / Ollama
- Embeddings: GigaChat / local (sentence-transformers)
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Константы для валидации
LLM_PROVIDERS = ("openai", "ollama")
EMBEDDING_PROVIDERS = ("gigachat", "local")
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

    # ── LLM ───────────────────────────────────────────────────────
    llm_provider: Literal["openai", "ollama"] = "openai"

    # OpenAI
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str | None = None  # Для совместимых прокси

    # Ollama
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    ollama_timeout: float = Field(default=60.0, gt=0, le=300)
    # Thinking-модели (qwen3 и др.) тратят лимит токенов на «размышления»
    # и могут вернуть пустой ответ. Для бота поддержки thinking отключён.
    ollama_think: bool = False

    # Circuit breaker
    cb_failure_threshold: int = Field(default=3, ge=1)
    cb_recovery_timeout: float = Field(default=600.0, gt=0)  # 10 минут

    # ── Embeddings ────────────────────────────────────────────────
    embedding_provider: Literal["gigachat", "local"] = "gigachat"

    # GigaChat
    gigachat_api_key: SecretStr | None = None
    gigachat_model: str = "Embeddings"
    gigachat_verify_ssl: bool = True

    # Local embeddings
    local_embedding_model: str = (
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    )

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
        """Проверяет, что API-ключи установлены для выбранного провайдера."""
        if self.llm_provider == "openai" and (
            self.openai_api_key is None
            or not self.openai_api_key.get_secret_value().strip()
        ):
            raise ValueError("LLM_PROVIDER=openai, но OPENAI_API_KEY не установлен")
        if self.embedding_provider == "gigachat" and (
            self.gigachat_api_key is None
            or not self.gigachat_api_key.get_secret_value().strip()
        ):
            raise ValueError(
                "EMBEDDING_PROVIDER=gigachat, но GIGACHAT_API_KEY не установлен"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Возвращает единственный экземпляр настроек (кэшированный)."""
    return Settings()  # type: ignore[call-arg]
