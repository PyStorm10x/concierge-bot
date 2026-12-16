"""Временная проверка сценария «частичное совпадение» с реальным LLM."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from support_bot.llm.ollama_client import OllamaClient
from support_bot.rag.retriever import RetrievalResult, RetrievedChunk
from support_bot.services.conversation import ConversationService


def _chunk(text: str, source: str, similarity: float) -> RetrievedChunk:
    return RetrievedChunk(
        text=text,
        source=source,
        distance=1.0 - similarity,
        similarity=similarity,
        metadata={"source": source},
    )


async def main() -> None:
    llm = OllamaClient(model="qwen3.5:4b", timeout=120, retries=1)
    chunks = [
        _chunk("Аккумулятор автомобиля требует подзарядки зимой.", "03_battery.md", 0.685),
        _chunk("Тормозные колодки меняют каждые 30 000 км.", "02_brakes.md", 0.68),
    ]
    retriever = MagicMock()
    retriever.retrieve = AsyncMock(
        return_value=RetrievalResult(chunks=chunks, has_answer=False)
    )
    service = ConversationService(
        llm, retriever, fallback_to_llm=True, min_score_for_llm=0.45
    )
    try:
        result = await service.process("u1", "Как сварить борщ?")
        with open("_out.txt", "w", encoding="utf-8") as fh:
            fh.write(f"SOURCE={result.answer_source}\n")
            fh.write(f"FALLBACK={result.fallback}\n")
            fh.write(result.answer)
    finally:
        await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())
