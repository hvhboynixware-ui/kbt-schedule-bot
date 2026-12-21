# bot/services/formatter.py
from __future__ import annotations

import html
from datetime import date, datetime
from typing import Any, Optional

from bot.services.bells import time_to_minutes

WEEKDAYS_RU = [
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
]

MONTHS_RU = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


def format_date_ru(date_iso: str) -> str:
    try:
        d = date.fromisoformat(date_iso)
        return f"{d.day} {MONTHS_RU[d.month]} ({WEEKDAYS_RU[d.weekday()]})"
    except ValueError:
        return date_iso


def _esc(val: str) -> str:
    return html.escape(val or "")


def _status_badge(lesson: dict[str, Any], date_iso: str, now_dt: Optional[datetime]) -> str:
    if not now_dt or now_dt.date().isoformat() != date_iso:
        return ""
    now_min = now_dt.hour * 60 + now_dt.minute
    s = time_to_minutes(lesson["start_time"])
    e = time_to_minutes(lesson["end_time"])
    if s <= now_min < e:
        return " 🟢 <i>(сейчас идёт)</i>"
    if now_min >= e:
        return " ✅"
    return ""


def _tag_badge(fmt: str) -> str:
    if fmt == "distant":
        return " [Дистант]"
    if fmt == "practice":
        return " [Практика]"
    if fmt == "one_hour":
        return " [1 час]"
    return ""


def build_live_status_banner(
    date_iso: str,
    lessons: list[dict[str, Any]],
    now_dt: Optional[datetime],
    is_teacher: bool = False,
) -> str:
    if not now_dt or not lessons or now_dt.date().isoformat() != date_iso:
        return ""

    ordered = sorted(
        lessons,
        key=lambda l: (time_to_minutes(l["start_time"]), time_to_minutes(l["end_time"]), l["pair_num"]),
    )
    # Deduplicate identical time slots so split/stream entries don't confuse status
    blocks: list[dict[str, Any]] = []
    seen_slots: set[tuple[str, str]] = set()
    for l in ordered:
        slot = (l["start_time"], l["end_time"])
        if slot not in seen_slots:
            seen_slots.add(slot)
            blocks.append(l)

    now_min = now_dt.hour * 60 + now_dt.minute

    def _next_line(nxt: dict[str, Any], prefix: str) -> str:
        room = f" · 🚪 {_esc(nxt['room'])}" if nxt.get("room") else ""
        who = f" · 👥 {_esc(nxt['group_name'])}" if is_teacher else (f" · 👤 {_esc(nxt['teacher_raw'])}" if nxt.get("teacher_raw") else "")
        return f"{prefix}<b>{nxt['pair_num']} пара</b> (<code>{nxt['start_time']}</code>) · {_esc(nxt['subject'])}{room}{who}"

    for idx, blk in enumerate(blocks):
        s_min = time_to_minutes(blk["start_time"])
        e_min = time_to_minutes(blk["end_time"])
        if s_min <= now_min < e_min:
            mins_left = e_min - now_min
            line = f"🟢 <b>Сейчас идёт {blk['pair_num']} пара</b> — до конца <b>{mins_left} мин</b> (до <code>{blk['end_time']}</code>)"
            if idx + 1 < len(blocks):
                line += "\n" + _next_line(blocks[idx + 1], "⏭ Далее: ")
            else:
                line += "\n🏁 Это последняя пара на сегодня."
            return line

    first_s = time_to_minutes(blocks[0]["start_time"])
    if now_min < first_s:
        mins = first_s - now_min
        room = f" · 🚪 {_esc(blocks[0]['room'])}" if blocks[0].get("room") else ""
        return (
            f"⏳ <b>До начала {blocks[0]['pair_num']} пары осталось {mins} мин</b> "
            f"(в <code>{blocks[0]['start_time']}</code>)\n"
            f"📘 {_esc(blocks[0]['subject'])}{room}"
        )

    for idx in range(len(blocks) - 1):
        prev_e = time_to_minutes(blocks[idx]["end_time"])
        nxt = blocks[idx + 1]
        nxt_s = time_to_minutes(nxt["start_time"])
        if prev_e <= now_min < nxt_s:
            mins = nxt_s - now_min
            room = f"\n🚪 {_esc(nxt['room'])}" if nxt.get("room") else ""
            who = f" · 👥 {_esc(nxt['group_name'])}" if is_teacher else (f" · 👤 {_esc(nxt['teacher_raw'])}" if nxt.get("teacher_raw") else "")
            return (
                f"☕ <b>Сейчас перемена</b> — через <b>{mins} мин</b> начнётся <b>{nxt['pair_num']} пара</b> "
                f"(<code>{nxt['start_time']}–{nxt['end_time']}</code>)\n"
                f"📘 {_esc(nxt['subject'])}{who}{room}"
            )

    last_e = blocks[-1]["end_time"]
    return f"✅ <b>Пары на сегодня закончились</b> (последняя в <code>{last_e}</code>)"


