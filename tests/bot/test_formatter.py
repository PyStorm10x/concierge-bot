"""Тесты модуля форматирования ответов (bot/formatter.py)."""

from __future__ import annotations

from concierge_bot.bot.formatter import (
    FormattedAnswer,
    _escape_html,
    _parse_source,
    _truncate,
    build_source_keyboard,
    format_answer,
    format_answer_text,
)


class TestEscapeHtml:
    """Тесты экранирования HTML-сущностей."""

    def test_escapes_ampersand(self):
        assert _escape_html("a & b") == "a &amp; b"

    def test_escapes_angle_brackets(self):
        assert _escape_html("<script>") == "&lt;script&gt;"

    def test_passes_through_plain_text(self):
        assert _escape_html("hello world") == "hello world"


class TestFormatAnswerText:
    """Тесты конвертации Markdown → HTML для Telegram."""

    def test_plain_text(self):
        assert format_answer_text("Просто текст") == "Просто текст"

    def test_bold(self):
        result = format_answer_text("**жирный текст**")
        assert "<b>жирный текст</b>" in result

    def test_italic(self):
        result = format_answer_text("_курсив_")
        assert "<em>курсив</em>" in result

    def test_inline_code(self):
        result = format_answer_text("Используйте `pip install`")
        assert "<code>pip install</code>" in result

    def test_code_block(self):
        result = format_answer_text("```\nconfig = True\n```")
        assert "<pre>config = True</pre>" in result

    def test_link(self):
        result = format_answer_text("[ссылка](https://example.com)")
        assert '<a href="https://example.com">ссылка</a>' in result

    def test_combined_markdown(self):
        text = "**Важно:** используйте `docker compose`\n\n_Подробнее_: [docs](https://d.io)"
        result = format_answer_text(text)
        assert "<b>Важно:</b>" in result
        assert "<code>docker compose</code>" in result
        assert "<em>Подробнее</em>" in result
        assert '<a href="https://d.io">docs</a>' in result

    def test_empty_answer(self):
        assert format_answer_text("") == ""

    def test_length_limit(self):
        long_text = "x" * 5000
        result = format_answer_text(long_text)
        assert len(result) <= 4000 + 3  # запас на "..."

    def test_html_escaping_in_markdown(self):
        """HTML-теги в тексте должны быть экранированы."""
        result = format_answer_text("Используйте <script>alert(1)</script>")
        assert "&lt;script&gt;" in result
        assert "<script>" not in result

    def test_horizontal_line_becomes_empty(self):
        """Telegram не поддерживает <hr> → --- превращается в пустую строку."""
        result = format_answer_text("Текст до\n---\nТекст после")
        assert "<hr>" not in result
        assert "Текст до" in result
        assert "Текст после" in result


class TestParseSource:
    """Тесты парсинга источников."""

    def test_url_source(self):
        info = _parse_source("https://example.com/docs/faq")
        assert info["type"] == "url"
        assert info["url"] == "https://example.com/docs/faq"
        assert "example.com" in info["preview"]

    def test_file_source(self):
        info = _parse_source("./data/uploads/faq.md")
        assert info["type"] == "file"
        assert info["filename"] == "faq.md"

    def test_local_file_source(self):
        info = _parse_source("docs/guide.txt")
        assert info["type"] == "file"
        assert info["filename"] == "guide.txt"

    def test_long_url_truncated(self):
        info = _parse_source("https://example.com/" + "a" * 100)
        assert len(info["preview"]) <= 80


class TestTruncate:
    """Тесты обрезки текста кнопок."""

    def test_short_text(self):
        assert _truncate("короткий") == "короткий"

    def test_long_text(self):
        result = _truncate("a" * 100)
        assert len(result) <= 64
        assert result.endswith("…")


