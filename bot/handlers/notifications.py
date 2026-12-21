# bot/handlers/notifications.py
from __future__ import annotations

import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.db import Database
from bot.keyboards.main_kb import BTN_NOTIFS
from bot.services.formatter import (
    build_live_status_banner,
    format_morning_digest,
    format_next_lesson_alert,
)

router = Router(name="notifications")

_HM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_TEST_COOLDOWN: dict[int, float] = {}


class NotifState(StatesGroup):
    waiting_morning_time = State()
    waiting_evening_time = State()


def _notif_kb(u: dict) -> InlineKeyboardMarkup:
    m_on = "✅ ВКЛ" if u["morning_enabled"] else "❌ ВЫКЛ"
    e_on_tom = "✅ ВКЛ" if u.get("evening_enabled") else "❌ ВЫКЛ"
    n_on = "✅ ВКЛ" if u["next_lesson_enabled"] else "❌ ВЫКЛ"
    c_on = "✅ ВКЛ" if u["changes_enabled"] else "❌ ВЫКЛ"
    emp_on = "✅ ВКЛ" if u["notify_empty_morning"] else "❌ ВЫКЛ"
    lead = int(u.get("first_lesson_alert_min") or 0)
    lead_lbl = f"{lead} мин" if lead > 0 else "ВЫКЛ"
    before_each = int(u.get("before_each_min") or 0)
    before_lbl = f"{before_each} мин" if before_each > 0 else "ВЫКЛ"
    e_time = u.get("evening_time") or "20:00"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"☀️ Утренняя сводка ({u['morning_time']}): {m_on}", callback_data="ntf:toggle:morning_enabled")],
            [InlineKeyboardButton(text="🕒 Изменить время утренней сводки", callback_data="ntf:time_menu")],
            [InlineKeyboardButton(text=f"🌙 Вечерняя сводка на завтра ({e_time}): {e_on_tom}", callback_data="ntf:toggle:evening_enabled")],
            [InlineKeyboardButton(text="🌆 Изменить время на завтра", callback_data="ntf:etime_menu")],
            [InlineKeyboardButton(text=f"⏭ След. пара когда текущая кончилась: {n_on}", callback_data="ntf:toggle:next_lesson_enabled")],
            [InlineKeyboardButton(text=f"⏰ За N мин до каждой пары: {before_lbl}", callback_data="ntf:cycle_before")],
            [InlineKeyboardButton(text=f"⏳ Напоминание до 1-й пары: {lead_lbl}", callback_data="ntf:cycle_lead")],
            [InlineKeyboardButton(text=f"🔄 Изменения на сайте: {c_on}", callback_data="ntf:toggle:changes_enabled")],
            [InlineKeyboardButton(text=f"📭 Писать, если пар нет: {emp_on}", callback_data="ntf:toggle:notify_empty_morning")],
            [InlineKeyboardButton(text="🧪 Проверить уведомление сейчас", callback_data="ntf:test")],
        ]
    )


def _notif_text(u: dict) -> str:
    return (
        "🔔 <b>Настройка уведомлений</b>\n\n"
        "• <b>Утренняя сводка</b> — пришлёт расписание на сегодня в выбранное время.\n"
        "• <b>Вечерняя сводка на завтра</b> — пришлёт пары на следующий день вечером.\n"
        "• <b>Следующая пара</b> — как только пара закончилась по звонку, бот сразу напомнит, "
        "какая пара следующая, в каком кабинете и сколько минут перемена.\n"
        "• <b>До каждой пары / до 1-й пары</b> — предупредит заранее до начала.\n"
        "• <b>Изменения на сайте</b> — оповестит, если колледж обновил расписание."
    )


@router.message(F.text == BTN_NOTIFS)
async def msg_notifs(message: Message, db: Database) -> None:
    u = await db.upsert_user(
        tg_id=message.from_user.id,
        username=message.from_user.username or "",
        full_name=message.from_user.full_name or "",
    )
    await message.answer(_notif_text(u), reply_markup=_notif_kb(u), parse_mode="HTML")


