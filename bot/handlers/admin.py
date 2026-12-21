# bot/handlers/admin.py
from __future__ import annotations

import asyncio
import html
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.db import Database
from bot.services.sync import ScheduleSyncService
from webapp.security import remove_uploaded_image

router = Router(name="admin")

ALLOWED_SETTING_KEYS = {
    "about_title",
    "about_text",
    "about_pc_channel_title",
    "about_pc_channel_url",
    "esports_title",
    "esports_text",
    "esports_group_title",
    "esports_group_url",
}


class AdminState(StatesGroup):
    waiting_setting_value = State()
    waiting_new_game = State()
    waiting_broadcast_text = State()


def _is_admin(tg_id: int, settings: Settings) -> bool:
    return tg_id in settings.admin_id_set


def _admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 Статистика", callback_data="adm:stats"),
                InlineKeyboardButton(text="🔄 Обновить расписание", callback_data="adm:sync"),
            ],
            [InlineKeyboardButton(text="✏️ Редактировать «О нас» (ПК-канал)", callback_data="adm:about")],
            [InlineKeyboardButton(text="🎮 Настроить «Киберспорт»", callback_data="adm:esports")],
            [InlineKeyboardButton(text="🛡 Модерация анкет и команд", callback_data="adm:mod")],
            [InlineKeyboardButton(text="📢 Рассылка", callback_data="adm:broadcast")],
        ]
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        await message.answer(
            f"⛔ Нет доступа к админ-панели.\nТвой Telegram ID: <code>{message.from_user.id}</code>",
            parse_mode="HTML",
        )
        return
    await state.clear()
    await message.answer("🛠 <b>Админ-панель КБТ</b>", reply_markup=_admin_menu_kb(), parse_mode="HTML")


