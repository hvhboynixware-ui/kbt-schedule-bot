# webapp/security.py
from __future__ import annotations

import re
import struct
import time
import unicodedata
import uuid
from collections import deque
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_IMAGE_DIMENSION = 4096
SAFE_UPLOAD_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")
SAFE_AVATAR_URL_RE = re.compile(r"^/uploads/[a-f0-9]{32}\.(jpg|png|webp)$")

# Bidi override & ASCII control chars (keep \n and \t only when multiline=True)
_BIDI_AND_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_POLYGLOT_MARKERS = (b"<script", b"<svg", b"<?php", b"<html", b"javascript:")

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://telegram.org; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org;"
)

UPLOAD_CSP_POLICY = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox;"


def get_real_client_ip(request: Request) -> str:
    direct = request.client.host if request.client else "unknown"
    if direct in ("127.0.0.1", "::1", "localhost"):
        x_real = (request.headers.get("x-real-ip") or "").strip()
        if x_real:
            return x_real[:64]
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            return xff.split(",")[0].strip()[:64]
    return direct


def is_proxied_request(request: Request) -> bool:
    return bool(request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"))


def is_same_origin(request: Request) -> bool:
    """Block cross-origin state-changing requests (CSRF defense)."""
    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        # Non-browser clients or same-origin requests without Origin header; check Sec-Fetch-Site if present
        sfs = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sfs and sfs not in ("same-origin", "same-site", "none"):
            return False
        return True
    try:
        parsed = urlparse(origin)
        origin_host = parsed.netloc.lower()
    except Exception:
        return False
    req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
    if not req_host:
        return False
    return origin_host == req_host


def clean_user_text(value: str, multiline: bool = False, max_combining: int = 3) -> str:
    """Strip control chars, bidi spoofing, and Zalgo combining-mark floods."""
    if not value:
        return ""
    s = _BIDI_AND_CTRL_RE.sub("", value)
    if not multiline:
        s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    else:
        s = s.replace("\r\n", "\n").replace("\r", "\n")

    out: list[str] = []
    comb_run = 0
    for ch in s:
        if unicodedata.combining(ch):
            comb_run += 1
            if comb_run > max_combining:
                continue
        else:
            comb_run = 0
        out.append(ch)
    cleaned = "".join(out).strip()
    if not multiline:
        cleaned = re.sub(r" {2,}", " ", cleaned)
    else:
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


class SlidingWindowRateLimiter:
    def __init__(self, max_keys: int = 10000) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys
        self._last_gc = time.monotonic()

    def _gc(self, now: float, max_window: float = 600.0) -> None:
        if now - self._last_gc < 60.0 and len(self._hits) < self._max_keys:
            return
        self._last_gc = now
        cutoff = now - max_window
        dead = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
        for k in dead:
            self._hits.pop(k, None)
        # Hard cap protection against spoofed IP floods
        if len(self._hits) >= self._max_keys:
            for k in list(self._hits.keys())[: len(self._hits) // 4]:
                self._hits.pop(k, None)

    def check(self, key: str, limit: int, window_sec: int = 60) -> bool:
        now = time.monotonic()
        self._gc(now, max_window=max(600.0, float(window_sec)))
        dq = self._hits.get(key)
        if dq is None:
            dq = deque()
            self._hits[key] = dq
        cutoff = now - window_sec
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    i = 2
    n = len(data)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while i + 4 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            break
        if marker in sof_markers and seg_len >= 7:
            h, w = struct.unpack(">HH", data[i + 3 : i + 7])
            return w, h
        i += seg_len
    raise ValueError("Повреждённый JPEG-файл")


def _inspect_image(data: bytes) -> tuple[str, int, int]:
    if len(data) < 24:
        raise ValueError("Файл слишком мал или повреждён")
    head_lower = data[:2048].lower()
    for bad in _POLYGLOT_MARKERS:
        if bad in head_lower:
            raise ValueError("Обнаружено недопустимое содержимое в файле")

    # PNG: \x89PNG\r\n\x1a\n + len(4) + 'IHDR'(4) + width(4) + height(4)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if data[12:16] != b"IHDR":
            raise ValueError("Некорректный заголовок PNG")
        w, h = struct.unpack(">II", data[16:24])
        return ".png", w, h

    # JPEG
    if data[:3] == b"\xff\xd8\xff":
        w, h = _parse_jpeg_dimensions(data)
        return ".jpg", w, h

    # WEBP
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            return ".webp", w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L" and len(data) >= 25:
            b0, b1, b2, b3 = data[21:25]
            w = 1 + (((b1 & 0x3F) << 8) | b0)
            h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
            return ".webp", w, h
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return ".webp", w, h
        raise ValueError("Некорректный формат WEBP")

    raise ValueError("Разрешены только изображения PNG, JPEG или WEBP")


def validate_and_save_image(data: bytes, uploads_dir: Path) -> str:
    if not data:
        raise ValueError("Пустой файл")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Размер изображения превышает 2 МБ")

    ext, width, height = _inspect_image(data)
    if width <= 0 or height <= 0:
        raise ValueError("Некорректные размеры изображения")
    if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
        raise ValueError(f"Разрешение изображения слишком велико (макс. {MAX_IMAGE_DIMENSION}px)")

    uploads_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    target = uploads_dir / filename
    target.write_bytes(data)
    return f"/uploads/{filename}"


def remove_uploaded_image(avatar_url: str, uploads_dir: Path) -> None:
    val = (avatar_url or "").strip()
    if not SAFE_AVATAR_URL_RE.match(val):
        return
    fname = val.split("/")[-1]
    target = (uploads_dir / fname).resolve()
    root = uploads_dir.resolve()
    if str(target).startswith(str(root)) and target.is_file():
        try:
            target.unlink()
        except OSError:
            pass


def sanitize_external_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith(("https://", "http://")) and not any(c in u for c in ('"', "'", "<", ">", " ")):
        return u
    return ""


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.url.path.startswith("/uploads/"):
            response.headers["Content-Security-Policy"] = UPLOAD_CSP_POLICY
        else:
            response.headers.setdefault("Content-Security-Policy", CSP_POLICY)
        return response
