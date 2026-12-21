# bot/services/notifier.py
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError

from bot.config import Settings
from bot.db import Database
from bot.services.bells import time_to_minutes
from bot.services.formatter import (
    format_before_lesson_alert,
    format_change_alert,
    format_evening_digest,
    format_morning_digest,
    format_next_lesson_alert,
)
from bot.services.sync import ScheduleChangeEvent, ScheduleSyncService
from webapp.security import remove_uploaded_image

logger = logging.getLogger(__name__)


def _group_lessons_into_blocks(lessons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order lessons by start_time/end_time; avoid duplicate alerts for identical time slots."""
    ordered = sorted(
        lessons,
        key=lambda l: (time_to_minutes(l["start_time"]), time_to_minutes(l["end_time"]), l["pair_num"]),
    )
    blocks: list[dict[str, Any]] = []
    seen_slots: set[tuple[str, str]] = set()
    for l in ordered:
        slot = (l["start_time"], l["end_time"])
        if slot in seen_slots:
            continue
        seen_slots.add(slot)
        blocks.append(l)
    return blocks


class NotifierService:
    def __init__(
        self,
        bot: Optional[Bot],
        db: Database,
        sync_service: ScheduleSyncService,
        settings: Settings,
    ) -> None:
        self.bot = bot
        self.db = db
        self.sync_service = sync_service
        self.settings = settings
        self.tz = ZoneInfo(settings.timezone)
        self._tasks: list[asyncio.Task] = []
        self._stopped = False

    def start(self) -> None:
        self._stopped = False
        self._tasks.append(asyncio.create_task(self._sync_loop(), name="kbt-sync-loop"))
        if self.bot is not None:
            self._tasks.append(asyncio.create_task(self._tick_loop(), name="kbt-notify-tick"))

    async def stop(self) -> None:
        self._stopped = True
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._tasks.clear()

    async def _safe_send(self, tg_id: int, text: str) -> bool:
        if self.bot is None:
            return False
        try:
            await self.bot.send_message(tg_id, text, parse_mode="HTML")
            return True
        except TelegramForbiddenError:
            logger.info("User %s blocked the bot", tg_id)
            return False
        except Exception as exc:
            logger.warning("Failed sending message to %s: %s", tg_id, exc)
            return False

    async def _get_user_lessons(self, user: dict[str, Any], date_iso: str) -> list[dict[str, Any]]:
        if user["role"] == "teacher":
            return await self.db.get_teacher_lessons(
                teacher_key=user["teacher_key"],
                date_iso=date_iso,
                campus=user["campus"],
            )
        return await self.db.get_student_lessons(
            campus=user["campus"],
            date_iso=date_iso,
            group_name=user["group_name"],
        )

    async def dispatch_change_events(self, events: list[ScheduleChangeEvent]) -> int:
        if not events or self.bot is None:
            return 0
        sent = 0
        for ev in events:
            users = await self.db.list_users_for_change_alert(ev.campus, ev.entity_type, ev.entity_key)
            for u in users:
                dedup_key = f"{ev.campus}:{ev.entity_type}:{ev.entity_key}:{datetime.now(self.tz).strftime('%H%M')}"
                # Also avoid spamming same day within same minute; use date+hour+entity
                if await self.db.was_notified(u["tg_id"], ev.date_iso, "change", dedup_key):
                    continue
                lessons = await self._get_user_lessons(u, ev.date_iso)
                if await self._safe_send(u["tg_id"], format_change_alert(u, ev.date_iso, lessons)):
                    await self.db.mark_notified(u["tg_id"], ev.date_iso, "change", dedup_key)
                    sent += 1
        return sent

    async def _sync_loop(self) -> None:
        interval = max(3, self.settings.sync_interval_minutes) * 60
        while not self._stopped:
            try:
                counts, changes = await self.sync_service.sync_all(limit_days=7, force=False)
                logger.info("Schedule sync complete: %s, changes=%d", counts, len(changes))
                if changes:
                    await self.dispatch_change_events(changes)
                # Periodic auto-cleanup of inactive esports profiles & teams
                ttl_raw = await self.db.get_setting("esports_inactive_days", "30")
                ttl_days = int(ttl_raw) if ttl_raw.isdigit() else 30
                if ttl_days > 0:
                    res = await self.db.cleanup_inactive_esports(ttl_days)
                    for av in res.get("avatars", []):
                        remove_uploaded_image(av, self.settings.resolved_uploads_dir)
                    if res["players_deleted"] or res["teams_deleted"]:
                        logger.info("Auto-cleaned inactive esports: %s", res)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Sync loop error: %s", exc)
            await asyncio.sleep(interval)

    async def _tick_loop(self) -> None:
        while not self._stopped:
            try:
                now_dt = datetime.now(self.tz)
                await self.process_tick(now_dt)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Notifier tick error: %s", exc)
            await asyncio.sleep(25)

    async def process_tick(self, now_dt: datetime) -> dict[str, int]:
        """Process one notification tick for given local datetime. Returns counters (useful for tests)."""
        counters = {"morning": 0, "evening": 0, "before_each": 0, "next_lesson": 0, "day_done": 0, "first_lesson": 0}
        today_iso = now_dt.date().isoformat()
        tomorrow_iso = (now_dt.date() + timedelta(days=1)).isoformat()
        now_min = now_dt.hour * 60 + now_dt.minute
        users = await self.db.list_users_for_notifications()

        for u in users:
            tg_id = u["tg_id"]
            lessons = await self._get_user_lessons(u, today_iso)
            blocks = _group_lessons_into_blocks(lessons)

            # 1. Morning digest
            if u["morning_enabled"]:
                m_time = u.get("morning_time") or "07:30"
                try:
                    m_min = time_to_minutes(m_time)
                except Exception:
                    m_min = 7 * 60 + 30
                diff_m = now_min - m_min
                if 0 <= diff_m <= 15:
                    if not await self.db.was_notified(tg_id, today_iso, "morning", m_time):
                        if blocks or u.get("notify_empty_morning"):
                            text = format_morning_digest(u, today_iso, lessons)
                            if await self._safe_send(tg_id, text):
                                await self.db.mark_notified(tg_id, today_iso, "morning", m_time)
                                counters["morning"] += 1

            # 1b. Evening digest for tomorrow
            if u.get("evening_enabled"):
                e_time = u.get("evening_time") or "20:00"
                try:
                    e_min = time_to_minutes(e_time)
                except Exception:
                    e_min = 20 * 60
                diff_e = now_min - e_min
                if 0 <= diff_e <= 15:
                    if not await self.db.was_notified(tg_id, tomorrow_iso, "evening", e_time):
                        tmr_lessons = await self._get_user_lessons(u, tomorrow_iso)
                        if tmr_lessons or u.get("notify_empty_morning"):
                            text = format_evening_digest(u, tomorrow_iso, tmr_lessons)
                            if await self._safe_send(tg_id, text):
                                await self.db.mark_notified(tg_id, tomorrow_iso, "evening", e_time)
                                counters["evening"] += 1

            if not blocks:
                continue

            # 2. Pre-first-lesson reminder
            lead_min = int(u.get("first_lesson_alert_min") or 0)
            if lead_min > 0:
                first_start = time_to_minutes(blocks[0]["start_time"])
                until_first = first_start - now_min
                if 0 <= until_first <= lead_min:
                    if not await self.db.was_notified(tg_id, today_iso, "first_lesson", str(lead_min)):
                        first_l = blocks[0]
                        room_s = f"\n🚪 Кабинет: <b>{html.escape(first_l['room'])}</b>" if first_l.get("room") else ""
                        txt = (
                            f"⏳ <b>Скоро 1-я пара!</b> (через {until_first} мин)\n"
                            f"⏱ <code>{first_l['start_time']}–{first_l['end_time']}</code>\n"
                            f"📘 <b>{html.escape(first_l['subject'])}</b>{room_s}"
                        )
                        if await self._safe_send(tg_id, txt):
                            await self.db.mark_notified(tg_id, today_iso, "first_lesson", str(lead_min))
                            counters["first_lesson"] += 1

            # 2b. Reminder N min before EACH lesson
            before_each = int(u.get("before_each_min") or 0)
            if before_each > 0:
                for idx, blk in enumerate(blocks):
                    b_start = time_to_minutes(blk["start_time"])
                    until_b = b_start - now_min
                    if 0 < until_b <= before_each:
                        dedup = f"{idx}_{before_each}"
                        if not await self.db.was_notified(tg_id, today_iso, "before_each", dedup):
                            txt = format_before_lesson_alert(u, blk, until_b)
                            if await self._safe_send(tg_id, txt):
                                await self.db.mark_notified(tg_id, today_iso, "before_each", dedup)
                                counters["before_each"] += 1

            # 3. Next lesson when current ends
            if u["next_lesson_enabled"]:
                for idx, blk in enumerate(blocks):
                    end_min = time_to_minutes(blk["end_time"])
                    since_end = now_min - end_min
                    if 0 <= since_end <= 4:
                        if idx + 1 < len(blocks):
                            nxt = blocks[idx + 1]
                            dedup = f"{idx}_to_{idx + 1}"
                            if not await self.db.was_notified(tg_id, today_iso, "next_lesson", dedup):
                                brk = max(0, time_to_minutes(nxt["start_time"]) - end_min)
                                text = format_next_lesson_alert(u, blk, nxt, brk)
                                if await self._safe_send(tg_id, text):
                                    await self.db.mark_notified(tg_id, today_iso, "next_lesson", dedup)
                                    counters["next_lesson"] += 1
                        else:
                            dedup = f"done_{idx}"
                            if not await self.db.was_notified(tg_id, today_iso, "day_done", dedup):
                                text = (
                                    "🎉 <b>Пары на сегодня закончились!</b>\n"
                                    f"Последняя пара завершилась в <code>{blk['end_time']}</code>. Хорошего отдыха!"
                                )
                                if await self._safe_send(tg_id, text):
                                    await self.db.mark_notified(tg_id, today_iso, "day_done", dedup)
                                    counters["day_done"] += 1

        return counters
