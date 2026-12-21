# bot/handlers/esports.py
from __future__ import annotations

import html as html_lib
from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from bot.config import Settings
from bot.db import Database
from bot.keyboards.main_kb import BTN_ESPORTS

router = Router(name="esports")


def _esports_main_kb(app_cfg: dict[str, str], settings: Settings) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if settings.has_https_miniapp:
        url = settings.miniapp_url.strip().rstrip("/") + "/#esports"
        rows.append([InlineKeyboardButton(text="🚀 Открыть Киберспорт в Mini App", web_app=WebAppInfo(url=url))])
    grp_url = app_cfg.get("esports_group_url", "").strip()
    grp_title = app_cfg.get("esports_group_title", "🎮 Группа киберспорта КБТ")
    if grp_url.startswith("http"):
        rows.append([InlineKeyboardButton(text=grp_title, url=grp_url)])
    rows.append(
        [
            InlineKeyboardButton(text="🏆 Команды", callback_data="esp:teams:0"),
            InlineKeyboardButton(text="👤 Анкеты игроков", callback_data="esp:players:0"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="📩 Заявки в мои команды", callback_data="esp:my_apps"),
            InlineKeyboardButton(text="📋 Мои анкеты", callback_data="esp:my_profiles"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(F.text == BTN_ESPORTS)
async def msg_esports(message: Message, db: Database, settings: Settings) -> None:
    cfg = await db.get_all_settings()
    games = await db.list_games(active_only=True)
    games_str = ", ".join(g["name"] for g in games) or "скоро"
    title = html_lib.escape(cfg.get("esports_title", "🎮 КБТ ДВИЖУХА · Киберспорт"))
    body = html_lib.escape(cfg.get("esports_text", ""))
    await message.answer(
        f"<b>{title}</b>\n\n{body}\n\n🕹 <b>Активные дисциплины:</b> {html_lib.escape(games_str)}",
        reply_markup=_esports_main_kb(cfg, settings),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("esp:teams:"))
async def cb_teams(call: CallbackQuery, db: Database) -> None:
    game_id = int(call.data.split(":")[2])
    games = await db.list_games(active_only=True)
    teams = await db.list_teams(game_id=game_id if game_id else None, status="approved")
    filter_row = [
        InlineKeyboardButton(
            text=("• Все" if game_id == 0 else "Все"),
            callback_data="esp:teams:0",
        )
    ] + [
        InlineKeyboardButton(
            text=(f"• {g['name']}" if game_id == g["id"] else g["name"]),
            callback_data=f"esp:teams:{g['id']}",
        )
        for g in games[:4]
    ]
    lines = ["🏆 <b>Команды колледжа:</b>\n"]
    if not teams:
        lines.append("Пока нет ни одной команды. Создай первую в Mini App!")
    else:
        for t in teams[:10]:
            tag = f"[{html_lib.escape(t['tag'])}] " if t.get("tag") else ""
            rec_lbl = "Полная тима" if t.get("is_full") else f"Набор {t['members_count']}/{t['max_members']}"
            lines.append(
                f"• <b>{tag}{html_lib.escape(t['name'])}</b> ({html_lib.escape(t['game_name'])}) "
                f"— <b>{rec_lbl}</b>\n"
                f"  Нужны: {html_lib.escape(t.get('needed_roles') or 'любые роли')} · Контакт: {html_lib.escape(t.get('contact') or 'через заявки')}"
            )
    await call.message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[filter_row]), parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data.startswith("esp:players:"))
async def cb_players(call: CallbackQuery, db: Database) -> None:
    game_id = int(call.data.split(":")[2])
    games = await db.list_games(active_only=True)
    players = await db.list_players(game_id=game_id if game_id else None, status="approved")
    filter_row = [
        InlineKeyboardButton(
            text=("• Все" if game_id == 0 else "Все"),
            callback_data="esp:players:0",
        )
    ] + [
        InlineKeyboardButton(
            text=(f"• {g['name']}" if game_id == g["id"] else g["name"]),
            callback_data=f"esp:players:{g['id']}",
        )
        for g in games[:4]
    ]
    lines = ["👤 <b>Анкеты игроков:</b>\n"]
    if not players:
        lines.append("Пока нет анкет. Заполни свою в Mini App!")
    else:
        for p in players[:12]:
            st = p.get("availability_status") or ("looking" if p["looking_for_team"] else "not_looking")
            st_lbl = p.get("busy_label") or {"looking": "Ищу команду", "standin": "На замену", "not_looking": "Занят в команде"}.get(st, "Ищу команду")
            lines.append(
                f"• <b>{html_lib.escape(p['nickname'])}</b> ({html_lib.escape(p['game_name'])}) · {html_lib.escape(st_lbl)}\n"
                f"  Ранг: {html_lib.escape(p.get('rank_text') or '—')} · Роль: {html_lib.escape(p.get('role_text') or '—')} · {html_lib.escape(p.get('contact') or '')}"
            )
    await call.message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[filter_row]), parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data == "esp:my_apps")
