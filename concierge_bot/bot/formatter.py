"""Форматирование ответов бота: Markdown + InlineKeyboard с источниками.

Превращает сырой ответ LLM в отформатированный Markdown-текст и формирует
клавиатуру с кнопками-ссылками на источники (документы, URL).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

# Максимальное число кнопок в одной клавиатуре (лимит Telegram).
MAX_KEYBOARD_BUTTONS = 8
# Максимальная длина текста кнопки.
MAX_BUTTON_TEXT = 64
# Максимальная длина превью источника.
MAX_SOURCE_PREVIEW = 80
# Максимальная длина отформатированного ответа (с запасом под Markdown-символы).
MAX_ANSWER_LENGTH = 4000


@dataclass(frozen=True, slots=True)
class FormattedAnswer:
    """Отформатированный ответ для отправки через Telegram."""

    text: str
    keyboard: InlineKeyboardMarkup | None = None
    parse_mode: str = "HTML"  # HTML надёжнее Markdown в Telegram API


# ── Форматирование текста ─────────────────────────────────────────


def _escape_html(text: str) -> str:
    """Экранирует HTML-сущности в тексте."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Маркер для временной подстановки уже сгенерированного HTML-фрагмента.
# Символ \x00 в обычном тексте ответа не встречается, поэтому маркеры не
# конфликтуют с содержимым.
_PLACEHOLDER = "\x00{}\x00"
_PLACEHOLDER_RE = re.compile(r"\x00(\d+)\x00")
# Регулярное выражение для поиска открывающих/закрывающих тегов.
_TAG_RE = re.compile(r"</?([a-zA-Z]+)[^>]*>")


def _stash(store: list[str], html: str) -> str:
    """Сохраняет готовый HTML-фрагмент и возвращает маркер-заглушку."""
    store.append(html)
    return _PLACEHOLDER.format(len(store) - 1)


def _format_markdown_to_html(text: str) -> str:
    """Конвертирует Markdown-разметку в HTML для Telegram.

    Поддерживаемые конструкции:
    - **bold** → <b>bold</b>
    - _italic_ → <em>italic</em>
    - `code` → <code>code</code>
    - ```code block``` → <pre>code block</pre>
    - [link](url) → <a href="url">link</a>

    Реализация в один проход с «заглушками»: готовые HTML-фрагменты
    (код-блоки, inline-код, ссылки) сразу заменяются маркерами и больше
    не участвуют в последующих заменах. Так регулярные выражения не могут
    «перепрыгнуть» через уже вставленный тег и породить несбалансированную
    разметку — именно из-за этого Telegram отвечал
    ``can't parse entities: Unmatched end tag``.
    """
    store: list[str] = []

    # 1) Кодовые блоки ```...``` (с необязательным указанием языка)
    text = re.sub(
        r"```[^\n`]*\n?([\s\S]*?)```",
        lambda m: _stash(store, f"<pre>{_escape_html(m.group(1).strip())}</pre>"),
        text,
    )

    # 2) Inline-код `...` (в пределах одной строки)
    text = re.sub(
        r"`([^`\n]+)`",
        lambda m: _stash(store, f"<code>{_escape_html(m.group(1))}</code>"),
        text,
    )

    # 3) Ссылки [text](url)
    text = re.sub(
        r"\[([^\]\n]+)\]\(([^)\s]+)\)",
        lambda m: _stash(
            store,
            f'<a href="{_escape_html(m.group(2))}">{_escape_html(m.group(1))}</a>',
        ),
        text,
    )

    # 4) Экранируем оставшийся «плоский» текст (уже без готовых тегов)
    text = _escape_html(text)

    # 5) Жирный **...**
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)

    # 6) Курсив _..._ (не внутри слов, чтобы не ломать markdown-списки)
    text = re.sub(r"(?<!\w)_(?!_)([^_\n]+?)_(?!\w)", r"<em>\1</em>", text)

    # 7) Горизонтальная линия --- → пустая строка (Telegram не поддерживает <hr>)
    text = re.sub(r"^---$", "", text, flags=re.MULTILINE)

    # 8) Возвращаем сохранённые HTML-фрагменты на место заглушек
    return _PLACEHOLDER_RE.sub(lambda m: store[int(m.group(1))], text)


