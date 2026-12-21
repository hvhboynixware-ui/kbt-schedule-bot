# bot/services/bells.py
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

# Weekday bells: 0 = Monday, 1..4 = Tue..Fri, 5 = Saturday, 6 = Sunday
BELLS_WEEKDAY: dict[int, tuple[str, str]] = {
    1: ("09:00", "10:30"),
    2: ("10:50", "12:20"),
    3: ("12:40", "14:10"),
    4: ("14:30", "16:00"),
    5: ("16:20", "17:50"),
    6: ("18:10", "19:40"),
}

BELLS_MONDAY_FIRST: dict[int, tuple[str, str]] = {
    1: ("09:00", "09:45"),  # Разговоры о важном
    2: ("09:45", "10:30"),  # Занятие по расписанию
}

BELLS_SATURDAY: dict[int, tuple[str, str]] = {
    1: ("09:00", "10:30"),
    2: ("10:40", "12:10"),
    3: ("12:20", "13:50"),
    4: ("14:00", "15:30"),
    5: ("15:40", "17:10"),
    6: ("17:20", "18:50"),
}

_TIME_RANGE_RE = re.compile(r"(\d{1,2})[.:](\d{2})\s*[-–]\s*(\d{1,2})[.:](\d{2})")
_TIME_START_RE = re.compile(r"(\d{1,2})[.:](\d{2})")


def _fmt_hm(h: int, m: int) -> str:
    return f"{h:02d}:{m:02d}"


def _add_minutes(hm: str, minutes: int) -> str:
    h, m = map(int, hm.split(":"))
    total = h * 60 + m + minutes
    return f"{(total // 60) % 24:02d}:{total % 60:02d}"


def time_to_minutes(hm: str) -> int:
    h, m = map(int, hm.split(":"))
    return h * 60 + m


def get_default_slot(date_iso: str, pair_num: int, sub_slot: int = 0) -> tuple[str, str]:
    try:
        wd = date.fromisoformat(date_iso).weekday()
    except ValueError:
        wd = 1

    if wd == 5:
        return BELLS_SATURDAY.get(pair_num, BELLS_WEEKDAY.get(pair_num, ("09:00", "10:30")))
    if wd == 0 and pair_num == 1 and sub_slot in (1, 2):
        return BELLS_MONDAY_FIRST[sub_slot]
    return BELLS_WEEKDAY.get(pair_num, ("09:00", "10:30"))


def resolve_lesson_time(
    date_iso: str,
    pair_num: int,
    sub_slot: int = 0,
    explicit_time: Optional[str] = None,
    one_hour: bool = False,
) -> tuple[str, str]:
    default_start, default_end = get_default_slot(date_iso, pair_num, sub_slot)
    if explicit_time:
        cleaned = explicit_time.strip()
        m_range = _TIME_RANGE_RE.search(cleaned)
        if m_range:
            s_h, s_m, e_h, e_m = map(int, m_range.groups())
            start = _fmt_hm(s_h, s_m)
            end = _fmt_hm(e_h, e_m)
            if one_hour:
                end = _add_minutes(start, 45)
            return start, end
        m_start = _TIME_START_RE.search(cleaned)
        if m_start:
            s_h, s_m = map(int, m_start.groups())
            start = _fmt_hm(s_h, s_m)
            if one_hour:
                return start, _add_minutes(start, 45)
            if start == default_start:
                return start, default_end
            # Check if second half of a pair (e.g. 9.45 or 13.25 or 15.15 or 17.05)
            if sub_slot >= 2 or s_m in (45, 25, 15, 5, 55):
                return start, _add_minutes(start, 45)
            return start, default_end

    if one_hour:
        return default_start, _add_minutes(default_start, 45)
    return default_start, default_end


def format_bells_text() -> str:
    return (
        "⏰ <b>Расписание звонков ГБПОУ КБТ</b>\n\n"
        "📌 <b>Понедельник</b>\n"
        "• 1 пара (ч.1): <code>09:00 – 09:45</code> — Поднятие флага / Разговоры о важном\n"
        "• 1 пара (ч.2): <code>09:45 – 10:30</code> — Занятие по расписанию\n"
        "• 2 пара: <code>10:50 – 12:20</code> (перемена 20 мин)\n"
        "• 3 пара: <code>12:40 – 14:10</code> (перемена 20 мин)\n"
        "• 4 пара: <code>14:30 – 16:00</code> (перемена 20 мин)\n"
        "• 5 пара: <code>16:20 – 17:50</code> (перемена 20 мин)\n"
        "• 6 пара: <code>18:10 – 19:40</code>\n\n"
        "📌 <b>Вторник – Пятница</b>\n"
        "• 1 пара: <code>09:00 – 10:30</code>\n"
        "• 2 пара: <code>10:50 – 12:20</code>\n"
        "• 3 пара: <code>12:40 – 14:10</code>\n"
        "• 4 пара: <code>14:30 – 16:00</code>\n"
        "• 5 пара: <code>16:20 – 17:50</code>\n"
        "• 6 пара: <code>18:10 – 19:40</code>\n\n"
        "📌 <b>Суббота</b>\n"
        "• 1 пара: <code>09:00 – 10:30</code>\n"
        "• 2 пара: <code>10:40 – 12:10</code>\n"
        "• 3 пара: <code>12:20 – 13:50</code>\n"
        "• 4 пара: <code>14:00 – 15:30</code>\n"
        "• 5 пара: <code>15:40 – 17:10</code>"
    )
