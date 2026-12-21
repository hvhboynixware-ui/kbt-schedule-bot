# webapp/api.py
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from bot.config import Settings, get_settings
from bot.db import Database
from bot.services.bells import BELLS_MONDAY_FIRST, BELLS_SATURDAY, BELLS_WEEKDAY, time_to_minutes
from webapp.auth import MiniAppUser, get_current_user
from webapp.security import (
    MAX_IMAGE_BYTES,
    SAFE_AVATAR_URL_RE,
    SAFE_UPLOAD_FILENAME_RE,
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    clean_user_text,
    get_real_client_ip,
    is_same_origin,
    remove_uploaded_image,
    sanitize_external_url,
    validate_and_save_image,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

api_router = APIRouter(prefix="/api")

MAX_TEAMS_PER_CAPTAIN = 3
MAX_PENDING_APPS_PER_USER = 10
PUBLIC_SETTINGS_KEYS = {
    "about_title",
    "about_text",
    "about_pc_channel_title",
    "about_pc_channel_url",
    "esports_title",
    "esports_text",
    "esports_group_title",
    "esports_group_url",
}


class ProfileUpdateIn(BaseModel):
    role: str = Field(pattern="^(student|teacher)$")
    campus: str = Field(pattern="^(it|economy|both)$")
    group_name: str = Field(default="", max_length=60)
    teacher_key: str = Field(default="", max_length=80)
    teacher_display: str = Field(default="", max_length=80)


class NotificationsUpdateIn(BaseModel):
    morning_enabled: bool
    morning_time: str = Field(pattern=r"^([01]?\d|2[0-3]):[0-5]\d$")
    evening_enabled: bool = False
    evening_time: str = Field(default="20:00", pattern=r"^([01]?\d|2[0-3]):[0-5]\d$")
    next_lesson_enabled: bool
    before_each_min: int = Field(default=0, ge=0, le=60)
    first_lesson_alert_min: int = Field(ge=0, le=120)
    changes_enabled: bool
    notify_empty_morning: bool


class PlayerUpsertIn(BaseModel):
    game_id: int = Field(ge=1)
    nickname: str = Field(min_length=2, max_length=60)
    rank_text: str = Field(default="", max_length=80)
    role_text: str = Field(default="", max_length=80)
    bio: str = Field(default="", max_length=400)
    contact: str = Field(default="", max_length=100)
    looking_for_team: bool = True
    availability_status: Optional[str] = Field(default=None, pattern="^(looking|standin|not_looking)$")


class PlayerStatusIn(BaseModel):
    availability_status: str = Field(pattern="^(looking|standin|not_looking)$")


class TeamCreateIn(BaseModel):
    game_id: int = Field(ge=1)
    name: str = Field(min_length=2, max_length=60)
    tag: str = Field(default="", max_length=16)
    description: str = Field(default="", max_length=400)
    needed_roles: str = Field(default="", max_length=120)
    max_members: int = Field(default=5, ge=1, le=20)
    contact: str = Field(default="", max_length=100)
    avatar_url: str = Field(default="", max_length=120)
    captain_nickname: str = Field(default="", max_length=60)


class TeamUpdateIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    tag: str = Field(default="", max_length=16)
    description: str = Field(default="", max_length=400)
    needed_roles: str = Field(default="", max_length=120)
    max_members: int = Field(default=5, ge=1, le=20)
    contact: str = Field(default="", max_length=100)
    avatar_url: str = Field(default="", max_length=120)


class ApplicationIn(BaseModel):
    message: str = Field(default="", max_length=300)


class DecisionIn(BaseModel):
    accept: bool


class TeamRecruitingIn(BaseModel):
    is_recruiting: bool


class AdminTtlIn(BaseModel):
    days: int = Field(ge=0, le=365)


class AdminCleanupIn(BaseModel):
    days: int = Field(ge=1, le=365)


class AdminAnnounceIn(BaseModel):
    audience: str = Field(default="all", pattern="^(all|it|economy|student|teacher)$")
    text: str = Field(min_length=2, max_length=3500)
    add_header: bool = True
    pin: bool = False
    silent: bool = False
    button_title: str = Field(default="", max_length=48)
    button_url: str = Field(default="", max_length=300)


def _require_admin(auth: MiniAppUser) -> None:
    settings: Settings = get_settings()
    if auth.tg_id not in settings.admin_id_set:
        raise HTTPException(status_code=403, detail="Доступ только для администратора")


def _get_db(request: Request) -> Database:
    return request.app.state.db


def _get_bot(request: Request) -> Optional[Bot]:
    return getattr(request.app.state, "bot", None)


def _check_user_write_limit(request: Request, tg_id: int, scope: str = "write", limit: int = 20, window: int = 60) -> None:
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    if not limiter.check(f"uid:{tg_id}:{scope}", limit=limit, window_sec=window):
        raise HTTPException(status_code=429, detail="Слишком много действий. Подожди немного.")


def _validate_avatar_url(avatar_url: str) -> str:
    val = (avatar_url or "").strip()
    if not val:
        return ""
    if not SAFE_AVATAR_URL_RE.match(val):
        raise HTTPException(status_code=400, detail="Некорректный путь к изображению команды")
    return val


def _sanitize_public_player(p: dict[str, Any], me_tg_id: int) -> dict[str, Any]:
    out = dict(p)
    out["is_me"] = out.get("tg_id") == me_tg_id
    out.pop("tg_id", None)
    return out


def _sanitize_public_team(t: dict[str, Any], me_tg_id: int) -> dict[str, Any]:
    out = dict(t)
    out["is_captain"] = out.get("captain_tg_id") == me_tg_id
    members = []
    is_member = False
    for m in out.get("members", []):
        if m.get("tg_id") == me_tg_id:
            is_member = True
        mc = dict(m)
        mc.pop("tg_id", None)
        members.append(mc)
    out["members"] = members
    out["is_member"] = is_member
    out.pop("captain_tg_id", None)
    return out


def _sanitize_application(a: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    out.pop("applicant_tg_id", None)
    out.pop("captain_tg_id", None)
    return out


def _public_settings(cfg: dict[str, str]) -> dict[str, str]:
    out = {k: cfg.get(k, "") for k in PUBLIC_SETTINGS_KEYS}
    out["about_pc_channel_url"] = sanitize_external_url(out.get("about_pc_channel_url", ""))
    out["esports_group_url"] = sanitize_external_url(out.get("esports_group_url", ""))
    return out


@api_router.get("/bootstrap")
async def bootstrap(
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    db = _get_db(request)
    settings: Settings = get_settings()
    user = await db.upsert_user(
        auth.tg_id,
        username=clean_user_text(auth.username),
        full_name=clean_user_text(auth.full_name),
    )
    cfg = await db.get_all_settings()
    games = await db.list_games(active_only=True)
    dates = await db.list_available_dates(campus="both", limit=10)
    return {
        "user": user,
        "is_admin": auth.tg_id in settings.admin_id_set,
        "games": games,
        "dates": dates,
        "settings": _public_settings(cfg),
        "campuses": [
            {"id": "it", "name": "Корпус 1905 года", "url": "https://raspmoskbt.ru"},
            {"id": "economy", "name": "Корпус Авиамоторная", "url": "https://kbteconomy.ru"},
        ],
    }


@api_router.post("/profile")
async def update_profile(
    payload: ProfileUpdateIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    user = await db.upsert_user(
        auth.tg_id,
        username=clean_user_text(auth.username),
        full_name=clean_user_text(auth.full_name),
        role=payload.role,
        campus=payload.campus,
        group_name=clean_user_text(payload.group_name),
        teacher_key=clean_user_text(payload.teacher_key),
        teacher_display=clean_user_text(payload.teacher_display),
    )
    return {"user": user}


@api_router.get("/directory")
async def directory(
    request: Request,
    campus: str = Query(default="it", pattern="^(it|economy|both)$"),
    auth: MiniAppUser = Depends(get_current_user),
):
    db = _get_db(request)
    groups = await db.list_groups(campus if campus in ("it", "economy") else "it")
    teachers = await db.list_teachers(campus)
    return {"groups": groups, "teachers": teachers}


@api_router.get("/schedule")
async def get_schedule(
    request: Request,
    date_iso: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    campus: Optional[str] = Query(default=None, pattern="^(it|economy|both)$"),
    mode: Optional[str] = Query(default=None, pattern="^(student|teacher)$"),
    target: Optional[str] = Query(default=None, max_length=80),
    auth: MiniAppUser = Depends(get_current_user),
):
    db = _get_db(request)
    settings: Settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    now_dt = datetime.now(tz)
    today_iso = now_dt.date().isoformat()
    user = await db.upsert_user(auth.tg_id, username=clean_user_text(auth.username), full_name=clean_user_text(auth.full_name))

    use_mode = mode or user["role"]
    use_campus = campus or user["campus"]
    use_target = clean_user_text(target) if target else (user["teacher_key"] if use_mode == "teacher" else user["group_name"])
    dates = await db.list_available_dates(campus=use_campus, limit=10)
    use_date = date_iso or (today_iso if any(d["date_iso"] == today_iso for d in dates) else (dates[0]["date_iso"] if dates else today_iso))

    if use_mode == "teacher" and use_target:
        raw_lessons = await db.get_teacher_lessons(use_target, use_date, use_campus)
    elif use_mode == "student" and use_target:
        c = use_campus if use_campus in ("it", "economy") else "it"
        raw_lessons = await db.get_student_lessons(c, use_date, use_target)
    else:
        raw_lessons = []

    now_min = now_dt.hour * 60 + now_dt.minute
    is_today = use_date == today_iso
    enriched: list[dict[str, Any]] = []
    current_idx: Optional[int] = None
    next_idx: Optional[int] = None

    for idx, l in enumerate(raw_lessons):
        s_min = time_to_minutes(l["start_time"])
        e_min = time_to_minutes(l["end_time"])
        status = "upcoming"
        progress = 0
        rem_min = 0
        if is_today:
            if now_min >= e_min:
                status = "done"
                progress = 100
            elif s_min <= now_min < e_min:
                status = "current"
                total = max(1, e_min - s_min)
                progress = min(100, max(0, int(((now_min - s_min) / total) * 100)))
                rem_min = e_min - now_min
                current_idx = idx
            else:
                if next_idx is None:
                    next_idx = idx
                rem_min = s_min - now_min
        enriched.append(
            {
                **l,
                "status": status,
                "progress_pct": progress,
                "minutes_left": rem_min,
            }
        )

    return {
        "date_iso": use_date,
        "is_today": is_today,
        "mode": use_mode,
        "campus": use_campus,
        "target": use_target,
        "lessons": enriched,
        "dates": dates,
        "current_idx": current_idx,
        "next_idx": next_idx,
        "live_summary": (
            f"Сейчас идёт {enriched[current_idx]['pair_num']} пара — до конца {enriched[current_idx]['minutes_left']} мин"
            if current_idx is not None
            else (
                f"Сейчас перемена — через {enriched[next_idx]['minutes_left']} мин {enriched[next_idx]['pair_num']} пара"
                if next_idx is not None
                else ""
            )
        ),
        "bells": {
            "weekday": BELLS_WEEKDAY,
            "monday_first": BELLS_MONDAY_FIRST,
            "saturday": BELLS_SATURDAY,
        },
    }


@api_router.get("/notifications")
async def get_notifications(
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    db = _get_db(request)
    user = await db.upsert_user(auth.tg_id, username=clean_user_text(auth.username), full_name=clean_user_text(auth.full_name))
    return {
        "morning_enabled": bool(user["morning_enabled"]),
        "morning_time": user["morning_time"],
        "evening_enabled": bool(user.get("evening_enabled", 0)),
        "evening_time": user.get("evening_time", "20:00"),
        "next_lesson_enabled": bool(user["next_lesson_enabled"]),
        "before_each_min": int(user.get("before_each_min", 0)),
        "first_lesson_alert_min": int(user["first_lesson_alert_min"]),
        "changes_enabled": bool(user["changes_enabled"]),
        "notify_empty_morning": bool(user["notify_empty_morning"]),
    }


@api_router.put("/notifications")
async def put_notifications(
    payload: NotificationsUpdateIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    h, m = map(int, payload.morning_time.split(":"))
    hm = f"{h:02d}:{m:02d}"
    eh, em = map(int, payload.evening_time.split(":"))
    ehm = f"{eh:02d}:{em:02d}"
    user = await db.upsert_user(
        auth.tg_id,
        morning_enabled=int(payload.morning_enabled),
        morning_time=hm,
        evening_enabled=int(payload.evening_enabled),
        evening_time=ehm,
        next_lesson_enabled=int(payload.next_lesson_enabled),
        before_each_min=payload.before_each_min,
        first_lesson_alert_min=payload.first_lesson_alert_min,
        changes_enabled=int(payload.changes_enabled),
        notify_empty_morning=int(payload.notify_empty_morning),
    )
    return {"ok": True, "user": user}


@api_router.post("/uploads/team-avatar")
async def upload_team_avatar(
    request: Request,
    file: UploadFile = File(...),
    auth: MiniAppUser = Depends(get_current_user),
):
    # Strict upload rate limit: max 6 image uploads per 10 minutes per user (disk-fill DoS defense)
    _check_user_write_limit(request, auth.tg_id, scope="upload", limit=6, window=600)
    settings: Settings = get_settings()
    data = await file.read(MAX_IMAGE_BYTES + 1)
    try:
        avatar_url = validate_and_save_image(data, settings.resolved_uploads_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"avatar_url": avatar_url}


@api_router.get("/esports/overview")
async def esports_overview(
    request: Request,
    game_id: Optional[int] = Query(default=None, ge=1),
    availability_status: Optional[str] = Query(default=None, pattern="^(looking|standin|not_looking)$"),
    search: Optional[str] = Query(default=None, max_length=80),
    only_open: bool = Query(default=False),
    auth: MiniAppUser = Depends(get_current_user),
):
    db = _get_db(request)
    cfg = await db.get_all_settings()
    games = await db.list_games(active_only=True)
    q_clean = clean_user_text(search) if search else None
    teams_raw = await db.list_teams(
        game_id=game_id,
        status="approved",
        search=q_clean,
        only_open=only_open,
    )
    players_raw = await db.list_players(
        game_id=game_id,
        status="approved",
        availability_status=availability_status,
        search=q_clean,
    )
    my_profiles = await db.list_players(status=None, tg_id=auth.tg_id)
    my_teams = await db.list_teams(status=None, captain_tg_id=auth.tg_id)
    incoming_apps = await db.list_applications_for_captain(auth.tg_id, status="pending")
    outgoing_apps = await db.list_outgoing_applications(auth.tg_id)
    ttl_raw = cfg.get("esports_inactive_days", "30")
    return {
        "settings": {
            "title": cfg.get("esports_title", "КБТ ДВИЖУХА · Киберспорт"),
            "text": cfg.get("esports_text", ""),
            "group_title": cfg.get("esports_group_title", "КБТ ДВИЖУХА (Киберспорт)"),
            "group_url": sanitize_external_url(cfg.get("esports_group_url", "")),
            "inactive_days_ttl": int(ttl_raw) if ttl_raw.isdigit() else 30,
        },
        "games": games,
        "teams": [_sanitize_public_team(t, auth.tg_id) for t in teams_raw],
        "players": [_sanitize_public_player(p, auth.tg_id) for p in players_raw],
        "my_profiles": [_sanitize_public_player(p, auth.tg_id) for p in my_profiles],
        "my_teams": [_sanitize_public_team(t, auth.tg_id) for t in my_teams],
        "incoming_applications": [_sanitize_application(a) for a in incoming_apps],
        "outgoing_applications": [_sanitize_application(a) for a in outgoing_apps],
    }


@api_router.post("/esports/players")
async def upsert_player(
    payload: PlayerUpsertIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    if not await db.is_active_game(payload.game_id):
        raise HTTPException(status_code=400, detail="Дисциплина не найдена или отключена")
    nickname = clean_user_text(payload.nickname)
    if len(nickname) < 2:
        raise HTTPException(status_code=400, detail="Никнейм слишком короткий")
    user = await db.upsert_user(auth.tg_id, username=clean_user_text(auth.username), full_name=clean_user_text(auth.full_name))
    contact = clean_user_text(payload.contact) or (f"@{user['username']}" if user.get("username") else "")
    profile = await db.upsert_player_profile(
        tg_id=auth.tg_id,
        game_id=payload.game_id,
        nickname=nickname,
        rank_text=clean_user_text(payload.rank_text),
        role_text=clean_user_text(payload.role_text),
        bio=clean_user_text(payload.bio, multiline=True),
        contact=contact,
        looking_for_team=payload.looking_for_team,
        availability_status=payload.availability_status,
    )
    return {"profile": _sanitize_public_player(profile, auth.tg_id)}


@api_router.patch("/esports/players/{player_id}/status")
async def patch_player_status(
    player_id: int,
    payload: PlayerStatusIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    updated = await db.update_player_status(player_id, auth.tg_id, payload.availability_status)
    if not updated:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    return {"profile": _sanitize_public_player(updated, auth.tg_id)}


@api_router.post("/esports/players/{player_id}/bump")
async def bump_player_activity(
    player_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    ok = await db.bump_player(player_id, auth.tg_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    return {"ok": True}


@api_router.delete("/esports/players/{player_id}")
async def remove_player(
    player_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    ok = await db.delete_player(player_id, tg_id=auth.tg_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    return {"ok": True}


@api_router.post("/esports/teams")
async def create_team(
    payload: TeamCreateIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    if not await db.is_active_game(payload.game_id):
        raise HTTPException(status_code=400, detail="Дисциплина не найдена или отключена")
    if await db.count_teams_by_captain(auth.tg_id) >= MAX_TEAMS_PER_CAPTAIN:
        raise HTTPException(status_code=400, detail=f"Можно создать не более {MAX_TEAMS_PER_CAPTAIN} команд")
    name = clean_user_text(payload.name)
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Название команды слишком короткое")
    avatar_url = _validate_avatar_url(payload.avatar_url)
    user = await db.upsert_user(auth.tg_id, username=clean_user_text(auth.username), full_name=clean_user_text(auth.full_name))
    contact = clean_user_text(payload.contact) or (f"@{user['username']}" if user.get("username") else "")
    cap_nick = clean_user_text(payload.captain_nickname) or clean_user_text(auth.username) or clean_user_text(auth.full_name) or "Капитан"
    team = await db.create_team(
        captain_tg_id=auth.tg_id,
        game_id=payload.game_id,
        name=name,
        tag=clean_user_text(payload.tag),
        description=clean_user_text(payload.description, multiline=True),
        needed_roles=clean_user_text(payload.needed_roles),
        max_members=payload.max_members,
        contact=contact,
        avatar_url=avatar_url,
        captain_nickname=cap_nick,
    )
    return {"team": _sanitize_public_team(team, auth.tg_id)}


@api_router.put("/esports/teams/{team_id}")
async def update_team(
    team_id: int,
    payload: TeamUpdateIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    settings: Settings = get_settings()
    name = clean_user_text(payload.name)
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Название команды слишком короткое")
    avatar_url = _validate_avatar_url(payload.avatar_url)
    existing = await db.get_team(team_id)
    if not existing or existing.get("captain_tg_id") != auth.tg_id:
        raise HTTPException(status_code=404, detail="Команда не найдена или нет прав")
    old_avatar = existing.get("avatar_url") or ""
    team = await db.update_team(
        team_id=team_id,
        captain_tg_id=auth.tg_id,
        name=name,
        tag=clean_user_text(payload.tag),
        description=clean_user_text(payload.description, multiline=True),
        needed_roles=clean_user_text(payload.needed_roles),
        max_members=payload.max_members,
        contact=clean_user_text(payload.contact),
        avatar_url=avatar_url,
    )
    if not team:
        raise HTTPException(status_code=404, detail="Команда не найдена или нет прав")
    if old_avatar and old_avatar != avatar_url:
        remove_uploaded_image(old_avatar, settings.resolved_uploads_dir)
    return {"team": _sanitize_public_team(team, auth.tg_id)}


@api_router.patch("/esports/teams/{team_id}/recruiting")
async def patch_team_recruiting(
    team_id: int,
    payload: TeamRecruitingIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    try:
        updated = await db.set_team_recruiting(team_id, auth.tg_id, payload.is_recruiting)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Команда не найдена")
    return {"team": _sanitize_public_team(updated, auth.tg_id)}


@api_router.post("/esports/teams/{team_id}/bump")
async def bump_team_activity(
    team_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    ok = await db.bump_team(team_id, auth.tg_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Команда не найдена")
    return {"ok": True}


@api_router.delete("/esports/teams/{team_id}/members/{member_id}")
async def remove_team_member(
    team_id: int,
    member_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    updated = await db.kick_team_member(team_id, auth.tg_id, member_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Команда не найдена")
    return {"team": _sanitize_public_team(updated, auth.tg_id)}


@api_router.delete("/esports/teams/{team_id}")
async def remove_team(
    team_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    settings: Settings = get_settings()
    existing = await db.get_team(team_id)
    ok = await db.delete_team(team_id, captain_tg_id=auth.tg_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Команда не найдена")
    if existing and existing.get("avatar_url"):
        remove_uploaded_image(existing["avatar_url"], settings.resolved_uploads_dir)
    return {"ok": True}


@api_router.post("/esports/teams/{team_id}/apply")
async def apply_to_team(
    team_id: int,
    payload: ApplicationIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id, scope="apply", limit=8, window=60)
    db = _get_db(request)
    bot = _get_bot(request)
    if await db.count_pending_apps_by_user(auth.tg_id) >= MAX_PENDING_APPS_PER_USER:
        raise HTTPException(status_code=400, detail="Слишком много активных заявок")
    clean_msg = clean_user_text(payload.message, multiline=True)
    try:
        app = await db.create_application(team_id, auth.tg_id, clean_msg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if bot is not None:
        nick = app.get("player_nickname") or app.get("applicant_username") or app.get("applicant_full_name") or str(auth.tg_id)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Принять", callback_data=f"esp:app_ok:{app['id']}"),
                    InlineKeyboardButton(text="❌ Отклонить", callback_data=f"esp:app_no:{app['id']}"),
                ]
            ]
        )
        try:
            await bot.send_message(
                app["captain_tg_id"],
                f"📩 <b>Новая заявка в команду {html.escape(app['team_name'])}</b> ({html.escape(app['game_name'])})\n"
                f"Игрок: <b>{html.escape(nick)}</b>\n"
                f"Сообщение: {html.escape(app.get('message') or '—')}",
                reply_markup=kb,
                parse_mode="HTML",
            )
        except Exception:
            pass

    return {"application": _sanitize_application(app)}


@api_router.post("/esports/applications/{app_id}/decide")
async def decide_app(
    app_id: int,
    payload: DecisionIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    bot = _get_bot(request)
    try:
        updated = await db.decide_application(app_id, auth.tg_id, payload.accept)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if bot is not None:
        msg = (
            f"🎉 Твоя заявка в команду <b>{html.escape(updated['team_name'])}</b> принята!"
            if payload.accept
            else f"😔 Твоя заявка в команду <b>{html.escape(updated['team_name'])}</b> отклонена."
        )
        try:
            await bot.send_message(updated["applicant_tg_id"], msg, parse_mode="HTML")
        except Exception:
            pass

    return {"application": _sanitize_application(updated)}


@api_router.get("/admin/esports")
async def admin_esports_list(
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _require_admin(auth)
    db = _get_db(request)
    ttl_raw = await db.get_setting("esports_inactive_days", "30")
    players = await db.list_players(status=None)
    teams = await db.list_teams(status=None)
    return {
        "inactive_days_ttl": int(ttl_raw) if ttl_raw.isdigit() else 30,
        "players": [_sanitize_public_player(p, auth.tg_id) for p in players],
        "teams": [_sanitize_public_team(t, auth.tg_id) for t in teams],
    }


@api_router.post("/admin/esports/ttl")
async def admin_set_ttl(
    payload: AdminTtlIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _require_admin(auth)
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    await db.set_setting("esports_inactive_days", str(payload.days))
    return {"ok": True, "inactive_days_ttl": payload.days}


@api_router.post("/admin/esports/cleanup")
async def admin_cleanup_inactive(
    payload: AdminCleanupIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _require_admin(auth)
    _check_user_write_limit(request, auth.tg_id)
    db = _get_db(request)
    settings: Settings = get_settings()
    res = await db.cleanup_inactive_esports(payload.days)
    for av in res.get("avatars", []):
        remove_uploaded_image(av, settings.resolved_uploads_dir)
    return {
        "ok": True,
        "players_deleted": res["players_deleted"],
        "teams_deleted": res["teams_deleted"],
    }


@api_router.delete("/admin/esports/players/{player_id}")
async def admin_delete_player(
    player_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _require_admin(auth)
    db = _get_db(request)
    ok = await db.delete_player(player_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Анкета не найдена")
    return {"ok": True}


@api_router.delete("/admin/esports/teams/{team_id}")
async def admin_delete_team(
    team_id: int,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _require_admin(auth)
    db = _get_db(request)
    settings: Settings = get_settings()
    existing = await db.get_team(team_id)
    ok = await db.delete_team(team_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Команда не найдена")
    if existing and existing.get("avatar_url"):
        remove_uploaded_image(existing["avatar_url"], settings.resolved_uploads_dir)
    return {"ok": True}


@api_router.post("/admin/announce")
async def admin_send_announcement(
    payload: AdminAnnounceIn,
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    _require_admin(auth)
    _check_user_write_limit(request, auth.tg_id, scope="announce", limit=5, window=60)
    bot = _get_bot(request)
    if bot is None:
        raise HTTPException(status_code=503, detail="Telegram-бот не подключён (режим web-only)")

    cleaned_text = clean_user_text(payload.text, multiline=True)
    if len(cleaned_text) < 2:
        raise HTTPException(status_code=400, detail="Текст анонса слишком короткий")

    btn_title = clean_user_text(payload.button_title)
    btn_url = ""
    if payload.button_url.strip():
        btn_url = sanitize_external_url(payload.button_url)
        if not btn_url:
            raise HTTPException(status_code=400, detail="Ссылка кнопки должна начинаться с https:// или http://")
        if not btn_title:
            btn_title = "Открыть ссылку"

    from bot.handlers.admin import deliver_announcement

    db = _get_db(request)
    targets = await db.list_broadcast_targets(payload.audience)
    stats = await deliver_announcement(
        bot,
        targets,
        text=cleaned_text,
        add_header=payload.add_header,
        pin=payload.pin,
        silent=payload.silent,
        btn_title=btn_title,
        btn_url=btn_url,
    )
    return {"success": True, **stats}


@api_router.get("/about")
async def about_info(
    request: Request,
    auth: MiniAppUser = Depends(get_current_user),
):
    db = _get_db(request)
    cfg = await db.get_all_settings()
    return {
        "title": cfg.get("about_title", "О проекте и сборке ПК"),
        "text": cfg.get("about_text", ""),
        "pc_channel_title": cfg.get("about_pc_channel_title", "Сборка ПК — наш Telegram-канал"),
        "pc_channel_url": sanitize_external_url(cfg.get("about_pc_channel_url", "")),
        "hub_modules": [
            {
                "id": "pc_builds",
                "title": "Сборки ПК и подбор железа",
                "status": "Активно",
                "description": "Разборы комплектующих, готовые конфигурации под любой бюджет и помощь с апгрейдом в нашем канале.",
            },
            {
                "id": "dating",
                "title": "Знакомства и нетворкинг КБТ",
                "status": "Скоро",
                "description": "Анкеты студентов по интересам, поиск напарников на хакатоны, проекты и совместные активности.",
            },
        ],
    }


def create_web_app(db: Database, bot: Optional[Bot] = None) -> FastAPI:
    settings: Settings = get_settings()
    docs_url = "/docs" if settings.allow_dev_auth else None
    redoc_url = "/redoc" if settings.allow_dev_auth else None
    openapi_url = "/openapi.json" if settings.allow_dev_auth else None

    app = FastAPI(
        title="KBT College Bot & Mini App",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
    )
    app.state.db = db
    app.state.bot = bot
    app.state.rate_limiter = SlidingWindowRateLimiter()

    app.add_middleware(SecurityHeadersMiddleware)

    @app.middleware("http")
    async def security_and_rate_limit_middleware(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            is_write = request.method in ("POST", "PUT", "PATCH", "DELETE")
            if is_write and not is_same_origin(request):
                return JSONResponse(status_code=403, content={"detail": "Cross-origin запрос отклонён"})
            client_ip = get_real_client_ip(request)
            limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
            limit = 40 if is_write else 150
            if not limiter.check(f"ip:{client_ip}:{is_write}", limit=limit, window_sec=60):
                return JSONResponse(status_code=429, content={"detail": "Слишком много запросов. Подожди немного."})
        return await call_next(request)

    app.include_router(api_router)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/uploads/{filename}")
    async def serve_upload(filename: str):
        if not SAFE_UPLOAD_FILENAME_RE.match(filename):
            raise HTTPException(status_code=404, detail="Not found")
        target = (settings.resolved_uploads_dir / filename).resolve()
        uploads_root = settings.resolved_uploads_dir.resolve()
        if not str(target).startswith(str(uploads_root)) or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(
            target,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "public, max-age=86400",
            },
        )

    @app.get("/")
    async def index():
        return FileResponse(
            STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )

    return app
