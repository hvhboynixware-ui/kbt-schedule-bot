# bot/db.py
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import aiosqlite

from bot.config import Settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _inactive_days(iso_ts: str) -> int:
    if not iso_ts:
        return 0
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt
        return max(0, delta.days)
    except Exception:
        return 0


DEFAULT_ABOUT_TEXT = (
    "Привет! Этот бот сделан для студентов и преподавателей ГБПОУ КБТ.\n\n"
    "А ещё у нас есть Telegram-канал про сборку ПК, подбор комплектующих, "
    "разборы сборок под разный бюджет и советы по железу — заглядывай!"
)

DEFAULT_ESPORTS_TEXT = (
    "Киберспорт ГБПОУ КБТ — ищи тиммейтов, собирай состав на турниры "
    "и оставляй анкету игрока прямо в Mini App или в боте.\n\n"
    "Вступай в нашу официальную группу по киберспорту, чтобы не пропустить анонсы турниров!"
)


class Database:
    def __init__(self, db_path: Path | str, settings: Optional[Settings] = None) -> None:
        self.db_path = Path(db_path)
        self.settings = settings
        self.conn: Optional[aiosqlite.Connection] = None

    async def init(self) -> None:
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(str(self.db_path), timeout=15.0)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA foreign_keys=ON")
        await self._create_tables()
        await self._migrate_schema()
        await self._seed_defaults()
        await self.conn.commit()

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self.conn is None:
            raise RuntimeError("Database is not initialized")
        return self.conn

    async def _create_tables(self) -> None:
        await self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                tg_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                full_name TEXT DEFAULT '',
                role TEXT NOT NULL DEFAULT 'student',
                campus TEXT NOT NULL DEFAULT 'it',
                group_name TEXT DEFAULT '',
                teacher_key TEXT DEFAULT '',
                teacher_display TEXT DEFAULT '',
                morning_enabled INTEGER NOT NULL DEFAULT 1,
                morning_time TEXT NOT NULL DEFAULT '07:30',
                evening_enabled INTEGER NOT NULL DEFAULT 0,
                evening_time TEXT NOT NULL DEFAULT '20:00',
                next_lesson_enabled INTEGER NOT NULL DEFAULT 1,
                before_each_min INTEGER NOT NULL DEFAULT 0,
                first_lesson_alert_min INTEGER NOT NULL DEFAULT 0,
                changes_enabled INTEGER NOT NULL DEFAULT 1,
                notify_empty_morning INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS schedule_days (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campus TEXT NOT NULL,
                date_iso TEXT NOT NULL,
                slug TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                UNIQUE(campus, date_iso)
            );

            CREATE TABLE IF NOT EXISTS lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campus TEXT NOT NULL,
                date_iso TEXT NOT NULL,
                group_name TEXT NOT NULL,
                pair_num INTEGER NOT NULL,
                sub_slot INTEGER NOT NULL DEFAULT 0,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                subject TEXT NOT NULL,
                teacher_raw TEXT NOT NULL DEFAULT '',
                teacher_key TEXT NOT NULL DEFAULT '',
                room TEXT NOT NULL DEFAULT '',
                format_tag TEXT NOT NULL DEFAULT 'normal',
                raw_text TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_lessons_group
                ON lessons(campus, date_iso, group_name);
            CREATE INDEX IF NOT EXISTS idx_lessons_teacher
                ON lessons(date_iso, teacher_key);

            CREATE TABLE IF NOT EXISTS schedule_snapshots (
                campus TEXT NOT NULL,
                date_iso TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_key TEXT NOT NULL,
                schedule_hash TEXT NOT NULL,
                PRIMARY KEY(campus, date_iso, entity_type, entity_key)
            );

            CREATE TABLE IF NOT EXISTS notification_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                date_iso TEXT NOT NULL,
                kind TEXT NOT NULL,
                dedup_key TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                UNIQUE(tg_id, date_iso, kind, dedup_key)
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS esports_games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                max_team_size INTEGER NOT NULL DEFAULT 5,
                is_active INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS esports_players (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                game_id INTEGER NOT NULL REFERENCES esports_games(id) ON DELETE CASCADE,
                nickname TEXT NOT NULL,
                rank_text TEXT NOT NULL DEFAULT '',
                role_text TEXT NOT NULL DEFAULT '',
                bio TEXT NOT NULL DEFAULT '',
                contact TEXT NOT NULL DEFAULT '',
                looking_for_team INTEGER NOT NULL DEFAULT 1,
                availability_status TEXT NOT NULL DEFAULT 'looking',
                status TEXT NOT NULL DEFAULT 'approved',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(tg_id, game_id)
            );

            CREATE TABLE IF NOT EXISTS esports_teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                captain_tg_id INTEGER NOT NULL,
                game_id INTEGER NOT NULL REFERENCES esports_games(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                tag TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                needed_roles TEXT NOT NULL DEFAULT '',
                max_members INTEGER NOT NULL DEFAULT 5,
                is_recruiting INTEGER NOT NULL DEFAULT 1,
                contact TEXT NOT NULL DEFAULT '',
                avatar_url TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'approved',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS esports_team_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id INTEGER NOT NULL REFERENCES esports_teams(id) ON DELETE CASCADE,
                tg_id INTEGER NOT NULL,
                nickname TEXT NOT NULL DEFAULT '',
                role_text TEXT NOT NULL DEFAULT '',
                is_captain INTEGER NOT NULL DEFAULT 0,
                joined_at TEXT NOT NULL,
                UNIQUE(team_id, tg_id)
            );

            CREATE TABLE IF NOT EXISTS esports_applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id INTEGER NOT NULL REFERENCES esports_teams(id) ON DELETE CASCADE,
                applicant_tg_id INTEGER NOT NULL,
                player_id INTEGER REFERENCES esports_players(id) ON DELETE SET NULL,
                message TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )

    async def _migrate_schema(self) -> None:
        cur = await self.db.execute("PRAGMA table_info(users)")
        cols = {r["name"] for r in await cur.fetchall()}
        migrations = [
            ("evening_enabled", "ALTER TABLE users ADD COLUMN evening_enabled INTEGER NOT NULL DEFAULT 0"),
            ("evening_time", "ALTER TABLE users ADD COLUMN evening_time TEXT NOT NULL DEFAULT '20:00'"),
            ("before_each_min", "ALTER TABLE users ADD COLUMN before_each_min INTEGER NOT NULL DEFAULT 0"),
        ]
        for col, ddl in migrations:
            if col not in cols:
                await self.db.execute(ddl)

        cur_p = await self.db.execute("PRAGMA table_info(esports_players)")
        p_cols = {r["name"] for r in await cur_p.fetchall()}
        if "availability_status" not in p_cols:
            await self.db.execute(
                "ALTER TABLE esports_players ADD COLUMN availability_status TEXT NOT NULL DEFAULT 'looking'"
            )
            await self.db.execute(
                "UPDATE esports_players SET availability_status = CASE WHEN looking_for_team = 1 THEN 'looking' ELSE 'not_looking' END"
            )

        cur_t = await self.db.execute("PRAGMA table_info(esports_teams)")
        t_cols = {r["name"] for r in await cur_t.fetchall()}
        if "avatar_url" not in t_cols:
            await self.db.execute(
                "ALTER TABLE esports_teams ADD COLUMN avatar_url TEXT NOT NULL DEFAULT ''"
            )
        if "is_recruiting" not in t_cols:
            await self.db.execute(
                "ALTER TABLE esports_teams ADD COLUMN is_recruiting INTEGER NOT NULL DEFAULT 1"
            )

    async def _seed_defaults(self) -> None:
        now = _utc_now()
        pc_title = self.settings.pc_channel_title if self.settings else "🔥 Сборка ПК — наш Telegram-канал"
        pc_url = self.settings.pc_channel_url if self.settings else "https://t.me/your_pc_build_channel"
        esp_title = self.settings.esports_group_title if self.settings else "🎮 КБТ ДВИЖУХА (Киберспорт)"
        esp_url = self.settings.esports_group_url if self.settings else "https://t.me/your_kbt_esports_group"

        defaults = {
            "about_title": "🖥 О проекте и сборке ПК",
            "about_text": DEFAULT_ABOUT_TEXT,
            "about_pc_channel_title": pc_title,
            "about_pc_channel_url": pc_url,
            "esports_title": "🎮 КБТ ДВИЖУХА · Киберспорт",
            "esports_text": DEFAULT_ESPORTS_TEXT,
            "esports_group_title": esp_title,
            "esports_group_url": esp_url,
            "esports_premoderation": "0",
            "esports_inactive_days": "30",
        }
        for k, v in defaults.items():
            await self.db.execute(
                "INSERT OR IGNORE INTO app_settings(key, value, updated_at) VALUES(?, ?, ?)",
                (k, v, now),
            )

        # Upgrade placeholder links when real URLs are provided via .env
        if esp_url != "https://t.me/your_kbt_esports_group":
            await self.db.execute(
                """
                UPDATE app_settings
                SET value = ?, updated_at = ?
                WHERE key = 'esports_group_url' AND value = 'https://t.me/your_kbt_esports_group'
                """,
                (esp_url, now),
            )
        if pc_url != "https://t.me/your_pc_build_channel":
            await self.db.execute(
                """
                UPDATE app_settings
                SET value = ?, updated_at = ?
                WHERE key = 'about_pc_channel_url' AND value = 'https://t.me/your_pc_build_channel'
                """,
                (pc_url, now),
            )

        seed_games = [
            ("cs2", "CS2", 5, 10),
            ("dota2", "Dota 2", 5, 20),
            ("valorant", "Valorant", 5, 30),
            ("fortnite", "Fortnite", 4, 40),
            ("standoff2", "Standoff 2", 5, 50),
            ("mlbb", "Mobile Legends (MLBB)", 5, 60),
        ]
        for slug, name, max_sz, order in seed_games:
            await self.db.execute(
                """
                INSERT OR IGNORE INTO esports_games(slug, name, max_team_size, is_active, sort_order)
                VALUES(?, ?, ?, 1, ?)
                """,
                (slug, name, max_sz, order),
            )

    # ---------- App Settings ----------
    async def get_setting(self, key: str, default: str = "") -> str:
        cur = await self.db.execute("SELECT value FROM app_settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row["value"] if row else default

    async def get_all_settings(self) -> dict[str, str]:
        cur = await self.db.execute("SELECT key, value FROM app_settings")
        rows = await cur.fetchall()
        return {r["key"]: r["value"] for r in rows}

    async def set_setting(self, key: str, value: str) -> None:
        await self.db.execute(
            """
            INSERT INTO app_settings(key, value, updated_at) VALUES(?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
            """,
            (key, value, _utc_now()),
        )
        await self.db.commit()

    # ---------- Users ----------
    async def get_user(self, tg_id: int) -> Optional[dict[str, Any]]:
        cur = await self.db.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def upsert_user(
        self,
        tg_id: int,
        username: str = "",
        full_name: str = "",
        **fields: Any,
    ) -> dict[str, Any]:
        existing = await self.get_user(tg_id)
        now = _utc_now()
        if existing is None:
            data = {
                "tg_id": tg_id,
                "username": username or "",
                "full_name": full_name or "",
                "role": fields.get("role", "student"),
                "campus": fields.get("campus", "it"),
                "group_name": fields.get("group_name", ""),
                "teacher_key": fields.get("teacher_key", ""),
                "teacher_display": fields.get("teacher_display", ""),
                "morning_enabled": int(fields.get("morning_enabled", 1)),
                "morning_time": fields.get("morning_time", "07:30"),
                "evening_enabled": int(fields.get("evening_enabled", 0)),
                "evening_time": fields.get("evening_time", "20:00"),
                "next_lesson_enabled": int(fields.get("next_lesson_enabled", 1)),
                "before_each_min": int(fields.get("before_each_min", 0)),
                "first_lesson_alert_min": int(fields.get("first_lesson_alert_min", 0)),
                "changes_enabled": int(fields.get("changes_enabled", 1)),
                "notify_empty_morning": int(fields.get("notify_empty_morning", 0)),
                "created_at": now,
                "updated_at": now,
            }
            cols = ", ".join(data.keys())
            placeholders = ", ".join("?" for _ in data)
            await self.db.execute(f"INSERT INTO users({cols}) VALUES({placeholders})", tuple(data.values()))
            await self.db.commit()
            return data

        updates: dict[str, Any] = {"updated_at": now}
        if username:
            updates["username"] = username
        if full_name:
            updates["full_name"] = full_name
        allowed = {
            "role",
            "campus",
            "group_name",
            "teacher_key",
            "teacher_display",
            "morning_enabled",
            "morning_time",
            "evening_enabled",
            "evening_time",
            "next_lesson_enabled",
            "before_each_min",
            "first_lesson_alert_min",
            "changes_enabled",
            "notify_empty_morning",
        }
        int_fields = {
            "morning_enabled",
            "evening_enabled",
            "next_lesson_enabled",
            "before_each_min",
            "first_lesson_alert_min",
            "changes_enabled",
            "notify_empty_morning",
        }
        for k, v in fields.items():
            if k in allowed and v is not None:
                if k in int_fields:
                    updates[k] = int(v)
                else:
                    updates[k] = v

        set_sql = ", ".join(f"{k} = ?" for k in updates)
        await self.db.execute(
            f"UPDATE users SET {set_sql} WHERE tg_id = ?",
            (*updates.values(), tg_id),
        )
        await self.db.commit()
        return (await self.get_user(tg_id)) or existing

    async def list_users_for_notifications(self) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            """
            SELECT * FROM users
            WHERE (role = 'student' AND group_name != '')
               OR (role = 'teacher' AND teacher_key != '')
            """
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_users_for_change_alert(
        self, campus: str, entity_type: str, entity_key: str
    ) -> list[dict[str, Any]]:
        if entity_type == "group":
            cur = await self.db.execute(
                """
                SELECT * FROM users
                WHERE changes_enabled = 1 AND role = 'student'
                  AND campus = ? AND group_name = ?
                """,
                (campus, entity_key),
            )
        else:
            cur = await self.db.execute(
                """
                SELECT * FROM users
                WHERE changes_enabled = 1 AND role = 'teacher'
                  AND teacher_key = ? AND (campus = ? OR campus = 'both')
                """,
                (entity_key, campus),
            )
        return [dict(r) for r in await cur.fetchall()]

    async def list_broadcast_targets(self, audience: str) -> list[int]:
        if audience == "it":
            q = "SELECT tg_id FROM users WHERE campus = 'it'"
        elif audience == "economy":
            q = "SELECT tg_id FROM users WHERE campus = 'economy'"
        elif audience == "student":
            q = "SELECT tg_id FROM users WHERE role = 'student'"
        elif audience == "teacher":
            q = "SELECT tg_id FROM users WHERE role = 'teacher'"
        else:
            q = "SELECT tg_id FROM users"
        cur = await self.db.execute(q)
        return [int(r["tg_id"]) for r in await cur.fetchall()]

    # ---------- Schedule & Lessons ----------
    async def get_schedule_day_hash(self, campus: str, date_iso: str) -> Optional[str]:
        cur = await self.db.execute(
            "SELECT content_hash FROM schedule_days WHERE campus = ? AND date_iso = ?",
            (campus, date_iso),
        )
        row = await cur.fetchone()
        return row["content_hash"] if row else None

    async def save_schedule_day(
        self,
        campus: str,
        date_iso: str,
        slug: str,
        title: str,
        source_url: str,
        content_hash: str,
        lessons: list[dict[str, Any]],
    ) -> None:
        now = _utc_now()
        await self.db.execute(
            """
            INSERT INTO schedule_days(campus, date_iso, slug, title, source_url, content_hash, fetched_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(campus, date_iso) DO UPDATE SET
                slug=excluded.slug,
                title=excluded.title,
                source_url=excluded.source_url,
                content_hash=excluded.content_hash,
                fetched_at=excluded.fetched_at
            """,
            (campus, date_iso, slug, title, source_url, content_hash, now),
        )
        await self.db.execute(
            "DELETE FROM lessons WHERE campus = ? AND date_iso = ?",
            (campus, date_iso),
        )
        if lessons:
            await self.db.executemany(
                """
                INSERT INTO lessons(
                    campus, date_iso, group_name, pair_num, sub_slot,
                    start_time, end_time, subject, teacher_raw, teacher_key,
                    room, format_tag, raw_text
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        campus,
                        date_iso,
                        l["group_name"],
                        l["pair_num"],
                        l.get("sub_slot", 0),
                        l["start_time"],
                        l["end_time"],
                        l["subject"],
                        l.get("teacher_raw", ""),
                        l.get("teacher_key", ""),
                        l.get("room", ""),
                        l.get("format_tag", "normal"),
                        l.get("raw_text", ""),
                    )
                    for l in lessons
                ],
            )
        await self.db.commit()

    async def get_snapshots(self, campus: str, date_iso: str) -> dict[tuple[str, str], str]:
        cur = await self.db.execute(
            "SELECT entity_type, entity_key, schedule_hash FROM schedule_snapshots WHERE campus = ? AND date_iso = ?",
            (campus, date_iso),
        )
        rows = await cur.fetchall()
        return {(r["entity_type"], r["entity_key"]): r["schedule_hash"] for r in rows}

    async def upsert_snapshots(
        self, campus: str, date_iso: str, hashes: dict[tuple[str, str], str]
    ) -> None:
        if not hashes:
            return
        await self.db.executemany(
            """
            INSERT INTO schedule_snapshots(campus, date_iso, entity_type, entity_key, schedule_hash)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(campus, date_iso, entity_type, entity_key) DO UPDATE SET
                schedule_hash=excluded.schedule_hash
            """,
            [(campus, date_iso, et, ek, h) for (et, ek), h in hashes.items()],
        )
        await self.db.commit()

    async def list_available_dates(self, campus: Optional[str] = None, limit: int = 10) -> list[dict[str, Any]]:
        if campus and campus != "both":
            cur = await self.db.execute(
                """
                SELECT date_iso, title, campus FROM schedule_days
                WHERE campus = ?
                ORDER BY date_iso DESC LIMIT ?
                """,
                (campus, limit),
            )
        else:
            cur = await self.db.execute(
                """
                SELECT date_iso, MAX(title) AS title, 'both' AS campus
                FROM schedule_days
                GROUP BY date_iso
                ORDER BY date_iso DESC LIMIT ?
                """,
                (limit,),
            )
        return [dict(r) for r in await cur.fetchall()]

    async def list_groups(self, campus: str) -> list[str]:
        cur = await self.db.execute(
            """
            SELECT DISTINCT group_name FROM lessons
            WHERE campus = ? AND group_name != ''
            ORDER BY group_name
            """,
            (campus,),
        )
        return [r["group_name"] for r in await cur.fetchall()]

    async def list_teachers(self, campus: Optional[str] = None) -> list[dict[str, str]]:
        if campus and campus != "both":
            cur = await self.db.execute(
                """
                SELECT teacher_key, MAX(teacher_raw) AS teacher_display
                FROM lessons
                WHERE campus = ? AND teacher_key != ''
                GROUP BY teacher_key
                ORDER BY teacher_display
                """,
                (campus,),
            )
        else:
            cur = await self.db.execute(
                """
                SELECT teacher_key, MAX(teacher_raw) AS teacher_display
                FROM lessons
                WHERE teacher_key != ''
                GROUP BY teacher_key
                ORDER BY teacher_display
                """
            )
        return [dict(r) for r in await cur.fetchall()]

    async def get_student_lessons(self, campus: str, date_iso: str, group_name: str) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            """
            SELECT * FROM lessons
            WHERE campus = ? AND date_iso = ? AND group_name = ?
            ORDER BY pair_num ASC, sub_slot ASC, start_time ASC
            """,
            (campus, date_iso, group_name),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_teacher_lessons(
        self, teacher_key: str, date_iso: str, campus: Optional[str] = None
    ) -> list[dict[str, Any]]:
        if campus and campus != "both":
            cur = await self.db.execute(
                """
                SELECT * FROM lessons
                WHERE date_iso = ? AND teacher_key = ? AND campus = ?
                ORDER BY start_time ASC, pair_num ASC, sub_slot ASC, group_name ASC
                """,
                (date_iso, teacher_key, campus),
            )
        else:
            cur = await self.db.execute(
                """
                SELECT * FROM lessons
                WHERE date_iso = ? AND teacher_key = ?
                ORDER BY start_time ASC, pair_num ASC, sub_slot ASC, campus ASC, group_name ASC
                """,
                (date_iso, teacher_key),
            )
        rows = [dict(r) for r in await cur.fetchall()]
        # Merge stream ("поток") groups for the same campus/time/subject/room
        merged: list[dict[str, Any]] = []
        index_map: dict[tuple[Any, ...], int] = {}
        for r in rows:
            sig = (
                r["campus"],
                r["pair_num"],
                r["sub_slot"],
                r["start_time"],
                r["end_time"],
                r["subject"],
                r["room"],
            )
            if sig in index_map:
                existing = merged[index_map[sig]]
                groups = existing.setdefault("groups_list", [existing["group_name"]])
                if r["group_name"] not in groups:
                    groups.append(r["group_name"])
                existing["group_name"] = ", ".join(groups)
            else:
                r["groups_list"] = [r["group_name"]]
                index_map[sig] = len(merged)
                merged.append(r)
        return merged

    # ---------- Notification Dedup ----------
    async def was_notified(self, tg_id: int, date_iso: str, kind: str, dedup_key: str) -> bool:
        cur = await self.db.execute(
            """
            SELECT 1 FROM notification_log
            WHERE tg_id = ? AND date_iso = ? AND kind = ? AND dedup_key = ?
            """,
            (tg_id, date_iso, kind, dedup_key),
        )
        return (await cur.fetchone()) is not None

    async def mark_notified(self, tg_id: int, date_iso: str, kind: str, dedup_key: str) -> None:
        await self.db.execute(
            """
            INSERT OR IGNORE INTO notification_log(tg_id, date_iso, kind, dedup_key, sent_at)
            VALUES(?, ?, ?, ?, ?)
            """,
            (tg_id, date_iso, kind, dedup_key, _utc_now()),
        )
        await self.db.commit()

    # ---------- Esports ----------
    async def list_games(self, active_only: bool = True) -> list[dict[str, Any]]:
        q = "SELECT * FROM esports_games"
        if active_only:
            q += " WHERE is_active = 1"
        q += " ORDER BY sort_order ASC, id ASC"
        cur = await self.db.execute(q)
        return [dict(r) for r in await cur.fetchall()]

    async def add_game(self, slug: str, name: str, max_team_size: int = 5) -> dict[str, Any]:
        cur = await self.db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 AS nxt FROM esports_games")
        nxt = (await cur.fetchone())["nxt"]
        await self.db.execute(
            "INSERT INTO esports_games(slug, name, max_team_size, is_active, sort_order) VALUES(?, ?, ?, 1, ?)",
            (slug.lower().strip(), name.strip(), max_team_size, nxt),
        )
        await self.db.commit()
        cur = await self.db.execute("SELECT * FROM esports_games WHERE slug = ?", (slug.lower().strip(),))
        return dict(await cur.fetchone())

    async def toggle_game(self, game_id: int) -> Optional[dict[str, Any]]:
        await self.db.execute(
            "UPDATE esports_games SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?",
            (game_id,),
        )
        await self.db.commit()
        cur = await self.db.execute("SELECT * FROM esports_games WHERE id = ?", (game_id,))
        r = await cur.fetchone()
        return dict(r) if r else None

    async def is_active_game(self, game_id: int) -> bool:
        cur = await self.db.execute("SELECT 1 FROM esports_games WHERE id = ? AND is_active = 1", (game_id,))
        return (await cur.fetchone()) is not None

    async def count_teams_by_captain(self, captain_tg_id: int) -> int:
        cur = await self.db.execute("SELECT COUNT(*) FROM esports_teams WHERE captain_tg_id = ?", (captain_tg_id,))
        row = await cur.fetchone()
        return int(row[0])

    async def count_pending_apps_by_user(self, applicant_tg_id: int) -> int:
        cur = await self.db.execute(
            "SELECT COUNT(*) FROM esports_applications WHERE applicant_tg_id = ? AND status = 'pending'",
            (applicant_tg_id,),
        )
        row = await cur.fetchone()
        return int(row[0])

    async def upsert_player_profile(
        self,
        tg_id: int,
        game_id: int,
        nickname: str,
        rank_text: str = "",
        role_text: str = "",
        bio: str = "",
        contact: str = "",
        looking_for_team: bool = True,
        availability_status: Optional[str] = None,
        status: Optional[str] = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        if status is None:
            premod = await self.get_setting("esports_premoderation", "0")
            status = "pending" if premod == "1" else "approved"
        if availability_status not in ("looking", "standin", "not_looking"):
            availability_status = "looking" if looking_for_team else "not_looking"
        lfg_int = 0 if availability_status == "not_looking" else 1
        await self.db.execute(
            """
            INSERT INTO esports_players(
                tg_id, game_id, nickname, rank_text, role_text, bio, contact,
                looking_for_team, availability_status, status, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tg_id, game_id) DO UPDATE SET
                nickname=excluded.nickname,
                rank_text=excluded.rank_text,
                role_text=excluded.role_text,
                bio=excluded.bio,
                contact=excluded.contact,
                looking_for_team=excluded.looking_for_team,
                availability_status=excluded.availability_status,
                status=excluded.status,
                updated_at=excluded.updated_at
            """,
            (
                tg_id,
                game_id,
                nickname.strip(),
                rank_text.strip(),
                role_text.strip(),
                bio.strip(),
                contact.strip(),
                lfg_int,
                availability_status,
                status,
                now,
                now,
            ),
        )
        await self.db.commit()
        cur = await self.db.execute(
            """
            SELECT p.*, g.name AS game_name, g.slug AS game_slug
            FROM esports_players p
            JOIN esports_games g ON g.id = p.game_id
            WHERE p.tg_id = ? AND p.game_id = ?
            """,
            (tg_id, game_id),
        )
        return dict(await cur.fetchone())

    async def update_player_status(
        self, player_id: int, tg_id: int, availability_status: str
    ) -> Optional[dict[str, Any]]:
        if availability_status not in ("looking", "standin", "not_looking"):
            raise ValueError("Invalid availability_status")
        lfg_int = 0 if availability_status == "not_looking" else 1
        cur = await self.db.execute(
            """
            UPDATE esports_players
            SET availability_status = ?, looking_for_team = ?, updated_at = ?
            WHERE id = ? AND tg_id = ?
            """,
            (availability_status, lfg_int, _utc_now(), player_id, tg_id),
        )
        await self.db.commit()
        if cur.rowcount == 0:
            return None
        q = await self.db.execute(
            """
            SELECT p.*, g.name AS game_name, g.slug AS game_slug
            FROM esports_players p
            JOIN esports_games g ON g.id = p.game_id
            WHERE p.id = ?
            """,
            (player_id,),
        )
        r = await q.fetchone()
        return dict(r) if r else None

    async def list_players(
        self,
        game_id: Optional[int] = None,
        status: Optional[str] = "approved",
        tg_id: Optional[int] = None,
        availability_status: Optional[str] = None,
        search: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if game_id is not None:
            clauses.append("p.game_id = ?")
            params.append(game_id)
        if status is not None:
            clauses.append("p.status = ?")
            params.append(status)
        if tg_id is not None:
            clauses.append("p.tg_id = ?")
            params.append(tg_id)
        if availability_status in ("looking", "standin", "not_looking"):
            clauses.append("p.availability_status = ?")
            params.append(availability_status)
        sql = f"""
            SELECT p.*, g.name AS game_name, g.slug AS game_slug,
                   u.username, u.group_name, u.campus,
                   (
                       SELECT t.name FROM esports_team_members tm
                       JOIN esports_teams t ON t.id = tm.team_id
                       WHERE tm.tg_id = p.tg_id AND t.game_id = p.game_id
                       ORDER BY tm.is_captain DESC, tm.joined_at DESC
                       LIMIT 1
                   ) AS active_team_name
            FROM esports_players p
            JOIN esports_games g ON g.id = p.game_id
            LEFT JOIN users u ON u.tg_id = p.tg_id
            WHERE {' AND '.join(clauses)}
            ORDER BY p.updated_at DESC
        """
        cur = await self.db.execute(sql, tuple(params))
        rows = [dict(r) for r in await cur.fetchall()]
        q = (search or "").strip().lower()
        out: list[dict[str, Any]] = []
        for r in rows:
            r["inactive_days"] = _inactive_days(r.get("updated_at", ""))
            if r.get("active_team_name") and r.get("availability_status") == "not_looking":
                r["busy_label"] = f"В команде · {r['active_team_name']}"
            elif r.get("availability_status") == "not_looking":
                r["busy_label"] = "Занят в команде"
            else:
                r["busy_label"] = ""
            if q:
                hay = " ".join(
                    str(r.get(k) or "")
                    for k in ("nickname", "rank_text", "role_text", "bio", "contact", "group_name", "game_name", "active_team_name")
                ).lower()
                if q not in hay:
                    continue
            out.append(r)
        return out

    async def bump_player(self, player_id: int, tg_id: int) -> bool:
        cur = await self.db.execute(
            "UPDATE esports_players SET updated_at = ? WHERE id = ? AND tg_id = ?",
            (_utc_now(), player_id, tg_id),
        )
        await self.db.commit()
        return cur.rowcount > 0

    async def delete_player(self, player_id: int, tg_id: Optional[int] = None) -> bool:
        if tg_id is not None:
            cur = await self.db.execute(
                "DELETE FROM esports_players WHERE id = ? AND tg_id = ?", (player_id, tg_id)
            )
        else:
            cur = await self.db.execute("DELETE FROM esports_players WHERE id = ?", (player_id,))
        await self.db.commit()
        return cur.rowcount > 0

    async def set_player_status(self, player_id: int, status: str) -> None:
        await self.db.execute(
            "UPDATE esports_players SET status = ?, updated_at = ? WHERE id = ?",
            (status, _utc_now(), player_id),
        )
        await self.db.commit()

    async def create_team(
        self,
        captain_tg_id: int,
        game_id: int,
        name: str,
        tag: str = "",
        description: str = "",
        needed_roles: str = "",
        max_members: int = 5,
        contact: str = "",
        avatar_url: str = "",
        captain_nickname: str = "",
        captain_role: str = "Капитан",
    ) -> dict[str, Any]:
        now = _utc_now()
        premod = await self.get_setting("esports_premoderation", "0")
        status = "pending" if premod == "1" else "approved"
        cur = await self.db.execute(
            """
            INSERT INTO esports_teams(
                captain_tg_id, game_id, name, tag, description, needed_roles,
                max_members, contact, avatar_url, status, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                captain_tg_id,
                game_id,
                name.strip(),
                tag.strip(),
                description.strip(),
                needed_roles.strip(),
                max_members,
                contact.strip(),
                avatar_url.strip(),
                status,
                now,
                now,
            ),
        )
        team_id = cur.lastrowid
        await self.db.execute(
            """
            INSERT OR IGNORE INTO esports_team_members(team_id, tg_id, nickname, role_text, is_captain, joined_at)
            VALUES(?, ?, ?, ?, 1, ?)
            """,
            (team_id, captain_tg_id, captain_nickname or "Капитан", captain_role, now),
        )
        await self.db.commit()
        return (await self.get_team(team_id))  # type: ignore[return-value]

    async def update_team(
        self,
        team_id: int,
        captain_tg_id: int,
        **fields: Any,
    ) -> Optional[dict[str, Any]]:
        allowed = {"name", "tag", "description", "needed_roles", "max_members", "contact", "avatar_url", "is_recruiting"}
        updates: dict[str, Any] = {"updated_at": _utc_now()}
        for k, v in fields.items():
            if k in allowed and v is not None:
                updates[k] = v.strip() if isinstance(v, str) else v
        set_sql = ", ".join(f"{k} = ?" for k in updates)
        cur = await self.db.execute(
            f"UPDATE esports_teams SET {set_sql} WHERE id = ? AND captain_tg_id = ?",
            (*updates.values(), team_id, captain_tg_id),
        )
        await self.db.commit()
        if cur.rowcount == 0:
            return None
        return await self.get_team(team_id)

    async def get_team(self, team_id: int) -> Optional[dict[str, Any]]:
        cur = await self.db.execute(
            """
            SELECT t.*, g.name AS game_name, g.slug AS game_slug,
                   (SELECT COUNT(*) FROM esports_team_members m WHERE m.team_id = t.id) AS members_count
            FROM esports_teams t
            JOIN esports_games g ON g.id = t.game_id
            WHERE t.id = ?
            """,
            (team_id,),
        )
        row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        mcur = await self.db.execute(
            "SELECT * FROM esports_team_members WHERE team_id = ? ORDER BY is_captain DESC, joined_at ASC",
            (team_id,),
        )
        d["members"] = [dict(m) for m in await mcur.fetchall()]
        d["is_full"] = (not bool(d.get("is_recruiting", 1))) or (d["members_count"] >= d["max_members"])
        d["inactive_days"] = _inactive_days(d.get("updated_at", ""))
        return d

    async def list_teams(
        self,
        game_id: Optional[int] = None,
        status: Optional[str] = "approved",
        captain_tg_id: Optional[int] = None,
        search: Optional[str] = None,
        only_open: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if game_id is not None:
            clauses.append("t.game_id = ?")
            params.append(game_id)
        if status is not None:
            clauses.append("t.status = ?")
            params.append(status)
        if captain_tg_id is not None:
            clauses.append("t.captain_tg_id = ?")
            params.append(captain_tg_id)
        cur = await self.db.execute(
            f"""
            SELECT t.*, g.name AS game_name, g.slug AS game_slug,
                   (SELECT COUNT(*) FROM esports_team_members m WHERE m.team_id = t.id) AS members_count
            FROM esports_teams t
            JOIN esports_games g ON g.id = t.game_id
            WHERE {' AND '.join(clauses)}
            ORDER BY t.updated_at DESC
            """,
            tuple(params),
        )
        teams_raw = [dict(r) for r in await cur.fetchall()]
        q = (search or "").strip().lower()
        teams: list[dict[str, Any]] = []
        for t in teams_raw:
            mcur = await self.db.execute(
                "SELECT * FROM esports_team_members WHERE team_id = ? ORDER BY is_captain DESC, joined_at ASC",
                (t["id"],),
            )
            t["members"] = [dict(m) for m in await mcur.fetchall()]
            t["is_full"] = (not bool(t.get("is_recruiting", 1))) or (t["members_count"] >= t["max_members"])
            t["inactive_days"] = _inactive_days(t.get("updated_at", ""))
            if only_open and t["is_full"]:
                continue
            if q:
                members_str = " ".join(str(m.get("nickname") or "") for m in t["members"])
                hay = " ".join(
                    [
                        str(t.get("name") or ""),
                        str(t.get("tag") or ""),
                        str(t.get("needed_roles") or ""),
                        str(t.get("description") or ""),
                        str(t.get("game_name") or ""),
                        members_str,
                    ]
                ).lower()
                if q not in hay:
                    continue
            teams.append(t)
        return teams

    async def set_team_recruiting(
        self, team_id: int, captain_tg_id: int, is_recruiting: bool
    ) -> Optional[dict[str, Any]]:
        team = await self.get_team(team_id)
        if not team or team["captain_tg_id"] != captain_tg_id:
            return None
        if is_recruiting and team["members_count"] >= team["max_members"]:
            raise ValueError("Состав уже полный (освободите место или увеличьте лимит мест)")
        await self.db.execute(
            "UPDATE esports_teams SET is_recruiting = ?, updated_at = ? WHERE id = ? AND captain_tg_id = ?",
            (1 if is_recruiting else 0, _utc_now(), team_id, captain_tg_id),
        )
        await self.db.commit()
        return await self.get_team(team_id)

    async def bump_team(self, team_id: int, captain_tg_id: int) -> bool:
        cur = await self.db.execute(
            "UPDATE esports_teams SET updated_at = ? WHERE id = ? AND captain_tg_id = ?",
            (_utc_now(), team_id, captain_tg_id),
        )
        await self.db.commit()
        return cur.rowcount > 0

    async def kick_team_member(
        self, team_id: int, captain_tg_id: int, member_id: int
    ) -> Optional[dict[str, Any]]:
        team = await self.get_team(team_id)
        if not team or team["captain_tg_id"] != captain_tg_id:
            return None
        await self.db.execute(
            "DELETE FROM esports_team_members WHERE id = ? AND team_id = ? AND is_captain = 0",
            (member_id, team_id),
        )
        await self.db.execute(
            "UPDATE esports_teams SET updated_at = ? WHERE id = ?",
            (_utc_now(), team_id),
        )
        await self.db.commit()
        return await self.get_team(team_id)

    async def cleanup_inactive_esports(self, max_age_days: int) -> dict[str, Any]:
        if max_age_days <= 0:
            return {"players_deleted": 0, "teams_deleted": 0, "avatars": []}
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).replace(microsecond=0).isoformat()
        acur = await self.db.execute(
            "SELECT avatar_url FROM esports_teams WHERE updated_at < ? AND avatar_url != ''",
            (cutoff,),
        )
        avatars = [r["avatar_url"] for r in await acur.fetchall()]
        pcur = await self.db.execute("DELETE FROM esports_players WHERE updated_at < ?", (cutoff,))
        tcur = await self.db.execute("DELETE FROM esports_teams WHERE updated_at < ?", (cutoff,))
        await self.db.commit()
        return {
            "players_deleted": pcur.rowcount,
            "teams_deleted": tcur.rowcount,
            "avatars": avatars,
        }

    async def delete_team(self, team_id: int, captain_tg_id: Optional[int] = None) -> bool:
        if captain_tg_id is not None:
            cur = await self.db.execute(
                "DELETE FROM esports_teams WHERE id = ? AND captain_tg_id = ?", (team_id, captain_tg_id)
            )
        else:
            cur = await self.db.execute("DELETE FROM esports_teams WHERE id = ?", (team_id,))
        await self.db.commit()
        return cur.rowcount > 0

    async def set_team_status(self, team_id: int, status: str) -> None:
        await self.db.execute(
            "UPDATE esports_teams SET status = ?, updated_at = ? WHERE id = ?",
            (status, _utc_now(), team_id),
        )
        await self.db.commit()

    async def create_application(
        self, team_id: int, applicant_tg_id: int, message: str = ""
    ) -> dict[str, Any]:
        team = await self.get_team(team_id)
        if not team:
            raise ValueError("Команда не найдена")
        if any(m["tg_id"] == applicant_tg_id for m in team["members"]):
            raise ValueError("Вы уже состоите в этой команде")
        if team.get("is_full") or team["members_count"] >= team["max_members"] or not team.get("is_recruiting", 1):
            raise ValueError("Команда уже укомплектована (набор закрыт)")

        cur = await self.db.execute(
            "SELECT * FROM esports_applications WHERE team_id = ? AND applicant_tg_id = ? AND status = 'pending'",
            (team_id, applicant_tg_id),
        )
        if await cur.fetchone():
            raise ValueError("Заявка в эту команду уже отправлена")

        pcur = await self.db.execute(
            "SELECT id FROM esports_players WHERE tg_id = ? AND game_id = ?",
            (applicant_tg_id, team["game_id"]),
        )
        prow = await pcur.fetchone()
        player_id = prow["id"] if prow else None
        now = _utc_now()
        ic = await self.db.execute(
            """
            INSERT INTO esports_applications(team_id, applicant_tg_id, player_id, message, status, created_at, updated_at)
            VALUES(?, ?, ?, ?, 'pending', ?, ?)
            """,
            (team_id, applicant_tg_id, player_id, message.strip(), now, now),
        )
        await self.db.commit()
        return await self.get_application(ic.lastrowid)  # type: ignore[return-value]

    async def get_application(self, app_id: int) -> Optional[dict[str, Any]]:
        cur = await self.db.execute(
            """
            SELECT a.*, t.name AS team_name, t.captain_tg_id, t.game_id, t.max_members,
                   g.name AS game_name,
                   p.nickname AS player_nickname, p.rank_text AS player_rank, p.role_text AS player_role,
                   u.username AS applicant_username, u.full_name AS applicant_full_name
            FROM esports_applications a
            JOIN esports_teams t ON t.id = a.team_id
            JOIN esports_games g ON g.id = t.game_id
            LEFT JOIN esports_players p ON p.id = a.player_id
            LEFT JOIN users u ON u.tg_id = a.applicant_tg_id
            WHERE a.id = ?
            """,
            (app_id,),
        )
        r = await cur.fetchone()
        return dict(r) if r else None

    async def list_applications_for_captain(self, captain_tg_id: int, status: str = "pending") -> list[dict[str, Any]]:
        cur = await self.db.execute(
            """
            SELECT a.*, t.name AS team_name, t.game_id, g.name AS game_name,
                   p.nickname AS player_nickname, p.rank_text AS player_rank, p.role_text AS player_role,
                   u.username AS applicant_username, u.full_name AS applicant_full_name
            FROM esports_applications a
            JOIN esports_teams t ON t.id = a.team_id
            JOIN esports_games g ON g.id = t.game_id
            LEFT JOIN esports_players p ON p.id = a.player_id
            LEFT JOIN users u ON u.tg_id = a.applicant_tg_id
            WHERE t.captain_tg_id = ? AND a.status = ?
            ORDER BY a.created_at DESC
            """,
            (captain_tg_id, status),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_outgoing_applications(self, applicant_tg_id: int) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            """
            SELECT a.*, t.name AS team_name, g.name AS game_name
            FROM esports_applications a
            JOIN esports_teams t ON t.id = a.team_id
            JOIN esports_games g ON g.id = t.game_id
            WHERE a.applicant_tg_id = ?
            ORDER BY a.created_at DESC
            """,
            (applicant_tg_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def decide_application(self, app_id: int, actor_tg_id: int, accept: bool) -> dict[str, Any]:
        app = await self.get_application(app_id)
        if not app:
            raise ValueError("Заявка не найдена")
        if app["captain_tg_id"] != actor_tg_id:
            raise PermissionError("Только капитан команды может решать по заявке")
        if app["status"] != "pending":
            raise ValueError("Заявка уже обработана")

        now = _utc_now()
        new_status = "accepted" if accept else "rejected"
        if accept:
            team = await self.get_team(app["team_id"])
            if not team or team["members_count"] >= team["max_members"]:
                raise ValueError("В команде нет свободных мест")
            nick = app.get("player_nickname") or app.get("applicant_username") or app.get("applicant_full_name") or f"Player {app['applicant_tg_id']}"
            role = app.get("player_role") or "Игрок"
            await self.db.execute(
                """
                INSERT OR IGNORE INTO esports_team_members(team_id, tg_id, nickname, role_text, is_captain, joined_at)
                VALUES(?, ?, ?, ?, 0, ?)
                """,
                (app["team_id"], app["applicant_tg_id"], nick, role, now),
            )
            # Automatically mark applicant's profile in this game as busy in team ("not_looking")
            await self.db.execute(
                """
                UPDATE esports_players
                SET availability_status = 'not_looking', looking_for_team = 0, updated_at = ?
                WHERE tg_id = ? AND game_id = ?
                """,
                (now, app["applicant_tg_id"], app["game_id"]),
            )
            # Auto-close recruiting if team just reached max capacity
            new_cnt = team["members_count"] + 1
            new_rec = 0 if new_cnt >= team["max_members"] else int(team.get("is_recruiting", 1))
            await self.db.execute(
                "UPDATE esports_teams SET is_recruiting = ?, updated_at = ? WHERE id = ?",
                (new_rec, now, app["team_id"]),
            )
        await self.db.execute(
            "UPDATE esports_applications SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now, app_id),
        )
        await self.db.commit()
        return (await self.get_application(app_id))  # type: ignore[return-value]

    # ---------- Stats ----------
    async def get_stats(self) -> dict[str, Any]:
        stats: dict[str, Any] = {}
        queries = {
            "users_total": "SELECT COUNT(*) FROM users",
            "users_students": "SELECT COUNT(*) FROM users WHERE role='student'",
            "users_teachers": "SELECT COUNT(*) FROM users WHERE role='teacher'",
            "users_it": "SELECT COUNT(*) FROM users WHERE campus='it'",
            "users_economy": "SELECT COUNT(*) FROM users WHERE campus='economy'",
            "users_morning": "SELECT COUNT(*) FROM users WHERE morning_enabled=1",
            "users_next": "SELECT COUNT(*) FROM users WHERE next_lesson_enabled=1",
            "days_total": "SELECT COUNT(*) FROM schedule_days",
            "lessons_total": "SELECT COUNT(*) FROM lessons",
            "players_total": "SELECT COUNT(*) FROM esports_players",
            "players_pending": "SELECT COUNT(*) FROM esports_players WHERE status='pending'",
            "teams_total": "SELECT COUNT(*) FROM esports_teams",
            "teams_pending": "SELECT COUNT(*) FROM esports_teams WHERE status='pending'",
        }
        for k, q in queries.items():
            cur = await self.db.execute(q)
            row = await cur.fetchone()
            stats[k] = int(row[0])
        return stats


def hash_lessons(lessons: list[dict[str, Any]]) -> str:
    payload = [
        (
            l["pair_num"],
            l.get("sub_slot", 0),
            l["start_time"],
            l["end_time"],
            l["subject"],
            l.get("teacher_key", ""),
            l.get("room", ""),
            l.get("format_tag", "normal"),
            l.get("group_name", ""),
        )
        for l in sorted(
            lessons,
            key=lambda x: (x["pair_num"], x.get("sub_slot", 0), x.get("group_name", ""), x["subject"]),
        )
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
