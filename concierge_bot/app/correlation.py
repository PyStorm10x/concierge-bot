"""Correlation ID для сквозного логирования запросов."""

from __future__ import annotations

import contextvars
import uuid

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "correlation_id", default=None
)


def new_correlation_id() -> str:
    """Генерирует и сохраняет новый correlation_id в текущем контексте."""
    cid = uuid.uuid4().hex[:16]
    correlation_id_var.set(cid)
    return cid
