"""Чанкинг документов: разбивка на чанки с перекрытием.

Используем character-based чанкинг с разбиением по абзацам/предложениям
для сохранения семантической целостности.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from concierge_bot.rag.loaders import Document

logger = logging.getLogger(__name__)

# Регулярка для разбиения на предложения (упрощённая)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True, slots=True)
class Chunk:
    """Чанк текста с метаданными."""

    text: str
    source: str
    doc_type: str
    chunk_index: int
    metadata: dict[str, Any] = field(default_factory=dict)


def chunk_document(
    document: Document,
    chunk_size: int = 500,
    chunk_overlap: int = 50,
) -> list[Chunk]:
    """Разбивает документ на чанки с перекрытием.

    Алгоритм:
    1. Если документ меньше chunk_size — возвращаем как один чанк.
    2. Разбиваем по абзацам, затем объединяем в чанки.
    3. Перекрываем соседние чанки на chunk_overlap символов.

    Args:
        document: Загруженный документ.
        chunk_size: Максимальная длина чанка в символах.
        chunk_overlap: Количество пересекающихся символов.

    Returns:
        Список чанков.
    """
    content = document.content
    if not content:
        logger.warning("Пустой документ: %s", document.source)
        return []

    # Если документ помещается в один чанк
    if len(content) <= chunk_size:
        return [
            Chunk(
                text=content,
                source=document.source,
                doc_type=document.doc_type,
                chunk_index=0,
                metadata=document.metadata,
            )
        ]

    # Разбиваем на абзацы
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]

    chunks: list[Chunk] = []
    current_chunk: list[str] = []
    current_length = 0
    chunk_index = 0

    for paragraph in paragraphs:
        para_length = len(paragraph)

        # Если абзац сам по себе больше chunk_size — разбиваем по предложениям
        if para_length > chunk_size:
            # Сначала добавляем текущий чанк, если есть
            if current_chunk:
                chunks.append(_make_chunk(current_chunk, document, chunk_index))
                chunk_index += 1
                current_chunk = []
                current_length = 0

            # Разбиваем длинный абзац по предложениям
            sentences = _SENTENCE_END.split(paragraph)
            for sentence in sentences:
                sentence = sentence.strip()
                if not sentence:
                    continue
                if len(sentence) <= chunk_size:
                    current_chunk.append(sentence)
                    current_length += len(sentence)
                else:
                    # Предложение слишком длинное — режем по символам
                    if current_chunk:
                        chunks.append(_make_chunk(current_chunk, document, chunk_index))
                        chunk_index += 1
                        current_chunk = []
                        current_length = 0

                    for i in range(0, len(sentence), chunk_size - chunk_overlap):
                        slice_text = sentence[i : i + chunk_size]
                        chunks.append(
                            Chunk(
                                text=slice_text,
                                source=document.source,
                                doc_type=document.doc_type,
                                chunk_index=chunk_index,
                                metadata=document.metadata,
                            )
                        )
                        chunk_index += 1
        else:
            # Абзац помещается — проверяем, влезет ли в текущий чанк
            separator = 1 if current_chunk else 0
            if current_length + para_length + separator <= chunk_size:
                current_chunk.append(paragraph)
                current_length += para_length + separator
            else:
                # Текущий чанк заполнен — добавляем с overlap
                if current_chunk:
                    chunks.append(_make_chunk(current_chunk, document, chunk_index))
                    chunk_index += 1

                    if chunk_overlap > 0:
                        last_text = current_chunk[-1]
                        overlap_text = (
                            last_text[-chunk_overlap:]
                            if len(last_text) > chunk_overlap
                            else last_text
                        )
                        current_chunk = [overlap_text, paragraph]
                        current_length = len(overlap_text) + len(paragraph) + 1
                    else:
                        current_chunk = [paragraph]
                        current_length = len(paragraph)
                else:
                    current_chunk = [paragraph]
                    current_length = len(paragraph)

    # Добавляем последний чанк
    if current_chunk:
        chunks.append(_make_chunk(current_chunk, document, chunk_index))

    logger.info(
        "Документ '%s': %d чанков (размер=%d, overlap=%d)",
        document.source,
        len(chunks),
        chunk_size,
        chunk_overlap,
    )
    return chunks


def _make_chunk(
    parts: list[str],
    document: Document,
    index: int,
) -> Chunk:
    """Создаёт чанк из списка частей."""
    text = "\n\n".join(parts)
    return Chunk(
        text=text,
        source=document.source,
        doc_type=document.doc_type,
        chunk_index=index,
        metadata=document.metadata,
    )
