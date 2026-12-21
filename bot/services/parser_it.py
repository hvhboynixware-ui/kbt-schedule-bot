# bot/services/parser_it.py
from __future__ import annotations

import re
from bs4 import BeautifulSoup, Tag

from bot.services.bells import resolve_lesson_time
from bot.services.parser_base import ParsedLesson, clean_ws, normalize_teacher

_PAIR_NUM_RE = re.compile(r"^(\d)")
_ONE_HOUR_RE = re.compile(r"\b1\s*час\b", re.I)

# Room extraction patterns at/near the end of IT campus cells
_ROOM_EXPLICIT_RE = re.compile(
    r"(?:^|[\s/.,])(?:ауд\.?|уд\.?|каб\.?)\s*([0-9]{2,4}[а-яa-z]?|ак\.?\s*з\.?|сз|тз)\b\.?",
    re.I,
)
_ROOM_SPECIAL_RE = re.compile(r"\b(Ак\.?\s*з\.?|СЗ|ТЗ|Дистант)\b", re.I)
_ROOM_TRAILING_NUM_RE = re.compile(r"(?:^|[\s.])(\d{3}[а-яa-z]?)\.?$")

# Teacher patterns inside IT campus cell text
_TEACHER_SURNAME_INIT_RE = re.compile(
    r"([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ]\.(?:\s*[А-ЯЁ]\.)?\.?)"
)
_TEACHER_INIT_SURNAME_RE = re.compile(
    r"([А-ЯЁ]\.\s*(?:[А-ЯЁ]\.)?)\s*([А-ЯЁ][а-яё-]+)"
)
_TEACHER_BARE_SURNAME_END_RE = re.compile(r"\s([А-ЯЁ][а-яё-]{3,})$")


def _cell_text(td: Tag) -> str:
    for br in td.find_all("br"):
        br.replace_with(" ")
    return clean_ws(td.get_text(" ", strip=True))


def _parse_it_cell(raw: str) -> tuple[str, str, str, str, str, bool]:
    """Return (subject, teacher_display, teacher_key, room, format_tag, one_hour)."""
    text = clean_ws(raw)
    if not text:
        return "", "", "", "", "normal", False

    low = text.lower()
    if low == "практика":
        return "Практика", "", "", "Практика", "practice", False

    one_hour = bool(_ONE_HOUR_RE.search(text))
    work = _ONE_HOUR_RE.sub(" ", text)
    work = clean_ws(work)

    room = ""
    # 1. Explicit "Ауд.305" / "уд.604" / "ауд 605"
    m_room = _ROOM_EXPLICIT_RE.search(work)
    if m_room:
        val = clean_ws(m_room.group(1))
        if re.match(r"^\d", val):
            room = f"ауд. {val}"
        else:
            room = val
        work = clean_ws(work[: m_room.start()] + " " + work[m_room.end() :])
    else:
        # 2. Special rooms (СЗ, ТЗ, Ак.з, Дистант)
        m_spec = _ROOM_SPECIAL_RE.search(work)
        if m_spec:
            room = clean_ws(m_spec.group(1))
            work = clean_ws(work[: m_spec.start()] + " " + work[m_spec.end() :])
        else:
            # 3. Trailing 3-digit room number (e.g. "Овчинников 508", "Архипова М.305")
            m_num = _ROOM_TRAILING_NUM_RE.search(work)
            if m_num:
                room = f"ауд. {m_num.group(1)}"
                prefix = work[: m_num.start()]
                # Preserve trailing dot after teacher initial like "Архипова М.305"
                if work[m_num.start() : m_num.start() + 1] == ".":
                    prefix += "."
                work = clean_ws(prefix)

    work = work.strip(" /,;")
    if not re.search(r"\b[А-ЯЁ]\.$", work):
        work = work.rstrip(".")
    teacher_disp = ""
    teacher_key = ""

    # Extract teacher
    m_t1 = _TEACHER_SURNAME_INIT_RE.search(work)
    m_t2 = _TEACHER_INIT_SURNAME_RE.search(work)
    if m_t1:
        teacher_disp, teacher_key = normalize_teacher(m_t1.group(0))
        work = clean_ws(work[: m_t1.start()] + " " + work[m_t1.end() :])
    elif m_t2:
        teacher_disp, teacher_key = normalize_teacher(m_t2.group(0))
        work = clean_ws(work[: m_t2.start()] + " " + work[m_t2.end() :])
    elif room and "разговоры о важном" not in work.lower():
        m_bare = _TEACHER_BARE_SURNAME_END_RE.search(work)
        if m_bare:
            cand = m_bare.group(1)
            if cand.lower() not in {"практика", "физика", "химия", "биология", "математика", "информатика"}:
                teacher_disp, teacher_key = normalize_teacher(cand)
                work = clean_ws(work[: m_bare.start()])

    subject = work.strip(" /.,;")
    if not subject:
        subject = text

    fmt = "normal"
    if "практика" in subject.lower() or subject.lower().startswith(("уп.", "пп.", "пп ")):
        fmt = "practice"
    elif "дистант" in room.lower() or "дистант" in subject.lower():
        fmt = "distant"
    elif one_hour:
        fmt = "one_hour"

    return subject, teacher_disp, teacher_key, room, fmt, one_hour


