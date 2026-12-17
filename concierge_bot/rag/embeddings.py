"""Асинхронный протокол и реализации эмбеддингов.

Поддерживаемые провайдеры:
- local — fastembed (по умолчанию; дёшево, офлайн, приватность);
- gigachat — облачный GigaChat API (опция; OAuth через ``GigaChatAuth``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Protocol, cast

import httpx

from concierge_bot.app.exceptions import (
    EmbeddingProviderError,
    GigaChatAuthError,
)
from concierge_bot.llm.base import CircuitBreaker
from concierge_bot.llm.gigachat_auth import GigaChatAuth

if TYPE_CHECKING:
    from concierge_bot.app.config import Settings

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    """Интерфейс провайдера эмбеддингов."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Получает эмбеддинги для списка текстов.

        Args:
            texts: Список текстов для векторизации.

        Returns:
            Список векторов (списков float).

        Raises:
            EmbeddingProviderError: Если провайдер недоступен.
        """
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Получает эмбеддинг поискового запроса.

        По умолчанию — ``embed([text])[0]`` (симметричная модель).
        """
        return (await self.embed([text]))[0]

    @property
    def dimension(self) -> int:
        """Размерность эмбеддингов."""
        ...


def _apply_prefix(texts: list[str], prefix: str) -> list[str]:
    """Добавляет префикс к каждому тексту (чистая функция)."""
    return [f"{prefix}{text}" for text in texts]


class GigaChatEmbeddingProvider:
    """Провайдер эмбеддингов через GigaChat API (Сбер).

    Использует общий OAuth2-клиент ``GigaChatAuth``. Модель: Embeddings.
    Токен кэшируется и обновляется принудительно при HTTP 401 с одной
    повторной попыткой.
    """

    # Размерность GigaChat Embeddings.
    DIMENSION = 1536

    def __init__(
        self,
        credentials: str,
        scope: str = "GIGACHAT_API_PERS",
        auth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        api_url: str = "https://gigachat.devices.sberbank.ru/api/v1",
        model: str = "Embeddings",
        verify_ssl: bool = True,
        timeout: float = 30.0,
        cb_threshold: int = 3,
        cb_recovery: float = 600.0,
    ) -> None:
        self._api_url = api_url.rstrip("/")
        self._model = model
        self._verify_ssl = verify_ssl
        self._timeout = timeout
        self._auth = GigaChatAuth(
            credentials=credentials,
            scope=scope,
            auth_url=auth_url,
            timeout=timeout,
            verify_ssl=verify_ssl,
        )
        self._breaker = CircuitBreaker(
            failure_threshold=cb_threshold,
            recovery_timeout=cb_recovery,
            name="gigachat-embeddings",
        )
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout, verify=self._verify_ssl
            )
        return self._client

    async def _post_embeddings(self, token: str, texts: list[str]) -> httpx.Response:
        client = self._get_client()
        return await client.post(
            f"{self._api_url}/embeddings",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json={"model": self._model, "input": texts},
        )

    @staticmethod
    def _parse_embeddings(response: httpx.Response, expected: int) -> list[list[float]]:
        status = response.status_code
        if status != 200:
            raise EmbeddingProviderError(f"GigaChat API error: HTTP {status}")
        try:
            data: dict[str, Any] = response.json()
        except ValueError as exc:
            raise EmbeddingProviderError(
                "GigaChat API вернул некорректный JSON"
            ) from exc

        items = data.get("data", [])
        ordered = sorted(items, key=lambda item: item.get("index", 0))
        vectors = [item["embedding"] for item in ordered if "embedding" in item]
        if len(vectors) != expected:
            raise EmbeddingProviderError(
                f"GigaChat вернул {len(vectors)} векторов на {expected} текстов"
            )
        return vectors

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Получает эмбеддинги через GigaChat API (через circuit breaker)."""
        if not texts:
            return []
        result = await self._breaker.call(self._embed_inner, texts)
        return cast(list[list[float]], result)

    async def embed_query(self, text: str) -> list[float]:
        """Эмбеддинг запроса: GigaChat симметричен, префиксы не нужны."""
        return (await self.embed([text]))[0]

    async def _embed_inner(self, texts: list[str]) -> list[list[float]]:
        """Внутренняя логика получения эмбеддингов (с обновлением токена)."""
        try:
            token = await self._auth.get_token()
            response = await self._post_embeddings(token, texts)
            if response.status_code == 401:
                self._auth.invalidate()
                token = await self._auth.get_token(force_refresh=True)
                response = await self._post_embeddings(token, texts)
                if response.status_code == 401:
                    raise EmbeddingProviderError(
                        "GigaChat API: 401 после обновления токена"
                    )
            return self._parse_embeddings(response, len(texts))
        except EmbeddingProviderError:
            raise
        except GigaChatAuthError as exc:
            raise EmbeddingProviderError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise EmbeddingProviderError(
                f"Ошибка получения эмбеддингов GigaChat: {exc}"
            ) from exc
        except Exception as exc:
            raise EmbeddingProviderError(
                f"Ошибка получения эмбеддингов GigaChat: {exc}"
            ) from exc

    @property
    def dimension(self) -> int:
        return self.DIMENSION

    async def aclose(self) -> None:
        """Закрывает HTTP-клиенты провайдера и авторизации."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        await self._auth.aclose()