async def cb_my_apps(call: CallbackQuery, db: Database) -> None:
    apps = await db.list_applications_for_captain(call.from_user.id, status="pending")
    if not apps:
        await call.answer("Входящих заявок пока нет", show_alert=True)
        return
    for a in apps[:5]:
        nick = a.get("player_nickname") or a.get("applicant_username") or a.get("applicant_full_name") or str(a["applicant_tg_id"])
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Принять", callback_data=f"esp:app_ok:{a['id']}"),
                    InlineKeyboardButton(text="❌ Отклонить", callback_data=f"esp:app_no:{a['id']}"),
                ]
            ]
        )
        await call.message.answer(
            f"📩 Заявка в <b>{html_lib.escape(a['team_name'])}</b> ({html_lib.escape(a['game_name'])})\n"
            f"Игрок: <b>{html_lib.escape(nick)}</b>\n"
            f"Ранг/роль: {html_lib.escape(a.get('player_rank') or '—')} / {html_lib.escape(a.get('player_role') or '—')}\n"
            f"Сообщение: {html_lib.escape(a.get('message') or '—')}",
            reply_markup=kb,
            parse_mode="HTML",
        )
    await call.answer()


@router.callback_query(F.data == "esp:my_profiles")
async def cb_my_profiles(call: CallbackQuery, db: Database) -> None:
    profiles = await db.list_players(status=None, tg_id=call.from_user.id)
    if not profiles:
        await call.answer("У тебя пока нет анкет. Создай в Mini App!", show_alert=True)
        return
    for p in profiles[:5]:
        st = p.get("availability_status") or ("looking" if p["looking_for_team"] else "not_looking")
        st_lbl = {"looking": "🟢 Ищу команду", "standin": "🟡 Готов на замену", "not_looking": "⚪ Занят в команде"}.get(st, "🟢 Ищу команду")
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🟢 Ищу", callback_data=f"esp:pst:{p['id']}:looking"),
                    InlineKeyboardButton(text="🟡 Замена", callback_data=f"esp:pst:{p['id']}:standin"),
                    InlineKeyboardButton(text="⚪ Занят в тиме", callback_data=f"esp:pst:{p['id']}:not_looking"),
                ],
                [InlineKeyboardButton(text="🗑 Удалить анкету", callback_data=f"esp:pdel:{p['id']}")],
            ]
        )
        await call.message.answer(
            f"👤 <b>{html_lib.escape(p['nickname'])}</b> ({html_lib.escape(p['game_name'])})\n"
            f"Статус: <b>{st_lbl}</b>\n"
            f"Ранг: {html_lib.escape(p.get('rank_text') or '—')} · Роль: {html_lib.escape(p.get('role_text') or '—')}",
            reply_markup=kb,
            parse_mode="HTML",
        )
    await call.answer()


@router.callback_query(F.data.startswith("esp:pst:"))
async def cb_player_status(call: CallbackQuery, db: Database) -> None:
    _, _, pid_s, new_st = call.data.split(":", 3)
    updated = await db.update_player_status(int(pid_s), call.from_user.id, new_st)
    if not updated:
        await call.answer("Анкета не найдена", show_alert=True)
        return
    st_lbl = {"looking": "🟢 Ищу команду", "standin": "🟡 Готов на замену", "not_looking": "⚪ Занят в команде"}.get(new_st, new_st)
    await call.message.edit_text(
        f"👤 <b>{html_lib.escape(updated['nickname'])}</b> ({html_lib.escape(updated['game_name'])})\n"
        f"Статус: <b>{st_lbl}</b>\n"
        f"Ранг: {html_lib.escape(updated.get('rank_text') or '—')} · Роль: {html_lib.escape(updated.get('role_text') or '—')}",
        reply_markup=call.message.reply_markup,
        parse_mode="HTML",
    )
    await call.answer("Статус обновлён")


@router.callback_query(F.data.startswith("esp:pdel:"))
async def cb_player_delete(call: CallbackQuery, db: Database) -> None:
    pid = int(call.data.split(":")[2])
    ok = await db.delete_player(pid, tg_id=call.from_user.id)
    if not ok:
        await call.answer("Анкета уже удалена", show_alert=True)
        return
    await call.message.edit_text("🗑 Анкета удалена.")
    await call.answer("Удалено")


@router.callback_query(F.data.startswith("esp:app_ok:") | F.data.startswith("esp:app_no:"))
async def cb_app_decide(call: CallbackQuery, db: Database) -> None:
    parts = call.data.split(":")
    accept = parts[1] == "app_ok"
    app_id = int(parts[2])
    try:
        updated = await db.decide_application(app_id, call.from_user.id, accept=accept)
    except Exception as exc:
        await call.answer(str(exc), show_alert=True)
        return
    status_lbl = "✅ Заявка принята!" if accept else "❌ Заявка отклонена."
    safe_orig = html_lib.escape(call.message.text or "")
    await call.message.edit_text(safe_orig + f"\n\n<b>{status_lbl}</b>", parse_mode="HTML")
    try:
        msg_to_applicant = (
            f"🎉 Твоя заявка в команду <b>{html_lib.escape(updated['team_name'])}</b> принята!"
            if accept
            else f"😔 Твоя заявка в команду <b>{html_lib.escape(updated['team_name'])}</b> отклонена."
        )
        await call.bot.send_message(updated["applicant_tg_id"], msg_to_applicant, parse_mode="HTML")
    except Exception:
        pass
    await call.answer("Готово")