def _truncate_html(html: str, max_len: int) -> str:
    """Обрезает HTML до ``max_len`` символов, не разрывая теги.

    Отбрасывает незакрытый тег на границе обрезки и дописывает закрывающие
    теги для всех оставшихся открытыми — чтобы Telegram не отверг сообщение
    из-за несбалансированной разметки.
    """
    if len(html) <= max_len:
        return html

    cut = html[: max_len - 3]
    # Если обрезка попала внутрь тега — убираем его «хвост».
    last_open = cut.rfind("<")
    if last_open > cut.rfind(">"):
        cut = cut[:last_open]

    # Собираем незакрытые теги и закрываем их в обратном порядке.
    open_tags: list[str] = []
    for match in _TAG_RE.finditer(cut):
        name = match.group(1).lower()
        if match.group(0).startswith("</"):
            if open_tags and open_tags[-1] == name:
                open_tags.pop()
        else:
            open_tags.append(name)
    closing = "".join(f"</{tag}>" for tag in reversed(open_tags))

    return cut.rstrip() + "..." + closing


def format_answer_text(answer: str) -> str:
    """Форматирует сырой ответ LLM в HTML-строку для Telegram.

    - Конвертирует Markdown → HTML.
    - Экранирует спецсимволы.
    - Ограничивает длину, не разрывая HTML-теги.
    """
    if not answer:
        return ""

    # Конвертируем Markdown → HTML
    html = _format_markdown_to_html(answer)

    # Ограничиваем длину (Telegram лимит 4096 символов)
    return _truncate_html(html, MAX_ANSWER_LENGTH)


# ── Парсинг источников ─────────────────────────────────────────────


def _parse_source(source: str) -> dict[str, str]:
    """Анализирует строку источника и возвращает структурированные данные.

    Returns:
        Словарь с полями:
        - type: "url" | "file" | "unknown"
        - url: URL (если тип url)
        - filename: имя файла (если тип file)
        - path: полный путь/URL
        - preview: короткое превью для кнопки
    """
    parsed = urlparse(source)

    if parsed.scheme in ("http", "https"):
        # URL-источник
        domain = parsed.netloc
        path_part = parsed.path.rstrip("/")
        if len(path_part) > 40:
            path_part = path_part[:40] + "…"
        preview = f"{domain}{path_part}"
        return {
            "type": "url",
            "url": source,
            "filename": domain + path_part,
            "path": source,
            "preview": preview,
        }

    # Файл-источник
    path = Path(source)
    return {
        "type": "file",
        "url": "",
        "filename": path.name,
        "path": source,
        "preview": (
            source
            if len(source) <= MAX_SOURCE_PREVIEW
            else source[:MAX_SOURCE_PREVIEW] + "…"
        ),
    }


def _truncate(text: str, max_len: int = MAX_BUTTON_TEXT) -> str:
    """Обрезает текст до max_len символов, добавляя … при необходимости."""
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


# ── Формирование клавиатуры ────────────────────────────────────────


def build_source_keyboard(
    sources: list[str],
    *,
    max_buttons: int = MAX_KEYBOARD_BUTTONS,
) -> InlineKeyboardMarkup | None:
    """Создаёт InlineKeyboardMarkup с кнопками-ссылками на источники.

    Args:
        sources: Список строк-источников (URL или пути к файлам).
        max_buttons: Максимальное число кнопок в клавиатуре.

    Returns:
        InlineKeyboardMarkup или None, если источников нет.
    """
    if not sources:
        return None

    # Ограничиваем число кнопок
    sources = sources[:max_buttons]

    buttons: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []

    for source in sources:
        info = _parse_source(source)
        label = _truncate(info["preview"])

        if info["type"] == "url" and info["url"]:
            button = InlineKeyboardButton(
                text=label,
                url=info["url"],
            )
        else:
            # Файл — показываем как текст (без url)
            button = InlineKeyboardButton(
                text=label,
                callback_data=f"src:{_escape_html(info['filename'])}",
            )

        row.append(button)
        if len(row) >= 2:  # Максимум 2 кнопки в строке
            buttons.append(row)
            row = []

    if row:
        buttons.append(row)

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ── Основной публичный API ────────────────────────────────────────


def format_answer(
    answer: str,
    sources: list[str] | None = None,
    *,
    has_context: bool = False,
    from_cache: bool = False,
    fallback: bool = False,
    answer_source: str = "kb",
) -> FormattedAnswer:
    """Форматирует ответ для отправки через Telegram.

    Args:
        answer: Сырой ответ LLM (Markdown).
        sources: Список источников (URL или пути).
        has_context: Был ли ответ основан на базе знаний.
        from_cache: Ответ из кэша.
        fallback: Ответ не из базы (оператор / свободный LLM).
        answer_source: Источник ответа (kb | kb_weak | llm | operator | cache).

    Returns:
        FormattedAnswer с HTML-текстом и клавиатурой.
    """
    # Форматируем текст
    formatted_text = format_answer_text(answer)

    # Формируем клавиатуру источников
    keyboard = None
    if sources and has_context and not fallback and not from_cache:
        keyboard = build_source_keyboard(sources)

    return FormattedAnswer(
        text=formatted_text,
        keyboard=keyboard,
        parse_mode="HTML",
    )
