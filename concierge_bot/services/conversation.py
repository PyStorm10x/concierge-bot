"""Сервис генерации ответов с защитой от галлюцинаций.

Пайплайн:
1. Проверяем Redis-кэш.
2. Ищем релевантные чанки через Retriever.
3. Выбираем режим ответа:
   - уверенное совпадение → ответ строго по базе знаний (строгий промпт);
   - база не помогла → свободный ответ ИИ общими знаниями (без контекста),
     с пометкой о частичном совпадении или об отсутствии информации;
   - фолбэк выключен → передача оператору.
4. Кэшируем ответы по базе знаний.
5. Логируем запрос в БД и статистику.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from concierge_bot.app.exceptions import (
    CircuitOpenError,
    EmbeddingError,
    LlmError,
    VectorStoreError,
)
from concierge_bot.app.metrics import (
    CACHE_HITS_TOTAL,
    CACHE_MISSES_TOTAL,
    LLM_ERRORS_TOTAL,
    QUESTION_LATENCY,
    QUESTIONS_TOTAL,
)
from concierge_bot.llm.base import LlmClient
from concierge_bot.rag.prompt import (
    FALLBACK_MESSAGE,
    GENERAL_SYSTEM_PROMPT,
    NO_INFO_PREFIX,
    PARTIAL_MATCH_PREFIX,
)
from concierge_bot.rag.retriever import Retriever
from concierge_bot.services.cache import AnswerCache

if TYPE_CHECKING:
    from concierge_bot.storage.repository import Database

logger = logging.getLogger(__name__)

# Режимы ответа (AnswerResult.answer_source).
SOURCE_KB = "kb"  # уверенный ответ по базе знаний
SOURCE_KB_WEAK = "kb_weak"  # частичное совпадение, ответ ИИ с пометкой
SOURCE_LLM = "llm"  # свободный ответ ИИ (в базе ничего нет)
SOURCE_OPERATOR = "operator"  # заглушка «передаю оператору»
SOURCE_CACHE = "cache"  # ответ из кэша


@dataclass(frozen=True, slots=True)
class AnswerResult:
    """Результат генерации ответа."""

    answer: str
    has_context: bool  # True если ответ строился по контексту базы
    from_cache: bool  # True если ответ из кэша
    fallback: bool  # True если ответ не из базы знаний (LLM или оператор)
    sources: list[str] = field(default_factory=list)
    answer_source: str = SOURCE_KB  # kb | kb_weak | llm | operator | cache


class ConversationService:
    """Сервис обработки вопросов пользователей.

    Объединяет RAG-пайплайн, кэширование, fallback и логирование.
    """

    def __init__(
        self,
        llm_client: LlmClient,
        retriever: Retriever,
        answer_cache: AnswerCache | None = None,
        database: Database | None = None,
        *,
        fallback_to_llm: bool = False,
        min_score_for_llm: float = 0.45,
    ) -> None:
        """
        Args:
            llm_client: LLM-клиент.
            retriever: Поиск по базе знаний.
            answer_cache: Кэш ответов (Redis), опционально.
            database: Репозиторий истории запросов, опционально.
            fallback_to_llm: Если база не помогла — отвечать через LLM
                (свободный ответ), а не передавать оператору.
            min_score_for_llm: Порог схожести, отделяющий «частичное
                совпадение» (с пометкой) от «в базе ничего нет».
        """
        self._llm = llm_client
        self._retriever = retriever
        self._cache = answer_cache
        self._database = database
        self._fallback_to_llm = fallback_to_llm
        self._min_score_for_llm = min_score_for_llm
        self._stats = _Stats()

    async def process(self, user_id: str, question: str) -> AnswerResult:
        """Обрабатывает вопрос пользователя (с метриками Prometheus)."""
        t0 = time.monotonic()
        try:
            result = await self._process_inner(user_id, question)
            QUESTIONS_TOTAL.labels(answer_source=result.answer_source).inc()
            if result.from_cache:
                CACHE_HITS_TOTAL.inc()
            else:
                CACHE_MISSES_TOTAL.inc()
            return result
        except LlmError as exc:
            LLM_ERRORS_TOTAL.labels(error_type=type(exc).__name__).inc()
            raise
        finally:
            QUESTION_LATENCY.observe(time.monotonic() - t0)

    async def _process_inner(self, user_id: str, question: str) -> AnswerResult:
        """Внутренняя логика обработки вопроса.

        Args:
            user_id: ID пользователя.
            question: Вопрос пользователя.

        Returns:
            AnswerResult с ответом и метаданными.
        """
        # 1. Проверяем кэш
        if self._cache is not None:
            cached = await self._cache.get(question)
            if cached is not None:
                logger.info("Ответ из кэша для user %s", user_id)
                self._stats.hit()
                await self._log(user_id, question, cached, from_cache=True)
                return AnswerResult(
                    answer=cached,
                    has_context=False,
                    from_cache=True,
                    fallback=False,
                    answer_source=SOURCE_CACHE,
                )

        # 2. Ищем релевантные чанки
        try:
            retrieval = await self._retriever.retrieve(question)
        except (CircuitOpenError, EmbeddingError, VectorStoreError) as exc:
            logger.warning("Retrieval недоступен, fallback оператору: %s", exc)
            answer = (
                "Извините, база знаний временно недоступна. "
                "Передаю ваш вопрос оператору."
            )
            self._stats.error()
            await self._log(user_id, question, answer, fallback=True)
            return AnswerResult(
                answer=answer,
                has_context=False,
                from_cache=False,
                fallback=True,
                sources=[],
                answer_source=SOURCE_OPERATOR,
            )
        self._stats.query()
        max_similarity = max(
            (chunk.similarity for chunk in retrieval.chunks), default=0.0
        )

        # 3. Уверенное совпадение → ответ строго по базе знаний
        if retrieval.has_answer:
            return await self._answer_from_kb(user_id, question, retrieval)

        # 4. База не помогла: отвечаем через ИИ (или оператор, если выключено)
        if not self._fallback_to_llm:
            return await self._answer_operator(user_id, question)

        partial = bool(retrieval.chunks) and max_similarity >= self._min_score_for_llm
        return await self._answer_free(user_id, question, partial=partial)

    async def _answer_from_kb(
        self,
        user_id: str,
        question: str,
        retrieval: Any,
    ) -> AnswerResult:
        """Отвечает по найденному контексту (строгий RAG-промпт)."""
        context = retrieval.context
        sources = retrieval.sources

        try:
            answer = await self._llm.generate(question, context)
        except Exception as exc:
            logger.error("Ошибка LLM для user %s: %s", user_id, exc)
            self._stats.error()
            await self._log(
                user_id, question, FALLBACK_MESSAGE, fallback=True, sources=sources
            )
            return AnswerResult(
                answer=FALLBACK_MESSAGE,
                has_context=True,
                from_cache=False,
                fallback=True,
                sources=sources,
                answer_source=SOURCE_OPERATOR,
            )

        self._stats.kb()

        # Кэшируем ответы по базе знаний (они детерминированы относительно БД)
        if self._cache is not None:
            await self._cache.set(question, answer)

        await self._log(user_id, question, answer, sources=sources)
        logger.info("Ответ по базе для user %s (sources=%d)", user_id, len(sources))
        return AnswerResult(
            answer=answer,
            has_context=True,
            from_cache=False,
            fallback=False,
            sources=sources,
            answer_source=SOURCE_KB,
        )

    async def _answer_free(
        self,
        user_id: str,
        question: str,
        *,
        partial: bool,
    ) -> AnswerResult:
        """Свободный ответ LLM по общим знаниям (без контекста базы).

        Args:
            partial: Был ли найден частично похожий фрагмент (влияет на пометку).
        """
        try:
            answer = await self._llm.generate(
                question, "", system_prompt=GENERAL_SYSTEM_PROMPT
            )
        except Exception as exc:
            logger.error("Ошибка LLM (свободный ответ) для user %s: %s", user_id, exc)
            self._stats.error()
            await self._log(user_id, question, FALLBACK_MESSAGE, fallback=True)
            return AnswerResult(
                answer=FALLBACK_MESSAGE,
                has_context=False,
                from_cache=False,
                fallback=True,
                answer_source=SOURCE_OPERATOR,
            )

        if partial:
            answer = PARTIAL_MATCH_PREFIX + answer
            self._stats.kb_weak()
            source = SOURCE_KB_WEAK
        else:
            answer = NO_INFO_PREFIX + answer
            self._stats.llm()
            source = SOURCE_LLM

        await self._log(user_id, question, answer, fallback=True)
        logger.info("Свободный ответ ИИ для user %s (partial=%s)", user_id, partial)
        return AnswerResult(
            answer=answer,
            has_context=False,
            from_cache=False,
            fallback=True,
            answer_source=source,
        )

    async def _answer_operator(self, user_id: str, question: str) -> AnswerResult:
        """Заглушка: ответа нет, вопрос передаётся оператору."""
        self._stats.operator()
        await self._log(user_id, question, FALLBACK_MESSAGE, fallback=True)
        return AnswerResult(
            answer=FALLBACK_MESSAGE,
            has_context=False,
            from_cache=False,
            fallback=True,
            answer_source=SOURCE_OPERATOR,
        )

    async def _log(
        self,
        user_id: str,
        question: str,
        answer: str,
        *,
        fallback: bool = False,
        from_cache: bool = False,
        sources: list[str] | None = None,
    ) -> None:
        """Пишет запрос в БД (если БД сконфигурирована)."""
        if self._database is None:
            return
        await self._database.log_query(
            user_id=user_id,
            question=question,
            answer=answer,
            fallback=fallback,
            from_cache=from_cache,
            sources=sources,
        )

    def get_stats(self) -> dict[str, Any]:
        """Возвращает статистику сервиса (in-memory)."""
        return self._stats.to_dict()


class _Stats:
    """Внутренняя статистика по режимам ответа."""

    def __init__(self) -> None:
        self._queries: int = 0
        self._kb: int = 0
        self._kb_weak: int = 0
        self._llm: int = 0
        self._operator: int = 0
        self._cache_hits: int = 0
        self._errors: int = 0

    def query(self) -> None:
        self._queries += 1

    def kb(self) -> None:
        self._kb += 1

    def kb_weak(self) -> None:
        self._kb_weak += 1

    def llm(self) -> None:
        self._llm += 1

    def operator(self) -> None:
        self._operator += 1

    def hit(self) -> None:
        self._cache_hits += 1

    def error(self) -> None:
        self._errors += 1

    def to_dict(self) -> dict[str, Any]:
        total = self._queries + self._cache_hits
        kb_miss = self._llm + self._operator
        return {
            "total_queries": self._queries,
            "kb_answers": self._kb,
            "kb_weak_answers": self._kb_weak,
            "llm_answers": self._llm,
            "operator_fallbacks": self._operator,
            "fallback_count": kb_miss,
            "cache_hits": self._cache_hits,
            "errors": self._errors,
            "fallback_rate": (round(kb_miss / total * 100, 1) if total else 0.0),
        }
