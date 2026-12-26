"""Background scheduler: Daily Mix (09:00), Friday New Releases radar (12:00), tmp cleanup & DB backup."""

from __future__ import annotations

import asyncio
import html
import logging
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot.app_api import refresh_daily_releases_cache
from bot.cards import fetch_covers_bulk, render_mix_card
from bot.config import get_settings
from bot.db import Database
from bot.delivery import deliver_track
from bot.handlers.wave import _RELEASE_FEED_CACHE, _cache_set, _render_release_slide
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
                sub = f" ({', '.join(tags[:4])})" if tags else ""
                cap = t(lang, "mix_header", subtitle=html.escape(sub))
                covers = await fetch_covers_bulk(
                    [p.get("cover_url", "") for p in picks if p.get("cover_url")], limit=4
                )
                try:
                    card_bytes = await asyncio.to_thread(
                        render_mix_card, picks, style_tags=tags, covers=covers, lang=lang
                    )
                    await bot.send_photo(
                        uid,
                        photo=BufferedInputFile(card_bytes, filename="daily_mix.jpg"),
                        caption=cap,
                        parse_mode="HTML",
                    )
                except Exception:
                    await bot.send_message(uid, cap, parse_mode="HTML")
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
            rels = await find_new_releases(db, uid, days=14, only_unseen=True, limit=20)
            if not rels:
                continue
            _cache_set(_RELEASE_FEED_CACHE, uid, (time.time(), rels))
            try:
                card_bytes, caption, kb = await _render_release_slide(lang, rels[0], 0, len(rels))
                await bot.send_photo(
                    uid,
                    photo=BufferedInputFile(card_bytes, filename="release_0.jpg"),
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            except Exception:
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
    last_app_rel_day = ""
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

            # Daily iOS New Releases cache pre-warm at 07:30
            if now.hour == 7 and now.minute >= 30 and last_app_rel_day != day_key:
                last_app_rel_day = day_key
                try:
                    cur_u = await db.conn.execute("SELECT DISTINCT user_id FROM app_sessions WHERE revoked = 0")
                    app_uids = [int(r[0]) for r in await cur_u.fetchall()]
                    for uid in app_uids:
                        try:
                            await refresh_daily_releases_cache(db, uid)
                        except Exception as e:
                            log.debug("daily app releases refresh skipped for %s: %r", uid, e)
                        await asyncio.sleep(1.0)
                except Exception as e:
                    log.debug("daily app releases query skipped: %r", e)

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
