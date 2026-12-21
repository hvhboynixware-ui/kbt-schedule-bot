# bot/config.py
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str = ""
    admin_ids: str = ""
    miniapp_url: str = ""
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    db_path: str = "data/kbt_bot.sqlite3"
    uploads_dir: str = "data/uploads"
    timezone: str = "Europe/Moscow"
    sync_interval_minutes: int = 15
    allow_dev_auth: bool = False

    pc_channel_title: str = "🔥 Сборка ПК — наш Telegram-канал"
    pc_channel_url: str = "https://t.me/your_pc_build_channel"
    esports_group_title: str = "🎮 КБТ ДВИЖУХА (Киберспорт)"
    esports_group_url: str = "https://t.me/your_kbt_esports_group"

    @property
    def admin_id_set(self) -> set[int]:
        res: set[int] = set()
        for part in (self.admin_ids or "").split(","):
            part = part.strip()
            if part.isdigit():
                res.add(int(part))
        return res

    @property
    def resolved_db_path(self) -> Path:
        p = Path(self.db_path)
        if not p.is_absolute():
            p = BASE_DIR / p
        return p

    @property
    def resolved_uploads_dir(self) -> Path:
        p = Path(self.uploads_dir)
        if not p.is_absolute():
            p = BASE_DIR / p
        return p

    @property
    def has_https_miniapp(self) -> bool:
        return (self.miniapp_url or "").strip().lower().startswith("https://")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
