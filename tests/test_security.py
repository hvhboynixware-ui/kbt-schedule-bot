# tests/test_security.py
from __future__ import annotations

import hashlib
import hmac
import json
import struct
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import aiohttp
import httpx
import pytest
from aiogram.types import Message

from bot.config import Settings, get_settings
from bot.db import Database
from bot.middleware import BotSecurityMiddleware
from bot.services.sync import ScheduleSyncService
from webapp.api import create_web_app
from webapp.auth import verify_telegram_init_data


def _make_init_data(bot_token: str, user_id: int, auth_date: int) -> str:
    payload = {
        "auth_date": str(auth_date),
        "user": json.dumps({"id": user_id, "first_name": "Test", "username": "tester"}, separators=(",", ":")),
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(payload.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(payload)


def _make_valid_png(width: int = 64, height: int = 64, extra: bytes = b"") -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00" * 16 + extra


def test_init_data_replay_tamper_and_size():
    tok = "12345:TEST_TOKEN"
    now = int(time.time())

    # Replay > 24h
    old_data = _make_init_data(tok, 777, now - 90000)
    with pytest.raises(ValueError, match="Expired"):
        verify_telegram_init_data(old_data, tok)

    # Future skew > 5 min
    future_data = _make_init_data(tok, 777, now + 900)
    with pytest.raises(ValueError, match="Expired"):
        verify_telegram_init_data(future_data, tok)

    # Tampered user_id with original hash
    fresh = _make_init_data(tok, 777, now - 5)
    tampered = fresh.replace("777", "888")
    with pytest.raises(ValueError, match="Invalid initData signature"):
        verify_telegram_init_data(tampered, tok)

    # Oversized initData DoS
    with pytest.raises(ValueError, match="too large"):
        verify_telegram_init_data("a=" + ("x" * 5000), tok)

    parsed = verify_telegram_init_data(fresh, tok)
    assert "user" in parsed


@pytest.mark.asyncio
async def test_pentest_api_vectors(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOW_DEV_AUTH", "true")
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    get_settings.cache_clear()

    settings = Settings(db_path=":memory:", allow_dev_auth=True, uploads_dir=str(tmp_path / "uploads"))
    db = Database(":memory:", settings=settings)
    await db.init()
    try:
        app = create_web_app(db=db, bot=None)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Reverse-proxy header blocks dev-auth impersonation even if ALLOW_DEV_AUTH=true!
            r_proxied = await client.get(
                "/api/bootstrap",
                headers={"X-Dev-User-Id": "1001", "X-Forwarded-For": "203.0.113.50"},
            )
            assert r_proxied.status_code == 401

            # 2. Cross-Origin CSRF blocked on write endpoints
            r_csrf = await client.post(
                "/api/profile",
                headers={"X-Dev-User-Id": "1001", "Origin": "https://evil-attacker.example"},
                json={"role": "student", "campus": "it", "group_name": "ИС21-25"},
            )
            assert r_csrf.status_code == 403

            r_sfs = await client.post(
                "/api/profile",
                headers={"X-Dev-User-Id": "1001", "Sec-Fetch-Site": "cross-site"},
                json={"role": "student", "campus": "it", "group_name": "ИС21-25"},
            )
            assert r_sfs.status_code == 403

            # 3. Bootstrap security headers + no internal settings leak
            r = await client.get("/api/bootstrap", headers={"X-Dev-User-Id": "1001"})
            assert r.status_code == 200
            assert r.headers.get("x-content-type-options") == "nosniff"
            assert "content-security-policy" in r.headers
            assert "esports_premoderation" not in r.json()["settings"]
            game_id = r.json()["games"][0]["id"]

            # 4. Upload vectors: SVG, PNG+script polyglot, PNG pixel-bomb (50000x50000)
            for payload_bytes in (
                b"<svg onload=alert(1)>",
                _make_valid_png(64, 64, extra=b"<script>alert(1)</script>"),
                _make_valid_png(50000, 50000),
            ):
                r_bad = await client.post(
                    "/api/uploads/team-avatar",
                    headers={"X-Dev-User-Id": "1001"},
                    files={"file": ("evil.png", payload_bytes, "image/png")},
                )
                assert r_bad.status_code == 400

            # 5. Valid 64x64 PNG upload + sandboxed CSP on /uploads/*
            r_ok = await client.post(
                "/api/uploads/team-avatar",
                headers={"X-Dev-User-Id": "1001"},
                files={"file": ("logo.png", _make_valid_png(64, 64), "image/png")},
            )
            assert r_ok.status_code == 200
            avatar_url = r_ok.json()["avatar_url"]

            r_img = await client.get(avatar_url)
            assert r_img.status_code == 200
            assert r_img.headers.get("x-content-type-options") == "nosniff"
            assert "sandbox" in r_img.headers.get("content-security-policy", "")

            # 6. Path traversal attempts
            for bad_path in ("/uploads/../../.env", "/uploads/..%2f..%2f.env", "/uploads/kbt_bot.sqlite3"):
                assert (await client.get(bad_path)).status_code == 404

            # 7. Zalgo + Bidi + SQLi payload sanitization + Player IDOR checks
            zalgo_nick = "N\u0300\u0301\u0302\u0303\u0304\u0305\u0306eo\u202e' OR 1=1 --"
            r_p = await client.post(
                "/api/esports/players",
                headers={"X-Dev-User-Id": "1001"},
                json={"game_id": game_id, "nickname": zalgo_nick, "availability_status": "looking"},
            )
            assert r_p.status_code == 200
            prof = r_p.json()["profile"]
            pid = prof["id"]
            assert "\u202e" not in prof["nickname"]
            assert "tg_id" not in prof  # stripped from public output

            # User 2002 tries IDOR status patch & delete on User 1001's profile
            assert (
                await client.patch(
                    f"/api/esports/players/{pid}/status",
                    headers={"X-Dev-User-Id": "2002"},
                    json={"availability_status": "not_looking"},
                )
            ).status_code == 404
            assert (
                await client.delete(f"/api/esports/players/{pid}", headers={"X-Dev-User-Id": "2002"})
            ).status_code == 404

            # 8. Team IDOR, Application IDOR, and PII stripping in overview
            rt = await client.post(
                "/api/esports/teams",
                headers={"X-Dev-User-Id": "1001"},
                json={"game_id": game_id, "name": "KBT Guard", "avatar_url": avatar_url},
            )
            assert rt.status_code == 200
            tid = rt.json()["team"]["id"]

            # User 2002 tries to edit or delete User 1001's team -> 404
            assert (
                await client.put(
                    f"/api/esports/teams/{tid}",
                    headers={"X-Dev-User-Id": "2002"},
                    json={"name": "Hacked", "max_members": 5},
                )
            ).status_code == 404
            assert (
                await client.delete(f"/api/esports/teams/{tid}", headers={"X-Dev-User-Id": "2002"})
            ).status_code == 404

            # User 2002 applies; User 3003 tries to accept -> 403
            r_app = await client.post(
                f"/api/esports/teams/{tid}/apply",
                headers={"X-Dev-User-Id": "2002"},
                json={"message": "Ready"},
            )
            assert r_app.status_code == 200
            aid = r_app.json()["application"]["id"]
            assert "applicant_tg_id" not in r_app.json()["application"]
            assert "captain_tg_id" not in r_app.json()["application"]

            r_hijack = await client.post(
                f"/api/esports/applications/{aid}/decide",
                headers={"X-Dev-User-Id": "3003"},
                json={"accept": True},
            )
            assert r_hijack.status_code == 403

            # Overview leaks zero raw tg_ids
            r_ov = await client.get("/api/esports/overview", headers={"X-Dev-User-Id": "1001"})
            raw_ov = json.dumps(r_ov.json())
            assert "applicant_tg_id" not in raw_ov
            assert "captain_tg_id" not in raw_ov
    finally:
        get_settings.cache_clear()
        await db.close()


@pytest.mark.asyncio
async def test_prod_blocks_dev_auth_and_docs(monkeypatch):
    monkeypatch.setenv("ALLOW_DEV_AUTH", "false")
    get_settings.cache_clear()
    settings = Settings(db_path=":memory:", allow_dev_auth=False)
    db = Database(":memory:", settings=settings)
    await db.init()
    try:
        app = create_web_app(db=db, bot=None)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/api/bootstrap", headers={"X-Dev-User-Id": "1001"})).status_code == 401
            assert (await client.get("/docs")).status_code == 404
            assert (await client.get("/openapi.json")).status_code == 404
    finally:
        get_settings.cache_clear()
        await db.close()


@pytest.mark.asyncio
async def test_bot_middleware_and_ssrf_guard():
    mw = BotSecurityMiddleware(limit=3, window_sec=10.0)
    calls = 0

    async def dummy_handler(event, data):
        nonlocal calls
        calls += 1
        return "ok"

    # Simulate group message -> blocked
    grp_msg = Message.model_construct(
        message_id=1,
        chat=SimpleNamespace(type="supergroup", id=-1001),
        from_user=SimpleNamespace(id=42),
    )
    assert await mw(dummy_handler, grp_msg, {}) is None
    assert calls == 0

    # Simulate private flood -> allows 3, blocks 4th
    priv_msg = Message.model_construct(
        message_id=2,
        chat=SimpleNamespace(type="private", id=42),
        from_user=SimpleNamespace(id=42),
    )
    for _ in range(5):
        await mw(dummy_handler, priv_msg, {})
    assert calls == 3

    # SSRF guard in sync service
    db = Database(":memory:")
    await db.init()
    try:
        svc = ScheduleSyncService(db)
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ValueError, match="Disallowed sync URL"):
                await svc._fetch_text(session, "http://127.0.0.1:8080/api/bootstrap")
            with pytest.raises(ValueError, match="Disallowed sync URL"):
                await svc._fetch_text(session, "https://evil.example/rasp")
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_admin_announce_endpoint_and_delivery(monkeypatch):
    monkeypatch.setenv("ALLOW_DEV_AUTH", "true")
    monkeypatch.setenv("ADMIN_IDS", "9001")
    get_settings.cache_clear()

    sent_messages: list[tuple[int, str, object]] = []
    pinned_messages: list[tuple[int, int]] = []

    class DummyBot:
        async def send_message(self, chat_id: int, text: str, **kwargs):
            sent_messages.append((chat_id, text, kwargs.get("reply_markup")))
            return SimpleNamespace(message_id=555)

        async def pin_chat_message(self, chat_id: int, message_id: int, **kwargs):
            pinned_messages.append((chat_id, message_id))

    settings = Settings(db_path=":memory:", allow_dev_auth=True, admin_ids="9001")
    db = Database(":memory:", settings=settings)
    await db.init()
    try:
        await db.upsert_user(101, role="student", campus="it", group_name="ИС21-25")
        await db.upsert_user(102, role="student", campus="economy", group_name="Б-11/26")

        app = create_web_app(db=db, bot=DummyBot())
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Non-admin rejected with 403
            r_forbid = await client.post(
                "/api/admin/announce",
                headers={"X-Dev-User-Id": "101"},
                json={"audience": "all", "text": "Hack attempt"},
            )
            assert r_forbid.status_code == 403

            # Admin with unsafe javascript: button URL rejected with 400
            r_xss_btn = await client.post(
                "/api/admin/announce",
                headers={"X-Dev-User-Id": "9001"},
                json={
                    "audience": "all",
                    "text": "Tournament!",
                    "button_title": "Click",
                    "button_url": "javascript:alert(1)",
                },
            )
            assert r_xss_btn.status_code == 400

            # Admin sends valid announcement to campus 'it' with pin + button
            r_ok = await client.post(
                "/api/admin/announce",
                headers={"X-Dev-User-Id": "9001"},
                json={
                    "audience": "it",
                    "text": "Турнир по CS2 <script> в 18:00!",
                    "pin": True,
                    "button_title": "Чат киберспорта",
                    "button_url": "https://t.me/example",
                },
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["success"] is True
            assert body["ok"] == 1 and body["total"] == 1
            assert body["pinned"] == 1

            assert len(sent_messages) == 1
            uid, msg_html, markup = sent_messages[0]
            assert uid == 101
            assert "&lt;script&gt;" in msg_html
            assert markup is not None
            assert pinned_messages == [(101, 555)]
    finally:
        get_settings.cache_clear()
        await db.close()
