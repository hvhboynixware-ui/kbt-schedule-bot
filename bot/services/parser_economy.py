# bot/services/parser_economy.py
from __future__ import annotations

import re
from bs4 import BeautifulSoup, Tag

from bot.services.bells import resolve_lesson_time
from bot.services.parser_base import ParsedLesson, clean_ws, normalize_teacher

_PAIR_NUM_RE = re.compile(r"^(\d)")


def _cell_text(td: Tag) -> str:
    for br in td.find_all("br"):
        br.replace_with(" ")
    return clean_ws(td.get_text(" ", strip=True))


def parse_economy_schedule(html: str, date_iso: str) -> list[ParsedLesson]:
    soup = BeautifulSoup(html, "lxml")
    article = soup.find("article") or soup
    tables = article.find_all("table")
    lessons: list[ParsedLesson] = []

    for table in tables:
        # Skip nested tables if any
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
        first_row_joined = " ".join(row_cells[0]).lower()
        if "утверждаю" in first_row_joined or "директор" in first_row_joined:
            continue

        # Header row: cols 2, 4, 6, ... hold group names
        hdr = row_cells[0]
        group_cols: list[tuple[int, str]] = []
        for idx in range(2, len(hdr), 2):
            gname = clean_ws(hdr[idx])
            if gname:
                group_cols.append((idx, gname))
        if not group_cols:
            continue

        current_pair = 0
        sub_slot = 0
        r = 1
        while r < len(row_cells):
            subj_row = row_cells[r]
            info_row = row_cells[r + 1] if (r + 1) < len(row_cells) else []

            # Check if subj_row is actually a pair row
            p_raw = subj_row[0] if len(subj_row) > 0 else ""
            t_raw = subj_row[1] if len(subj_row) > 1 else ""
            m_pair = _PAIR_NUM_RE.match(p_raw)
            if m_pair:
                new_pair = int(m_pair.group(1))
                if new_pair == current_pair:
                    sub_slot += 1
                else:
                    current_pair = new_pair
                    sub_slot = 1
            elif current_pair > 0:
                # Continuation row (second 45-min half of a pair, e.g., Monday 9.45-10.30)
                sub_slot += 1
            else:
                r += 1
                continue

            if current_pair <= 0:
                r += 2
                continue

            start_time, end_time = resolve_lesson_time(
                date_iso=date_iso,
                pair_num=current_pair,
                sub_slot=sub_slot,
                explicit_time=t_raw,
                one_hour=False,
            )

            for g_idx, g_name in group_cols:
                subj = subj_row[g_idx] if g_idx < len(subj_row) else ""
                if not subj:
                    continue
                upper_flag = subj_row[g_idx + 1] if (g_idx + 1) < len(subj_row) else ""
                teacher_raw = info_row[g_idx] if g_idx < len(info_row) else ""
                room_raw = info_row[g_idx + 1] if (g_idx + 1) < len(info_row) else ""

                teacher_disp, teacher_key = normalize_teacher(teacher_raw)
                room = clean_ws(room_raw)
                flag = clean_ws(upper_flag)

                fmt = "normal"
                low_subj = subj.lower()
                low_room = room.lower()
                if flag.upper() == "Д" or room.upper() == "Д":
                    fmt = "distant"
                    if not room or room.upper() == "Д":
                        room = "Дистант"
                elif room.upper() == "П" or "практика" in low_subj:
                    fmt = "practice"
                    if room.upper() == "П":
                        room = "Практика"
                elif "поток" in low_room:
                    fmt = "stream"

                raw_parts = [subj]
                if teacher_disp:
                    raw_parts.append(teacher_disp)
                if room:
                    raw_parts.append(room)

                lessons.append(
                    ParsedLesson(
                        campus="economy",
                        date_iso=date_iso,
                        group_name=g_name,
                        pair_num=current_pair,
                        sub_slot=sub_slot,
                        start_time=start_time,
                        end_time=end_time,
                        subject=subj,
                        teacher_raw=teacher_disp,
                        teacher_key=teacher_key,
                        room=room,
                        format_tag=fmt,
                        raw_text=" | ".join(raw_parts),
                    )
                )

            r += 2

    return lessons
