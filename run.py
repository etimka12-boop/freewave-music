"""Main entry point for FreeWave Telegram Bot."""

from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode

from bot.branding import apply_bot_branding, generate_avatar
from bot.config import get_settings
from bot.db import Database
from bot.http_api import start_http_api
from bot.handlers import admin, donate, imports, inline, search, start, wave
from bot.handlers.middleware import AccessMiddleware
from bot.net import http_hub
from bot.scheduler import scheduler_loop

log = logging.getLogger("music_bot")


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


async def main() -> None:
    s = get_settings()
    _setup_logging(s.log_level)

    s.tmp_dir.mkdir(parents=True, exist_ok=True)
    s.assets_dir.mkdir(parents=True, exist_ok=True)
    # Clean any leftover temp files from an interrupted previous run (Zero-Footprint)
    for orphan in s.tmp_dir.iterdir():
        if orphan.is_file():
            orphan.unlink(missing_ok=True)
    if not (s.assets_dir / "avatar.png").is_file():
        generate_avatar()

    db = Database(s.db_path)
    await db.connect()
    http_hub.start()

    session = AiohttpSession(proxy=s.proxy_url or None, timeout=90)
    bot = Bot(
        token=s.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    dp = Dispatcher()
    dp["db"] = db
    mw = AccessMiddleware(db)
    dp.message.middleware(mw)
    dp.callback_query.middleware(mw)
    dp.inline_query.middleware(mw)

    # Order matters: admin & start -> donate -> wave -> inline -> imports -> search (fallback free text)
    dp.include_routers(
        start.router,
        admin.router,
        donate.router,
        wave.router,
        inline.router,
        imports.router,
        search.router,
    )

    # Apply RU/EN bot profile name, descriptions, and command menus automatically
    await apply_bot_branding(bot)

    sched_task = asyncio.create_task(scheduler_loop(bot, db), name="music_scheduler")
    api_runner = await start_http_api(bot, db)
    log.info("FreeWave bot started (proxy=%s, data_dir=%s)", s.proxy_url, s.data_dir)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        sched_task.cancel()
        if api_runner:
            await api_runner.cleanup()
        await http_hub.close()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
