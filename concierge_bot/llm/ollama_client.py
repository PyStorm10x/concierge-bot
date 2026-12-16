"""Асинхронный клиент Ollama для локальной генерации ответов.

Поддерживает:
- Локальные модели (llama3.1, qwen2.5 и др.)
- Настраиваемый timeout и keep_alive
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
    LlmResponseError,
)
from concierge_bot.llm.base import CircuitBreaker, LlmClient
from concierge_bot.rag.prompt import SYSTEM_PROMPT, build_user_message

logger = logging.getLogger(__name__)


class OllamaClient(LlmClient):
    """LLM-клиент для локальной модели Ollama (асинхронный).

    Использует Ollama REST API:
    POST /api/chat — генерация с контекстом
    GET  /api/tags  — список моделей
    """

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "llama3.1",
        timeout: float = 60.0,
        keep_alive: str = "30m",
        think: bool = False,
        retries: int = 2,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._keep_alive = keep_alive
        self._think = think
        self._retries = retries
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=3,
            recovery_timeout=600.0,
            name="ollama",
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
                base_url=self._base_url,
                timeout=self._timeout,
            )
        return self._client

    async def generate(
        self,
        prompt: str,
        context: str = "",
        *,
        system_prompt: str | None = None,
    ) -> str:
        """Генерирует ответ через Ollama API."""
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
            logger.error("Ошибка генерации ответа Ollama: %s", exc)
            raise LlmConnectionError(
                f"Не удалось получить ответ от Ollama: {exc}"
            ) from exc

    async def _request(self, messages: list[dict[str, str]]) -> str:
        """Выполняет асинхронный HTTP-запрос к Ollama API с retry."""
        httpx = self._get_httpx()
        client = self._get_client()

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "stream": False,
            "think": self._think,
            "options": {
                "temperature": 0.3,
                "num_predict": 1024,
                "keep_alive": self._keep_alive,
            },
        }

        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._retries),
            wait=wait_exponential(multiplier=0.5, max=8),
            retry=retry_if_exception_type((httpx.TransportError,)),
            reraise=True,
            before_sleep=self._log_retry,
        )

        async for attempt in retrying:
            with attempt:
                response = await client.post("/api/chat", json=payload)
                if response.status_code == 400 and "think" in response.text.lower():
                    # Старый Ollama не поддерживает параметр think — повторяем без него
                    payload.pop("think", None)
                    response = await client.post("/api/chat", json=payload)
                if response.status_code == 404:
                    raise LlmResponseError(
                        f"Модель '{self._model}' не найдена в Ollama. "
                        f"Загрузите её командой: ollama pull {self._model}"
                    )
                if response.status_code != 200:
                    raise LlmResponseError(
                        f"Ollama вернул HTTP {response.status_code}: "
                        f"{response.text[:200]}"
                    )
                data: dict[str, Any] = response.json()
                return self._extract_answer(data)

        raise AssertionError("Цикл повторов завершился без результата")

    @staticmethod
    def _extract_answer(data: dict[str, Any]) -> str:
        """Извлекает ответ из JSON-ответа Ollama."""
        message = data.get("message", {})
        content = message.get("content")
        if not content:
            if message.get("thinking"):
                raise LlmResponseError(
                    "Ollama вернул только 'thinking' без ответа (модель "
                    "израсходовала лимит токенов на размышления). "
                    "Отключите thinking: OLLAMA_THINK=false"
                )
            done_reason = data.get("done_reason")
            raise LlmResponseError(
                f"Ответ Ollama не содержит message.content (done_reason={done_reason})"
            )
        return str(content.strip())

    @staticmethod
    def _log_retry(state: RetryCallState) -> None:
        logger.warning(
            "Повтор запроса к Ollama",
            extra={"event": "llm_retry", "attempt": state.attempt_number},
        )

    async def is_available(self) -> bool:
        """Проверяет доступность Ollama API."""
        try:
            client = self._get_client()
            response = await client.get("/api/tags")
            return bool(response.status_code == 200)
        except Exception as exc:
            logger.debug("Ollama недоступен: %s", exc)
            return False

    async def aclose(self) -> None:
        """Закрывает асинхронную HTTP-сессию."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> OllamaClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