def format_day_schedule_student(
    campus: str,
    group_name: str,
    date_iso: str,
    lessons: list[dict[str, Any]],
    now_dt: Optional[datetime] = None,
) -> str:
    campus_label = "Корпус 1905 года" if campus == "it" else "Корпус Авиамоторная"
    header = (
        f"📅 <b>{_esc(format_date_ru(date_iso))}</b>\n"
        f"🎓 Группа: <b>{_esc(group_name)}</b> · {_esc(campus_label)}\n"
    )
    if not lessons:
        return header + "\n✨ Пар не найдено (выходной или расписание ещё не опубликовано)."

    lines = [header]
    banner = build_live_status_banner(date_iso, lessons, now_dt, is_teacher=False)
    if banner:
        lines.append(banner + "\n")
    for l in lessons:
        badge = _status_badge(l, date_iso, now_dt)
        t_badge = _tag_badge(l.get("format_tag", "normal"))
        lines.append(
            f"<b>{l['pair_num']} пара</b> · <code>{l['start_time']}–{l['end_time']}</code>{badge}\n"
            f"📘 {_esc(l['subject'])}{_esc(t_badge)}"
        )
        meta: list[str] = []
        if l.get("teacher_raw"):
            meta.append(f"👤 {_esc(l['teacher_raw'])}")
        if l.get("room"):
            meta.append(f"🚪 {_esc(l['room'])}")
        if meta:
            lines.append("   " + " · ".join(meta))
    return "\n".join(lines)


def format_day_schedule_teacher(
    teacher_display: str,
    date_iso: str,
    lessons: list[dict[str, Any]],
    now_dt: Optional[datetime] = None,
) -> str:
    header = (
        f"📅 <b>{_esc(format_date_ru(date_iso))}</b>\n"
        f"👨‍🏫 Преподаватель: <b>{_esc(teacher_display)}</b>\n"
    )
    if not lessons:
        return header + "\n✨ Пар не найдено."

    lines = [header]
    banner = build_live_status_banner(date_iso, lessons, now_dt, is_teacher=True)
    if banner:
        lines.append(banner + "\n")
    for l in lessons:
        badge = _status_badge(l, date_iso, now_dt)
        c_tag = "1905 года" if l["campus"] == "it" else "Авиамоторная"
        lines.append(
            f"<b>{l['pair_num']} пара</b> · <code>{l['start_time']}–{l['end_time']}</code> [{c_tag}]{badge}\n"
            f"📘 {_esc(l['subject'])}"
        )
        meta = [f"👥 {_esc(l['group_name'])}"]
        if l.get("room"):
            meta.append(f"🚪 {_esc(l['room'])}")
        lines.append("   " + " · ".join(meta))
    return "\n".join(lines)


def format_morning_digest(user: dict[str, Any], date_iso: str, lessons: list[dict[str, Any]]) -> str:
    if user["role"] == "teacher":
        body = format_day_schedule_teacher(user.get("teacher_display") or user.get("teacher_key", ""), date_iso, lessons)
    else:
        body = format_day_schedule_student(user["campus"], user.get("group_name", ""), date_iso, lessons)
    return "☀️ <b>Доброе утро! Расписание на сегодня:</b>\n\n" + body


def format_evening_digest(user: dict[str, Any], date_iso: str, lessons: list[dict[str, Any]]) -> str:
    if user["role"] == "teacher":
        body = format_day_schedule_teacher(user.get("teacher_display") or user.get("teacher_key", ""), date_iso, lessons)
    else:
        body = format_day_schedule_student(user["campus"], user.get("group_name", ""), date_iso, lessons)
    return "🌙 <b>Расписание на завтра:</b>\n\n" + body


def format_before_lesson_alert(user: dict[str, Any], lesson: dict[str, Any], mins_left: int) -> str:
    if user["role"] == "teacher":
        c_tag = "1905 года" if lesson["campus"] == "it" else "Авиамоторная"
        who = f"👥 Группа: <b>{_esc(lesson['group_name'])}</b> ({c_tag})"
    else:
        who = f"👤 Преподаватель: <b>{_esc(lesson.get('teacher_raw') or 'не указан')}</b>"
    room = f"\n🚪 Кабинет: <b>{_esc(lesson['room'])}</b>" if lesson.get("room") else ""
    return (
        f"⏰ <b>Через {mins_left} мин начнётся {lesson['pair_num']} пара!</b>\n"
        f"⏱ <code>{lesson['start_time']}–{lesson['end_time']}</code>\n\n"
        f"📘 <b>{_esc(lesson['subject'])}</b>\n"
        f"{who}{room}"
    )


def format_next_lesson_alert(
    user: dict[str, Any],
    ended_lesson: dict[str, Any],
    next_lesson: dict[str, Any],
    break_minutes: int,
) -> str:
    if user["role"] == "teacher":
        c_tag = "1905 года" if next_lesson["campus"] == "it" else "Авиамоторная"
        who = f"👥 Группа: <b>{_esc(next_lesson['group_name'])}</b> ({c_tag})"
    else:
        who = f"👤 Преподаватель: <b>{_esc(next_lesson.get('teacher_raw') or 'не указан')}</b>"

    room = f"\n🚪 Кабинет: <b>{_esc(next_lesson['room'])}</b>" if next_lesson.get("room") else ""
    brk = f"Перемена <b>{break_minutes} мин</b>" if break_minutes > 0 else "Сразу без перемены"
    return (
        f"⏭ <b>Пара закончилась! Следующая — {next_lesson['pair_num']} пара</b>\n"
        f"⏱ <code>{next_lesson['start_time']}–{next_lesson['end_time']}</code> · {brk}\n\n"
        f"📘 <b>{_esc(next_lesson['subject'])}</b>\n"
        f"{who}{room}"
    )


def format_change_alert(user: dict[str, Any], date_iso: str, lessons: list[dict[str, Any]]) -> str:
    if user["role"] == "teacher":
        body = format_day_schedule_teacher(user.get("teacher_display") or user.get("teacher_key", ""), date_iso, lessons)
    else:
        body = format_day_schedule_student(user["campus"], user.get("group_name", ""), date_iso, lessons)
    return "🔄 <b>Обновилось расписание на сайте!</b>\n\n" + body