@router.callback_query(F.data.startswith("ntf:toggle:"))
async def cb_toggle(call: CallbackQuery, db: Database) -> None:
    field = call.data.split(":")[2]
    u = await db.get_user(call.from_user.id)
    if not u or field not in {"morning_enabled", "evening_enabled", "next_lesson_enabled", "changes_enabled", "notify_empty_morning"}:
        await call.answer()
        return
    new_val = 0 if u[field] else 1
    u = await db.upsert_user(call.from_user.id, **{field: new_val})
    await call.message.edit_reply_markup(reply_markup=_notif_kb(u))
    await call.answer("Сохранено")


@router.callback_query(F.data == "ntf:cycle_before")
async def cb_cycle_before(call: CallbackQuery, db: Database) -> None:
    u = await db.get_user(call.from_user.id)
    if not u:
        await call.answer()
        return
    order = [0, 5, 10]
    cur = int(u.get("before_each_min") or 0)
    nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else 5
    u = await db.upsert_user(call.from_user.id, before_each_min=nxt)
    await call.message.edit_reply_markup(reply_markup=_notif_kb(u))
    await call.answer(f"До каждой пары: {nxt} мин" if nxt else "Выключено")


@router.callback_query(F.data == "ntf:cycle_lead")
async def cb_cycle_lead(call: CallbackQuery, db: Database) -> None:
    u = await db.get_user(call.from_user.id)
    if not u:
        await call.answer()
        return
    order = [0, 15, 30, 60]
    cur = int(u.get("first_lesson_alert_min") or 0)
    nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else 15
    u = await db.upsert_user(call.from_user.id, first_lesson_alert_min=nxt)
    await call.message.edit_reply_markup(reply_markup=_notif_kb(u))
    await call.answer(f"Напоминание: {nxt} мин" if nxt else "Напоминание выключено")


@router.callback_query(F.data == "ntf:time_menu")
async def cb_time_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(NotifState.waiting_morning_time)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="07:00", callback_data="ntf:settime:07:00"),
                InlineKeyboardButton(text="07:30", callback_data="ntf:settime:07:30"),
                InlineKeyboardButton(text="08:00", callback_data="ntf:settime:08:00"),
                InlineKeyboardButton(text="08:30", callback_data="ntf:settime:08:30"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="ntf:back")],
        ]
    )
    await call.message.edit_text(
        "🕒 Выбери время утренней сводки или отправь своё в формате <code>ЧЧ:ММ</code> (например <code>07:45</code>):",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("ntf:settime:"))
async def cb_settime(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    hm = call.data.split(":", 2)[2]
    u = await db.upsert_user(call.from_user.id, morning_time=hm, morning_enabled=1)
    await call.message.edit_text(_notif_text(u), reply_markup=_notif_kb(u), parse_mode="HTML")
    await call.answer(f"Время: {hm}")


@router.callback_query(F.data == "ntf:etime_menu")
async def cb_etime_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(NotifState.waiting_evening_time)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="19:00", callback_data="ntf:setetime:19:00"),
                InlineKeyboardButton(text="20:00", callback_data="ntf:setetime:20:00"),
                InlineKeyboardButton(text="21:00", callback_data="ntf:setetime:21:00"),
                InlineKeyboardButton(text="22:00", callback_data="ntf:setetime:22:00"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="ntf:back")],
        ]
    )
    await call.message.edit_text(
        "🌆 Выбери время вечерней сводки на завтра или отправь своё в формате <code>ЧЧ:ММ</code> (например <code>20:30</code>):",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("ntf:setetime:"))
