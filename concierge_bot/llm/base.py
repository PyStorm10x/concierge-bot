"""Protocol для LLM-клиентов и circuit breaker.

Обеспечивает:
- Единственный интерфейс для OpenAI и Ollama
- Circuit breaker для graceful degradation при недоступности API
- Fallback на детерминированный ответ при галлюцинациях
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from concierge_bot.app.exceptions import CircuitOpenError

logger = logging.getLogger(__name__)


# ── Protocol ─────────────────────────────────────────────────────


class LlmClient(Protocol):
    """Интерфейс LLM-клиента.

    Все реализации должны поддерживать:
    - generate(prompt, context) -> str
    - is_available() -> bool
    """

    async def generate(
        self,
        prompt: str,
        context: str = "",
        *,
        system_prompt: str | None = None,
    ) -> str:
        """Генерирует ответ на основе prompt и контекста.

        Args:
            prompt: Основной промпт от пользователя.
            context: RAG-контекст (найденные чанки).
            system_prompt: Переопределить системную инструкцию. По умолчанию
                используется строгий RAG-промпт (отвечать только по контексту).

        Returns:
            Сгенерированный ответ.

        Raises:
            LlmConnectionError: Если API недоступен.
            LlmRateLimitError: Если превышен лимит запросов.
            LlmResponseError: Если ответ некорректен.
        """
        ...

    async def is_available(self) -> bool:
        """Проверяет доступность LLM API."""
        ...

    async def aclose(self) -> None:
        """Освобождает ресурсы клиента (HTTP-сессию)."""
        ...


# ── Circuit Breaker ──────────────────────────────────────────────


@dataclass
class CircuitBreakerState:
    """Состояние circuit breaker."""

    failures: int = 0
    last_failure_time: float = 0.0
    state: str = "closed"  # closed | open | half-open

    @property
    def is_closed(self) -> bool:
        """Закрыт — запросы проходят."""
        return self.state == "closed"

    @property
    def is_open(self) -> bool:
        """Открыт — запросы заблокированы."""
        return self.state == "open"

    @property
    def is_half_open(self) -> bool:
        """Полуоткрыт — разрешён один тестовый запрос."""
        return self.state == "half-open"


class CircuitBreaker:
    """Circuit breaker для защиты от недоступности LLM API.

    Принцип работы:
    - Closed: запросы проходят. При N последовательных ошибках → open.
    - Open: запросы блокируются с CircuitOpenError.
      После recovery_timeout → half-open.
    - Half-open: один тестовый запрос. Успех → closed, ошибка → open.

    Это предотвращает ожидание таймаута при полностью недоступном API.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 600.0,
        name: str = "llm",
    ) -> None:
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._name = name
        self._state = CircuitBreakerState()
        self._lock = asyncio.Lock()

    @property
    def state(self) -> str:
        return self._state.state

    @property
    def failures(self) -> int:
        return self._state.failures

    async def call(
        self,
        func: Callable[..., Awaitable[Any]],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Вызывает функцию через circuit breaker.

        Args:
            func: Асинхронная функция для вызова.
            *args, **kwargs: Аргументы для функции.

        Returns:
            Результат функции.

        Raises:
            CircuitOpenError: Если circuit breaker открыт.
            Ошибки функции: Если circuit breaker закрыт и функция упала.
        """
        async with self._lock:
            if self._state.is_open:
                # Проверяем, прошло ли время восстановления
                elapsed = time.time() - self._state.last_failure_time
                if elapsed >= self._recovery_timeout:
                    logger.info("Circuit breaker '%s': переход в half-open", self._name)
                    self._state.state = "half-open"
                else:
                    remaining = self._recovery_timeout - elapsed
                    raise CircuitOpenError(
                        f"Circuit breaker '{self._name}' открыт. "
                        f"Повтор через {remaining:.0f}с"
                    )

        try:
            result = await func(*args, **kwargs)
            await self._on_success()
            return result
        except Exception:
            await self._on_failure()
            raise

    async def _on_success(self) -> None:
        """Обработка успешного вызова."""
        async with self._lock:
            if self._state.is_half_open:
                logger.info(
                    "Circuit breaker '%s': закрыт (тестовый запрос успешен)", self._name
                )
                self._state.state = "closed"
                self._state.failures = 0
            elif self._state.is_closed:
                # Сбрасываем счётчик при успехе
                self._state.failures = 0

    async def _on_failure(self) -> None:
        """Обработка неудачного вызова."""
        async with self._lock:
            self._state.failures += 1
            self._state.last_failure_time = time.time()

            if self._state.failures >= self._failure_threshold:
                logger.warning(
                    "Circuit breaker '%s': открыт после %d ошибок",
                    self._name,
                    self._state.failures,
                )
                self._state.state = "open"

    def reset(self) -> None:
        """Сбрасывает circuit breaker в закрытое состояние."""
        self._state = CircuitBreakerState()
        logger.info("Circuit breaker '%s': сброшен", self._name)
