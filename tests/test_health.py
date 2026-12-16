"""Тесты health-эндпоинтов (/healthz, /readyz, /metrics)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from concierge_bot.health.server import build_health_app


def _make_ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.database.ping = AsyncMock()
    ctx.cache.ping = AsyncMock()
    ctx.llm.is_available = AsyncMock(return_value=True)
    return ctx


class TestHealthApp:
    """Тесты HTTP-эндпоинтов."""

    def test_healthz(self) -> None:
        client = TestClient(build_health_app(_make_ctx()))
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_readyz_all_ok(self) -> None:
        client = TestClient(build_health_app(_make_ctx()))
        response = client.get("/readyz")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["checks"] == {
            "database": "ok",
            "redis": "ok",
            "gigachat": "ok",
        }

    def test_readyz_redis_fail(self) -> None:
        ctx = _make_ctx()
        ctx.cache.ping = AsyncMock(side_effect=RuntimeError("redis down"))
        client = TestClient(build_health_app(ctx))
        response = client.get("/readyz")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["redis"] == "fail"
        assert body["checks"]["database"] == "ok"

    def test_readyz_database_fail(self) -> None:
        ctx = _make_ctx()
        ctx.database.ping = AsyncMock(side_effect=RuntimeError("db down"))
        client = TestClient(build_health_app(ctx))
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["checks"]["database"] == "fail"

    def test_readyz_gigachat_unavailable(self) -> None:
        ctx = _make_ctx()
        ctx.llm.is_available = AsyncMock(return_value=False)
        client = TestClient(build_health_app(ctx))
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["checks"]["gigachat"] == "fail"

    def test_metrics_contains_names(self) -> None:
        client = TestClient(build_health_app(_make_ctx()))
        response = client.get("/metrics")
        assert response.status_code == 200
        text = response.text
        assert "concierge_questions_total" in text
        assert "concierge_question_latency_seconds" in text
        assert "concierge_llm_errors_total" in text
