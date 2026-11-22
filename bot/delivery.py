"""Audio delivery to Telegram: shared Storage Channel (copyMessage) or direct file_id cache + reactions UI."""

from __future__ import annotations

import asyncio
import html
import json
import logging
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import get_settings
from bot.db import Database
from bot.i18n import t
from bot.matching import fingerprint
from bot.providers.pipeline import PreparedAudio, fetch_uncensored_track

log = logging.getLogger(__name__)


def track_keyboard(track_id: int, liked: bool = False) -> InlineKeyboardMarkup:
    heart = "❤️" if liked else "🤍"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=heart, callback_data=f"trk:like:{track_id}"),
                InlineKeyboardButton(text="👎", callback_data=f"trk:dislike:{track_id}"),
                InlineKeyboardButton(text="➕", callback_data=f"trk:add:{track_id}"),
                InlineKeyboardButton(text="🌊", callback_data=f"trk:wave:{track_id}"),
                InlineKeyboardButton(text="🔄", callback_data=f"trk:alt:{track_id}"),
            ]
        ]
    )


async def apply_track_like(
    db: Database,
    *,
    user_id: int,
    lang: str,
    row: dict[str, Any],
    liked: bool,
) -> bool:
    """Idempotently set track like/unlike state and keep ❤️ Favorites playlist synced. Returns True if changed."""
    fp = row["fingerprint"]
    currently_liked = await db.is_liked(user_id, fp)
    if currently_liked == liked:
        return False

    await db.add_event(
        user_id,
        fp,
        row["artist"],
        row["title"],
        "like" if liked else "unlike",
        catalog_ref=row.get("catalog_ref") or "",
    )
    fav_pl_id = await db.get_or_create_favorites_playlist(user_id, title=t(lang, "favorites_pl_title"))
    if liked:
        await db.add_track_to_playlist(
            fav_pl_id,
            artist=row["artist"],
            title=row["title"],
            album=row.get("album", ""),
            duration_s=int(row.get("duration_s") or 0),
            catalog_ref=row.get("catalog_ref", ""),
        )
    else:
        await db.remove_track_from_playlist(fav_pl_id, artist=row["artist"], title=row["title"])
    return True


async def apply_track_dislike(
    db: Database,
    *,
    user_id: int,
    lang: str,
    row: dict[str, Any],
) -> bool:
    """Idempotently record track dislike and remove it from ❤️ Favorites if present. Returns True if changed."""
    fp = row["fingerprint"]
    last_vote = await db.get_last_vote(user_id, fp)
    if last_vote == "dislike":
        return False

    await db.add_event(
        user_id,
        fp,
        row["artist"],
        row["title"],
        "dislike",
        catalog_ref=row.get("catalog_ref") or "",
    )
    if last_vote == "like":
        fav_pl_id = await db.get_or_create_favorites_playlist(user_id, title=t(lang, "favorites_pl_title"))
        await db.remove_track_from_playlist(fav_pl_id, artist=row["artist"], title=row["title"])
    return True


def format_caption(
    lang: str,
    artist: str,
    title: str,
    duration_s: int,
    bitrate_kbps: int,
    source: str,
    is_uncensored: bool,
) -> str:
    mins, secs = divmod(max(0, int(duration_s or 0)), 60)
    parts = [f"{mins}:{secs:02d}"]
    if bitrate_kbps:
        parts.append(f"{bitrate_kbps}k")
    if source:
        parts.append(source)
    badge = t(lang, "badge_uncensored") if is_uncensored else t(lang, "badge_standard")
    return t(
        lang,
        "caption_track",
        uncensored_badge=badge,
        artist=html.escape(artist),
        title=html.escape(title),
        meta=" • ".join(parts),
    )


async def _send_with_retry(coro_factory):
    for attempt in range(3):
        try:
            return await coro_factory()
        except TelegramRetryAfter as e:
            wait = min(int(e.retry_after) + 1, 30)
            log.warning("Telegram flood limit, sleeping %ss", wait)
            await asyncio.sleep(wait)
        except Exception:
            if attempt == 2:
                raise
            await asyncio.sleep(1.5)


