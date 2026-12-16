"""Тесты circuit breaker и LLM-клиентов (асинхронные моки)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from concierge_bot.app.exceptions import (
    CircuitOpenError,
    LlmConnectionError,
)
from concierge_bot.llm.base import CircuitBreaker
from concierge_bot.llm.ollama_client import OllamaClient
from concierge_bot.llm.openai_client import OpenAiClient


def _make_response(status_code: int, payload: dict | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.text = ""
    response.request = MagicMock()
    response.json.return_value = payload or {}
    return response


def _fake_client(response: MagicMock) -> MagicMock:
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    client.aclose = AsyncMock()
    return client


# ── Circuit Breaker Tests ────────────────────────────────────────


class TestCircuitBreaker:
    """Тесты circuit breaker."""

    @pytest.fixture
    def cb(self):
        return CircuitBreaker(failure_threshold=2, recovery_timeout=0.1, name="test")

    @pytest.fixture
    def async_func(self):
        async def func():
            return "ok"

        return func

    @pytest.fixture
    def failing_func(self):
        async def func():
            raise ConnectionError("API down")

        return func

    @pytest.mark.asyncio
    async def test_closed_allows_calls(self, cb, async_func):
        """Закрытый CB пропускает запросы."""
        result = await cb.call(async_func)
        assert result == "ok"
        assert cb.state == "closed"
        assert cb.failures == 0

    @pytest.mark.asyncio
    async def test_opens_after_threshold(self, cb, failing_func):
        """CB открывается после N ошибок."""
        with pytest.raises(ConnectionError):
            await cb.call(failing_func)
        assert cb.state == "closed"
        assert cb.failures == 1

        with pytest.raises(ConnectionError):
            await cb.call(failing_func)
        assert cb.state == "open"
        assert cb.failures == 2

    @pytest.mark.asyncio
    async def test_blocked_when_open(self, cb, async_func):
        """Открытый CB блокирует запросы."""

        async def fail():
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            await cb.call(fail)
        with pytest.raises(ConnectionError):
            await cb.call(fail)
        assert cb.state == "open"

        with pytest.raises(CircuitOpenError):
            await cb.call(async_func)

    @pytest.mark.asyncio
    async def test_half_open_after_timeout(self, cb, async_func):
        """После recovery_timeout → half-open, успешный запрос → closed."""

        async def fail():
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            await cb.call(fail)
        with pytest.raises(ConnectionError):
            await cb.call(fail)
        assert cb.state == "open"

        await asyncio.sleep(0.15)
        result = await cb.call(async_func)
        assert result == "ok"
        assert cb.state == "closed"

    @pytest.mark.asyncio
    async def test_half_open_still_opens_on_failure(self, cb, failing_func):
        """Half-open + ошибка → снова open."""

        async def fail():
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            await cb.call(fail)
        with pytest.raises(ConnectionError):
            await cb.call(fail)
        assert cb.state == "open"

        await asyncio.sleep(0.15)
        with pytest.raises(ConnectionError):
            await cb.call(failing_func)
        assert cb.state == "open"

    def test_reset(self, cb):
        """Сброс CB в закрытое состояние."""
        cb.reset()
        assert cb.state == "closed"
        assert cb.failures == 0


# ── OpenAI Client Tests (Mocked) ─────────────────────────────────


class TestOpenAiClient:
    """Тесты OpenAI клиента с моками."""

    @pytest.mark.asyncio
    async def test_generate_returns_answer(self):
        """generate() возвращает ответ из API."""
        response = _make_response(
            200, {"choices": [{"message": {"content": "Ответ на вопрос"}}]}
        )
        client = OpenAiClient(api_key="test-key", model="gpt-4o-mini", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OpenAiClient, "_get_client", return_value=fake),
            patch.object(OpenAiClient, "_get_httpx", return_value=httpx),
        ):
            result = await client.generate("Привет", "Контекст")

        assert result == "Ответ на вопрос"

    @pytest.mark.asyncio
    async def test_generate_builds_correct_url(self):
        """Регресс: URL не дублирует /chat/completions."""
        response = _make_response(200, {"choices": [{"message": {"content": "ok"}}]})
        client = OpenAiClient(api_key="test-key", model="gpt-4o-mini", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OpenAiClient, "_get_client", return_value=fake),
            patch.object(OpenAiClient, "_get_httpx", return_value=httpx),
        ):
            await client.generate("Вопрос", "Контекст")

        args, _ = fake.post.await_args
        assert args[0] == "https://api.openai.com/v1/chat/completions"

    @pytest.mark.asyncio
    async def test_generate_without_context(self):
        """generate() работает без контекста."""
        response = _make_response(
            200, {"choices": [{"message": {"content": "Привет"}}]}
        )
        client = OpenAiClient(api_key="test-key", model="gpt-4o-mini", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OpenAiClient, "_get_client", return_value=fake),
            patch.object(OpenAiClient, "_get_httpx", return_value=httpx),
        ):
            result = await client.generate("Привет")

        assert result == "Привет"

    @pytest.mark.asyncio
    async def test_rate_limit_raises_connection_error(self):
        """HTTP 429 → LlmConnectionError после исчерпания попыток."""
        response = _make_response(429)
        client = OpenAiClient(api_key="test-key", model="test", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OpenAiClient, "_get_client", return_value=fake),
            patch.object(OpenAiClient, "_get_httpx", return_value=httpx),
            pytest.raises(LlmConnectionError),
        ):
            await client.generate("Вопрос")

    @pytest.mark.asyncio
    async def test_circuit_breaker_integration(self):
        """Circuit breaker блокирует после N ошибок."""
        client = OpenAiClient(api_key="test", model="test", retries=1)
        cb = client._circuit_breaker

        async def always_fail():
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            await cb.call(always_fail)
        with pytest.raises(ConnectionError):
            await cb.call(always_fail)
        with pytest.raises(ConnectionError):
            await cb.call(always_fail)

        with pytest.raises(CircuitOpenError):
            await cb.call(always_fail)

    @pytest.mark.asyncio
    async def test_is_available(self):
        """is_available() возвращает True при HTTP 200."""
        response = _make_response(200)
        client = OpenAiClient(api_key="test", model="test")
        fake = _fake_client(response)

        with patch.object(OpenAiClient, "_get_client", return_value=fake):
            assert await client.is_available() is True

    @pytest.mark.asyncio
    async def test_close(self):
        """aclose() закрывает HTTP-сессию."""
        client = OpenAiClient(api_key="test", model="test")
        mock = MagicMock()
        mock.aclose = AsyncMock()
        client._client = mock
        await client.aclose()
        mock.aclose.assert_awaited_once()
        assert client._client is None


# ── Ollama Client Tests (Mocked) ─────────────────────────────────


class TestOllamaClient:
    """Тесты Ollama клиента с моками."""

    @pytest.mark.asyncio
    async def test_generate_returns_answer(self):
        """generate() возвращает ответ от Ollama."""
        response = _make_response(200, {"message": {"content": "Локальный ответ"}})
        client = OllamaClient(
            base_url="http://localhost:11434", model="llama3.1", retries=1
        )
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
        ):
            result = await client.generate("Привет", "Контекст")

        assert result == "Локальный ответ"
        args, _ = fake.post.await_args
        assert args[0] == "/api/chat"

    @pytest.mark.asyncio
    async def test_generate_without_context(self):
        """generate() работает без контекста."""
        response = _make_response(200, {"message": {"content": "Без контекста"}})
        client = OllamaClient(
            base_url="http://localhost:11434", model="llama3.1", retries=1
        )
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
        ):
            result = await client.generate("Привет")

        assert result == "Без контекста"

    @pytest.mark.asyncio
    async def test_http_error_raises_connection_error(self):
        """HTTP 500 → LlmConnectionError."""
        response = _make_response(500)
        client = OllamaClient(base_url="http://localhost:11434", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
            pytest.raises(LlmConnectionError),
        ):
            await client.generate("Привет")

    @pytest.mark.asyncio
    async def test_circuit_breaker_integration(self):
        """Circuit breaker работает с OllamaClient."""
        client = OllamaClient(
            base_url="http://localhost:11434", model="test", retries=1
        )
        cb = client._circuit_breaker

        async def fail():
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            await cb.call(fail)
        with pytest.raises(ConnectionError):
            await cb.call(fail)
        with pytest.raises(ConnectionError):
            await cb.call(fail)

        with pytest.raises(CircuitOpenError):
            await cb.call(fail)

    @pytest.mark.asyncio
    async def test_close(self):
        """aclose() закрывает HTTP-сессию."""
        client = OllamaClient(base_url="http://localhost:11434")
        mock = MagicMock()
        mock.aclose = AsyncMock()
        client._client = mock
        await client.aclose()
        mock.aclose.assert_awaited_once()
        assert client._client is None

    @pytest.mark.asyncio
    async def test_thinking_disabled_by_default(self):
        """По умолчанию в запрос передаётся think=False."""
        response = _make_response(200, {"message": {"content": "ok"}})
        client = OllamaClient(model="qwen3.5:4b", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
        ):
            await client.generate("Привет")

        _, kwargs = fake.post.await_args
        assert kwargs["json"]["think"] is False

    @pytest.mark.asyncio
    async def test_thinking_can_be_enabled(self):
        """think=True передаётся в запрос."""
        response = _make_response(200, {"message": {"content": "ok"}})
        client = OllamaClient(model="qwen3.5:4b", think=True, retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
        ):
            await client.generate("Привет")

        _, kwargs = fake.post.await_args
        assert kwargs["json"]["think"] is True

    @pytest.mark.asyncio
    async def test_retries_without_think_on_400(self):
        """Если Ollama не поддерживает think (400) — повтор без параметра."""
        bad = _make_response(400)
        bad.text = "model does not support think"
        good = _make_response(200, {"message": {"content": "ok"}})
        client = OllamaClient(model="m", retries=1)
        fake = MagicMock()
        fake.post = AsyncMock(side_effect=[bad, good])
        fake.aclose = AsyncMock()

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
        ):
            result = await client.generate("Привет")

        assert result == "ok"
        assert "think" not in fake.post.await_args.kwargs["json"]

    @pytest.mark.asyncio
    async def test_model_not_found_hint(self):
        """HTTP 404 → подсказка про ollama pull."""
        response = _make_response(404)
        response.text = '{"error":"model \'ghost\' not found"}'
        client = OllamaClient(model="ghost", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
            pytest.raises(LlmConnectionError) as exc,
        ):
            await client.generate("Привет")

        assert "ollama pull ghost" in str(exc.value)

    @pytest.mark.asyncio
    async def test_empty_content_with_thinking_raises(self):
        """Пустой content при наличии thinking → понятная ошибка."""
        response = _make_response(
            200,
            {"message": {"content": "", "thinking": "..."}, "done_reason": "length"},
        )
        client = OllamaClient(model="qwen3.5:4b", retries=1)
        fake = _fake_client(response)

        with (
            patch.object(OllamaClient, "_get_client", return_value=fake),
            patch.object(OllamaClient, "_get_httpx", return_value=httpx),
            pytest.raises(LlmConnectionError) as exc,
        ):
            await client.generate("Привет")

        assert "thinking" in str(exc.value)
