"""Асинхронный Redis-кэш ответов LLM и rate limiting.

Использует:
- Хэш запроса → ответ (TTL, по умолчанию 1 час)
- Sliding window для rate limiting (10 запросов/мин)

Библиотека ``redis`` синхронная, поэтому вызовы выполняются в отдельном
потоке через ``asyncio.to_thread``. При недоступности Redis работаем
fail-open (не блокируем пользователей).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

# Атомарный sliding-window rate limiter.
# Выполняется на стороне Redis как единая операция (EVAL), поэтому
# последовательность «очистка → подсчёт → добавление» не подвержена
# race condition при параллельных запросах. Время берётся с сервера Redis.
_RATE_LIMIT_LUA = """
local key = KEYS[1]
local window = tonumber(ARGV[1])
local max_requests = tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= max_requests then
    redis.call('EXPIRE', key, window + 1)
    return 0
end
local member = tostring(now) .. ':' .. tostring(math.random(1, 1000000))
redis.call('ZADD', key, now, member)
redis.call('EXPIRE', key, window + 1)
return 1
"""


class _RedisGate:
    """«Предохранитель» для Redis.

    После первой ошибки соединения обращения к Redis на время ``cooldown``
    секунд пропускаются, чтобы не тратить время на таймауты в каждом
    запросе. По истечении паузы одна попытка делается снова — режим
    fail-open сохраняется.
    """

    def __init__(self, cooldown: float = 30.0) -> None:
        self._cooldown = cooldown
        self._open_until = 0.0

    def is_open(self) -> bool:
        """True, если Redis временно считается недоступным."""
        return time.monotonic() < self._open_until

    def is_degraded(self) -> bool:
        """True, если предохранитель открыт (Redis недоступен)."""
        return self.is_open()

    def trip(self) -> None:
        """Открывает предохранитель на ``cooldown`` секунд."""
        self._open_until = time.monotonic() + self._cooldown

    def reset(self) -> None:
        """Закрывает предохранитель (соединение восстановлено)."""
        self._open_until = 0.0


class AnswerCache:
    """Кэш ответов LLM через Redis.

    Ключ: ``answer:<sha256(query[:200])>``
    Значение: ответ LLM
    TTL: ``answer_cache_ttl`` (по умолчанию 3600 секунд).
    """

    def __init__(self, redis_url: str, ttl: int = 3600) -> None:
        self._redis_url = redis_url
        self._ttl = ttl
        self._redis: Any = None
        self._gate = _RedisGate()

    def _get_redis(self) -> Any:
        if self._redis is None:
            import redis

            self._redis = redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1,
                socket_timeout=1,
            )
        return self._redis

    @staticmethod
    def _hash_query(query: str) -> str:
        """Хэширует запрос для использования в ключе Redis."""
        return hashlib.sha256(query[:200].encode("utf-8")).hexdigest()

    @staticmethod
    def _key(query: str) -> str:
        return f"answer:{AnswerCache._hash_query(query)}"

    async def get(self, query: str) -> str | None:
        """Получает кэшированный ответ.

        Returns:
            Ответ из кэша или None.
        """
        if self._gate.is_open():
            return None
        try:
            redis = self._get_redis()
            result: str | None = await asyncio.to_thread(redis.get, self._key(query))
        except Exception as exc:
            self._gate.trip()
            logger.warning("Ошибка чтения кэша: %s", exc)
            return None
        self._gate.reset()
        return result

    async def set(self, query: str, answer: str) -> None:
        """Сохраняет ответ в кэш."""
        if self._gate.is_open():
            return
        try:
            redis = self._get_redis()
            await asyncio.to_thread(redis.setex, self._key(query), self._ttl, answer)
        except Exception as exc:
            self._gate.trip()
            logger.warning("Ошибка записи в кэш: %s", exc)
        else:
            self._gate.reset()

    async def invalidate_all(self) -> int:
        """Инвалидирует все кэшированные ответы (при обновлении БД).

        Returns:
            Количество удалённых записей.
        """
        if self._gate.is_open():
            return 0
        keys: list[str] = []
        try:
            redis = self._get_redis()
            keys = await asyncio.to_thread(redis.keys, "answer:*")
            if keys:
                await asyncio.to_thread(redis.delete, *keys)
                logger.info("Инвалидировано %d записей кэша", len(keys))
        except Exception as exc:
            self._gate.trip()
            logger.warning("Ошибка инвалидации кэша: %s", exc)
            return 0
        self._gate.reset()
        return len(keys)

    async def clear(self) -> int:
        """Полная очистка кэша ответов."""
        return await self.invalidate_all()

    async def ping(self) -> None:
        """Ping Redis для /readyz. Идёт мимо gate и бросает при ошибке."""
        redis = self._get_redis()
        await asyncio.to_thread(redis.ping)


_GLOBAL_KEY = "__global_rate_limit__"


class RateLimiter:
    """Sliding window rate limiter через Redis.

    Ограничение: N запросов за W секунд на пользователя.
    Проверка атомарна (Lua-скрипт), время берётся с сервера Redis.
    """

    def __init__(
        self,
        redis_url: str,
        max_requests: int = 10,
        window_seconds: int = 60,
    ) -> None:
        self._redis_url = redis_url
        self._max_requests = max_requests
        self._window = window_seconds
        self._redis: Any = None
        self._script: Any = None
        self._gate = _RedisGate()

    def _get_redis(self) -> Any:
        if self._redis is None:
            import redis

            self._redis = redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1,
                socket_timeout=1,
            )
        return self._redis

    def _get_script(self) -> Any:
        if self._script is None:
            self._script = self._get_redis().register_script(_RATE_LIMIT_LUA)
        return self._script

    async def is_allowed(self, user_id: str) -> bool:
        """Проверяет, не превысил ли пользователь лимит.

        Args:
            user_id: Telegram user ID.

        Returns:
            True если запрос разрешён. При ошибке Redis — fail-open (True).
        """
        if self._gate.is_open():
            return True
        try:
            script = self._get_script()
            allowed = await asyncio.to_thread(
                script,
                keys=[f"rate:{user_id}"],
                args=[self._window, self._max_requests],
            )
        except Exception as exc:
            self._gate.trip()
            logger.warning("Ошибка проверки rate limit: %s", exc)
            return True
        self._gate.reset()
        if not allowed:
            logger.warning(
                "Rate limit для user %s (лимит %d за %sс)",
                user_id,
                self._max_requests,
                self._window,
            )
        return bool(allowed)

    def is_degraded(self) -> bool:
        """True, если Redis временно недоступен (fail-open режим)."""
        return self._gate.is_degraded()

    async def check_global(self) -> bool:
        """Проверка глобального лимита (общий ключ)."""
        return await self.is_allowed(_GLOBAL_KEY)

    async def reset(self, user_id: str) -> None:
        """Сбрасывает счётчик пользователя."""
        if self._gate.is_open():
            return
        try:
            redis = self._get_redis()
            await asyncio.to_thread(redis.delete, f"rate:{user_id}")
        except Exception as exc:
            self._gate.trip()
            logger.warning("Ошибка сброса rate limit: %s", exc)
        else:
            self._gate.reset()
