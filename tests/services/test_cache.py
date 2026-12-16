"""Тесты Redis-кэша ответов и rate limiter (с фейковым Redis)."""

from __future__ import annotations

import fnmatch
import time

import pytest

from concierge_bot.services.cache import AnswerCache, RateLimiter


class FakeRedis:
    """Минимальный фейк redis-клиента."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.zsets: dict[str, dict[str, float]] = {}

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:
        self.store[key] = value

    def keys(self, pattern: str):
        return [k for k in self.store if fnmatch.fnmatch(k, pattern)]

    def delete(self, *keys: str) -> None:
        for key in keys:
            self.store.pop(key, None)

    def zremrangebyscore(self, key: str, min_: float, max_: float) -> None:
        zset = self.zsets.get(key, {})
        self.zsets[key] = {m: s for m, s in zset.items() if not (min_ <= s <= max_)}

    def zcard(self, key: str) -> int:
        return len(self.zsets.get(key, {}))

    def zadd(self, key: str, mapping: dict[str, float]) -> None:
        self.zsets.setdefault(key, {}).update(mapping)

    def expire(self, key: str, ttl: int) -> None:
        return None

    def register_script(self, _script: str):
        """Возвращает вызываемый объект, эмулирующий Lua-скрипт лимитера."""

        def _run(keys, args):
            key = keys[0]
            window = float(args[0])
            max_requests = int(args[1])
            now = time.time()
            self.zremrangebyscore(key, 0, now - window)
            count = self.zcard(key)
            if count >= max_requests:
                return 0
            self.zadd(key, {f"{now}:{count}": now})
            self.expire(key, int(window) + 1)
            return 1

        return _run


class TestAnswerCache:
    """Тесты кэша ответов."""

    @pytest.mark.asyncio
    async def test_set_and_get(self, monkeypatch):
        cache = AnswerCache("redis://localhost/0", ttl=60)
        fake = FakeRedis()
        monkeypatch.setattr(cache, "_get_redis", lambda: fake)

        await cache.set("вопрос", "ответ")
        assert await cache.get("вопрос") == "ответ"

    @pytest.mark.asyncio
    async def test_get_miss(self, monkeypatch):
        cache = AnswerCache("redis://localhost/0")
        monkeypatch.setattr(cache, "_get_redis", lambda: FakeRedis())
        assert await cache.get("нет такого") is None

    @pytest.mark.asyncio
    async def test_invalidate_all(self, monkeypatch):
        cache = AnswerCache("redis://localhost/0")
        fake = FakeRedis()
        monkeypatch.setattr(cache, "_get_redis", lambda: fake)
        await cache.set("q1", "a1")
        await cache.set("q2", "a2")

        removed = await cache.invalidate_all()
        assert removed == 2
        assert await cache.get("q1") is None

    @pytest.mark.asyncio
    async def test_get_fail_open_on_error(self, monkeypatch):
        cache = AnswerCache("redis://localhost/0")

        def boom():
            raise RuntimeError("redis down")

        monkeypatch.setattr(cache, "_get_redis", boom)
        assert await cache.get("q") is None


class TestRateLimiter:
    """Тесты rate limiter."""

    @pytest.mark.asyncio
    async def test_allows_under_limit(self, monkeypatch):
        limiter = RateLimiter("redis://localhost/0", max_requests=2, window_seconds=60)
        fake = FakeRedis()
        monkeypatch.setattr(limiter, "_get_redis", lambda: fake)

        assert await limiter.is_allowed("u1") is True
        assert await limiter.is_allowed("u1") is True

    @pytest.mark.asyncio
    async def test_blocks_over_limit(self, monkeypatch):
        limiter = RateLimiter("redis://localhost/0", max_requests=2, window_seconds=60)
        fake = FakeRedis()
        monkeypatch.setattr(limiter, "_get_redis", lambda: fake)

        await limiter.is_allowed("u1")
        await limiter.is_allowed("u1")
        assert await limiter.is_allowed("u1") is False

    @pytest.mark.asyncio
    async def test_fail_open_on_error(self, monkeypatch):
        limiter = RateLimiter("redis://localhost/0")

        def boom():
            raise RuntimeError("redis down")

        monkeypatch.setattr(limiter, "_get_redis", boom)
        assert await limiter.is_allowed("u1") is True

    @pytest.mark.asyncio
    async def test_global_rate_limit_allows_until_threshold(self, monkeypatch):
        limiter = RateLimiter("redis://localhost/0", max_requests=3, window_seconds=60)
        fake = FakeRedis()
        monkeypatch.setattr(limiter, "_get_redis", lambda: fake)

        assert await limiter.check_global() is True
        assert await limiter.check_global() is True
        assert await limiter.check_global() is True
        assert await limiter.check_global() is False

    @pytest.mark.asyncio
    async def test_global_key_isolated_from_user_keys(self, monkeypatch):
        limiter = RateLimiter("redis://localhost/0", max_requests=1, window_seconds=60)
        fake = FakeRedis()
        monkeypatch.setattr(limiter, "_get_redis", lambda: fake)

        assert await limiter.check_global() is True
        assert await limiter.check_global() is False
        # Пользовательский ключ не затронут глобальным лимитом.
        assert await limiter.is_allowed("12345") is True
