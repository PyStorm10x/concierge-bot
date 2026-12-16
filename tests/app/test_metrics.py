"""Тесты метрик Prometheus (через generate_latest)."""

from __future__ import annotations

from prometheus_client import generate_latest

from concierge_bot.app.metrics import QUESTIONS_TOTAL


class TestMetrics:
    """Тесты регистрации метрик."""

    def test_questions_counter_in_output(self) -> None:
        QUESTIONS_TOTAL.labels(answer_source="kb").inc()
        output = generate_latest().decode("utf-8")
        assert "concierge_questions_total" in output
        assert 'answer_source="kb"' in output
