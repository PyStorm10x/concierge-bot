"""Фильтры aiogram для бота поддержки."""

from __future__ import annotations

from aiogram.filters import BaseFilter
from aiogram.types import Message


class IsAdmin(BaseFilter):
    """Пропускает апдейт только от администратора."""

    def __init__(self, admin_id: int) -> None:
        self._admin_id = admin_id

    async def __call__(self, message: Message) -> bool:
        return message.from_user is not None and message.from_user.id == self._admin_id
