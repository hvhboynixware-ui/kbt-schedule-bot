# webapp/auth.py
from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qsl

from fastapi import Header, HTTPException, Query, Request

from bot.config import Settings, get_settings
from webapp.security import is_proxied_request

LOCAL_DEV_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


@dataclass
class MiniAppUser:
    tg_id: int
    username: str = ""
    full_name: str = ""


def verify_telegram_init_data(init_data: str, bot_token: str, max_age_sec: int = 86400) -> dict:
    if not init_data or not bot_token:
        raise ValueError("Missing initData or bot_token")
    if len(init_data) > 4096:
        raise ValueError("initData payload too large")
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash or len(received_hash) != 64:
        raise ValueError("Missing or malformed hash in initData")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        raise ValueError("Invalid initData signature")

    auth_date_raw = parsed.get("auth_date")
    if not auth_date_raw or not auth_date_raw.isdigit():
        raise ValueError("Missing or invalid auth_date")
    age = int(time.time()) - int(auth_date_raw)
    if age > max_age_sec or age < -300:
        raise ValueError("Expired initData auth_date")

    return parsed


def extract_user_from_init_data(init_data: str, bot_token: str) -> MiniAppUser:
    parsed = verify_telegram_init_data(init_data, bot_token)
    user_raw = parsed.get("user")
    if not user_raw:
        raise ValueError("No user payload in initData")
    u = json.loads(user_raw)
    tg_id = int(u["id"])
    if tg_id <= 0:
        raise ValueError("Invalid user id")
    first = str(u.get("first_name", ""))[:80]
    last = str(u.get("last_name", ""))[:80]
    full = f"{first} {last}".strip()
    return MiniAppUser(
        tg_id=tg_id,
        username=str(u.get("username", ""))[:64],
        full_name=full,
    )


async def get_current_user(
    request: Request,
    x_telegram_init_data: Optional[str] = Header(default=None),
    x_dev_user_id: Optional[str] = Header(default=None),
    dev_user: Optional[int] = Query(default=None),
) -> MiniAppUser:
    settings: Settings = get_settings()
    if x_telegram_init_data:
        try:
            return extract_user_from_init_data(x_telegram_init_data, settings.bot_token)
        except Exception as exc:
            raise HTTPException(status_code=401, detail=f"Invalid Telegram auth: {exc}") from exc

    client_host = request.client.host if request.client else ""
    # Block dev-auth bypass whenever request comes through a reverse proxy (X-Forwarded-For / X-Real-IP)
    if settings.allow_dev_auth and client_host in LOCAL_DEV_HOSTS and not is_proxied_request(request):
        uid = 100001
        if dev_user is not None:
            uid = int(dev_user)
        elif x_dev_user_id and x_dev_user_id.isdigit():
            uid = int(x_dev_user_id)
        if uid <= 0 or uid > 10**13:
            raise HTTPException(status_code=400, detail="Invalid dev user id")
        return MiniAppUser(tg_id=uid, username="dev_user", full_name="Dev Preview")

    raise HTTPException(status_code=401, detail="Telegram WebApp authentication required")
