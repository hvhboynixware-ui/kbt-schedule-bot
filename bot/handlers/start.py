# bot/handlers/start.py
from __future__ import annotations

import html
from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.db import Database
from bot.keyboards.main_kb import BTN_PROFILE, build_main_keyboard

router = Router(name="start")

PAGE_SIZE = 16


class OnboardingState(StatesGroup):
    waiting_group_text = State()
    waiting_teacher_text = State()


def _role_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎓 Я студент", callback_data="ob:role:student"),
                InlineKeyboardButton(text="👨‍🏫 Я преподаватель", callback_data="ob:role:teacher"),
            ]
        ]
    )


def _campus_kb(role: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="💻 Корпус 1905 года (raspmoskbt.ru)", callback_data=f"ob:campus:{role}:it")],
        [InlineKeyboardButton(text="💼 Корпус Авиамоторная (kbteconomy.ru)", callback_data=f"ob:campus:{role}:economy")],
    ]
    if role == "teacher":
        rows.append([InlineKeyboardButton(text="🏫 Оба корпуса сразу", callback_data="ob:campus:teacher:both")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="ob:back_role")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _group_prefix(group_name: str) -> str:
    letters: list[str] = []
    for ch in group_name.strip():
        if ch.isalpha():
            letters.append(ch.upper())
        else:
            break
    return "".join(letters) or "Другие"


def _group_prefixes_kb(campus: str, groups: list[str]) -> InlineKeyboardMarkup:
    counts: dict[str, int] = {}
    for g in groups:
        p = _group_prefix(g)
        counts[p] = counts.get(p, 0) + 1
    prefixes = sorted(counts.keys())
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(prefixes), 3):
        chunk = prefixes[i : i + 3]
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{p} ({counts[p]})",
                    callback_data=f"ob:gprefix:{campus}:{p}",
                )
                for p in chunk
            ]
        )
    rows.append([InlineKeyboardButton(text=f"📋 Все группы ({len(groups)})", callback_data=f"ob:gprefix:{campus}:__ALL__")])
    rows.append([InlineKeyboardButton(text="⬅️ Сменить корпус", callback_data="ob:role:student")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _paginated_groups_kb(campus: str, groups: list[str], page: int = 0, prefix: str = "__ALL__") -> InlineKeyboardMarkup:
    total_pages = max(1, (len(groups) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = groups[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(chunk), 2):
        pair = chunk[i : i + 2]
        rows.append(
            [InlineKeyboardButton(text=g, callback_data=f"ob:set_group:{campus}:{g}") for g in pair]
        )
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"ob:gpage:{campus}:{prefix}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"ob:gpage:{campus}:{prefix}:{page + 1}"))
    if total_pages > 1:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="⬅️ К направлениям (префиксам)", callback_data=f"ob:campus:student:{campus}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _paginated_teachers_kb(campus: str, teachers: list[dict[str, str]], page: int = 0) -> InlineKeyboardMarkup:
    total_pages = max(1, (len(teachers) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = teachers[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(chunk), 2):
        pair = chunk[i : i + 2]
        rows.append(
            [
                InlineKeyboardButton(
                    text=t["teacher_display"],
                    callback_data=f"ob:set_teacher:{campus}:{t['teacher_key'][:45]}",
                )
                for t in pair
            ]
        )
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"ob:tpage:{campus}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"ob:tpage:{campus}:{page + 1}"))
    if total_pages > 1:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="⬅️ Сменить корпус", callback_data="ob:role:teacher")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_profile_summary(message: Message, db: Database, settings: Settings, tg_id: int) -> None:
    user = await db.get_user(tg_id)
    if not user or (user["role"] == "student" and not user["group_name"]) or (user["role"] == "teacher" and not user["teacher_key"]):
        await message.answer(
            "👋 Добро пожаловать в бота <b>ГБПОУ КБТ</b>!\n"
            "Для начала выбери, кто ты:",
            reply_markup=_role_kb(),
            parse_mode="HTML",
        )
        return

    campus_map = {
        "it": "Корпус 1905 года (raspmoskbt.ru)",
        "economy": "Корпус Авиамоторная (kbteconomy.ru)",
        "both": "Оба корпуса (1905 года + Авиамоторная)",
    }
    role_str = "🎓 Студент" if user["role"] == "student" else "👨‍🏫 Преподаватель"
    target_str = f"Группа: <b>{user['group_name']}</b>" if user["role"] == "student" else f"ФИО: <b>{user['teacher_display']}</b>"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Изменить роль / группу / ФИО", callback_data="ob:restart")],
        ]
    )
    await message.answer(
        f"⚙️ <b>Твой профиль</b>\n\n"
        f"Роль: {role_str}\n"
        f"Корпус: <b>{campus_map.get(user['campus'], user['campus'])}</b>\n"
        f"{target_str}\n\n"
        f"Утренняя сводка: {'ВКЛ (' + user['morning_time'] + ')' if user['morning_enabled'] else 'ВЫКЛ'}\n"
        f"Увед о следующей паре: {'ВКЛ' if user['next_lesson_enabled'] else 'ВЫКЛ'}",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    await state.clear()
    await db.upsert_user(
        tg_id=message.from_user.id,
        username=message.from_user.username or "",
        full_name=message.from_user.full_name or "",
    )
    is_adm = message.from_user.id in settings.admin_id_set
    await message.answer(
        "👋 Привет! Я бот расписания и киберспорта <b>ГБПОУ КБТ</b>.",
        reply_markup=build_main_keyboard(settings, is_admin=is_adm),
        parse_mode="HTML",
    )
    await _send_profile_summary(message, db, settings, message.from_user.id)


@router.message(F.text == BTN_PROFILE)
async def btn_profile(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    await state.clear()
    await _send_profile_summary(message, db, settings, message.from_user.id)


@router.callback_query(F.data == "ob:restart")
@router.callback_query(F.data == "ob:back_role")
async def cb_back_role(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_text("Выбери свою роль:", reply_markup=_role_kb())
    await call.answer()


@router.callback_query(F.data.startswith("ob:role:"))
async def cb_role(call: CallbackQuery) -> None:
    role = call.data.split(":")[2]
    await call.message.edit_text(
        "Выбери корпус колледжа:",
        reply_markup=_campus_kb(role),
    )
    await call.answer()


@router.callback_query(F.data.startswith("ob:campus:"))
async def cb_campus(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    _, _, role, campus = call.data.split(":")
    if role == "student":
        groups = await db.list_groups(campus)
        await state.set_state(OnboardingState.waiting_group_text)
        await state.update_data(campus=campus)
        if groups:
            await call.message.edit_text(
                "Выбери направление своей группы или <b>напиши её название сообщением</b> (например: <code>ИС21-25</code> или <code>Б-11/26</code>):",
                reply_markup=_group_prefixes_kb(campus, groups),
                parse_mode="HTML",
            )
        else:
            await call.message.edit_text(
                "Группы ещё загружаются или пока отсутствуют. Напиши название группы вручную или нажми /start чуть позже."
            )
    else:
        teachers = await db.list_teachers(campus)
        await state.set_state(OnboardingState.waiting_teacher_text)
        await state.update_data(campus=campus)
        if teachers:
            await call.message.edit_text(
                "Выбери себя из списка или <b>напиши фамилию сообщением</b> (например: <code>Мозговой</code>):",
                reply_markup=_paginated_teachers_kb(campus, teachers, 0),
                parse_mode="HTML",
            )
        else:
            await call.message.edit_text("Список преподавателей пока пуст. Напиши фамилию вручную или подожди синхронизацию.")
    await call.answer()


@router.callback_query(F.data.startswith("ob:gprefix:"))
async def cb_group_prefix(call: CallbackQuery, db: Database) -> None:
    _, _, campus, prefix = call.data.split(":", 3)
    groups = await db.list_groups(campus)
    filtered = groups if prefix == "__ALL__" else [g for g in groups if _group_prefix(g) == prefix]
    label = "Все группы" if prefix == "__ALL__" else f"Направление <b>{html.escape(prefix)}</b>"
    await call.message.edit_text(
        f"{label} — выбери свою группу или напиши её текстом:",
        reply_markup=_paginated_groups_kb(campus, filtered, 0, prefix=prefix),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("ob:gpage:"))
async def cb_group_page(call: CallbackQuery, db: Database) -> None:
    parts = call.data.split(":")
    campus = parts[2]
    prefix = parts[3] if len(parts) > 4 else "__ALL__"
    page_s = parts[4] if len(parts) > 4 else parts[3]
    groups = await db.list_groups(campus)
    filtered = groups if prefix == "__ALL__" else [g for g in groups if _group_prefix(g) == prefix]
    await call.message.edit_reply_markup(reply_markup=_paginated_groups_kb(campus, filtered, int(page_s), prefix=prefix))
    await call.answer()


@router.callback_query(F.data.startswith("ob:tpage:"))
async def cb_teacher_page(call: CallbackQuery, db: Database) -> None:
    _, _, campus, page_s = call.data.split(":")
    teachers = await db.list_teachers(campus)
    await call.message.edit_reply_markup(reply_markup=_paginated_teachers_kb(campus, teachers, int(page_s)))
    await call.answer()


@router.callback_query(F.data.startswith("ob:set_group:"))
async def cb_set_group(call: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    _, _, campus, group_name = call.data.split(":", 3)
    await state.clear()
    await db.upsert_user(
        tg_id=call.from_user.id,
        username=call.from_user.username or "",
        full_name=call.from_user.full_name or "",
        role="student",
        campus=campus,
        group_name=group_name,
        teacher_key="",
        teacher_display="",
    )
    await call.message.edit_text(
        f"✅ Готово! Сохранена группа <b>{html.escape(group_name)}</b>.\n"
        f"Используй кнопки меню ниже: «📅 Сегодня», «📆 Завтра» и «🔔 Уведомления».",
        parse_mode="HTML",
    )
    await call.answer("Группа сохранена")


@router.callback_query(F.data.startswith("ob:set_teacher:"))
async def cb_set_teacher(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    _, _, campus, key_prefix = call.data.split(":", 3)
    teachers = await db.list_teachers(campus)
    match = next((t for t in teachers if t["teacher_key"].startswith(key_prefix)), None)
    if not match:
        await call.answer("Преподаватель не найден, введи фамилию текстом", show_alert=True)
        return
    await state.clear()
    await db.upsert_user(
        tg_id=call.from_user.id,
        username=call.from_user.username or "",
        full_name=call.from_user.full_name or "",
        role="teacher",
        campus=campus,
        group_name="",
        teacher_key=match["teacher_key"],
        teacher_display=match["teacher_display"],
    )
    await call.message.edit_text(
        f"✅ Готово! Профиль преподавателя <b>{html.escape(match['teacher_display'])}</b> сохранён.\n"
        f"Нажми «📅 Сегодня» или настрой «🔔 Уведомления».",
        parse_mode="HTML",
    )
    await call.answer("Профиль сохранён")


@router.message(OnboardingState.waiting_group_text)
async def msg_group_search(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    campus = data.get("campus", "it")
    q = (message.text or "").strip().lower()
    groups = await db.list_groups(campus)
    matches = [g for g in groups if q in g.lower()]
    if len(matches) == 1:
        g = matches[0]
        await state.clear()
        await db.upsert_user(
            tg_id=message.from_user.id,
            username=message.from_user.username or "",
            full_name=message.from_user.full_name or "",
            role="student",
            campus=campus,
            group_name=g,
            teacher_key="",
            teacher_display="",
        )
        await message.answer(f"✅ Найдена и сохранена группа <b>{html.escape(g)}</b>!", parse_mode="HTML")
        return
    if matches:
        await message.answer(
            f"Найдено групп: {len(matches)}. Выбери свою:",
            reply_markup=_paginated_groups_kb(campus, matches, 0),
        )
    else:
        await message.answer("Группа не найдена. Проверь написание или выбери из списка выше.")


@router.message(OnboardingState.waiting_teacher_text)
async def msg_teacher_search(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    campus = data.get("campus", "both")
    q = (message.text or "").strip().lower()
    teachers = await db.list_teachers(campus)
    matches = [t for t in teachers if q in t["teacher_key"] or q in t["teacher_display"].lower()]
    if len(matches) == 1:
        t = matches[0]
        await state.clear()
        await db.upsert_user(
            tg_id=message.from_user.id,
            username=message.from_user.username or "",
            full_name=message.from_user.full_name or "",
            role="teacher",
            campus=campus,
            group_name="",
            teacher_key=t["teacher_key"],
            teacher_display=t["teacher_display"],
        )
        await message.answer(f"✅ Профиль преподавателя <b>{html.escape(t['teacher_display'])}</b> сохранён!", parse_mode="HTML")
        return
    if matches:
        await message.answer(
            f"Найдено преподавателей: {len(matches)}. Выбери:",
            reply_markup=_paginated_teachers_kb(campus, matches, 0),
        )
    else:
        await message.answer("Преподаватель не найден. Попробуй ввести только фамилию.")


@router.callback_query(F.data == "noop")
async def cb_noop(call: CallbackQuery) -> None:
    await call.answer()
