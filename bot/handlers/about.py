# bot/handlers/about.py
from __future__ import annotations

import html
from aiogram import F, Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from bot.config import Settings
from bot.db import Database
from bot.keyboards.main_kb import BTN_ABOUT

router = Router(name="about")


@router.message(F.text == BTN_ABOUT)
async def msg_about(message: Message, db: Database, settings: Settings) -> None:
    cfg = await db.get_all_settings()
    title = html.escape(cfg.get("about_title", "🖥 О нас и сборке ПК"))
    text = html.escape(cfg.get("about_text", ""))
    pc_title = cfg.get("about_pc_channel_title", "🔥 Сборка ПК — наш Telegram-канал")
    pc_url = cfg.get("about_pc_channel_url", "").strip()

    rows: list[list[InlineKeyboardButton]] = []
    if pc_url.startswith("http"):
        rows.append([InlineKeyboardButton(text=pc_title, url=pc_url)])
    if settings.has_https_miniapp:
        url = settings.miniapp_url.strip().rstrip("/") + "/#about"
        rows.append([InlineKeyboardButton(text="📱 Открыть в Mini App", web_app=WebAppInfo(url=url))])

    kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    await message.answer(f"<b>{title}</b>\n\n{text}", reply_markup=kb, parse_mode="HTML")
