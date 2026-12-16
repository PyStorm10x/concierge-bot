"""Загрузчики документов для RAG-пайплайна.

Поддерживаемые форматы:
- .txt / .md — текстовые файлы
- .pdf — PDF (pypdf)
- URL — веб-страницы (httpx + BeautifulSoup)
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from concierge_bot.app.exceptions import DocumentLoadError, DocumentParseError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Document:
    """Загруженный документ с метаданными."""

    content: str
    source: str  # путь к файлу или URL
    doc_type: str  # "text", "pdf", "url"
    metadata: dict[str, Any] = field(default_factory=dict)
    chunk_id: int = 0  # заполняется чанкером

    @property
    def length(self) -> int:
        return len(self.content)


class DocumentLoader(ABC):
    """Базовый класс для загрузчиков документов."""

    @abstractmethod
    async def load(self, source: str) -> Document:
        """Загружает документ из источника.

        Args:
            source: Путь к файлу или URL.

        Returns:
            Document с загруженным контентом.

        Raises:
            DocumentLoadError: Если загрузка не удалась.
        """
        ...


class TextLoader(DocumentLoader):
    """Загрузчик текстовых файлов (.txt, .md)."""

    def __init__(self, encoding: str = "utf-8") -> None:
        self._encoding = encoding

    async def load(self, source: str) -> Document:
        try:
            path = Path(source)
            if not path.exists():
                raise DocumentLoadError(f"Файл не найден: {source}")
            content = path.read_text(encoding=self._encoding)
            return Document(
                content=content.strip(),
                source=source,
                doc_type="text",
                metadata={"filename": path.name},
            )
        except DocumentLoadError:
            raise
        except OSError as exc:
            raise DocumentLoadError(f"Не удалось прочитать {source}: {exc}") from exc


class PdfLoader(DocumentLoader):
    """Загрузчик PDF-файлов через pypdf."""

    async def load(self, source: str) -> Document:
        try:
            path = Path(source)
            if not path.exists():
                raise DocumentLoadError(f"PDF-файл не найден: {source}")

            import pypdf

            reader = pypdf.PdfReader(str(path))
            pages = []
            for page in reader.pages:
                text = page.extract_text()
                if text:
                    pages.append(text)

            content = "\n\n".join(pages).strip()
            if not content:
                raise DocumentParseError(
                    f"PDF не содержит извлекаемого текста: {source}"
                )

            return Document(
                content=content,
                source=source,
                doc_type="pdf",
                metadata={
                    "filename": path.name,
                    "pages": len(reader.pages),
                },
            )
        except (DocumentLoadError, DocumentParseError):
            raise
        except ImportError:
            raise DocumentLoadError(
                "pypdf не установлен. Установите: pip install pypdf"
            ) from None
        except Exception as exc:
            raise DocumentLoadError(f"Ошибка парсинга PDF {source}: {exc}") from exc


class UrlLoader(DocumentLoader):
    """Загрузчик веб-страниц через httpx + BeautifulSoup."""

    def __init__(self, timeout: float = 15.0) -> None:
        self._timeout = timeout

    async def load(self, source: str) -> Document:
        try:
            parsed = urlparse(source)
            if parsed.scheme not in ("http", "https"):
                raise DocumentLoadError(f"Неподдерживаемый URL: {source}")

            import httpx
            from bs4 import BeautifulSoup

            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(source)
                response.raise_for_status()

            html = response.text
            soup = BeautifulSoup(html, "html.parser")

            # Удаляем скрипты и стили
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()

            # Извлекаем текст
            text = soup.get_text(separator="\n", strip=True)
            # Сжимаем пустые строки
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            content = "\n".join(lines)

            if not content:
                raise DocumentParseError(f"URL не содержит текста: {source}")

            return Document(
                content=content[:50_000],  # Ограничение размера
                source=source,
                doc_type="url",
                metadata={
                    "url": source,
                    "title": soup.title.string if soup.title else source,
                },
            )
        except (DocumentLoadError, DocumentParseError):
            raise
        except ImportError:
            raise DocumentLoadError(
                "Необходимые пакеты не установлены: pip install httpx beautifulsoup4"
            ) from None
        except Exception as exc:
            raise DocumentLoadError(f"Ошибка загрузки {source}: {exc}") from exc


def get_loader(source: str) -> DocumentLoader:
    """Возвращает подходящий загрузчик по типу источника.

    Args:
        source: Путь к файлу или URL.

    Returns:
        Инициализированный DocumentLoader.

    Raises:
        DocumentLoadError: Если тип файла не поддерживается.
    """
    parsed = urlparse(source)

    # Проверяем URL
    if parsed.scheme in ("http", "https"):
        return UrlLoader()

    # Проверяем расширение файла
    path = Path(source)
    ext = path.suffix.lower()

    if ext in (".txt", ".md", ".text"):
        return TextLoader()
    elif ext == ".pdf":
        return PdfLoader()
    else:
        # По умолчанию — текстовый загрузчик (попытка прочитать как текст)
        logger.warning("Неизвестное расширение '%s', пытаемся прочитать как текст", ext)
        return TextLoader()
