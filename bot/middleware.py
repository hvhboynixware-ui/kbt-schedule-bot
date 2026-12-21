# bot/middleware.py
from __future__ import annotations

import time
from collections import deque
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject


class BotSecurityMiddleware(BaseMiddleware):
    """
    1. Restricts interactive bot handlers to private chats only (blocks group-chat spam/probing).
    2. Enforces per-user sliding-window flood control to protect the bot token from Telegram 429 bans.
    """

    def __init__(self, limit: int = 14, window_sec: float = 10.0) -> None:
        self.limit = limit
        self.window_sec = window_sec
        self._hits: dict[int, deque[float]] = {}
        self._last_gc = time.monotonic()

    def _check_rate(self, user_id: int) -> bool:
        now = time.monotonic()
        if now - self._last_gc > 120.0 or len(self._hits) > 10000:
            self._last_gc = now
            cutoff_gc = now - self.window_sec * 2
            for uid in [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff_gc]:
                self._hits.pop(uid, None)

        dq = self._hits.get(user_id)
        if dq is None:
            dq = deque()
            self._hits[user_id] = dq
        cutoff = now - self.window_sec
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= self.limit:
            return False
        dq.append(now)
        return True

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message):
            if event.chat.type != "private":
                return None
            uid = event.from_user.id if event.from_user else 0
            if uid and not self._check_rate(uid):
                return None
        elif isinstance(event, CallbackQuery):
            if event.message and event.message.chat.type != "private":
                await event.answer("Доступно только в личных сообщениях с ботом.", show_alert=True)
                return None
            uid = event.from_user.id if event.from_user else 0
            if uid and not self._check_rate(uid):
                await event.answer("Слишком быстро! Подожди пару секунд.", show_alert=False)
                return None

        return await handler(event, data)
