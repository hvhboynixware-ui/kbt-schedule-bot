# run.py
from __future__ import annotations

import argparse
import asyncio
import logging

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import get_settings
from bot.db import Database
from bot.handlers import about, admin, esports, notifications, schedule, start
from bot.middleware import BotSecurityMiddleware
from bot.services.notifier import NotifierService
from bot.services.sync import ScheduleSyncService
from webapp.api import create_web_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("kbt-bot")


async def main(web_only: bool = False) -> None:
    settings = get_settings()
    db = Database(settings.resolved_db_path, settings=settings)
    await db.init()

    sync_service = ScheduleSyncService(db, timezone_name=settings.timezone)

    bot: Bot | None = None
    dp: Dispatcher | None = None
    has_token = bool(settings.bot_token and ":" in settings.bot_token and not web_only)
    if has_token:
        bot = Bot(token=settings.bot_token)
        dp = Dispatcher(storage=MemoryStorage())
        sec_mw = BotSecurityMiddleware(limit=14, window_sec=10.0)
        dp.message.middleware(sec_mw)
        dp.callback_query.middleware(sec_mw)
        dp.include_router(start.router)
        dp.include_router(schedule.router)
        dp.include_router(notifications.router)
        dp.include_router(esports.router)
        dp.include_router(about.router)
        dp.include_router(admin.router)
    else:
        logger.warning("BOT_TOKEN не задан (или включён --web-only). Запуск только FastAPI Mini App + синхронизации расписания.")

    notifier = NotifierService(bot=bot, db=db, sync_service=sync_service, settings=settings)
    notifier.start()

    app = create_web_app(db=db, bot=bot)
    uv_config = uvicorn.Config(
        app=app,
        host=settings.web_host,
        port=settings.web_port,
        log_level="info",
    )
    server = uvicorn.Server(uv_config)

    tasks: list[asyncio.Task] = [asyncio.create_task(server.serve(), name="uvicorn")]
    if bot is not None and dp is not None:
        tasks.append(
            asyncio.create_task(
                dp.start_polling(
                    bot,
                    db=db,
                    settings=settings,
                    sync_service=sync_service,
                    handle_signals=False,
                ),
                name="aiogram-polling",
            )
        )

    try:
        await asyncio.gather(*tasks)
    finally:
        await notifier.stop()
        if bot is not None:
            await bot.session.close()
        await db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ГБПОУ КБТ Telegram Bot & Mini App")
    parser.add_argument("--web-only", action="store_true", help="Запустить только Mini App и парсер без Telegram-бота")
    args = parser.parse_args()
    try:
        asyncio.run(main(web_only=args.web_only))
    except KeyboardInterrupt:
        pass
