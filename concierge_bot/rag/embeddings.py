"""Асинхронный протокол и реализации эмбеддингов.

Поддерживаемые провайдеры:
- GigaChat (Сбер) — облачный, лучшее качество для русского языка
- Local — fastembed (paraphrase-multilingual-MiniLM-L12-v2)

Все провайдеры реализуют единый асинхронный интерфейс ``embed``.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, Protocol

from concierge_bot.app.exceptions import EmbeddingProviderError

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

    @property
    def dimension(self) -> int:
        """Размерность эмбеддингов."""
        ...


class GigaChatEmbeddingProvider:
    """Провайдер эмбеддингов через GigaChat API (Сбер).

    Использует OAuth-токен для аутентификации.
    Модель: Embeddings (GigaChat Embeddings).

    Токен кэшируется и обновляется:
    - заранее по TTL (``expires_at`` из ответа API, иначе запасное значение);
    - принудительно при HTTP 401 с одной повторной попыткой.
    """

    # Размерность GigaChat Embeddings
    DIMENSION = 1536
    OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    API_URL = "https://gigachat.devices.sberbank.ru/api/v3/embeddings"
    # Запасной TTL токена, если API не вернул expires_at (секунды).
    DEFAULT_TOKEN_TTL = 25 * 60
    # Обновляем токен за N секунд до истечения.
    TOKEN_REFRESH_MARGIN = 60

    def __init__(
        self,
        api_key: str,
        model: str = "Embeddings",
        verify_ssl: bool = True,
        timeout: float = 30.0,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._verify_ssl = verify_ssl
        self._timeout = timeout
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    def _is_token_valid(self) -> bool:
        """Проверяет, что токен есть и не истёк (с учётом запаса)."""
        if self._access_token is None:
            return False
        return time.time() < self._token_expires_at - self.TOKEN_REFRESH_MARGIN

    async def _fetch_token(self) -> str:
        """Получает OAuth access_token по API-ключу и сохраняет его TTL."""
        import httpx

        async with httpx.AsyncClient(
            timeout=self._timeout, verify=self._verify_ssl
        ) as client:
            response = await client.post(
                self.OAUTH_URL,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                    "RqUID": uuid.uuid4().hex,
                },
                data={"scope": "GIGACHAT_API_PERS"},
            )
            response.raise_for_status()
            data = response.json()

        token = data.get("access_token", "")
        if not token:
            raise EmbeddingProviderError("GigaChat не вернул access_token")

        expires_at = data.get("expires_at")
        if isinstance(expires_at, (int, float)) and expires_at > 0:
            # GigaChat возвращает expires_at в миллисекундах epoch
            self._token_expires_at = float(expires_at) / 1000.0
        else:
            self._token_expires_at = time.time() + self.DEFAULT_TOKEN_TTL

        self._access_token = str(token)
        return self._access_token

    def _invalidate_token(self) -> None:
        self._access_token = None
        self._token_expires_at = 0.0

    async def _embed_request(self, texts: list[str]) -> list[list[float]]:
        """Выполняет один запрос эмбеддингов (при необходимости обновляя токен)."""
        import httpx

        if not self._is_token_valid():
            await self._fetch_token()

        async with httpx.AsyncClient(
            timeout=self._timeout, verify=self._verify_ssl
        ) as client:
            response = await client.post(
                self.API_URL,
                headers={
                    "Authorization": f"Bearer {self._access_token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json={"model": self._model, "texts": texts},
            )
            response.raise_for_status()
            data = response.json()

        results = data.get("data", [])
        vectors = [item["embedding"] for item in results if "embedding" in item]
        if len(vectors) != len(texts):
            raise EmbeddingProviderError(
                f"GigaChat вернул {len(vectors)} векторов на {len(texts)} текстов"
            )
        return vectors

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Получает эмбеддинги через GigaChat API (с обновлением токена)."""
        import httpx

        if not texts:
            return []

        try:
            return await self._embed_request(texts)
        except httpx.HTTPStatusError as exc:
            # 401 — токен истёк/недействителен: обновляем и повторяем один раз
            if exc.response.status_code == 401:
                self._invalidate_token()
                try:
                    return await self._embed_request(texts)
                except Exception as retry_exc:
                    raise EmbeddingProviderError(
                        f"GigaChat API error после обновления токена: {retry_exc}"
                    ) from retry_exc
            raise EmbeddingProviderError(
                f"GigaChat API error: HTTP {exc.response.status_code}"
            ) from exc
        except EmbeddingProviderError:
            raise
        except Exception as exc:
            raise EmbeddingProviderError(
                f"Ошибка получения эмбеддингов GigaChat: {exc}"
            ) from exc

    @property
    def dimension(self) -> int:
        return self.DIMENSION


class LocalEmbeddingProvider:
    """Локальный провайдер эмбеддингов через fastembed.

    Модель: paraphrase-multilingual-MiniLM-L12-v2 (мультиязычная, русский).
    Инференс синхронный, поэтому выполняется в отдельном потоке.
    """

    DIMENSION = 384

    def __init__(
        self,
        model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    ) -> None:
        self._model_name = model_name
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
        """Заранее загружает модель (скачивание при первом запуске).

        Первый вызов может скачать модель (~240 МБ) с HuggingFace Hub и
        занять несколько минут. Прогрев на старте переносит эту задержку
        с первого пользовательского запроса на запуск процесса.
        """
        await asyncio.to_thread(self._load_model)

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        model = self._load_model()
        embeddings = list(model.embed(texts))
        return [emb.tolist() for emb in embeddings]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Получает эмбеддинги через локальную модель (в отдельном потоке)."""
        if not texts:
            return []
        try:
            return await asyncio.to_thread(self._embed_sync, texts)
        except EmbeddingProviderError:
            raise
        except Exception as exc:
            raise EmbeddingProviderError(
                f"Ошибка локальных эмбеддингов: {exc}"
            ) from exc

    @property
    def dimension(self) -> int:
        return self.DIMENSION


def create_embedding_provider(
    provider: str,
    api_key: str | None = None,
    model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    verify_ssl: bool = True,
) -> EmbeddingProvider:
    """Создаёт провайдера эмбеддингов по конфигурации.

    Args:
        provider: "gigachat" или "local".
        api_key: API-ключ для GigaChat.
        model_name: Название модели для локального режима.
        verify_ssl: Проверять TLS-сертификат (GigaChat использует НУЦ Минцифры).

    Returns:
        Инициализированный EmbeddingProvider.

    Raises:
        EmbeddingProviderError: Если провайдер не поддерживается.
    """
    if provider == "gigachat":
        if not api_key:
            raise EmbeddingProviderError(
                "EMBEDDING_PROVIDER=gigachat, но GIGACHAT_API_KEY не установлен"
            )
        logger.info("Создан GigaChat Embedding провайдер")
        return GigaChatEmbeddingProvider(api_key=api_key, verify_ssl=verify_ssl)

    if provider == "local":
        logger.info("Создан Local Embedding провайдер (модель=%s)", model_name)
        return LocalEmbeddingProvider(model_name=model_name)

    raise EmbeddingProviderError(
        f"Неизвестный EMBEDDING_PROVIDER: {provider}. Ожидалось: gigachat | local"
    )
