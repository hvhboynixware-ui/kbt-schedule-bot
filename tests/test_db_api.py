# tests/test_db_api.py
from __future__ import annotations

import pytest
import httpx

from bot.config import Settings, get_settings
from bot.db import Database
from webapp.api import create_web_app


@pytest.mark.asyncio
async def test_esports_and_schedule_api():
    settings = Settings(db_path=":memory:", allow_dev_auth=True)
    db = Database(":memory:", settings=settings)
    await db.init()
    try:
        await db.save_schedule_day(
            campus="it",
            date_iso="2026-12-21",
            slug="21dekabrya2026",
            title="Расписание 21 декабря",
            source_url="https://raspmoskbt.ru/rasp/21dekabrya2026",
            content_hash="h1",
            lessons=[
                {
                    "group_name": "ИС21-25",
                    "pair_num": 1,
                    "sub_slot": 0,
                    "start_time": "09:00",
                    "end_time": "10:30",
                    "subject": "Web-разработка",
                    "teacher_raw": "Сулимова А.В.",
                    "teacher_key": "сулимова а.в.",
                    "room": "ауд. 416",
                    "format_tag": "normal",
                }
            ],
        )

        app = create_web_app(db=db, bot=None)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Bootstrap
            r = await client.get("/api/bootstrap", headers={"X-Dev-User-Id": "1001"})
            assert r.status_code == 200
            boot = r.json()
            game_id = boot["games"][0]["id"]
            assert len(boot["games"]) == 6
            assert {g["slug"] for g in boot["games"]} == {"cs2", "dota2", "valorant", "fortnite", "standoff2", "mlbb"}

            # Update profile and fetch schedule
            r = await client.post(
                "/api/profile",
                headers={"X-Dev-User-Id": "1001"},
                json={"role": "student", "campus": "it", "group_name": "ИС21-25"},
            )
            assert r.status_code == 200

            r = await client.get("/api/schedule?date_iso=2026-12-21", headers={"X-Dev-User-Id": "1001"})
            assert r.status_code == 200
            assert len(r.json()["lessons"]) == 1

            # Captain 1001 creates team
            r = await client.post(
                "/api/esports/teams",
                headers={"X-Dev-User-Id": "1001"},
                json={"game_id": game_id, "name": "KBT Five", "tag": "KBT", "max_members": 5},
            )
            assert r.status_code == 200
            team_id = r.json()["team"]["id"]

            # Player 2002 creates profile and applies
            r = await client.post(
                "/api/esports/players",
                headers={"X-Dev-User-Id": "2002"},
                json={"game_id": game_id, "nickname": "s1mple_kbt", "rank_text": "8 lvl", "role_text": "AWPer"},
            )
            assert r.status_code == 200

            r = await client.post(
                f"/api/esports/teams/{team_id}/apply",
                headers={"X-Dev-User-Id": "2002"},
                json={"message": "Возьмите в основу"},
            )
            assert r.status_code == 200
            app_id = r.json()["application"]["id"]

            # Captain 1001 accepts
            r = await client.post(
                f"/api/esports/applications/{app_id}/decide",
                headers={"X-Dev-User-Id": "1001"},
                json={"accept": True},
            )
            assert r.status_code == 200
            assert r.json()["application"]["status"] == "accepted"

            # Verify team now has 2 members and player 2002 was auto-marked busy in team
            r = await client.get("/api/esports/overview", headers={"X-Dev-User-Id": "1001"})
            assert r.status_code == 200
            ov = r.json()
            team = next(t for t in ov["teams"] if t["id"] == team_id)
            assert team["members_count"] == 2
            p2 = next(p for p in ov["players"] if p["nickname"] == "s1mple_kbt")
            assert p2["availability_status"] == "not_looking"
            assert "KBT Five" in p2["busy_label"]

            # Cyrillic / role search + only_open + manual "Полная тима" toggle
            r_search = await client.get("/api/esports/overview?search=awper", headers={"X-Dev-User-Id": "1001"})
            assert len(r_search.json()["players"]) == 1

            r_close = await client.patch(
                f"/api/esports/teams/{team_id}/recruiting",
                headers={"X-Dev-User-Id": "1001"},
                json={"is_recruiting": False},
            )
            assert r_close.status_code == 200
            assert r_close.json()["team"]["is_full"] is True

            # New applicant blocked when team marked full
            r_blocked = await client.post(
                f"/api/esports/teams/{team_id}/apply",
                headers={"X-Dev-User-Id": "3003"},
                json={"message": "Хочу"},
            )
            assert r_blocked.status_code == 400

            # only_open=true hides closed/full team
            r_open_only = await client.get("/api/esports/overview?only_open=true", headers={"X-Dev-User-Id": "1001"})
            assert r_open_only.json()["teams"] == []

            # Non-admin blocked from /api/admin/esports
            assert (await client.get("/api/admin/esports", headers={"X-Dev-User-Id": "2002"})).status_code == 403

            # Simulate 45-day stale player and verify cleanup_inactive_esports removes only stale
            await db.db.execute("UPDATE esports_players SET updated_at = '2020-01-01T00:00:00+00:00' WHERE nickname = 's1mple_kbt'")
            await db.db.commit()
            cleaned = await db.cleanup_inactive_esports(30)
            assert cleaned["players_deleted"] == 1
            assert cleaned["teams_deleted"] == 0

            # About endpoint
            r = await client.get("/api/about", headers={"X-Dev-User-Id": "1001"})
            assert r.status_code == 200
            assert "pc_channel_url" in r.json()
    finally:
        get_settings.cache_clear()
        await db.close()
