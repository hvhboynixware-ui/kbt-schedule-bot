# bot/handlers/admin.py
from __future__ import annotations

import asyncio
import html
from typing import Any, Optional

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.db import Database
from bot.keyboards.main_kb import BTN_ADMIN, BTN_ANNOUNCE
from bot.services.sync import ScheduleSyncService
from webapp.security import remove_uploaded_image, sanitize_external_url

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

AUDIENCE_LABELS = {
    "all": "Всем пользователям",
    "it": "Корпус 1905 года",
    "economy": "Корпус Авиамоторная",
    "student": "Студентам",
    "teacher": "Преподавателям",
}


class AdminState(StatesGroup):
    waiting_setting_value = State()
    waiting_new_game = State()
    waiting_announce_post = State()
    waiting_announce_btn = State()


def _is_admin(tg_id: int, settings: Settings) -> bool:
    return tg_id in settings.admin_id_set


def _admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📢 Быстрый анонс / рассылка", callback_data="adm:announce")],
            [
                InlineKeyboardButton(text="📊 Статистика", callback_data="adm:stats"),
                InlineKeyboardButton(text="🔄 Обновить расписание", callback_data="adm:sync"),
            ],
            [InlineKeyboardButton(text="✏️ Редактировать «О нас» (ПК-канал)", callback_data="adm:about")],
            [InlineKeyboardButton(text="🎮 Настроить «Киберспорт»", callback_data="adm:esports")],
            [InlineKeyboardButton(text="🛡 Модерация анкет и команд", callback_data="adm:mod")],
        ]
    )


def _build_announce_reply_markup(btn_title: str, btn_url: str) -> Optional[InlineKeyboardMarkup]:
    safe_url = sanitize_external_url(btn_url)
    title = (btn_title or "").strip()[:48]
    if safe_url and title:
        return InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=title, url=safe_url)]]
        )
    return None


async def deliver_announcement(
    bot: Bot,
    targets: list[int],
    *,
    text: str = "",
    src_chat_id: Optional[int] = None,
    src_message_id: Optional[int] = None,
    add_header: bool = True,
    pin: bool = False,
    silent: bool = False,
    btn_title: str = "",
    btn_url: str = "",
) -> dict[str, int]:
    """Deliver text or media announcement to target user IDs with flood-limit handling."""
    kb = _build_announce_reply_markup(btn_title, btn_url)
    header = "📢 <b>Анонс КБТ</b>\n\n" if add_header else ""
    formatted_text = f"{header}{html.escape(text.strip()[:3800])}" if text else ""

    ok = 0
    fail = 0
    pinned = 0
    for uid in targets:
        sent_msg_id: Optional[int] = None
        for attempt in range(2):
            try:
                if src_chat_id is not None and src_message_id is not None and not text:
                    copied = await bot.copy_message(
                        chat_id=uid,
                        from_chat_id=src_chat_id,
                        message_id=src_message_id,
                        disable_notification=silent,
                        reply_markup=kb,
                    )
                    sent_msg_id = copied.message_id
                else:
                    sent = await bot.send_message(
                        chat_id=uid,
                        text=formatted_text,
                        parse_mode="HTML",
                        disable_web_page_preview=False,
                        disable_notification=silent,
                        reply_markup=kb,
                    )
                    sent_msg_id = sent.message_id
                ok += 1
                break
            except TelegramRetryAfter as exc:
                if attempt == 0:
                    await asyncio.sleep(min(float(exc.retry_after) + 0.5, 15.0))
                    continue
                fail += 1
            except Exception:
                fail += 1
                break

        if pin and sent_msg_id is not None:
            try:
                await bot.pin_chat_message(
                    chat_id=uid,
                    message_id=sent_msg_id,
                    disable_notification=True,
                )
                pinned += 1
            except Exception:
                pass

        await asyncio.sleep(0.04)

    return {"ok": ok, "fail": fail, "pinned": pinned, "total": len(targets)}


