"""Общая OAuth2-аутентификация GigaChat API.

Используется и LLM-клиентом (``GigaChatClient``), и провайдером эмбеддингов
(``GigaChatEmbeddingProvider``).

Запрос токена:
    POST {auth_url}
    Authorization: Basic <credentials>
    Content-Type: application/x-www-form-urlencoded
    Accept: application/json
    RqUID: <uuid4>
    scope=<scope>&grant_type=client_credentials

``credentials`` — уже base64(client_id:client_secret) из личного кабинета
GigaChat (без повторного кодирования).
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

import httpx

from concierge_bot.app.exceptions import GigaChatAuthError

logger = logging.getLogger(__name__)


class GigaChatAuth:
    """Получает и кэширует OAuth2 access_token GigaChat."""

    # Запасной TTL токена, если API не вернул expires_at (секунды).
    DEFAULT_TOKEN_TTL = 25 * 60
    # Обновляем токен за 30 секунд до истечения.
    TOKEN_REFRESH_MARGIN = 30.0

    def __init__(
        self,
        credentials: str,
        scope: str = "GIGACHAT_API_PERS",
        auth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        *,
        timeout: float = 30.0,
        verify_ssl: bool = True,
    ) -> None:
        self._credentials = credentials
        self._scope = scope
        self._auth_url = auth_url
        self._timeout = timeout
        self._verify_ssl = verify_ssl
        self._access_token: str | None = None
        self._expires_at: float = 0.0
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout, verify=self._verify_ssl
            )
        return self._client

    def _is_token_valid(self) -> bool:
        """Проверяет, что токен есть и не истёк (с учётом запаса)."""
        if self._access_token is None:
            return False
        return time.time() < self._expires_at - self.TOKEN_REFRESH_MARGIN

    async def get_token(self, *, force_refresh: bool = False) -> str:
        """Возвращает действующий access_token (при необходимости запрашивает новый)."""
        if not force_refresh and self._is_token_valid():
            assert self._access_token is not None
            return self._access_token
        return await self._fetch_token()

    def invalidate(self) -> None:
        """Сбрасывает кэшированный токен (например, после HTTP 401)."""
        self._access_token = None
        self._expires_at = 0.0

    async def _fetch_token(self) -> str:
        """Запрашивает новый access_token и сохраняет его срок действия."""
        client = self._get_client()
        try:
            response = await client.post(
                self._auth_url,
                headers={
                    "Authorization": f"Basic {self._credentials}",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                    "RqUID": str(uuid.uuid4()),
                },
                data={"scope": self._scope, "grant_type": "client_credentials"},
            )
        except httpx.HTTPError as exc:
            raise GigaChatAuthError(f"GigaChat OAuth недоступен: {exc}") from exc

        if response.status_code != 200:
            raise GigaChatAuthError(
                f"GigaChat OAuth вернул HTTP {response.status_code}"
            )

        try:
            data: dict[str, Any] = response.json()
        except ValueError as exc:
            raise GigaChatAuthError("GigaChat OAuth вернул некорректный JSON") from exc

        token = data.get("access_token")
        if not token:
            raise GigaChatAuthError("GigaChat OAuth не вернул access_token")

        expires_at = data.get("expires_at")
        if isinstance(expires_at, (int, float)) and expires_at > 0:
            # expires_at — Unix time в миллисекундах.
            self._expires_at = float(expires_at) / 1000.0
        else:
            self._expires_at = time.time() + self.DEFAULT_TOKEN_TTL

        self._access_token = str(token)
        logger.debug("Получен новый access_token GigaChat")
        return self._access_token

    async def aclose(self) -> None:
        """Закрывает HTTP-клиент."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