class TestBuildSourceKeyboard:
    """Тесты формирования клавиатуры источников."""

    def test_no_sources(self):
        assert build_source_keyboard([]) is None

    def test_none_sources(self):
        assert build_source_keyboard(None) is None

    def test_single_source(self):
        kb = build_source_keyboard(["https://example.com"])
        assert kb is not None
        assert len(kb.inline_keyboard) >= 1

    def test_two_sources_per_row(self):
        sources = [f"https://example.com/{i}" for i in range(4)]
        kb = build_source_keyboard(sources)
        assert kb is not None
        # Должно быть 2 строки по 2 кнопки
        assert len(kb.inline_keyboard) == 2
        assert len(kb.inline_keyboard[0]) == 2
        assert len(kb.inline_keyboard[1]) == 2

    def test_max_buttons_limit(self):
        sources = [f"https://example.com/{i}" for i in range(20)]
        kb = build_source_keyboard(sources, max_buttons=4)
        assert kb is not None
        total_buttons = sum(len(row) for row in kb.inline_keyboard)
        assert total_buttons <= 4

    def test_url_buttons_have_url(self):
        kb = build_source_keyboard(["https://example.com/docs"])
        btn = kb.inline_keyboard[0][0]
        assert btn.url == "https://example.com/docs"

    def test_file_buttons_have_callback(self):
        kb = build_source_keyboard(["./data/uploads/faq.md"])
        btn = kb.inline_keyboard[0][0]
        assert btn.callback_data is not None
        assert "faq.md" in btn.callback_data


class TestFormatAnswer:
    """Интеграционные тесты format_answer()."""

    def test_kb_answer_with_sources(self):
        formatted = format_answer(
            "Ответ **по базе** знаний.",
            sources=["https://example.com", "./docs/guide.md"],
            has_context=True,
            from_cache=False,
            fallback=False,
            answer_source="kb",
        )
        assert formatted.parse_mode == "HTML"
        assert formatted.keyboard is not None
        assert "<b>по базе</b>" in formatted.text

    def test_fallback_no_keyboard(self):
        formatted = format_answer(
            "Не знаю.",
            sources=[],
            has_context=False,
            from_cache=False,
            fallback=True,
            answer_source="operator",
        )
        assert formatted.keyboard is None

    def test_no_sources_no_keyboard(self):
        formatted = format_answer(
            "Ответ.",
            sources=[],
            has_context=True,
            from_cache=False,
            fallback=False,
            answer_source="kb",
        )
        assert formatted.keyboard is None

    def test_cached_answer(self):
        formatted = format_answer(
            "Кэш.",
            sources=["doc.txt"],
            has_context=True,
            from_cache=True,
            fallback=False,
            answer_source="cache",
        )
        # Из кэша — без клавиатуры (источники не показываем)
        assert formatted.keyboard is None

    def test_markdown_in_answer(self):
        formatted = format_answer(
            "**Важно:** используйте `docker compose`\n\n_Подробнее_.",
            sources=["https://example.com"],
            has_context=True,
            fallback=False,
        )
        assert "<b>Важно:</b>" in formatted.text
        assert "<code>docker compose</code>" in formatted.text
        assert "<em>Подробнее</em>" in formatted.text

    def test_returns_formatted_answer_dataclass(self):
        formatted = format_answer("ok", sources=["doc.txt"], has_context=True)
        assert isinstance(formatted, FormattedAnswer)
        assert formatted.text == "ok"


class TestFormattingRobustness:
    """Регрессии: разметка не должна «перепрыгивать» через вставленные теги.

    Ранее последовательные regex-проходы могли матчиться сквозь границы
    сгенерированных тегов и давать несбалансированный HTML, из-за чего
    Telegram отвечал ``can't parse entities: Unmatched end tag``.
    """

    def test_backtick_in_code_block_does_not_break_inline_code(self):
        text = "```\na ` b\n```\nuse `x`"
        result = format_answer_text(text)
        assert "<pre>a ` b</pre>" in result
        assert "<code>x</code>" in result
        assert "<pre>a <code>" not in result

    def test_tags_are_balanced_in_complex_answer(self):
        text = "**Важно** — см. ```\nprint(`x`)\n```\nи `pip install`"
        result = format_answer_text(text)
        for tag in ("pre", "code", "b"):
            assert result.count(f"<{tag}>") == result.count(f"</{tag}>")

    def test_truncation_keeps_tags_balanced(self):
        result = format_answer_text("**" + "x" * 5000 + "**")
        assert len(result) <= 4096  # лимит Telegram
        assert result.count("<b>") == result.count("</b>")