@router.callback_query(F.data == "adm:menu")
async def cb_adm_menu(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        await call.answer("Нет доступа", show_alert=True)
        return
    await state.clear()
    await call.message.edit_text("🛠 <b>Админ-панель КБТ</b>", reply_markup=_admin_menu_kb(), parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data == "adm:stats")
async def cb_adm_stats(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        await call.answer("Нет доступа", show_alert=True)
        return
    s = await db.get_stats()
    txt = (
        "📊 <b>Статистика бота</b>\n\n"
        f"👥 Пользователей: <b>{s['users_total']}</b> (студентов: {s['users_students']}, преподов: {s['users_teachers']})\n"
        f"🏫 По корпусам: 1905 года — {s['users_it']}, Авиамоторная — {s['users_economy']}\n"
        f"🔔 Утренняя сводка: {s['users_morning']} · След. пара: {s['users_next']}\n\n"
        f"📅 Загружено дней: {s['days_total']} · Пар в базе: {s['lessons_total']}\n"
        f"🎮 Анкет игроков: {s['players_total']} (на проверке: {s['players_pending']})\n"
        f"🏆 Команд: {s['teams_total']} (на проверке: {s['teams_pending']})"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")]])
    await call.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data == "adm:sync")
async def cb_adm_sync(call: CallbackQuery, sync_service: ScheduleSyncService, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        await call.answer("Нет доступа", show_alert=True)
        return
    await call.answer("Синхронизация запущена...")
    counts, changes = await sync_service.sync_all(limit_days=7, force=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")]])
    await call.message.edit_text(
        f"✅ <b>Синхронизация завершена</b>\n"
        f"Корпус 1905 года: обновлено дней — <b>{counts['it']}</b>\n"
        f"Корпус Авиамоторная: обновлено дней — <b>{counts['economy']}</b>\n"
        f"Обнаружено изменений: {len(changes)}",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data == "adm:about")
async def cb_adm_about(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    cfg = await db.get_all_settings()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Заголовок «О нас»", callback_data="adm:set:about_title")],
            [InlineKeyboardButton(text="✏️ Текст (реклама ПК-канала)", callback_data="adm:set:about_text")],
            [InlineKeyboardButton(text="✏️ Текст кнопки ПК-канала", callback_data="adm:set:about_pc_channel_title")],
            [InlineKeyboardButton(text="🔗 Ссылка на ПК-канал", callback_data="adm:set:about_pc_channel_url")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")],
        ]
    )
    await call.message.edit_text(
        f"✏️ <b>Раздел «О нас»</b>\n\n"
        f"Заголовок: {html.escape(cfg.get('about_title', ''))}\n"
        f"Кнопка: {html.escape(cfg.get('about_pc_channel_title', ''))}\n"
        f"URL: {html.escape(cfg.get('about_pc_channel_url', ''))}",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "adm:esports")
async def cb_adm_esports(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    cfg = await db.get_all_settings()
    premod = "ВКЛ" if cfg.get("esports_premoderation") == "1" else "ВЫКЛ"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Заголовок киберспорта", callback_data="adm:set:esports_title")],
            [InlineKeyboardButton(text="✏️ Описание киберспорта", callback_data="adm:set:esports_text")],
            [InlineKeyboardButton(text="✏️ Текст кнопки группы", callback_data="adm:set:esports_group_title")],
            [InlineKeyboardButton(text="🔗 Ссылка на группу киберспорта", callback_data="adm:set:esports_group_url")],
            [InlineKeyboardButton(text=f"🛡 Премодерация анкет: {premod}", callback_data="adm:toggle_premod")],
            [InlineKeyboardButton(text="🕹 Управление дисциплинами", callback_data="adm:games")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")],
        ]
    )
    await call.message.edit_text(
        f"🎮 <b>Настройки Киберспорта</b>\n\n"
        f"Группа: {html.escape(cfg.get('esports_group_url', ''))}",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "adm:toggle_premod")
async def cb_toggle_premod(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    cur = await db.get_setting("esports_premoderation", "0")
    await db.set_setting("esports_premoderation", "0" if cur == "1" else "1")
    await cb_adm_esports(call, db, settings)


@router.callback_query(F.data == "adm:games")
async def cb_adm_games(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    games = await db.list_games(active_only=False)
    rows = [
        [
            InlineKeyboardButton(
                text=f"{'✅' if g['is_active'] else '⏸'} {g['name']} (до {g['max_team_size']} чел.)",
                callback_data=f"adm:tgame:{g['id']}",
            )
        ]
        for g in games
    ]
    rows.append([InlineKeyboardButton(text="➕ Добавить дисциплину", callback_data="adm:add_game")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:esports")])
    await call.message.edit_text("🕹 <b>Дисциплины киберспорта</b> (нажми, чтобы вкл/выкл):", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data.startswith("adm:tgame:"))
async def cb_toggle_game(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    gid = int(call.data.split(":")[2])
    await db.toggle_game(gid)
    await cb_adm_games(call, db, settings)


@router.callback_query(F.data == "adm:add_game")
async def cb_add_game(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    await state.set_state(AdminState.waiting_new_game)
    await call.message.edit_text(
        "Отправь новую дисциплину в формате: <code>Название | размер_команды</code>\n"
        "Например: <code>Valorant | 5</code> или <code>FIFA / EA FC | 1</code>",
        parse_mode="HTML",
    )
    await call.answer()


@router.message(AdminState.waiting_new_game)
async def msg_new_game(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        return
    parts = [p.strip() for p in (message.text or "").split("|")]
    name = parts[0][:60]
    if len(name) < 2:
        await message.answer("Название дисциплины слишком короткое.")
        return
    size = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 5
    slug = "".join(ch for ch in name.lower() if ch.isalnum())[:32] or f"game{abs(hash(name)) % 10000}"
    try:
        await db.add_game(slug=slug, name=name, max_team_size=max(1, min(size, 20)))
    except Exception:
        await message.answer("⚠️ Такая дисциплина уже существует.", reply_markup=_admin_menu_kb())
        await state.clear()
        return
    await state.clear()
    await message.answer(f"✅ Дисциплина <b>{html.escape(name)}</b> (до {size} чел.) добавлена!", reply_markup=_admin_menu_kb(), parse_mode="HTML")


@router.callback_query(F.data.startswith("adm:set:"))
async def cb_set_key(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    key = call.data.split(":", 2)[2]
    if key not in ALLOWED_SETTING_KEYS:
        await call.answer("Недопустимый ключ настройки", show_alert=True)
        return
    await state.set_state(AdminState.waiting_setting_value)
    await state.update_data(setting_key=key)
    await call.message.edit_text(f"Отправь новое значение для <code>{html.escape(key)}</code>:", parse_mode="HTML")
    await call.answer()


@router.message(AdminState.waiting_setting_value)
async def msg_setting_val(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        return
    data = await state.get_data()
    key = data.get("setting_key")
    val = (message.text or "").strip()[:2000]
    if key not in ALLOWED_SETTING_KEYS:
        await state.clear()
        return
    if key.endswith("_url") and val and not val.startswith(("https://", "http://")):
        await message.answer("Ссылка должна начинаться с <code>https://</code> или <code>http://</code>.", parse_mode="HTML")
        return
    await db.set_setting(key, val)
    await state.clear()
    await message.answer("✅ Сохранено!", reply_markup=_admin_menu_kb())


@router.callback_query(F.data == "adm:mod")
async def cb_adm_mod(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    ttl_raw = await db.get_setting("esports_inactive_days", "30")
    ttl_days = int(ttl_raw) if ttl_raw.isdigit() else 30
    ttl_lbl = f"{ttl_days} дн." if ttl_days > 0 else "ВЫКЛ"

    players = await db.list_players(status=None)
    teams = await db.list_teams(status=None)
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=f"⏱ Автоудаление неактивных: {ttl_lbl}", callback_data="adm:cycle_ttl")],
    ]
    if ttl_days > 0:
        rows.append(
            [InlineKeyboardButton(text=f"🧹 Удалить неактивные сейчас (> {ttl_days} дн.)", callback_data=f"adm:cleanup:{ttl_days}")]
        )

    for p in players[:8]:
        st = p.get("availability_status", "looking")
        st_tag = {"looking": "Ищу", "standin": "Замена", "not_looking": "Занят"}.get(st, "Ищу")
        age = p.get("inactive_days", 0)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"👤 {p['nickname']} ({p['game_name']}) · {st_tag} · {age}д",
                    callback_data="noop",
                ),
                InlineKeyboardButton(text="🗑", callback_data=f"adm:del_p:{p['id']}"),
            ]
        )
    for t in teams[:8]:
        full_tag = "Полная" if t.get("is_full") else f"Набор {t['members_count']}/{t['max_members']}"
        age = t.get("inactive_days", 0)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🏆 {t['name']} ({t['game_name']}) · {full_tag} · {age}д",
                    callback_data="noop",
                ),
                InlineKeyboardButton(text="🗑", callback_data=f"adm:del_t:{t['id']}"),
            ]
        )
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")])
    await call.message.edit_text(
        f"🛡 <b>Модерация и очистка неактивных</b>\n"
        f"Анкет: <b>{len(players)}</b> · Команд: <b>{len(teams)}</b>\n"
        f"Карточки без активности дольше лимита удаляются автоматически.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "adm:cycle_ttl")
async def cb_adm_cycle_ttl(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    order = [14, 30, 60, 0]
    cur_raw = await db.get_setting("esports_inactive_days", "30")
    cur = int(cur_raw) if cur_raw.isdigit() else 30
    nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else 30
    await db.set_setting("esports_inactive_days", str(nxt))
    await cb_adm_mod(call, db, settings)


@router.callback_query(F.data.startswith("adm:cleanup:"))
async def cb_adm_cleanup(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    days_s = call.data.split(":")[2]
    days = int(days_s) if days_s.isdigit() else 30
    res = await db.cleanup_inactive_esports(days)
    for av in res.get("avatars", []):
        remove_uploaded_image(av, settings.resolved_uploads_dir)
    await call.answer(
        f"Удалено: анкет — {res['players_deleted']}, команд — {res['teams_deleted']}",
        show_alert=True,
    )
    await cb_adm_mod(call, db, settings)


@router.callback_query(F.data.startswith("adm:del_p:"))
async def cb_del_p(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    pid_s = call.data.split(":")[2]
    if pid_s.isdigit():
        await db.delete_player(int(pid_s))
    await cb_adm_mod(call, db, settings)


@router.callback_query(F.data.startswith("adm:del_t:"))
async def cb_del_t(call: CallbackQuery, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    tid_s = call.data.split(":")[2]
    if tid_s.isdigit():
        existing = await db.get_team(int(tid_s))
        await db.delete_team(int(tid_s))
        if existing and existing.get("avatar_url"):
            remove_uploaded_image(existing["avatar_url"], settings.resolved_uploads_dir)
    await cb_adm_mod(call, db, settings)


@router.callback_query(F.data == "adm:broadcast")
async def cb_broadcast(call: CallbackQuery, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👥 Всем пользователям", callback_data="adm:bc:all")],
            [
                InlineKeyboardButton(text="💻 1905 года", callback_data="adm:bc:it"),
                InlineKeyboardButton(text="💼 Авиамоторная", callback_data="adm:bc:economy"),
            ],
            [
                InlineKeyboardButton(text="🎓 Студентам", callback_data="adm:bc:student"),
                InlineKeyboardButton(text="👨‍🏫 Преподавателям", callback_data="adm:bc:teacher"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")],
        ]
    )
    await call.message.edit_text("📢 Выбери аудиторию для рассылки:", reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("adm:bc:"))
async def cb_bc_audience(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    aud = call.data.split(":")[2]
    await state.set_state(AdminState.waiting_broadcast_text)
    await state.update_data(audience=aud)
    await call.message.edit_text(f"Отправь текст рассылки для аудитории <code>{aud}</code>:", parse_mode="HTML")
    await call.answer()


@router.message(AdminState.waiting_broadcast_text)
async def msg_broadcast_send(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        return
    data = await state.get_data()
    aud = data.get("audience", "all")
    await state.clear()
    targets = await db.list_broadcast_targets(aud)
    ok = 0
    fail = 0
    for uid in targets:
        try:
            await message.bot.send_message(uid, (message.text or "")[:4000])
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.04)
    await message.answer(
        f"📢 Рассылка завершена.\nДоставлено: <b>{ok}</b> · Ошибок: <b>{fail}</b>",
        reply_markup=_admin_menu_kb(),
        parse_mode="HTML",
    )
