# tests/test_bells_notifier.py
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from bot.config import Settings
from bot.db import Database
from bot.services.bells import resolve_lesson_time
from bot.services.formatter import build_live_status_banner
from bot.services.notifier import NotifierService
from bot.services.sync import ScheduleSyncService


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs) -> None:
        self.sent.append((chat_id, text))


def test_bells_weekday_and_saturday():
    # Monday 2026-12-21
    assert resolve_lesson_time("2026-12-21", 1, sub_slot=1) == ("09:00", "09:45")
    assert resolve_lesson_time("2026-12-21", 1, sub_slot=2) == ("09:45", "10:30")
    assert resolve_lesson_time("2026-12-21", 2, one_hour=True) == ("10:50", "11:35")
    # Saturday 2026-12-19
    assert resolve_lesson_time("2026-12-19", 2) == ("10:40", "12:10")
    assert resolve_lesson_time("2026-12-19", 3) == ("12:20", "13:50")


@pytest.mark.asyncio
async def test_notifier_morning_and_next_lesson():
    settings = Settings(db_path=":memory:")
    db = Database(":memory:", settings=settings)
    await db.init()
    try:
        await db.upsert_user(
            tg_id=555,
            username="tester",
            full_name="Tester",
            role="student",
            campus="it",
            group_name="ИС21-25",
            morning_enabled=1,
            morning_time="07:30",
            next_lesson_enabled=1,
        )
        await db.save_schedule_day(
            campus="it",
            date_iso="2026-12-21",
            slug="21dekabrya2026",
            title="Расписание",
            source_url="https://raspmoskbt.ru/rasp/21dekabrya2026",
            content_hash="abc",
            lessons=[
                {
                    "group_name": "ИС21-25",
                    "pair_num": 1,
                    "sub_slot": 1,
                    "start_time": "09:00",
                    "end_time": "09:45",
                    "subject": "Разговоры о важном",
                    "teacher_raw": "Иванов И.И.",
                    "teacher_key": "иванов и.и.",
                    "room": "ауд. 301",
                    "format_tag": "normal",
                },
                {
                    "group_name": "ИС21-25",
                    "pair_num": 1,
                    "sub_slot": 2,
                    "start_time": "09:45",
                    "end_time": "10:30",
                    "subject": "Математика",
                    "teacher_raw": "Петрова А.А.",
                    "teacher_key": "петрова а.а.",
                    "room": "ауд. 212",
                    "format_tag": "normal",
                },
            ],
        )

        bot = FakeBot()
        sync_svc = ScheduleSyncService(db)
        notifier = NotifierService(bot=bot, db=db, sync_service=sync_svc, settings=settings)
        tz = ZoneInfo("Europe/Moscow")

        # 07:32 -> morning digest fires once
        c1 = await notifier.process_tick(datetime(2026, 12, 21, 7, 32, tzinfo=tz))
        assert c1["morning"] == 1
        c1_dup = await notifier.process_tick(datetime(2026, 12, 21, 7, 35, tzinfo=tz))
        assert c1_dup["morning"] == 0

        # 09:45 -> 1st half ended, next lesson alert fires once
        c2 = await notifier.process_tick(datetime(2026, 12, 21, 9, 45, tzinfo=tz))
        assert c2["next_lesson"] == 1
        assert "Математика" in bot.sent[-1][1]

        # 10:31 -> last lesson ended -> day_done fires
        c3 = await notifier.process_tick(datetime(2026, 12, 21, 10, 31, tzinfo=tz))
        assert c3["day_done"] == 1

        # Test evening digest for tomorrow + before_each_min reminder
        await db.upsert_user(
            tg_id=555,
            evening_enabled=1,
            evening_time="20:00",
            before_each_min=10,
        )
        await db.save_schedule_day(
            campus="it",
            date_iso="2026-12-22",
            slug="22dekabrya2026",
            title="Расписание 22 декабря",
            source_url="https://raspmoskbt.ru/rasp/22dekabrya2026",
            content_hash="def",
            lessons=[
                {
                    "group_name": "ИС21-25",
                    "pair_num": 1,
                    "sub_slot": 0,
                    "start_time": "09:00",
                    "end_time": "10:30",
                    "subject": "Физика",
                    "teacher_raw": "Мозговой О.М.",
                    "teacher_key": "мозговой о.м.",
                    "room": "ауд. 501",
                    "format_tag": "normal",
                }
            ],
        )
        c_before = await notifier.process_tick(datetime(2026, 12, 21, 8, 52, tzinfo=tz))
        assert c_before["before_each"] == 1
        assert "Через 8 мин" in bot.sent[-1][1]

        c_ev = await notifier.process_tick(datetime(2026, 12, 21, 20, 3, tzinfo=tz))
        assert c_ev["evening"] == 1
        assert "Расписание на завтра" in bot.sent[-1][1]
        c_ev_dup = await notifier.process_tick(datetime(2026, 12, 21, 20, 6, tzinfo=tz))
        assert c_ev_dup["evening"] == 0
    finally:
        await db.close()


def test_live_status_banner():
    tz = ZoneInfo("Europe/Moscow")
    lessons = [
        {"pair_num": 1, "start_time": "09:00", "end_time": "10:30", "subject": "Математика", "teacher_raw": "Иванов И.И.", "room": "ауд. 212", "group_name": "ИС21-25"},
        {"pair_num": 2, "start_time": "10:50", "end_time": "12:20", "subject": "Физика", "teacher_raw": "Мозговой О.М.", "room": "ауд. 501", "group_name": "ИС21-25"},
    ]
    b_before = build_live_status_banner("2026-12-21", lessons, datetime(2026, 12, 21, 8, 45, tzinfo=tz))
    assert "осталось 15 мин" in b_before

    b_during = build_live_status_banner("2026-12-21", lessons, datetime(2026, 12, 21, 9, 50, tzinfo=tz))
    assert "Сейчас идёт 1 пара" in b_during and "40 мин" in b_during and "Физика" in b_during

    b_break = build_live_status_banner("2026-12-21", lessons, datetime(2026, 12, 21, 10, 37, tzinfo=tz))
    assert "Сейчас перемена" in b_break and "13 мин" in b_break and "2 пара" in b_break

    b_done = build_live_status_banner("2026-12-21", lessons, datetime(2026, 12, 21, 12, 30, tzinfo=tz))
    assert "закончились" in b_done
