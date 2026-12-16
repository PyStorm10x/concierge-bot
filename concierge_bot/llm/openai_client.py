"""Асинхронный клиент OpenAI для генерации ответов.

Поддерживает:
- OpenAI API (gpt-4o-mini и другие модели)
- Совместимые прокси (OpenRouter, локальные OpenAI-совместимые API)
- Retry с экспоненциальной задержкой (tenacity.AsyncRetrying)
- Circuit breaker для graceful degradation
"""

from __future__ import annotations

import logging
from typing import Any, cast

from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from concierge_bot.app.exceptions import (
    CircuitOpenError,
    LlmConnectionError,
    LlmRateLimitError,
    LlmResponseError,
)
from concierge_bot.llm.base import CircuitBreaker, LlmClient
from concierge_bot.rag.prompt import SYSTEM_PROMPT, build_user_message

logger = logging.getLogger(__name__)

# HTTP-статусы, которые имеет смысл повторить
_RETRYABLE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


class OpenAiClient(LlmClient):
    """LLM-клиент для OpenAI API и совместимых прокси (асинхронный)."""

    DEFAULT_BASE_URL = "https://api.openai.com/v1"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        base_url: str | None = None,
        timeout: float = 30.0,
        retries: int = 3,
    ) -> None:
        self._api_key = api_key
        self._model = model
        # base_url — это КОРЕНЬ API (например, https://api.openai.com/v1),
        # а не полный путь до endpoint. Endpoint дописывается в _request().
        self._base_url = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        self._timeout = timeout
        self._retries = retries
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=3,
            recovery_timeout=600.0,
            name="openai",
        )
        self._httpx: Any = None
        self._client: Any = None

    def _get_httpx(self) -> Any:
        if self._httpx is None:
            import httpx

            self._httpx = httpx
        return self._httpx

    def _get_client(self) -> Any:
        if self._client is None:
            httpx = self._get_httpx()
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    async def generate(
        self,
        prompt: str,
        context: str = "",
        *,
        system_prompt: str | None = None,
    ) -> str:
        """Генерирует ответ через OpenAI Chat Completions API."""
        messages = [
            {"role": "system", "content": system_prompt or SYSTEM_PROMPT},
            {"role": "user", "content": build_user_message(prompt, context)},
        ]

        async def _do_request() -> str:
            return await self._request(messages)

        try:
            return cast(str, await self._circuit_breaker.call(_do_request))
        except CircuitOpenError:
            raise
        except Exception as exc:
            logger.error("Ошибка генерации ответа: %s", exc)
            raise LlmConnectionError(f"Не удалось получить ответ: {exc}") from exc

    async def _request(self, messages: list[dict[str, str]]) -> str:
        """Выполняет асинхронный HTTP-запрос к OpenAI API с retry."""
        httpx = self._get_httpx()
        client = self._get_client()

        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": 1024,
        }

        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._retries),
            wait=wait_exponential(multiplier=0.5, max=8),
            retry=retry_if_exception_type(
                (httpx.TransportError, httpx.HTTPStatusError, LlmRateLimitError)
            ),
            reraise=True,
            before_sleep=self._log_retry,
        )

        async for attempt in retrying:
            with attempt:
                response = await client.post(
                    f"{self._base_url}/chat/completions",
                    json=payload,
                )
                status = response.status_code
                if status == 429:
                    raise LlmRateLimitError(
                        f"OpenAI вернул HTTP 429 (rate limit): {response.text[:200]}"
                    )
                if status in _RETRYABLE_STATUSES:
                    raise httpx.HTTPStatusError(
                        f"HTTP {status}",
                        request=response.request,
                        response=response,
                    )
                if status != 200:
                    raise LlmResponseError(
                        f"Неожиданный ответ API: HTTP {status}: {response.text[:200]}"
                    )
                data: dict[str, Any] = response.json()
                return self._extract_answer(data)

        raise AssertionError("Цикл повторов завершился без результата")

    @staticmethod
    def _extract_answer(data: dict[str, Any]) -> str:
        """Извлекает ответ из JSON-ответа OpenAI."""
        choices = data.get("choices")
        if not choices:
            raise LlmResponseError("Ответ API не содержит choices")

        message = choices[0].get("message", {})
        content = message.get("content")
        if not content:
            raise LlmResponseError("Ответ API не содержит content")

        return str(content.strip())

    @staticmethod
    def _log_retry(state: RetryCallState) -> None:
        logger.warning(
            "Повтор запроса к OpenAI",
            extra={"event": "llm_retry", "attempt": state.attempt_number},
        )

    async def is_available(self) -> bool:
        """Проверяет доступность OpenAI API."""
        try:
            client = self._get_client()
            response = await client.post(
                f"{self._base_url}/chat/completions",
                json={
                    "model": self._model,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 5,
                },
            )
            return bool(response.status_code == 200)
        except Exception as exc:
            logger.debug("OpenAI недоступен: %s", exc)
            return False

    async def aclose(self) -> None:
        """Закрывает асинхронную HTTP-сессию."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> OpenAiClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
