# bot/handlers/schedule.py
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from bot.config import Settings
from bot.db import Database
from bot.keyboards.main_kb import BTN_BELLS, BTN_DATES, BTN_TODAY, BTN_TOMORROW
from bot.services.bells import format_bells_text
from bot.services.formatter import (
    format_date_ru,
    format_day_schedule_student,
    format_day_schedule_teacher,
)

router = Router(name="schedule")
_DATE_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _schedule_inline_kb(date_iso: str, settings: Settings) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="🔄 Обновить", callback_data=f"sch:day:{date_iso}"),
            InlineKeyboardButton(text="🗓 Другая дата", callback_data="sch:dates"),
        ]
    ]
    if settings.has_https_miniapp:
        url = settings.miniapp_url.strip().rstrip("/") + "/#schedule"
        rows.append([InlineKeyboardButton(text="📱 Подробнее в Mini App", web_app=WebAppInfo(url=url))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_user_schedule(db: Database, settings: Settings, tg_id: int, date_iso: str) -> tuple[str, InlineKeyboardMarkup | None]:
    user = await db.get_user(tg_id)
    if not user or (user["role"] == "student" and not user["group_name"]) or (user["role"] == "teacher" and not user["teacher_key"]):
        return (
            "Сначала настрой профиль: нажми «⚙️ Профиль» или /start.",
            None,
        )
    now_dt = datetime.now(ZoneInfo(settings.timezone))
    if user["role"] == "teacher":
        lessons = await db.get_teacher_lessons(user["teacher_key"], date_iso, user["campus"])
        text = format_day_schedule_teacher(user["teacher_display"] or user["teacher_key"], date_iso, lessons, now_dt)
    else:
        lessons = await db.get_student_lessons(user["campus"], date_iso, user["group_name"])
        text = format_day_schedule_student(user["campus"], user["group_name"], date_iso, lessons, now_dt)
    return text, _schedule_inline_kb(date_iso, settings)


@router.message(F.text == BTN_TODAY)
async def msg_today(message: Message, db: Database, settings: Settings) -> None:
    today_iso = datetime.now(ZoneInfo(settings.timezone)).date().isoformat()
    text, kb = await _render_user_schedule(db, settings, message.from_user.id, today_iso)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(F.text == BTN_TOMORROW)
async def msg_tomorrow(message: Message, db: Database, settings: Settings) -> None:
    tmr_iso = (datetime.now(ZoneInfo(settings.timezone)).date() + timedelta(days=1)).isoformat()
    text, kb = await _render_user_schedule(db, settings, message.from_user.id, tmr_iso)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(F.text == BTN_DATES)
async def msg_dates(message: Message, db: Database) -> None:
    user = await db.get_user(message.from_user.id)
    campus = user["campus"] if user else "both"
    dates = await db.list_available_dates(campus=campus, limit=8)
    if not dates:
        await message.answer("Пока нет загруженных дат расписания. Попробуй через минуту.")
        return
    rows = [
        [InlineKeyboardButton(text=format_date_ru(d["date_iso"]), callback_data=f"sch:day:{d['date_iso']}")]
        for d in dates
    ]
    await message.answer(
        "🗓 <b>Выбери дату:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "sch:dates")
async def cb_dates(call: CallbackQuery, db: Database) -> None:
    user = await db.get_user(call.from_user.id)
    campus = user["campus"] if user else "both"
    dates = await db.list_available_dates(campus=campus, limit=8)
    rows = [
        [InlineKeyboardButton(text=format_date_ru(d["date_iso"]), callback_data=f"sch:day:{d['date_iso']}")]
        for d in dates
    ]
    await call.message.edit_text(
        "🗓 <b>Выбери дату:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("sch:day:"))
async def cb_day(call: CallbackQuery, db: Database, settings: Settings) -> None:
    parts = call.data.split(":")
    if len(parts) < 3 or not _DATE_ISO_RE.match(parts[2]):
        await call.answer("Некорректная дата", show_alert=True)
        return
    date_iso = parts[2]
    text, kb = await _render_user_schedule(db, settings, call.from_user.id, date_iso)
    try:
        await call.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass
    await call.answer("Обновлено")


@router.message(F.text == BTN_BELLS)
async def msg_bells(message: Message) -> None:
    await message.answer(format_bells_text(), parse_mode="HTML")