def parse_it_schedule(html: str, date_iso: str) -> list[ParsedLesson]:
    soup = BeautifulSoup(html, "lxml")
    article = soup.find("article") or soup
    tables = article.find_all("table")
    lessons: list[ParsedLesson] = []

    for table in tables:
        if table.find_parent("table") is not None:
            continue
        rows = table.find_all("tr", recursive=False)
        if not rows:
            tbody = table.find("tbody", recursive=False)
            if tbody:
                rows = tbody.find_all("tr", recursive=False)
        if len(rows) < 2:
            continue

        row_cells = [[_cell_text(td) for td in tr.find_all(["td", "th"], recursive=False)] for tr in rows]
        hdr = row_cells[0]
        group_cols: list[tuple[int, str]] = []
        for idx in range(1, len(hdr)):
            gname = clean_ws(hdr[idx])
            if gname:
                group_cols.append((idx, gname))
        if not group_cols:
            continue

        has_monday_rv = False
        for r_idx in range(1, len(row_cells)):
            row = row_cells[r_idx]
            p_raw = row[0] if len(row) > 0 else ""
            row_joined = " ".join(row[1:]).lower()

            if not p_raw and "разговоры о важном" in row_joined:
                has_monday_rv = True
                pair_num = 1
                sub_slot = 1
            else:
                m_p = _PAIR_NUM_RE.match(p_raw)
                if not m_p:
                    continue
                pair_num = int(m_p.group(1))
                sub_slot = 2 if (pair_num == 1 and has_monday_rv) else 0

            for g_idx, g_name in group_cols:
                cell = row[g_idx] if g_idx < len(row) else ""
                if not cell:
                    continue
                subj, t_disp, t_key, room, fmt, one_hour = _parse_it_cell(cell)
                if not subj:
                    continue
                start_time, end_time = resolve_lesson_time(
                    date_iso=date_iso,
                    pair_num=pair_num,
                    sub_slot=sub_slot,
                    explicit_time=None,
                    one_hour=one_hour,
                )
                lessons.append(
                    ParsedLesson(
                        campus="it",
                        date_iso=date_iso,
                        group_name=g_name,
                        pair_num=pair_num,
                        sub_slot=sub_slot,
                        start_time=start_time,
                        end_time=end_time,
                        subject=subj,
                        teacher_raw=t_disp,
                        teacher_key=t_key,
                        room=room,
                        format_tag=fmt,
                        raw_text=cell,
                    )
                )

    return lessons
