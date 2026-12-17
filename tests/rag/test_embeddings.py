"""Тесты GigaChat-провайдера эмбеддингов (httpx.MockTransport)."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from concierge_bot.app.config import Settings
from concierge_bot.app.exceptions import CircuitOpenError, EmbeddingProviderError
from concierge_bot.rag.embeddings import (
    GigaChatEmbeddingProvider,
    LocalEmbeddingProvider,
    _apply_prefix,
    create_embedding_provider,
)

CREDENTIALS = "Y2xpZW50LWlkOmNsaWVudC1zZWNyZXQ="
AUTH_URL = "https://auth.test/api/v2/oauth"
API_URL = "https://api.test/v1"


def _token_payload(value: str = "token-1") -> dict:
    return {
        "access_token": value,
        "expires_at": int(time.time() * 1000) + 1_800_000,
    }


def _make_provider(
    handler, *, cb_threshold: int = 3, cb_recovery: float = 600.0
) -> GigaChatEmbeddingProvider:
    provider = GigaChatEmbeddingProvider(
        credentials=CREDENTIALS,
        auth_url=AUTH_URL,
        api_url=API_URL,
        model="Embeddings",
        cb_threshold=cb_threshold,
        cb_recovery=cb_recovery,
    )
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider._client = http_client
    provider._auth._client = http_client
    return provider


class TestGigaChatEmbeddingProvider:
    """Тесты провайдера эмбеддингов GigaChat."""

    def test_dimension(self):
        assert GigaChatEmbeddingProvider.DIMENSION == 1536

    @pytest.mark.asyncio
    async def test_embed_empty_returns_empty(self):
        provider = _make_provider(lambda request: httpx.Response(500))
        assert await provider.embed([]) == []

    @pytest.mark.asyncio
    async def test_embed_request_shape_and_order(self):
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 1, "embedding": [2.0, 2.0]},
                        {"index": 0, "embedding": [1.0, 1.0]},
                    ]
                },
            )

        provider = _make_provider(handler)
        vectors = await provider.embed(["первый", "второй"])

        assert vectors == [[1.0, 1.0], [2.0, 2.0]]
        embed_request = requests[1]
        assert embed_request.method == "POST"
        assert str(embed_request.url) == f"{API_URL}/embeddings"
        assert embed_request.headers["authorization"] == "Bearer token-1"
        payload = json.loads(embed_request.content)
        assert payload == {"model": "Embeddings", "input": ["первый", "второй"]}

    @pytest.mark.asyncio
    async def test_embed_refreshes_token_on_401(self):
        tokens = iter(["token-1", "token-2"])
        oauth_calls = 0
        embed_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal oauth_calls, embed_calls
            if request.url.path.endswith("/oauth"):
                oauth_calls += 1
                return httpx.Response(200, json=_token_payload(next(tokens)))
            embed_calls += 1
            if embed_calls == 1:
                return httpx.Response(401, json={"message": "expired"})
            assert request.headers["authorization"] == "Bearer token-2"
            return httpx.Response(
                200, json={"data": [{"index": 0, "embedding": [1.0]}]}
            )

        provider = _make_provider(handler)
        assert await provider.embed(["текст"]) == [[1.0]]
        assert oauth_calls == 2
        assert embed_calls == 2

    @pytest.mark.asyncio
    async def test_embed_http_error_raises(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(500, json={"message": "boom"})

        provider = _make_provider(handler)
        with pytest.raises(EmbeddingProviderError):
            await provider.embed(["текст"])

    @pytest.mark.asyncio
    async def test_embed_count_mismatch_raises(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            return httpx.Response(
                200, json={"data": [{"index": 0, "embedding": [1.0]}]}
            )

        provider = _make_provider(handler)
        with pytest.raises(EmbeddingProviderError):
            await provider.embed(["раз", "два"])

    @pytest.mark.asyncio
    async def test_circuit_breaker_opens_and_recovers(self):
        state = {"fail": True}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/oauth"):
                return httpx.Response(200, json=_token_payload())
            if state["fail"]:
                return httpx.Response(500, json={"message": "boom"})
            return httpx.Response(
                200, json={"data": [{"index": 0, "embedding": [1.0]}]}
            )

        provider = _make_provider(handler, cb_threshold=2, cb_recovery=0.05)

        with pytest.raises(EmbeddingProviderError):
            await provider.embed(["раз"])
        with pytest.raises(EmbeddingProviderError):
            await provider.embed(["два"])
        with pytest.raises(CircuitOpenError):
            await provider.embed(["три"])

        state["fail"] = False
        await asyncio.sleep(0.1)
        assert await provider.embed(["четыре"]) == [[1.0]]


class TestCreateEmbeddingProvider:
    """Тесты фабрики провайдеров эмбеддингов."""

    def test_default_is_local(self, env_values):
        settings = Settings(_env_file=None, **env_values)
        provider = create_embedding_provider(settings)
        assert isinstance(provider, LocalEmbeddingProvider)
        assert provider.dimension == 1024

    def test_gigachat_option(self, env_values):
        settings = Settings(
            _env_file=None,
            **{**env_values, "EMBEDDING_PROVIDER": "gigachat"},
        )
        provider = create_embedding_provider(settings)
        assert isinstance(provider, GigaChatEmbeddingProvider)


class TestLocalEmbeddingPrefixes:
    """Префиксы асимметричной модели e5 (без загрузки модели)."""

    def test_apply_prefix(self):
        assert _apply_prefix(["a", "b"], "passage: ") == ["passage: a", "passage: b"]

    @pytest.mark.asyncio
    async def test_embed_adds_passage_prefix(self, monkeypatch):
        provider = LocalEmbeddingProvider()
        captured: list[str] = []

        def fake_embed_sync(texts: list[str]) -> list[list[float]]:
            captured.extend(texts)
            return [[0.5] for _ in texts]

        monkeypatch.setattr(provider, "_embed_sync", fake_embed_sync)
        assert await provider.embed(["документ"]) == [[0.5]]
        assert captured == ["passage: документ"]

    @pytest.mark.asyncio
    async def test_embed_query_adds_query_prefix(self, monkeypatch):
        provider = LocalEmbeddingProvider()
        captured: list[str] = []

        def fake_embed_sync(texts: list[str]) -> list[list[float]]:
            captured.extend(texts)
            return [[0.5] for _ in texts]

        monkeypatch.setattr(provider, "_embed_sync", fake_embed_sync)
        assert await provider.embed_query("вопрос") == [0.5]
        assert captured == ["query: вопрос"]

    @pytest.mark.asyncio
    async def test_gigachat_embed_query_no_prefix(self, monkeypatch):
        provider = GigaChatEmbeddingProvider(
            credentials=CREDENTIALS,
            auth_url=AUTH_URL,
            api_url=API_URL,
        )
        captured: list[list[str]] = []

        async def fake_embed(texts: list[str]) -> list[list[float]]:
            captured.append(texts)
            return [[1.0] for _ in texts]

        monkeypatch.setattr(provider, "embed", fake_embed)
        assert await provider.embed_query("вопрос") == [1.0]
        assert captured == [["вопрос"]]
