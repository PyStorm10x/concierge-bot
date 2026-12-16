"""Асинхронный LLM-клиент GigaChat (единственный провайдер).

Использует OAuth2-аутентификацию через ``GigaChatAuth``, circuit breaker
для graceful degradation и явные разделители контекста.
"""

from __future__ import annotations

import logging
import time
from typing import Any, cast

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from concierge_bot.app.exceptions import (
    CircuitOpenError,
    GigaChatAuthError,
    LlmConnectionError,
    LlmRateLimitError,
    LlmResponseError,
)
from concierge_bot.app.metrics import LLM_RETRIES_TOTAL
from concierge_bot.llm.base import CircuitBreaker, LlmClient
from concierge_bot.llm.gigachat_auth import GigaChatAuth
from concierge_bot.rag.prompt import SYSTEM_PROMPT

logger = logging.getLogger(__name__)

# Кэш результата проверки доступности (GET /models), секунды.
_AVAILABILITY_CACHE_TTL = 60.0


class _TokenExpired(Exception):
    """Внутренний маркер: 401 от GigaChat, требуется обновить токен."""


def _on_retry(state: RetryCallState) -> None:
    """Callback tenacity: логирует и учитывает повтор запроса."""
    LLM_RETRIES_TOTAL.labels(reason="connection").inc()
    logger.warning("Повтор запроса к GigaChat (попытка %d)", state.attempt_number)


class GigaChatClient(LlmClient):
    """LLM-клиент GigaChat API (асинхронный)."""

    def __init__(
        self,
        credentials: str,
        scope: str = "GIGACHAT_API_PERS",
        auth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        api_url: str = "https://gigachat.devices.sberbank.ru/api/v1",
        model: str = "GigaChat",
        verify_ssl: bool = True,
        timeout: float = 60.0,
        circuit_breaker_threshold: int = 3,
        circuit_breaker_recovery: float = 600.0,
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
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=circuit_breaker_threshold,
            recovery_timeout=circuit_breaker_recovery,
            name="gigachat-llm",
        )
        self._client: httpx.AsyncClient | None = None
        self._availability_checked_at: float = 0.0
        self._availability_result: bool = False

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout, verify=self._verify_ssl
            )
        return self._client

    @staticmethod
    def _build_user_content(prompt: str, context: str) -> str:
        """Формирует пользовательское сообщение с явными разделителями контекста."""
        if not context:
            return prompt
        return (
            "<<<CONTEXT>>>\n" f"{context}\n" "<<<END_CONTEXT>>>\n\n" f"Вопрос: {prompt}"
        )

    async def generate(
        self,
        prompt: str,
        context: str = "",
        *,
        system_prompt: str | None = None,
    ) -> str:
        """Генерирует ответ через GigaChat Chat Completions API."""
        messages = [
            {"role": "system", "content": system_prompt or SYSTEM_PROMPT},
            {"role": "user", "content": self._build_user_content(prompt, context)},
        ]
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.2,
        }

        async def _do_request() -> str:
            return await self._request_chat(payload)

        try:
            return cast(str, await self._circuit_breaker.call(_do_request))
        except (
            CircuitOpenError,
            LlmConnectionError,
            LlmRateLimitError,
            LlmResponseError,
        ):
            raise
        except Exception as exc:
            logger.error("Ошибка генерации ответа GigaChat: %s", exc)
            raise LlmConnectionError(
                f"Не удалось получить ответ GigaChat: {exc}"
            ) from exc

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=10, jitter=1),
        retry=retry_if_exception_type(LlmConnectionError),
        reraise=True,
        before_sleep=_on_retry,
    )
    async def _request_with_retry(
        self, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        """HTTP-запрос с retry на connection errors и 5xx.

        Не ретраит 401 (обновление токена — отдельная логика) и 429/4xx.
        """
        client = self._get_client()
        try:
            response = await client.request(method, f"{self._api_url}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise LlmConnectionError(f"GigaChat HTTP error: {exc}") from exc

        status = response.status_code
        if status == 401:
            raise _TokenExpired
        if status == 429:
            raise LlmRateLimitError(
                f"GigaChat API вернул HTTP 429 (rate limit): {response.text[:200]}"
            )
        if status >= 500:
            raise LlmConnectionError(
                f"GigaChat API вернул HTTP {status}: {response.text[:200]}"
            )
        if 400 <= status < 500:
            raise LlmResponseError(
                f"GigaChat API вернул HTTP {status}: {response.text[:200]}"
            )
        return response

    async def _request_chat(self, payload: dict[str, Any]) -> str:
        """Выполняет запрос к chat/completions с обновлением токена на 401."""
        for attempt in range(2):
            try:
                token = await self._auth.get_token()
            except GigaChatAuthError as exc:
                raise LlmConnectionError(str(exc)) from exc

            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            try:
                response = await self._request_with_retry(
                    "POST", "/chat/completions", headers=headers, json=payload
                )
            except _TokenExpired:
                if attempt == 1:
                    raise LlmConnectionError(
                        "GigaChat API: 401 после обновления токена"
                    ) from None
                self._auth.invalidate()
                continue

            return self._parse_chat_response(response)

        raise LlmConnectionError("GigaChat API: не удалось авторизоваться")

    @staticmethod
    def _parse_chat_response(response: httpx.Response) -> str:
        try:
            data: dict[str, Any] = response.json()
        except ValueError as exc:
            raise LlmResponseError("GigaChat API вернул некорректный JSON") from exc
        return GigaChatClient._extract_answer(data)

    @staticmethod
    def _extract_answer(data: dict[str, Any]) -> str:
        """Извлекает ответ из JSON-ответа GigaChat."""
        choices = data.get("choices")
        if not choices:
            raise LlmResponseError("Ответ GigaChat не содержит choices")

        message = choices[0].get("message", {})
        content = message.get("content")
        if not content:
            raise LlmResponseError("Ответ GigaChat не содержит content")

        return str(content).strip()

    async def _fetch_models(self, token: str) -> httpx.Response:
        client = self._get_client()
        return await client.get(
            f"{self._api_url}/models",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            },
        )

    async def is_available(self) -> bool:
        """Проверяет доступность GigaChat API (GET /models, кэш 60 секунд)."""
        now = time.monotonic()
        if now - self._availability_checked_at < _AVAILABILITY_CACHE_TTL:
            return self._availability_result

        try:
            token = await self._auth.get_token()
            response = await self._fetch_models(token)
            if response.status_code == 401:
                self._auth.invalidate()
                token = await self._auth.get_token(force_refresh=True)
                response = await self._fetch_models(token)
            result = response.status_code == 200
        except Exception as exc:
            logger.debug("GigaChat недоступен: %s", exc)
            result = False

        self._availability_checked_at = now
        self._availability_result = result
        return result

    async def aclose(self) -> None:
        """Закрывает асинхронные HTTP-сессии."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        await self._auth.aclose()

    async def __aenter__(self) -> GigaChatClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
