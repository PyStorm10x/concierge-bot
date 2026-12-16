"""Конфигурация pytest для concierge_bot.

Импорт пакета ``concierge_bot`` обеспечивается опцией ``pythonpath = .``
в корневом pytest.ini, поэтому sys.path здесь не модифицируется
(иначе корневой пакет ``app`` будет затенён ``concierge_bot/app``).
"""

from __future__ import annotations

import pytest


@pytest.fixture
def env_values() -> dict[str, str]:
    """Минимальный валидный набор переменных окружения."""
    return {
        "TELEGRAM_TOKEN": "123456:TEST-TOKEN",
        "TELEGRAM_ADMIN_ID": "123456789",
        "OPENAI_API_KEY": "sk-test-key",
        "GIGACHAT_API_KEY": "gc-test-key",
    }
