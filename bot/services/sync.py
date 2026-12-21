# bot/services/sync.py
from __future__ import annotations

import hashlib
import logging
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import aiohttp

from bot.db import Database, hash_lessons
from bot.services.parser_base import IndexEntry, parse_index_links
from bot.services.parser_economy import parse_economy_schedule
from bot.services.parser_it import parse_it_schedule

logger = logging.getLogger(__name__)

CAMPUS_URLS = {
    "it": "https://raspmoskbt.ru",
    "economy": "https://kbteconomy.ru",
}

CAMPUS_LABELS = {
    "it": "Корпус 1905 года",
    "economy": "Корпус Авиамоторная",
}


@dataclass
class ScheduleChangeEvent:
    campus: str
    date_iso: str
    entity_type: str  # group | teacher
    entity_key: str


ALLOWED_SYNC_HOSTS = {"raspmoskbt.ru", "www.raspmoskbt.ru", "kbteconomy.ru", "www.kbteconomy.ru"}
MAX_SYNC_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB cap against upstream memory DoS


class ScheduleSyncService:
    def __init__(self, db: Database, timezone_name: str = "Europe/Moscow") -> None:
        self.db = db
        self.tz = ZoneInfo(timezone_name)

    async def _fetch_text(self, session: aiohttp.ClientSession, url: str) -> str:
        parsed_url = urlparse(url)
        if parsed_url.scheme != "https" or (parsed_url.hostname or "").lower() not in ALLOWED_SYNC_HOSTS:
            raise ValueError(f"Disallowed sync URL: {url}")
        headers = {"User-Agent": "KBT-Schedule-Bot/1.0 (+https://t.me/)"}
        try:
            async with session.get(url, headers=headers, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                resp.raise_for_status()
                raw = await resp.content.read(MAX_SYNC_RESPONSE_BYTES + 1)
                if len(raw) > MAX_SYNC_RESPONSE_BYTES:
                    raise ValueError("Schedule page exceeds 5 MB limit")
                return raw.decode("utf-8", errors="replace")
        except aiohttp.ClientConnectorCertificateError:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            async with session.get(url, headers=headers, ssl=ctx, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                resp.raise_for_status()
                raw = await resp.content.read(MAX_SYNC_RESPONSE_BYTES + 1)
                if len(raw) > MAX_SYNC_RESPONSE_BYTES:
                    raise ValueError("Schedule page exceeds 5 MB limit")
                return raw.decode("utf-8", errors="replace")

    async def sync_campus(
        self,
        session: aiohttp.ClientSession,
        campus: str,
        limit_days: int = 7,
        force: bool = False,
    ) -> tuple[int, list[ScheduleChangeEvent]]:
        base_url = CAMPUS_URLS[campus]
        index_html = await self._fetch_text(session, base_url + "/")
        entries: list[IndexEntry] = parse_index_links(index_html, base_url, limit=limit_days)

        now_local = datetime.now(self.tz).date()
        watch_dates = {now_local.isoformat(), (now_local + timedelta(days=1)).isoformat()}

        updated_days = 0
        changes: list[ScheduleChangeEvent] = []

        for entry in entries:
            try:
                page_html = await self._fetch_text(session, entry.url)
            except Exception as exc:
                logger.warning("Failed fetching %s (%s): %s", entry.url, campus, exc)
                continue

            content_hash = hashlib.sha256(page_html.encode("utf-8", errors="ignore")).hexdigest()[:24]
            prev_hash = await self.db.get_schedule_day_hash(campus, entry.date_iso)
            if prev_hash == content_hash and not force:
                continue

            if campus == "economy":
                parsed = parse_economy_schedule(page_html, entry.date_iso)
            else:
                parsed = parse_it_schedule(page_html, entry.date_iso)

            lesson_dicts = [l.to_dict() for l in parsed]
            await self.db.save_schedule_day(
                campus=campus,
                date_iso=entry.date_iso,
                slug=entry.slug,
                title=entry.title,
                source_url=entry.url,
                content_hash=content_hash,
                lessons=lesson_dicts,
            )
            updated_days += 1

            # Diff per-group and per-teacher hashes for today/tomorrow
            new_hashes: dict[tuple[str, str], str] = {}
            by_group: dict[str, list[dict]] = {}
            by_teacher: dict[str, list[dict]] = {}
            for ld in lesson_dicts:
                by_group.setdefault(ld["group_name"], []).append(ld)
                if ld["teacher_key"]:
                    by_teacher.setdefault(ld["teacher_key"], []).append(ld)

            for g, items in by_group.items():
                new_hashes[("group", g)] = hash_lessons(items)
            for t, items in by_teacher.items():
                new_hashes[("teacher", t)] = hash_lessons(items)

            old_snaps = await self.db.get_snapshots(campus, entry.date_iso)
            if old_snaps and entry.date_iso in watch_dates:
                for key_pair, new_h in new_hashes.items():
                    old_h = old_snaps.get(key_pair)
                    if old_h is not None and old_h != new_h:
                        changes.append(
                            ScheduleChangeEvent(
                                campus=campus,
                                date_iso=entry.date_iso,
                                entity_type=key_pair[0],
                                entity_key=key_pair[1],
                            )
                        )
            await self.db.upsert_snapshots(campus, entry.date_iso, new_hashes)

        return updated_days, changes

    async def sync_all(self, limit_days: int = 7, force: bool = False) -> tuple[dict[str, int], list[ScheduleChangeEvent]]:
        counts = {"it": 0, "economy": 0}
        all_changes: list[ScheduleChangeEvent] = []
        connector = aiohttp.TCPConnector(happy_eyeballs_delay=0.25)
        async with aiohttp.ClientSession(connector=connector) as session:
            for campus in ("it", "economy"):
                try:
                    cnt, ch = await self.sync_campus(session, campus, limit_days=limit_days, force=force)
                    counts[campus] = cnt
                    all_changes.extend(ch)
                except Exception as exc:
                    logger.exception("Sync failed for campus %s: %s", campus, exc)
        return counts, all_changes
