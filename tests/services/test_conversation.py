"""Тесты ConversationService: fallback, кэш, генерация."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from concierge_bot.rag.prompt import (
    FALLBACK_MESSAGE,
    NO_INFO_PREFIX,
    PARTIAL_MATCH_PREFIX,
)
from concierge_bot.rag.retriever import RetrievalResult, RetrievedChunk
from concierge_bot.services.conversation import ConversationService


def _chunk(text: str = "Ответ", source: str = "doc.txt") -> RetrievedChunk:
    return RetrievedChunk(
        text=text,
        source=source,
        distance=0.2,
        similarity=0.9,
        metadata={"source": source},
    )


def _retrieval(has_answer: bool, chunks=None) -> RetrievalResult:
    return RetrievalResult(chunks=chunks or [], has_answer=has_answer)


def _make_service(
    *,
    llm_answer: str | None = "Ответ LLM",
    llm_error: bool = False,
    has_answer: bool = True,
    chunks=None,
    cached: str | None = None,
    fallback_to_llm: bool = False,
):
    llm = MagicMock()
    if llm_error:
        llm.generate = AsyncMock(side_effect=RuntimeError("boom"))
    else:
        llm.generate = AsyncMock(return_value=llm_answer)

    retriever = MagicMock()
    retrieval_chunks = [_chunk()] if chunks is None else chunks
    retriever.retrieve = AsyncMock(
        return_value=_retrieval(has_answer, retrieval_chunks)
    )

    cache = MagicMock()
    cache.get = AsyncMock(return_value=cached)
    cache.set = AsyncMock()

    database = MagicMock()
    database.log_query = AsyncMock()

    service = ConversationService(
        llm,
        retriever,
        answer_cache=cache,
        database=database,
        fallback_to_llm=fallback_to_llm,
    )
    return service, llm, retriever, cache, database


class TestConversationService:
    """Тесты пайплайна генерации ответа."""

    @pytest.mark.asyncio
    async def test_success_uses_context(self):
        service, llm, _retriever, cache, database = _make_service(
            llm_answer="Ответ по контексту"
        )
        result = await service.process("u1", "Как вернуть товар?")

        assert result.answer == "Ответ по контексту"
        assert result.has_context is True
        assert result.fallback is False
        assert result.sources == ["doc.txt"]
        llm.generate.assert_awaited_once()
        cache.set.assert_awaited_once()
        database.log_query.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_fallback_when_no_context(self):
        """При similarity ниже порога — fallback и предложение оператора."""
        service, llm, _retriever, _cache, database = _make_service(has_answer=False)
        result = await service.process("u1", "Совсем неизвестный вопрос")

        assert result.fallback is True
        assert result.answer == FALLBACK_MESSAGE
        assert result.sources == []
        assert result.answer_source == "operator"
        llm.generate.assert_not_awaited()
        database.log_query.assert_awaited_once()
        assert database.log_query.await_args.kwargs["fallback"] is True

    @pytest.mark.asyncio
    async def test_weak_context_answer(self):
        """Частичное совпадение → ответ по базе с оговоркой."""
        weak = RetrievedChunk(
            text="частично",
            source="doc.txt",
            distance=0.8,
            similarity=0.6,
            metadata={"source": "doc.txt"},
        )
        service, llm, *_ = _make_service(
            has_answer=False, chunks=[weak], fallback_to_llm=True
        )
        result = await service.process("u1", "частично похожий вопрос")

        assert result.answer_source == "kb_weak"
        assert result.answer.startswith(PARTIAL_MATCH_PREFIX)
        assert result.has_context is False
        assert result.fallback is True
        llm.generate.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_free_llm_answer_when_no_context(self):
        """Нет совпадений + fallback_to_llm → свободный ответ ИИ."""
        service, llm, *_ = _make_service(
            has_answer=False, chunks=[], fallback_to_llm=True
        )
        result = await service.process("u1", "Как сварить борщ?")

        assert result.answer_source == "llm"
        assert result.answer.startswith(NO_INFO_PREFIX)
        assert result.fallback is True
        llm.generate.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_operator_fallback_when_disabled(self):
        """fallback_to_llm=False → прежнее поведение (оператор)."""
        service, llm, *_ = _make_service(
            has_answer=False, chunks=[], fallback_to_llm=False
        )
        result = await service.process("u1", "вопрос")

        assert result.answer_source == "operator"
        assert result.answer == FALLBACK_MESSAGE
        llm.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_cache_hit(self):
        """Ответ из кэша — LLM и retriever не вызываются."""
        service, llm, retriever, _cache, database = _make_service(cached="Из кэша")
        result = await service.process("u1", "частый вопрос")

        assert result.from_cache is True
        assert result.answer == "Из кэша"
        llm.generate.assert_not_awaited()
        retriever.retrieve.assert_not_awaited()
        assert database.log_query.await_args.kwargs["from_cache"] is True

    @pytest.mark.asyncio
    async def test_llm_error_falls_back(self):
        """Ошибка LLM → fallback, а не исключение наружу."""
        service, _llm, _retriever, _cache, database = _make_service(llm_error=True)
        result = await service.process("u1", "вопрос")

        assert result.fallback is True
        assert result.answer == FALLBACK_MESSAGE
        assert database.log_query.await_args.kwargs["fallback"] is True

    @pytest.mark.asyncio
    async def test_stats_counters(self):
        service, *_ = _make_service()
        await service.process("u1", "вопрос")
        stats = service.get_stats()
        assert stats["total_queries"] == 1
        assert stats["kb_answers"] == 1
        assert stats["fallback_count"] == 0
        assert stats["fallback_rate"] == 0.0

    @pytest.mark.asyncio
    async def test_retrieval_circuit_open_falls_back(self):
        """CircuitOpenError при retrieve → fallback оператору, а не исключение."""
        from concierge_bot.app.exceptions import CircuitOpenError

        service, llm, retriever, _cache, database = _make_service()
        retriever.retrieve = AsyncMock(side_effect=CircuitOpenError("open"))
        result = await service.process("u1", "вопрос")

        assert result.answer_source == "operator"
        assert result.fallback is True
        assert result.has_context is False
        llm.generate.assert_not_awaited()
        assert database.log_query.await_args.kwargs["fallback"] is True

    @pytest.mark.asyncio
    async def test_retrieval_embedding_error_falls_back(self):
        """EmbeddingError при retrieve → fallback оператору."""
        from concierge_bot.app.exceptions import EmbeddingProviderError

        service, llm, retriever, _cache, database = _make_service()
        retriever.retrieve = AsyncMock(side_effect=EmbeddingProviderError("down"))
        result = await service.process("u1", "вопрос")

        assert result.answer_source == "operator"
        assert result.fallback is True
        llm.generate.assert_not_awaited()
        assert database.log_query.await_args.kwargs["fallback"] is True

    @pytest.mark.asyncio
    async def test_works_without_cache_and_database(self):
        llm = MagicMock()
        llm.generate = AsyncMock(return_value="ok")
        retriever = MagicMock()
        retriever.retrieve = AsyncMock(return_value=_retrieval(True, [_chunk()]))
        service = ConversationService(llm, retriever)
        result = await service.process("u1", "вопрос")
        assert result.answer == "ok"