async def deliver_track(
    bot: Bot,
    db: Database,
    *,
    chat_id: int,
    user_id: int,
    lang: str,
    artist: str,
    title: str,
    album: str = "",
    duration_s: int = 0,
    cover_url: str = "",
    catalog_ref: str = "",
    force_alt: bool = False,
    record_event_kind: str = "play",
    include_buttons: bool = True,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Deliver a track from Telegram cache or download uncensored original, cache it, and clean up tmp."""
    fp = fingerprint(artist, title)
    cached = await db.get_cached_track(fp)
    storage_chat_id = await db.get_storage_channel_id()

    # 1. Fast path: deliver from Telegram cache (zero CPU, zero disk, zero quota consumed!)
    if cached and not force_alt:
        track_id = int(cached["id"])
        liked = await db.is_liked(user_id, fp) if include_buttons else False
        kb = track_keyboard(track_id, liked=liked) if include_buttons else None
        cap = format_caption(
            lang,
            cached["artist"],
            cached["title"],
            cached["duration_s"],
            cached["bitrate_kbps"],
            cached["source"],
            bool(cached["is_uncensored"]),
        )
        sent_msg_id: int | None = None
        # Prefer copyMessage from storage channel (survives bot token migration!)
        if cached.get("storage_chat_id") and cached.get("storage_msg_id"):
            try:
                copied = await _send_with_retry(
                    lambda: bot.copy_message(
                        chat_id=chat_id,
                        from_chat_id=int(cached["storage_chat_id"]),
                        message_id=int(cached["storage_msg_id"]),
                        caption=cap,
                        parse_mode="HTML",
                        reply_markup=kb,
                    )
                )
                sent_msg_id = int(copied.message_id)
            except TelegramBadRequest as e:
                log.warning("storage copyMessage failed for track %s: %s", track_id, e)

        if sent_msg_id is None and cached.get("file_id"):
            try:
                sent_msg = await _send_with_retry(
                    lambda: bot.send_audio(
                        chat_id=chat_id,
                        audio=cached["file_id"],
                        caption=cap,
                        parse_mode="HTML",
                        reply_markup=kb,
                    )
                )
                sent_msg_id = int(sent_msg.message_id)
            except TelegramBadRequest as e:
                log.warning("cached file_id sendAudio failed for track %s: %s", track_id, e)

        if sent_msg_id is not None:
            await db.record_delivered_message(
                chat_id=chat_id,
                message_id=sent_msg_id,
                track_id=track_id,
                user_id=user_id,
                is_channel=(chat_id < 0),
            )
            await db.bump_cache_hit(track_id)
            if record_event_kind:
                await db.add_event(
                    user_id, fp, cached["artist"], cached["title"], record_event_kind,
                    catalog_ref=cached.get("catalog_ref") or "",
                )
            return cached

    # 2. Cache miss or forced alternative: check per-user hourly quota (admins & active supporters are exempt)
    s = get_settings()
    exempt = is_admin or await db.is_supporter(user_id)
    if not await db.check_and_record_quota(user_id, s.user_hourly_new_limit, is_admin=exempt):
        raise PermissionError(t(lang, "quota_exceeded", limit=s.user_hourly_new_limit))

    excluded_urls: set[str] = set()
    if cached and force_alt:
        try:
            excluded_urls.update(json.loads(cached.get("excluded_urls_json") or "[]"))
        except Exception:
            pass
        if cached.get("source_url"):
            excluded_urls.add(cached["source_url"])

    prep: PreparedAudio | None = None
    try:
        prep = await fetch_uncensored_track(
            artist,
            title,
            album=album,
            duration_s=duration_s or None,
            cover_url=cover_url,
            catalog_ref=catalog_ref,
            excluded_urls=excluded_urls,
        )
        cap = format_caption(
            lang, prep.artist, prep.title, prep.duration_s, prep.bitrate_kbps, prep.source, prep.is_uncensored
        )
        audio_input = FSInputFile(prep.file_path, filename=f"{prep.artist} - {prep.title}{prep.file_path.suffix}")
        thumb_input = FSInputFile(prep.thumb_path) if prep.thumb_path and prep.thumb_path.is_file() else None

        saved_storage_chat: int | None = None
        saved_storage_msg: int | None = None
        file_id = ""

        # Upload once to Storage Channel if configured, then copyMessage to user
        if storage_chat_id:
            try:
                st_msg = await _send_with_retry(
                    lambda: bot.send_audio(
                        chat_id=storage_chat_id,
                        audio=audio_input,
                        thumbnail=thumb_input,
                        performer=prep.artist,
                        title=prep.title,
                        duration=prep.duration_s or None,
                        caption=cap,
                        parse_mode="HTML",
                    )
                )
                saved_storage_chat = storage_chat_id
                saved_storage_msg = st_msg.message_id
                if st_msg.audio:
                    file_id = st_msg.audio.file_id
            except Exception as e:
                log.warning("storage channel upload failed (%s), falling back to direct send", e)

        row = await db.save_cached_track(
            fingerprint=prep.fingerprint,
            catalog_ref=prep.catalog_ref,
            artist=prep.artist,
            title=prep.title,
            album=prep.album,
            duration_s=prep.duration_s,
            bitrate_kbps=prep.bitrate_kbps,
            source=prep.source,
            source_url=prep.source_url,
            is_uncensored=prep.is_uncensored,
            file_id=file_id,
            storage_chat_id=saved_storage_chat,
            storage_msg_id=saved_storage_msg,
            cover_url=prep.cover_url,
            excluded_urls=sorted(excluded_urls),
        )
        track_id = int(row["id"])
        liked = await db.is_liked(user_id, prep.fingerprint) if include_buttons else False
        kb = track_keyboard(track_id, liked=liked) if include_buttons else None

        sent_msg_id: int | None = None
        if saved_storage_chat and saved_storage_msg:
            copied = await _send_with_retry(
                lambda: bot.copy_message(
                    chat_id=chat_id,
                    from_chat_id=saved_storage_chat,
                    message_id=saved_storage_msg,
                    caption=cap,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            )
            sent_msg_id = int(copied.message_id)
        else:
            msg = await _send_with_retry(
                lambda: bot.send_audio(
                    chat_id=chat_id,
                    audio=audio_input,
                    thumbnail=thumb_input,
                    performer=prep.artist,
                    title=prep.title,
                    duration=prep.duration_s or None,
                    caption=cap,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            )
            sent_msg_id = int(msg.message_id)
            if msg.audio and msg.audio.file_id:
                row = await db.save_cached_track(
                    fingerprint=prep.fingerprint,
                    catalog_ref=prep.catalog_ref,
                    artist=prep.artist,
                    title=prep.title,
                    album=prep.album,
                    duration_s=prep.duration_s,
                    bitrate_kbps=prep.bitrate_kbps,
                    source=prep.source,
                    source_url=prep.source_url,
                    is_uncensored=prep.is_uncensored,
                    file_id=msg.audio.file_id,
                    storage_chat_id=None,
                    storage_msg_id=None,
                    cover_url=prep.cover_url,
                    excluded_urls=sorted(excluded_urls),
                )

        if sent_msg_id is not None:
            await db.record_delivered_message(
                chat_id=chat_id,
                message_id=sent_msg_id,
                track_id=track_id,
                user_id=user_id,
                is_channel=(chat_id < 0),
            )
        if record_event_kind:
            await db.add_event(
                user_id, prep.fingerprint, prep.artist, prep.title, record_event_kind,
                catalog_ref=prep.catalog_ref,
            )
        return row
    finally:
        # Zero-Footprint: remove temporary audio & thumbnail immediately
        if prep is not None:
            prep.cleanup()
