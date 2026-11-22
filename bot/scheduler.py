"""Background scheduler: Daily Mix (09:00), Friday New Releases radar (12:00), tmp cleanup & DB backup."""

from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import get_settings
from bot.db import Database
from bot.delivery import deliver_track
from bot.i18n import t
from bot.net import set_batch_mode
from bot.recs import build_daily_mix, find_new_releases

log = logging.getLogger(__name__)


def _cleanup_stale_tmp(max_age_s: int = 6 * 3600) -> int:
    tmp = get_settings().tmp_dir
    if not tmp.is_dir():
        return 0
    cutoff = time.time() - max_age_s
    removed = 0
    for p in tmp.iterdir():
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed


def _backup_sqlite() -> Path | None:
    s = get_settings()
    if not s.db_path.is_file():
        return None
    bdir = s.data_dir / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    dest = bdir / f"music_bot-{datetime.now():%Y%m%d}.sqlite3"
    tmp = bdir / ".backup.tmp"
    src = sqlite3.connect(s.db_path)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    shutil.move(str(tmp), str(dest))
    for old in sorted(bdir.glob("music_bot-*.sqlite3"))[:-7]:
        old.unlink(missing_ok=True)
    return dest


async def _run_daily_mixes(bot: Bot, db: Database) -> None:
    users = await db.subscribed_users("daily_mix_enabled")
    tok = set_batch_mode(True)
    try:
        for u in users:
            uid = int(u["telegram_id"])
            lang = u.get("lang") or "ru"
            try:
                picks, tags = await build_daily_mix(db, uid, size=8)
                if not picks:
                    continue
                sub = f" ({', '.join(tags[:3])})" if tags else ""
                await bot.send_message(uid, t(lang, "mix_header", subtitle=sub), parse_mode="HTML")
                for p in picks:
                    try:
                        await deliver_track(
                            bot, db,
                            chat_id=uid, user_id=uid, lang=lang,
                            artist=p["artist"], title=p["title"], album=p.get("album", ""),
                            duration_s=p.get("duration_s", 0), cover_url=p.get("cover_url", ""),
                            catalog_ref=p.get("catalog_ref", ""),
                            record_event_kind="wave_hit",
                            is_admin=bool(u.get("is_admin")),
                        )
                        await asyncio.sleep(1.5)
                    except Exception as e:
                        log.debug("daily mix track failed for %s: %r", uid, e)
            except Exception as e:
                log.warning("daily mix failed for %s: %r", uid, e)
    finally:
        from bot.net import _is_batch

        _is_batch.reset(tok)


async def _run_weekly_releases(bot: Bot, db: Database) -> None:
    users = await db.subscribed_users("releases_enabled")
    for u in users:
        uid = int(u["telegram_id"])
        lang = u.get("lang") or "ru"
        try:
            rels = await find_new_releases(db, uid, days=14, only_unseen=True)
            if not rels:
                continue
            rows = [
                [
                    InlineKeyboardButton(
                        text=t(lang, "btn_get_release", artist=r.artist, title=r.title, date=r.release_date)[:62],
                        callback_data=f"rel:alb:{r.album_id}",
                    )
                ]
                for r in rels[:8]
            ]
            await bot.send_message(
                uid,
                t(lang, "releases_header"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            await db.mark_releases_seen(uid, [r.release_key for r in rels])
            await asyncio.sleep(1.0)
        except Exception as e:
            log.warning("release digest failed for %s: %r", uid, e)


async def scheduler_loop(bot: Bot, db: Database) -> None:
    tz = ZoneInfo(get_settings().timezone)
    last_mix_day = ""
    last_rel_week = ""
    last_housekeep_day = ""
    while True:
        try:
            now = datetime.now(tz)
            day_key = now.strftime("%Y-%m-%d")
            week_key = now.strftime("%Y-W%W")

            # Daily housekeeping & backup at 04:15
            if now.hour == 4 and now.minute >= 15 and last_housekeep_day != day_key:
                last_housekeep_day = day_key
                removed = await asyncio.to_thread(_cleanup_stale_tmp)
                pruned = await db.prune_delivered_messages(max_age_days=180)
                rec_pruned = await db.prune_wave_rec_meta(max_age_days=180)
                bpath = await asyncio.to_thread(_backup_sqlite)
                log.info(
                    "Housekeeping: tmp_removed=%s msgs_pruned=%s rec_pruned=%s backup=%s",
                    removed, pruned, rec_pruned, bpath,
                )

            # Daily Mix at 09:00
            if now.hour == 9 and last_mix_day != day_key:
                last_mix_day = day_key
                asyncio.create_task(_run_daily_mixes(bot, db))

            # Friday New Releases radar at 12:00 (weekday 4 == Friday)
            if now.weekday() == 4 and now.hour == 12 and last_rel_week != week_key:
                last_rel_week = week_key
                asyncio.create_task(_run_weekly_releases(bot, db))
        except Exception:
            log.exception("scheduler tick error")
        await asyncio.sleep(60)
