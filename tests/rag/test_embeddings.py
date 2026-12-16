"""Тесты провайдеров эмбеддингов (локальный warmup)."""

from __future__ import annotations

import pytest

from concierge_bot.rag.embeddings import (
    EmbeddingProviderError,
    LocalEmbeddingProvider,
    create_embedding_provider,
)


class TestLocalEmbeddingWarmup:
    """Тесты прогрева локальной модели эмбеддингов."""

    @pytest.mark.asyncio
    async def test_warmup_loads_model(self, monkeypatch):
        provider = LocalEmbeddingProvider()
        calls: list[int] = []

        def fake_load() -> object:
            calls.append(1)
            return object()

        monkeypatch.setattr(provider, "_load_model", fake_load)

        await provider.warmup()

        assert calls == [1]

    @pytest.mark.asyncio
    async def test_embed_empty_returns_empty(self):
        provider = LocalEmbeddingProvider()
        assert await provider.embed([]) == []


class TestCreateEmbeddingProvider:
    """Тесты фабрики провайдеров эмбеддингов."""

    def test_local_has_warmup(self):
        provider = create_embedding_provider("local")
        assert callable(getattr(provider, "warmup", None))

    def test_gigachat_requires_key(self):
        with pytest.raises(EmbeddingProviderError):
            create_embedding_provider("gigachat", api_key=None)

    def test_unknown_provider(self):
        with pytest.raises(EmbeddingProviderError):
            create_embedding_provider("unknown")
