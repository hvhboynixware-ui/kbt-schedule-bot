# tests/test_parsers.py
from __future__ import annotations

import pytest

from bot.services.parser_base import normalize_teacher, parse_index_links, parse_slug_date
from bot.services.parser_economy import parse_economy_schedule
from bot.services.parser_it import parse_it_schedule


def test_slug_date_and_teacher_norm():
    assert parse_slug_date("/rasp/21dekabrya2026") == "2026-12-21"
    assert parse_slug_date("https://kbteconomy.ru/rasp/09dekabrya2026") == "2026-12-09"
    assert parse_slug_date("/rasp/25sentyabrya2026") == "2026-09-25"

    assert normalize_teacher("А.Р. Елисеева") == ("Елисеева А.Р.", "елисеева а.р.")
    assert normalize_teacher("Елисеева А.Р.") == ("Елисеева А.Р.", "елисеева а.р.")
    assert normalize_teacher("Казаков Д..") == ("Казаков Д.", "казаков д.")
    assert normalize_teacher("Овчинников") == ("Овчинников", "овчинников")


def test_parse_economy_fixture():
    html = """
    <article>
      <table><tr><td>Утверждаю Директор колледжа</td></tr></table>
      <table>
        <tr><td>пара</td><td></td><td>Б-11/26</td><td></td><td>Б-12/26</td><td></td></tr>
        <tr><td>1</td><td>9.00-9.45</td><td>Разговоры о важном</td><td></td><td>Разговоры о важном</td><td>Д</td></tr>
        <tr><td></td><td></td><td>Ширнина М.В.</td><td>каб.109</td><td>А.Р. Елисеева</td><td></td></tr>
        <tr><td></td><td>9.45-10.30</td><td>ОУП.07 Химия</td><td></td><td>ПП.01 Практика</td><td></td></tr>
        <tr><td></td><td></td><td>Смыкова А.В.</td><td>поток405</td><td>Куликова М.С.</td><td>П</td></tr>
      </table>
    </article>
    """
    lessons = parse_economy_schedule(html, "2026-12-21")
    assert len(lessons) == 4
    assert lessons[0].group_name == "Б-11/26"
    assert lessons[0].start_time == "09:00" and lessons[0].end_time == "09:45"
    assert lessons[0].room == "каб.109"

    assert lessons[1].group_name == "Б-12/26"
    assert lessons[1].format_tag == "distant"
    assert lessons[1].teacher_raw == "Елисеева А.Р."

    assert lessons[2].start_time == "09:45" and lessons[2].end_time == "10:30"
    assert lessons[2].format_tag == "stream"
    assert lessons[3].format_tag == "practice"


def test_parse_it_fixture():
    html = """
    <article>
      <table>
        <tr><td>пара</td><td>СА11-26</td><td>ИБ11-26</td><td>БА31-24</td></tr>
        <tr><td></td><td>Разговоры о важном Ауд.</td><td>Разговоры о важном Ауд.</td><td>Разговоры о важном Ауд.</td></tr>
        <tr><td>1</td><td>Ц.куратор Архипова М.305</td><td>Литература / Павлова Е. А. ауд.505</td><td>ТЭБВС ВТ / Овчинников 508</td></tr>
        <tr><td>2</td><td>Ц.куратор 1 час Архипова М.305</td><td>Практика</td><td>К и ТЭФО / Овчинников 508</td></tr>
      </table>
    </article>
    """
    lessons = parse_it_schedule(html, "2026-12-21")
    sa = [l for l in lessons if l.group_name == "СА11-26"]
    assert len(sa) == 3
    assert sa[0].start_time == "09:00" and sa[0].end_time == "09:45"
    assert sa[1].start_time == "09:45" and sa[1].end_time == "10:30"
    assert sa[1].teacher_raw == "Архипова М."
    assert sa[1].room == "ауд. 305"
    # 1 hour pair 2 starts at 10:50 -> ends 11:35
    assert sa[2].start_time == "10:50" and sa[2].end_time == "11:35"
    assert sa[2].format_tag == "one_hour"

    ba = [l for l in lessons if l.group_name == "БА31-24"]
    assert ba[1].teacher_raw == "Овчинников"
    assert ba[1].room == "ауд. 508"


def test_parse_index_links():
    html = '<div class="time_table"><h2>Расписание 21 декабря</h2><p><a href="/rasp/21dekabrya2026">Перейти</a></p></div>'
    entries = parse_index_links(html, "https://raspmoskbt.ru")
    assert len(entries) == 1
    assert entries[0].date_iso == "2026-12-21"
    assert entries[0].url == "https://raspmoskbt.ru/rasp/21dekabrya2026"
