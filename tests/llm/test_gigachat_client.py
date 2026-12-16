"""Тесты GigaChatClient и GigaChatAuth (httpx.MockTransport)."""

from __future__ import annotations

import json
import time
import uuid

import httpx
import pytest

from concierge_bot.app.exceptions import (
    CircuitOpenError,
    GigaChatAuthError,
    LlmConnectionError,
    LlmRateLimitError,
)
from concierge_bot.llm.gigachat_auth import GigaChatAuth
from concierge_bot.llm.gigachat_client import GigaChatClient

CREDENTIALS = "Y2xpZW50LWlkOmNsaWVudC1zZWNyZXQ="
AUTH_URL = "https://auth.test/api/v2/oauth"
API_URL = "https://api.test/v1"


def _token_payload(value: str = "token-1", ttl_ms: int = 1_800_000) -> dict:
    return {
        "access_token": value,
        "expires_at": int(time.time() * 1000) + ttl_ms,
    }


def _chat_payload(content: str = "ok") -> dict:
    return {"choices": [{"message": {"content": content}}]}


def _make_client(handler, *, cb_threshold: int = 3) -> GigaChatClient:
    client = GigaChatClient(
        credentials=CREDENTIALS,
        auth_url=AUTH_URL,
        api_url=API_URL,
        model="GigaChat",
        circuit_breaker_threshold=cb_threshold,
        circuit_breaker_recovery=60.0,
    )
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client._client = http_client
    client._auth._client = http_client
    return client


class TestGigaChatAuth:
    """Тесты OAuth2-аутентификации."""

    @pytest.mark.asyncio
    async def test_token_request_shape(self):
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json=_token_payload())

        auth = GigaChatAuth(credentials=CREDENTIALS, auth_url=AUTH_URL)
        auth._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

        token = await auth.get_token()

        assert token == "token-1"
        request = requests[0]
        assert request.method == "POST"
        assert str(request.url) == AUTH_URL
        assert request.headers["authorization"] == f"Basic {CREDENTIALS}"
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        assert request.headers["accept"] == "application/json"
        uuid.UUID(request.headers["rquid"])
        body = request.content.decode()
        assert "scope=GIGACHAT_API_PERS" in body
        assert "grant_type=client_credentials" in body

    @pytest.mark.asyncio
    async def test_token_cached_and_expires_at_is_milliseconds(self):
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=_token_payload())

        auth = GigaChatAuth(credentials=CREDENTIALS, auth_url=AUTH_URL)
        auth._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

        assert await auth.get_token() == "token-1"
        assert await auth.get_token() == "token-1"
        assert calls == 1

        auth.invalidate()
        assert await auth.get_token() == "token-1"
        assert calls == 2

    @pytest.mark.asyncio
    async def test_token_refreshed_when_within_margin(self):
        tokens = iter(["token-1", "token-2"])

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_token_payload(next(tokens), ttl_ms=10_000))

        auth = GigaChatAuth(credentials=CREDENTIALS, auth_url=AUTH_URL)
        auth._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

        assert await auth.get_token() == "token-1"
        # TTL 10с меньше запаса 30с → токен сразу считается недействительным.
        assert await auth.get_token() == "token-2"

    @pytest.mark.asyncio
    async def test_auth_error_on_bad_status(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": "bad creds"})

        auth = GigaChatAuth(credentials=CREDENTIALS, auth_url=AUTH_URL)
        auth._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

        with pytest.raises(GigaChatAuthError):
            await auth.get_token()


class TestGigaChatClient:
    """Тесты LLM-клиента GigaChat."""

    @pytest.mark.asyncio
    async def test_generate_message_shape(self):
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(200, json=_chat_payload("Ответ"))

        client = _make_client(handler)
        result = await client.generate("Что делать?", "Текст из базы знаний")

        assert result == "Ответ"
        assert len(requests) == 2

        chat = requests[1]
        assert chat.method == "POST"
        assert str(chat.url) == f"{API_URL}/chat/completions"
        assert chat.headers["authorization"] == "Bearer token-1"
        assert chat.headers["content-type"] == "application/json"

        payload = json.loads(chat.content)
        assert payload["model"] == "GigaChat"
        assert payload["temperature"] == 0.2
        messages = payload["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        user_content = messages[1]["content"]
        assert "<<<CONTEXT>>>" in user_content
        assert "<<<END_CONTEXT>>>" in user_content
        assert "Текст из базы знаний" in user_content
        assert "Что делать?" in user_content

    @pytest.mark.asyncio
    async def test_generate_without_context(self):
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(200, json=_chat_payload("Привет"))

        client = _make_client(handler)
        assert await client.generate("Привет") == "Привет"

        payload = json.loads(requests[1].content)
        user_content = payload["messages"][1]["content"]
        assert "<<<CONTEXT>>>" not in user_content
        assert user_content == "Привет"

    @pytest.mark.asyncio
    async def test_token_cached_between_requests(self):
        oauth_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal oauth_calls
            if request.url.path.endswith("/oauth"):
                oauth_calls += 1
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(200, json=_chat_payload())

        client = _make_client(handler)
        await client.generate("раз")
        await client.generate("два")

        assert oauth_calls == 1

    @pytest.mark.asyncio
    async def test_refresh_on_401_and_retry_once(self):
        tokens = iter(["token-1", "token-2"])
        oauth_calls = 0
        chat_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal oauth_calls, chat_calls
            if request.url.path.endswith("/oauth"):
                oauth_calls += 1
                return httpx.Response(200, json=_token_payload(next(tokens)))
            chat_calls += 1
            if chat_calls == 1:
                return httpx.Response(401, json={"message": "expired"})
            assert request.headers["authorization"] == "Bearer token-2"
            return httpx.Response(200, json=_chat_payload("ok"))

        client = _make_client(handler)
        assert await client.generate("Вопрос") == "ok"
        assert oauth_calls == 2
        assert chat_calls == 2

    @pytest.mark.asyncio
    async def test_second_401_raises_connection_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(401, json={"message": "expired"})

        client = _make_client(handler)
        with pytest.raises(LlmConnectionError):
            await client.generate("Вопрос")

    @pytest.mark.asyncio
    async def test_retries_on_5xx_then_succeeds(self):
        chat_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal chat_calls
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            chat_calls += 1
            if chat_calls == 1:
                return httpx.Response(503, json={"message": "temporary"})
            return httpx.Response(200, json=_chat_payload("ok"))

        client = _make_client(handler)
        assert await client.generate("Вопрос") == "ok"
        assert chat_calls == 2

    @pytest.mark.asyncio
    async def test_429_not_retried(self):
        chat_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal chat_calls
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            chat_calls += 1
            return httpx.Response(429, json={"message": "too many"})

        client = _make_client(handler)
        with pytest.raises(LlmRateLimitError):
            await client.generate("Вопрос")
        assert chat_calls == 1

    @pytest.mark.asyncio
    async def test_circuit_breaker_opens_after_failures(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(500, json={"message": "boom"})

        client = _make_client(handler, cb_threshold=2)

        with pytest.raises(LlmConnectionError):
            await client.generate("раз")
        with pytest.raises(LlmConnectionError):
            await client.generate("два")
        with pytest.raises(CircuitOpenError):
            await client.generate("три")

    @pytest.mark.asyncio
    async def test_is_available_uses_models_endpoint(self):
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(200, json={"data": []})

        client = _make_client(handler)
        assert await client.is_available() is True
        assert paths[-1] == "/v1/models"
        # Повторный вызов в течение 60 секунд берётся из кэша.
        assert await client.is_available() is True
        assert len(paths) == 2
