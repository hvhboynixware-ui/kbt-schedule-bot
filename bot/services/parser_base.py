# bot/services/parser_base.py
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

MONTHS_SLUG: dict[str, int] = {
    "yanvarya": 1,
    "yanvar": 1,
    "fevralya": 2,
    "fevral": 2,
    "marta": 3,
    "mart": 3,
    "aprelya": 4,
    "aprel": 4,
    "maya": 5,
    "may": 5,
    "iyunya": 6,
    "iyun": 6,
    "iyulya": 7,
    "iyul": 7,
    "avgusta": 8,
    "avgust": 8,
    "sentyabrya": 9,
    "sentyabr": 9,
    "oktyabrya": 10,
    "oktyabr": 10,
    "noyabrya": 11,
    "noyabr": 11,
    "dekabrya": 12,
    "dekabr": 12,
}

_SLUG_DATE_RE = re.compile(r"(\d{1,2})([a-z]+)(\d{4})", re.I)


@dataclass
class IndexEntry:
    slug: str
    url: str
    date_iso: str
    title: str


@dataclass
class ParsedLesson:
    campus: str
    date_iso: str
    group_name: str
    pair_num: int
    sub_slot: int
    start_time: str
    end_time: str
    subject: str
    teacher_raw: str = ""
    teacher_key: str = ""
    room: str = ""
    format_tag: str = "normal"  # normal | distant | practice | stream | one_hour
    raw_text: str = ""

    def to_dict(self) -> dict:
        return {
            "campus": self.campus,
            "date_iso": self.date_iso,
            "group_name": self.group_name,
            "pair_num": self.pair_num,
            "sub_slot": self.sub_slot,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "subject": self.subject,
            "teacher_raw": self.teacher_raw,
            "teacher_key": self.teacher_key,
            "room": self.room,
            "format_tag": self.format_tag,
            "raw_text": self.raw_text,
        }


@dataclass
class ParsedDay:
    campus: str
    date_iso: str
    slug: str
    title: str
    source_url: str
    lessons: list[ParsedLesson] = field(default_factory=list)


def parse_slug_date(slug_or_url: str) -> Optional[str]:
    slug = slug_or_url.rstrip("/").split("/")[-1]
    m = _SLUG_DATE_RE.search(slug)
    if not m:
        return None
    day_s, mon_s, year_s = m.groups()
    mon = MONTHS_SLUG.get(mon_s.lower())
    if not mon:
        return None
    day = int(day_s)
    year = int(year_s)
    if not (1 <= day <= 31 and 2020 <= year <= 2035):
        return None
    return f"{year:04d}-{mon:02d}-{day:02d}"


def clean_ws(text: str) -> str:
    return re.sub(r"[ \t\r\n\xa0]+", " ", text or "").strip()


# Patterns for teacher normalization:
# 1) "А.Р. Елисеева" or "А. Р. Елисеева"
_INIT_FIRST_RE = re.compile(r"^([А-ЯЁ]\.\s*(?:[А-ЯЁ]\.)?)\s*([А-ЯЁ][а-яё-]+)$")
# 2) "Елисеева А.Р." or "Елисеева А. Р." or "Казаков Д.." or "Архипова М."
_SURNAME_FIRST_RE = re.compile(r"^([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ])\.?\s*(?:([А-ЯЁ])\.?)?\.?$")
# 3) Single capitalized surname like "Овчинников"
_SINGLE_SURNAME_RE = re.compile(r"^[А-ЯЁ][а-яё-]{2,}$")


def normalize_teacher(raw: str) -> tuple[str, str]:
    s = clean_ws(raw)
    if not s:
        return "", ""
    # Clean trailing double dots or stray commas/slashes
    s = re.sub(r"\.{2,}", ".", s)
    s = s.strip(" ,;/\\")
    if not s or len(s) < 3:
        return "", ""

    low = s.lower()
    if low in {"практика", "дистант", "д", "п", "разговоры о важном"}:
        return "", ""

    m1 = _INIT_FIRST_RE.match(s)
    if m1:
        inits = re.sub(r"\s+", "", m1.group(1))
        if not inits.endswith("."):
            inits += "."
        surname = m1.group(2)
        disp = f"{surname} {inits}"
        return disp, disp.lower()

    m2 = _SURNAME_FIRST_RE.match(s)
    if m2:
        surname, i1, i2 = m2.groups()
        inits = f"{i1}." + (f"{i2}." if i2 else "")
        disp = f"{surname} {inits}"
        return disp, disp.lower()

    if _SINGLE_SURNAME_RE.match(s):
        return s, s.lower()

    return s, s.lower()


def parse_index_links(html: str, base_url: str, limit: int = 8) -> list[IndexEntry]:
    soup = BeautifulSoup(html, "lxml")
    entries: list[IndexEntry] = []
    seen_dates: set[str] = set()

    for a in soup.select('a[href*="/rasp/"]'):
        href = (a.get("href") or "").strip()
        if not href:
            continue
        date_iso = parse_slug_date(href)
        if not date_iso or date_iso in seen_dates:
            continue
        seen_dates.add(date_iso)
        slug = href.rstrip("/").split("/")[-1]
        full_url = urljoin(base_url.rstrip("/") + "/", href.lstrip("/"))
        title = ""
        parent_card = a.find_parent(class_="time_table")
        if parent_card:
            h2 = parent_card.find("h2")
            if h2:
                title = clean_ws(h2.get_text(" ", strip=True))
        if not title:
            title = f"Расписание на {date_iso}"
        entries.append(IndexEntry(slug=slug, url=full_url, date_iso=date_iso, title=title))
        if len(entries) >= limit:
            break

    entries.sort(key=lambda e: e.date_iso, reverse=True)
    return entries