class LocalEmbeddingProvider:
    """Локальный провайдер эмбеддингов через fastembed.

    Инференс синхронный, поэтому выполняется в отдельном потоке.
    Модель загружается лениво (при первом вызове или ``warmup``).
    """

    # Префиксы асимметричной модели e5 (fastembed их не добавляет сам).
    PASSAGE_PREFIX = "passage: "
    QUERY_PREFIX = "query: "

    def __init__(
        self,
        model_name: str = "intfloat/multilingual-e5-large",
        dimension: int = 1024,
    ) -> None:
        self._model_name = model_name
        self._dimension = dimension
        self._model: Any = None

    def _load_model(self) -> Any:
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:
                raise EmbeddingProviderError(
                    "fastembed не установлен. Установите: pip install fastembed"
                ) from exc
            self._model = TextEmbedding(model_name=self._model_name)
        return self._model

    async def warmup(self) -> None:
        """Заранее загружает модель (скачивание при первом запуске)."""
        await asyncio.to_thread(self._load_model)

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        model = self._load_model()
        embeddings = list(model.embed(texts))
        return [emb.tolist() for emb in embeddings]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Эмбеддинги документов: к каждому тексту добавляется ``passage: ``."""
        if not texts:
            return []
        prefixed = _apply_prefix(texts, self.PASSAGE_PREFIX)
        try:
            return await asyncio.to_thread(self._embed_sync, prefixed)
        except EmbeddingProviderError:
            raise
        except Exception as exc:
            raise EmbeddingProviderError(
                f"Ошибка локальных эмбеддингов: {exc}"
            ) from exc

    async def embed_query(self, text: str) -> list[float]:
        """Эмбеддинг запроса: к тексту добавляется ``query: ``."""
        prefixed = _apply_prefix([text], self.QUERY_PREFIX)
        try:
            vectors = await asyncio.to_thread(self._embed_sync, prefixed)
        except EmbeddingProviderError:
            raise
        except Exception as exc:
            raise EmbeddingProviderError(
                f"Ошибка локальных эмбеддингов: {exc}"
            ) from exc
        return vectors[0]

    @property
    def dimension(self) -> int:
        return self._dimension


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Создаёт провайдера эмбеддингов по настройке ``EMBEDDING_PROVIDER``."""
    if settings.embedding_provider == "gigachat":
        credentials = settings.gigachat_credentials
        if credentials is None:
            raise EmbeddingProviderError(
                "EMBEDDING_PROVIDER=gigachat, но GIGACHAT_CREDENTIALS не установлен"
            )
        logger.info(
            "Создан GigaChat Embedding провайдер (модель=%s)",
            settings.gigachat_embedding_model,
        )
        return GigaChatEmbeddingProvider(
            credentials=credentials.get_secret_value(),
            scope=settings.gigachat_scope,
            auth_url=settings.gigachat_auth_url,
            api_url=settings.gigachat_api_url,
            model=settings.gigachat_embedding_model,
            verify_ssl=settings.gigachat_verify_ssl,
            cb_threshold=settings.cb_failure_threshold,
            cb_recovery=settings.cb_recovery_timeout,
        )

    logger.info(
        "Создан Local Embedding провайдер (модель=%s, dim=%s)",
        settings.embedding_model,
        settings.embedding_dim,
    )
    return LocalEmbeddingProvider(
        model_name=settings.embedding_model,
        dimension=settings.embedding_dim,
    )