async def cb_setetime(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    hm = call.data.split(":", 2)[2]
    u = await db.upsert_user(call.from_user.id, evening_time=hm, evening_enabled=1)
    await call.message.edit_text(_notif_text(u), reply_markup=_notif_kb(u), parse_mode="HTML")
    await call.answer(f"Время на завтра: {hm}")


@router.message(NotifState.waiting_evening_time)
async def msg_evening_time(message: Message, state: FSMContext, db: Database) -> None:
    txt = (message.text or "").strip()
    m = _HM_RE.match(txt)
    if not m:
        await message.answer("Неверный формат. Введи время как <code>20:00</code> или <code>21:15</code>.", parse_mode="HTML")
        return
    hm = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
    await state.clear()
    u = await db.upsert_user(message.from_user.id, evening_time=hm, evening_enabled=1)
    await message.answer(_notif_text(u), reply_markup=_notif_kb(u), parse_mode="HTML")


@router.callback_query(F.data == "ntf:back")
async def cb_back(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    u = await db.get_user(call.from_user.id)
    await call.message.edit_text(_notif_text(u), reply_markup=_notif_kb(u), parse_mode="HTML")
    await call.answer()


@router.message(NotifState.waiting_morning_time)
async def msg_morning_time(message: Message, state: FSMContext, db: Database) -> None:
    txt = (message.text or "").strip()
    m = _HM_RE.match(txt)
    if not m:
        await message.answer("Неверный формат. Введи время как <code>07:30</code> или <code>08:15</code>.", parse_mode="HTML")
        return
    hm = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
    await state.clear()
    u = await db.upsert_user(message.from_user.id, morning_time=hm, morning_enabled=1)
    await message.answer(_notif_text(u), reply_markup=_notif_kb(u), parse_mode="HTML")


@router.callback_query(F.data == "ntf:test")
async def cb_test_notif(call: CallbackQuery, db: Database, settings: Settings) -> None:
    now_mono = time.monotonic()
    last_t = _TEST_COOLDOWN.get(call.from_user.id, 0.0)
    if now_mono - last_t < 15.0:
        await call.answer("Подожди 15 секунд перед следующим тестом.", show_alert=True)
        return
    _TEST_COOLDOWN[call.from_user.id] = now_mono
    if len(_TEST_COOLDOWN) > 5000:
        _TEST_COOLDOWN.clear()
    u = await db.get_user(call.from_user.id)
    if not u:
        await call.answer()
        return
    today_iso = datetime.now(ZoneInfo(settings.timezone)).date().isoformat()
    if u["role"] == "teacher" and u["teacher_key"]:
        lessons = await db.get_teacher_lessons(u["teacher_key"], today_iso, u["campus"])
    elif u["group_name"]:
        lessons = await db.get_student_lessons(u["campus"], today_iso, u["group_name"])
    else:
        lessons = []

    if lessons:
        await call.message.answer(format_morning_digest(u, today_iso, lessons), parse_mode="HTML")
        if len(lessons) >= 2:
            await call.message.answer(format_next_lesson_alert(u, lessons[0], lessons[1], 20), parse_mode="HTML")
    else:
        sample = [
            {
                "campus": "it",
                "pair_num": 1,
                "start_time": "09:00",
                "end_time": "10:30",
                "subject": "Разработка веб-приложений",
                "teacher_raw": "Сулимова А.В.",
                "room": "ауд. 416",
                "group_name": u.get("group_name") or "ИС21-25",
                "format_tag": "normal",
            },
            {
                "campus": "it",
                "pair_num": 2,
                "start_time": "10:50",
                "end_time": "12:20",
                "subject": "Информационная безопасность",
                "teacher_raw": "Стежко М.М.",
                "room": "ауд. 302",
                "group_name": u.get("group_name") or "ИС21-25",
                "format_tag": "normal",
            },
        ]
        sample_now = datetime.now(ZoneInfo(settings.timezone)).replace(hour=10, minute=37)
        live_demo = build_live_status_banner(today_iso, sample, sample_now, is_teacher=(u["role"] == "teacher"))
        await call.message.answer(
            "🧪 <i>Пример уведомления и живого статуса (на сегодня пар нет):</i>\n\n"
            + live_demo
            + "\n\n"
            + format_next_lesson_alert(u, sample[0], sample[1], 20),
            parse_mode="HTML",
        )
    await call.answer("Тест отправлен")
