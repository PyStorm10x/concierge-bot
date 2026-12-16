"""Тесты retriever и prompt."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from concierge_bot.rag.prompt import SYSTEM_PROMPT, build_prompt, build_user_message
from concierge_bot.rag.retriever import Retriever


class TestPrompt:
    """Тесты формирования промпта."""

    def test_system_prompt_exists(self):
        """System prompt содержит инструкции и маркеры контекста."""
        assert "ТОЛЬКО" in SYSTEM_PROMPT
        assert "<<<CONTEXT>>>" in SYSTEM_PROMPT
        assert "<<<END_CONTEXT>>>" in SYSTEM_PROMPT
        assert "Не выдумывай" in SYSTEM_PROMPT

    def test_build_user_message_with_context(self):
        """build_user_message добавляет контекст и вопрос."""
        message = build_user_message("Как вернуть товар?", "Ответ о возврате.")
        assert "Ответ о возврате." in message
        assert "Как вернуть товар?" in message

    def test_build_user_message_without_context(self):
        """build_user_message без контекста → предупреждение."""
        message = build_user_message("Какой ваш адрес?", "")
        assert "Контекст не предоставлен" in message
        assert "Какой ваш адрес?" in message

    def test_build_prompt_contains_system_and_user(self):
        """build_prompt объединяет system и user части."""
        prompt = build_prompt("Вопрос", "Контекст")
        assert SYSTEM_PROMPT in prompt
        assert "Контекст" in prompt
        assert "Вопрос" in prompt


def _make_mock_store(results):
    store = MagicMock()
    store.search = AsyncMock(return_value=results)
    return store


class TestRetriever:
    """Тесты retriever с моками."""

    @pytest.mark.asyncio
    async def test_retrieve_above_threshold(self):
        """Поиск с similarity выше порога → has_answer=True."""
        mock_results = [
            {
                "text": "Ответ на вопрос",
                "metadata": {"source": "doc1.txt"},
                "distance": 0.3,  # similarity = 1 - 0.3/2 = 0.85
                "id": "doc1:0",
            }
        ]
        store = _make_mock_store(mock_results)
        retriever = Retriever(vector_store=store, top_k=5, similarity_threshold=0.7)
        result = await retriever.retrieve("Вопрос")

        assert result.has_answer is True
        assert len(result.chunks) == 1
        assert abs(result.chunks[0].similarity - 0.85) < 0.001
        assert "Ответ на вопрос" in result.context
        assert result.sources == ["doc1.txt"]

    @pytest.mark.asyncio
    async def test_retrieve_below_threshold(self):
        """Поиск с similarity ниже порога → has_answer=False."""
        mock_results = [
            {
                "text": "Нерелевантный текст",
                "metadata": {"source": "doc2.txt"},
                "distance": 1.8,  # similarity = 0.1
                "id": "doc2:0",
            }
        ]
        store = _make_mock_store(mock_results)
        retriever = Retriever(vector_store=store, top_k=5, similarity_threshold=0.7)
        result = await retriever.retrieve("Нерелевантный вопрос")

        assert result.has_answer is False
        assert len(result.chunks) == 1
        assert abs(result.chunks[0].similarity - 0.1) < 0.001

    @pytest.mark.asyncio
    async def test_retrieve_no_results(self):
        """Поиск без результатов → has_answer=False."""
        store = _make_mock_store([])
        retriever = Retriever(vector_store=store, top_k=5, similarity_threshold=0.7)
        result = await retriever.retrieve("Ничего не найдено")

        assert result.has_answer is False
        assert len(result.chunks) == 0
        assert result.context == ""
        assert result.sources == []

    @pytest.mark.asyncio
    async def test_retrieve_multiple_chunks(self):
        """Поиск возвращает несколько чанков."""
        mock_results = [
            {
                "text": f"Чанк {i}",
                "metadata": {"source": f"doc{i}.txt"},
                "distance": 0.2 + i * 0.1,
                "id": f"doc{i}:0",
            }
            for i in range(3)
        ]
        store = _make_mock_store(mock_results)
        retriever = Retriever(vector_store=store, top_k=5, similarity_threshold=0.7)
        result = await retriever.retrieve("Вопрос")

        assert len(result.chunks) == 3
        assert result.has_answer is True

    def test_update_threshold(self):
        """Обновление порога similarity."""
        store = _make_mock_store([])
        retriever = Retriever(vector_store=store, similarity_threshold=0.7)
        retriever.update_threshold(0.9)
        assert retriever._threshold == 0.9

    @pytest.mark.asyncio
    async def test_context_joins_chunks(self):
        """context объединяет чанки с разделителем."""
        mock_results = [
            {
                "text": "Первый чанк",
                "metadata": {"source": "doc1.txt"},
                "distance": 0.1,
                "id": "doc1:0",
            },
            {
                "text": "Второй чанк",
                "metadata": {"source": "doc2.txt"},
                "distance": 0.2,
                "id": "doc2:0",
            },
        ]
        store = _make_mock_store(mock_results)
        retriever = Retriever(vector_store=store, similarity_threshold=0.7)
        result = await retriever.retrieve("Вопрос")

        assert "Первый чанк" in result.context
        assert "Второй чанк" in result.context
        assert "---" in result.context