async def _announce_panel_kb(db: Database, data: dict[str, Any]) -> InlineKeyboardMarkup:
    all_cnt = len(await db.list_broadcast_targets("all"))
    it_cnt = len(await db.list_broadcast_targets("it"))
    ec_cnt = len(await db.list_broadcast_targets("economy"))
    st_cnt = len(await db.list_broadcast_targets("student"))
    tc_cnt = len(await db.list_broadcast_targets("teacher"))

    is_copy = bool(data.get("src_message_id") and not data.get("text"))
    hdr_on = bool(data.get("add_header", True))
    pin_on = bool(data.get("pin", False))
    silent_on = bool(data.get("silent", False))
    has_btn = bool(data.get("btn_title") and data.get("btn_url"))

    toggle_row: list[InlineKeyboardButton] = []
    if not is_copy:
        toggle_row.append(
            InlineKeyboardButton(
                text=f"🏷 Шапка: {'ВКЛ' if hdr_on else 'ВЫКЛ'}",
                callback_data="adm:an_tog:hdr",
            )
        )
    toggle_row.append(
        InlineKeyboardButton(
            text=f"📌 Закреп: {'ВКЛ' if pin_on else 'ВЫКЛ'}",
            callback_data="adm:an_tog:pin",
        )
    )
    toggle_row.append(
        InlineKeyboardButton(
            text=f"🔕 Тихо: {'ДА' if silent_on else 'НЕТ'}",
            callback_data="adm:an_tog:silent",
        )
    )

    btn_label = f"🔗 Кнопка: {data['btn_title'][:18]}" if has_btn else "➕ Добавить кнопку-ссылку"
    rows: list[list[InlineKeyboardButton]] = [
        toggle_row,
        [
            InlineKeyboardButton(text=btn_label, callback_data="adm:an_btn"),
            *(
                [InlineKeyboardButton(text="✖ Убрать кнопку", callback_data="adm:an_btn_clear")]
                if has_btn
                else []
            ),
        ],
        [InlineKeyboardButton(text="👁 Тест себе (предпросмотр)", callback_data="adm:an_preview")],
        [InlineKeyboardButton(text=f"🚀 Отправить ВСЕМ ({all_cnt})", callback_data="adm:an_send:all")],
        [
            InlineKeyboardButton(text=f"💻 1905 года ({it_cnt})", callback_data="adm:an_send:it"),
            InlineKeyboardButton(text=f"💼 Авиамоторная ({ec_cnt})", callback_data="adm:an_send:economy"),
        ],
        [
            InlineKeyboardButton(text=f"🎓 Студентам ({st_cnt})", callback_data="adm:an_send:student"),
            InlineKeyboardButton(text=f"👨‍🏫 Преподам ({tc_cnt})", callback_data="adm:an_send:teacher"),
        ],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:menu")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _announce_summary_text(data: dict[str, Any]) -> str:
    is_copy = bool(data.get("src_message_id") and not data.get("text"))
    kind = "Медиа / пересланный пост (1:1 с форматированием)" if is_copy else "Текстовый анонс"
    preview = (data.get("preview_snippet") or data.get("text") or "Пост без текста")[:300]
    btn_info = (
        f"\n🔗 Кнопка: <b>{html.escape(data['btn_title'])}</b> → {html.escape(data['btn_url'])}"
        if data.get("btn_title") and data.get("btn_url")
        else ""
    )
    return (
        "📢 <b>Быстрый анонс готов к отправке</b>\n\n"
        f"📄 Тип: <b>{kind}</b>\n"
        f"💬 Содержимое:\n<i>{html.escape(preview)}</i>"
        f"{btn_info}\n\n"
        "Настрой опции ниже или сразу выбери аудиторию для мгновенной рассылки:"
    )


@router.message(StateFilter("*"), Command("admin"))
@router.message(StateFilter("*"), F.text == BTN_ADMIN)
async def cmd_admin(message: Message, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        if (message.text or "").startswith("/admin"):
            await message.answer(
                f"⛔ Нет доступа к админ-панели.\nТвой Telegram ID: <code>{message.from_user.id}</code>",
                parse_mode="HTML",
            )
        return
    await state.clear()
    await message.answer("🛠 <b>Админ-панель КБТ</b>", reply_markup=_admin_menu_kb(), parse_mode="HTML")


@router.message(StateFilter("*"), Command("announce", "anons", "post"))
@router.message(StateFilter("*"), F.text == BTN_ANNOUNCE)
async def cmd_quick_announce(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        return
    await state.clear()

    raw_text = (message.text or "").strip()
    if raw_text == BTN_ANNOUNCE:
        inline_body = ""
    else:
        parts = raw_text.split(maxsplit=1)
        inline_body = parts[1].strip() if len(parts) > 1 else ""

    # Mode 1: /announce replied to any message (photo, video, formatted post, etc.)
    if message.reply_to_message and not inline_body:
        rep = message.reply_to_message
        snippet = rep.text or rep.caption or f"[{rep.content_type}]"
        draft = {
            "text": "",
            "src_chat_id": rep.chat.id,
            "src_message_id": rep.message_id,
            "preview_snippet": snippet,
            "add_header": False,
            "pin": False,
            "silent": False,
            "btn_title": "",
            "btn_url": "",
        }
        await state.update_data(announce_draft=draft)
        kb = await _announce_panel_kb(db, draft)
        await message.answer(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")
        return

    # Mode 2: /announce <text> in a single command
    if inline_body:
        draft = {
            "text": inline_body[:3800],
            "src_chat_id": None,
            "src_message_id": None,
            "preview_snippet": inline_body[:300],
            "add_header": True,
            "pin": False,
            "silent": False,
            "btn_title": "",
            "btn_url": "",
        }
        await state.update_data(announce_draft=draft)
        kb = await _announce_panel_kb(db, draft)
        await message.answer(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")
        return

    # Mode 3: Interactive prompt accepting text, photo, video, GIF, sticker, etc.
    await state.set_state(AdminState.waiting_announce_post)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Отмена", callback_data="adm:menu")]])
    await message.answer(
        "📢 <b>Быстрый анонс</b>\n\n"
        "Отправь сюда пост для рассылки:\n"
        "• обычный текст\n"
        "• фото / видео / GIF с подписью и форматированием\n"
        "• любой готовый пересланный пост\n\n"
        "<i>Подсказка: можно также писать сразу <code>/announce Текст</code> или отвечать <code>/announce</code> на любое сообщение.</i>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({"adm:announce", "adm:broadcast"}))
async def cb_adm_announce_start(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        await call.answer("Нет доступа", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminState.waiting_announce_post)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:menu")]])
    await call.message.edit_text(
        "📢 <b>Быстрый анонс</b>\n\n"
        "Отправь сообщение для анонса — поддерживается текст, фото, видео, GIF и любое форматирование Telegram.\n\n"
        "<i>Быстрая команда из любого места: <code>/announce Текст анонса</code></i>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await call.answer()


@router.message(AdminState.waiting_announce_post)
async def msg_announce_capture(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        return
    is_plain_text = bool(message.text and not message.entities)
    snippet = message.text or message.caption or f"[{message.content_type}]"
    draft = {
        "text": (message.text or "")[:3800] if is_plain_text else "",
        "src_chat_id": None if is_plain_text else message.chat.id,
        "src_message_id": None if is_plain_text else message.message_id,
        "preview_snippet": snippet[:300],
        "add_header": is_plain_text,
        "pin": False,
        "silent": False,
        "btn_title": "",
        "btn_url": "",
    }
    await state.set_state(None)
    await state.update_data(announce_draft=draft)
    kb = await _announce_panel_kb(db, draft)
    await message.answer(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("adm:an_tog:"))
async def cb_announce_toggle(call: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    st_data = await state.get_data()
    draft = st_data.get("announce_draft")
    if not draft:
        await call.answer("Черновик анонса устарел, создай заново через /announce", show_alert=True)
        return
    flag = call.data.split(":")[2]
    if flag == "hdr":
        draft["add_header"] = not draft.get("add_header", True)
    elif flag == "pin":
        draft["pin"] = not draft.get("pin", False)
    elif flag == "silent":
        draft["silent"] = not draft.get("silent", False)
    await state.update_data(announce_draft=draft)
    kb = await _announce_panel_kb(db, draft)
    await call.message.edit_text(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data == "adm:an_btn")
async def cb_announce_add_btn(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    st_data = await state.get_data()
    if not st_data.get("announce_draft"):
        await call.answer("Черновик анонса не найден", show_alert=True)
        return
    await state.set_state(AdminState.waiting_announce_btn)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к анонсу", callback_data="adm:an_back")]])
    await call.message.edit_text(
        "🔗 Отправь кнопку одной строкой в формате:\n"
        "<code>Текст кнопки | https://t.me/...</code>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "adm:an_btn_clear")
async def cb_announce_clear_btn(call: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    st_data = await state.get_data()
    draft = st_data.get("announce_draft")
    if not draft:
        return
    draft["btn_title"] = ""
    draft["btn_url"] = ""
    await state.update_data(announce_draft=draft)
    kb = await _announce_panel_kb(db, draft)
    await call.message.edit_text(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")
    await call.answer("Кнопка убрана")


@router.callback_query(F.data == "adm:an_back")
async def cb_announce_back(call: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    await state.set_state(None)
    st_data = await state.get_data()
    draft = st_data.get("announce_draft")
    if not draft:
        await cb_adm_menu(call, state, settings)
        return
    kb = await _announce_panel_kb(db, draft)
    await call.message.edit_text(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")
    await call.answer()


@router.message(AdminState.waiting_announce_btn)
async def msg_announce_btn_save(message: Message, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(message.from_user.id, settings):
        return
    st_data = await state.get_data()
    draft = st_data.get("announce_draft")
    if not draft:
        await state.clear()
        return
    raw = (message.text or "").strip()
    if "|" not in raw:
        await message.answer("Нужен формат: <code>Текст кнопки | https://...</code>", parse_mode="HTML")
        return
    title, url = [p.strip() for p in raw.split("|", 1)]
    safe_url = sanitize_external_url(url)
    if not title or not safe_url:
        await message.answer("Ссылка должна начинаться с <code>https://</code> или <code>http://</code>.", parse_mode="HTML")
        return
    draft["btn_title"] = title[:48]
    draft["btn_url"] = safe_url
    await state.set_state(None)
    await state.update_data(announce_draft=draft)
    kb = await _announce_panel_kb(db, draft)
    await message.answer(_announce_summary_text(draft), reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data == "adm:an_preview")
async def cb_announce_preview(call: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    st_data = await state.get_data()
    draft = st_data.get("announce_draft")
    if not draft:
        await call.answer("Черновик анонса устарел", show_alert=True)
        return
    await deliver_announcement(
        call.bot,
        [call.from_user.id],
        text=draft.get("text", ""),
        src_chat_id=draft.get("src_chat_id"),
        src_message_id=draft.get("src_message_id"),
        add_header=bool(draft.get("add_header", True)),
        pin=False,
        silent=True,
        btn_title=draft.get("btn_title", ""),
        btn_url=draft.get("btn_url", ""),
    )
    await call.answer("Тестовый анонс отправлен тебе в чат!")


@router.callback_query(F.data.startswith("adm:an_send:"))
async def cb_announce_send(call: CallbackQuery, state: FSMContext, db: Database, settings: Settings) -> None:
    if not _is_admin(call.from_user.id, settings):
        return
    st_data = await state.get_data()
    draft = st_data.get("announce_draft")
    if not draft:
        await call.answer("Черновик анонса уже отправлен или устарел", show_alert=True)
        return
    aud = call.data.split(":")[2]
    if aud not in AUDIENCE_LABELS:
        aud = "all"

    await state.clear()
    targets = await db.list_broadcast_targets(aud)
    await call.message.edit_text(
        f"⏳ Отправляю анонс аудитории <b>{AUDIENCE_LABELS[aud]}</b> ({len(targets)} чел.)...",
        parse_mode="HTML",
    )
    await call.answer()

    stats = await deliver_announcement(
        call.bot,
        targets,
        text=draft.get("text", ""),
        src_chat_id=draft.get("src_chat_id"),
        src_message_id=draft.get("src_message_id"),
        add_header=bool(draft.get("add_header", True)),
        pin=bool(draft.get("pin", False)),
        silent=bool(draft.get("silent", False)),
        btn_title=draft.get("btn_title", ""),
        btn_url=draft.get("btn_url", ""),
    )
    pin_line = f"\n📌 Закреплено: <b>{stats['pinned']}</b>" if draft.get("pin") else ""
    await call.message.edit_text(
        f"✅ <b>Анонс отправлен!</b>\n"
        f"Аудитория: <b>{AUDIENCE_LABELS[aud]}</b>\n"
        f"Доставлено: <b>{stats['ok']}</b> из <b>{stats['total']}</b> · Недоступны: <b>{stats['fail']}</b>"
        f"{pin_line}",
        reply_markup=_admin_menu_kb(),
        parse_mode="HTML",
    )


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
    await call.message.edit_text(
        "🕹 <b>Дисциплины киберспорта</b> (нажми, чтобы вкл/выкл):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )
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
    await message.answer(
        f"✅ Дисциплина <b>{html.escape(name)}</b> (до {size} чел.) добавлена!",
        reply_markup=_admin_menu_kb(),
        parse_mode="HTML",
    )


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
