"""Конфигурация pytest для concierge_bot.

Импорт пакета ``concierge_bot`` обеспечивается опцией ``pythonpath = .``
в корневом pytest.ini, поэтому sys.path здесь не модифицируется
(иначе корневой пакет ``app`` будет затенён ``concierge_bot/app``).
"""

from __future__ import annotations

import pytest


@pytest.fixture
def env_values() -> dict[str, str]:
    """Минимальный валидный набор переменных окружения.

    GIGACHAT_CREDENTIALS — base64("client-id:client-secret").
    """
    return {
        "TELEGRAM_TOKEN": "123456:TEST-TOKEN",
        "TELEGRAM_ADMIN_ID": "123456789",
        "GIGACHAT_CREDENTIALS": "Y2xpZW50LWlkOmNsaWVudC1zZWNyZXQ=",
    }
