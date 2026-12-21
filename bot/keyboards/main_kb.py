# bot/keyboards/main_kb.py
from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo

from bot.config import Settings

BTN_TODAY = "📅 Сегодня"
BTN_TOMORROW = "📆 Завтра"
BTN_DATES = "🗓 Другие даты"
BTN_NOTIFS = "🔔 Уведомления"
BTN_ESPORTS = "🎮 Киберспорт"
BTN_ABOUT = "ℹ️ О нас"
BTN_BELLS = "⏰ Звонки"
BTN_PROFILE = "⚙️ Профиль"
BTN_MINIAPP = "📱 Открыть Mini App"
BTN_ANNOUNCE = "📢 Анонс"
BTN_ADMIN = "🛠 Админка"


def build_main_keyboard(settings: Settings, *, is_admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=BTN_TODAY), KeyboardButton(text=BTN_TOMORROW)],
        [KeyboardButton(text=BTN_DATES), KeyboardButton(text=BTN_NOTIFS)],
        [KeyboardButton(text=BTN_ESPORTS), KeyboardButton(text=BTN_ABOUT)],
        [KeyboardButton(text=BTN_BELLS), KeyboardButton(text=BTN_PROFILE)],
    ]
    if is_admin:
        rows.append([KeyboardButton(text=BTN_ANNOUNCE), KeyboardButton(text=BTN_ADMIN)])
    if settings.has_https_miniapp:
        rows.append(
            [
                KeyboardButton(
                    text=BTN_MINIAPP,
                    web_app=WebAppInfo(url=settings.miniapp_url.strip()),
                )
            ]
        )
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)
