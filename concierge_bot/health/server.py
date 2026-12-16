"""HTTP-сервер health-эндпоинтов и метрик Prometheus."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from concierge_bot.bot.context import BotContext


def build_health_app(ctx: BotContext) -> FastAPI:
    """Создаёт FastAPI-приложение с /healthz, /readyz и /metrics."""
    app = FastAPI()

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        checks: dict[str, str] = {}
        try:
            await ctx.database.ping()
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "fail"
        try:
            await ctx.cache.ping()
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "fail"
        try:
            checks["gigachat"] = (
                "ok" if await ctx.llm.is_available() else "fail"
            )
        except Exception:
            checks["gigachat"] = "fail"
        ready = all(v == "ok" for v in checks.values())
        return JSONResponse(
            content={
                "status": "ready" if ready else "not_ready",
                "checks": checks,
            },
            status_code=200 if ready else 503,
        )

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
