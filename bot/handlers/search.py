"""Track search handler and audio message inline reactions (❤️ / 👎 / 🌊 / 🔄)."""

from __future__ import annotations

import asyncio
import html
import logging
import secrets
import time
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageReactionCountUpdated,
    MessageReactionUpdated,
    ReactionTypeEmoji,
)

from bot.catalog import CatalogTrack, deezer_search_tracks
from bot.config import get_settings
from bot.db import Database
from bot.delivery import apply_track_dislike, apply_track_like, deliver_track, track_keyboard
from bot.handlers.wave import run_wave
from bot.i18n import ALL_MENU_LABELS, t
from bot.matching import fingerprint
from bot.providers.base import TrackQuery
from bot.providers.hitmoz import hitmoz_provider

log = logging.getLogger(__name__)
router = Router(name="search")

# Short-lived in-memory search result cache: token -> (created_ts, list[CatalogTrack])
_search_cache: dict[str, tuple[float, list[CatalogTrack]]] = {}
_ALL_MENU_STRINGS = {lbl for grp in ALL_MENU_LABELS.values() for lbl in grp}


def _prune_search_cache() -> None:
    cutoff = time.monotonic() - 1800
    for k, (ts, _) in list(_search_cache.items()):
        if ts < cutoff:
            _search_cache.pop(k, None)


def _fmt_dur(dur_s: int) -> str:
    if not dur_s:
        return ""
    m, s = divmod(dur_s, 60)
    return f" [{m}:{s:02d}]"


async def _run_search(message: Message, query: str, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    status = await message.answer(t(lang, "searching", query=html.escape(query)), parse_mode="HTML")

    # Search Deezer + Hitmoz in parallel so both mainstream and RU/underground tracks appear right away
    dz_res, hm_res = await asyncio.gather(
        deezer_search_tracks(query, limit=6),
        hitmoz_provider.search(TrackQuery(artist="", title=query), limit=6),
        return_exceptions=True,
    )
    results: list[CatalogTrack] = []
    if isinstance(dz_res, list):
        results.extend(dz_res)
    if isinstance(hm_res, list):
        for c in hm_res:
            results.append(
                CatalogTrack(
                    ref="",
                    artist=c.artist,
                    title=c.title,
                    duration_s=c.duration_s or 0,
                    cover_url=c.cover_url,
                    source="hitmoz",
                )
            )

    if not results:
        await status.edit_text(t(lang, "search_empty", query=html.escape(query)), parse_mode="HTML")
        return

    # Deduplicate by fingerprint, preserving Deezer canonical entries first + adding unique Hitmoz hits
    unique: list[CatalogTrack] = []
    seen_fp: set[str] = set()
    for r in results:
        fp = fingerprint(r.artist, r.title)
        if fp not in seen_fp:
            seen_fp.add(fp)
            unique.append(r)
        if len(unique) >= 8:
            break

    _prune_search_cache()
    tok = secrets.token_hex(4)
    _search_cache[tok] = (time.monotonic(), unique)

    rows = [
        [
            InlineKeyboardButton(
                text=f"🎵 {r.artist} — {r.title}{_fmt_dur(r.duration_s)}"[:62],
                callback_data=f"pick:{tok}:{idx}",
            )
        ]
        for idx, r in enumerate(unique)
    ]
    await status.edit_text(
        t(lang, "search_header", query=html.escape(query)),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(Command("search", "find"))
async def cmd_search(message: Message, command: CommandObject, user_row: dict[str, Any]) -> None:
    query = (command.args or "").strip()
    lang = user_row.get("lang") or "ru"
    if len(query) < 2:
        await message.answer(t(lang, "search_prompt"), parse_mode="HTML")
        return
    await _run_search(message, query, user_row)


@router.message(F.text.in_(ALL_MENU_LABELS["search"]))
async def btn_search(message: Message, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    await message.answer(t(lang, "search_prompt"), parse_mode="HTML")


@router.message(F.text.func(lambda s: bool(s) and not s.startswith("/") and s not in _ALL_MENU_STRINGS))
async def on_text_search(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    query = (message.text or "").strip()
    if len(query) < 2 or len(query) > 160:
        return
    await _run_search(message, query, user_row)


@router.callback_query(F.data.startswith("pick:"))
async def cb_pick_track(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3:
        await cb.answer()
        return
    tok, idx_s = parts[1], parts[2]
    entry = _search_cache.get(tok)
    if not entry or not idx_s.isdigit() or int(idx_s) >= len(entry[1]):
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return

    tr = entry[1][int(idx_s)]
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    await cb.answer()
    if not cb.message:
        return

    wait = await cb.message.answer(
        t(lang, "downloading", artist=html.escape(tr.artist), title=html.escape(tr.title)),
        parse_mode="HTML",
    )
    try:
        await deliver_track(
            bot, db,
            chat_id=cb.message.chat.id,
            user_id=uid,
            lang=lang,
            artist=tr.artist,
            title=tr.title,
            album=tr.album,
            duration_s=tr.duration_s,
            cover_url=tr.cover_url,
            catalog_ref=tr.ref,
            record_event_kind="play",
            is_admin=is_admin,
        )
        await wait.delete()
    except PermissionError as e:
        await wait.edit_text(str(e))
    except Exception as e:
        await wait.edit_text(
            t(
                lang,
                "download_failed",
                artist=html.escape(tr.artist),
                title=html.escape(tr.title),
                reason=html.escape(str(e)),
            ),
            parse_mode="HTML",
        )


# --- Audio track inline buttons: ❤️ / 👎 / 🌊 / 🔄 ---


@router.callback_query(F.data.startswith("trk:"))
async def cb_track_action(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await cb.answer()
        return
    action, track_id = parts[1], int(parts[2])
    row = await db.get_cached_track_by_id(track_id)
    if not row:
        await cb.answer("Track not found", show_alert=True)
        return

    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    fp = row["fingerprint"]

    if action == "like":
        new_liked = not await db.is_liked(uid, fp)
        await apply_track_like(db, user_id=uid, lang=lang, row=row, liked=new_liked)
        await cb.answer(t(lang, "liked" if new_liked else "unliked"))
        if cb.message:
            try:
                await cb.message.edit_reply_markup(reply_markup=track_keyboard(track_id, liked=new_liked))
            except Exception:
                pass
        return

    if action == "add":
        await cb.answer()
        if not cb.message:
            return
        fav_pl_id = await db.get_or_create_favorites_playlist(uid, title=t(lang, "favorites_pl_title"))
        pls = await db.list_playlists(uid, limit=10)
        kb_rows = [
            [
                InlineKeyboardButton(
                    text=f"📂 {p['title'][:38]} ({p['total_count']})",
                    callback_data=f"addpl:{track_id}:{p['id']}",
                )
            ]
            for p in pls
        ]
        if not kb_rows:
            kb_rows.append(
                [InlineKeyboardButton(text=t(lang, "btn_new_pl_fav"), callback_data=f"addpl:{track_id}:{fav_pl_id}")]
            )
        await cb.message.answer(
            t(lang, "add_to_pl_prompt", artist=html.escape(row["artist"]), title=html.escape(row["title"])),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
        )
        return

    if action == "dislike":
        await apply_track_dislike(db, user_id=uid, lang=lang, row=row)
        await cb.answer(t(lang, "disliked"))
        if cb.message:
            try:
                await cb.message.edit_reply_markup(reply_markup=track_keyboard(track_id, liked=False))
            except Exception:
                pass
        return

    if action == "wave":
        await cb.answer()
        if cb.message:
            await run_wave(
                bot, db,
                chat_id=cb.message.chat.id,
                user_row=user_row,
                mode="seed",
                seed_artist=row["artist"],
                seed_title=row["title"],
            )
        return

    if action == "alt":
        await cb.answer()
        if not cb.message:
            return
        wait = await cb.message.answer(
            t(lang, "alt_searching", artist=html.escape(row["artist"]), title=html.escape(row["title"])),
            parse_mode="HTML",
        )
        try:
            await deliver_track(
                bot, db,
                chat_id=cb.message.chat.id,
                user_id=uid,
                lang=lang,
                artist=row["artist"],
                title=row["title"],
                album=row.get("album", ""),
                duration_s=int(row.get("duration_s") or 0),
                cover_url=row.get("cover_url", ""),
                catalog_ref=row.get("catalog_ref", ""),
                force_alt=True,
                record_event_kind="",
                is_admin=is_admin,
            )
            await wait.delete()
        except PermissionError as e:
            await wait.edit_text(str(e))
        except Exception:
            await wait.edit_text(
                t(lang, "alt_none", artist=html.escape(row["artist"]), title=html.escape(row["title"])),
                parse_mode="HTML",
            )


@router.callback_query(F.data.startswith("addpl:"))
async def cb_add_track_to_playlist(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await cb.answer()
        return
    track_id, pl_id = int(parts[1]), int(parts[2])
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    row = await db.get_cached_track_by_id(track_id)
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not row or not pl:
        await cb.answer("Not found", show_alert=True)
        return
    added = await db.add_track_to_playlist(
        pl_id,
        artist=row["artist"],
        title=row["title"],
        album=row.get("album", ""),
        duration_s=int(row.get("duration_s") or 0),
        catalog_ref=row.get("catalog_ref", ""),
    )
    if added and pl.get("source") == "favorites":
        await db.add_event(uid, row["fingerprint"], row["artist"], row["title"], "like", catalog_ref=row.get("catalog_ref") or "")
    msg = t(lang, "added_to_pl" if added else "already_in_pl", pl=pl["title"])
    await cb.answer(msg, show_alert=False)
    if cb.message:
        try:
            await cb.message.edit_text(msg, parse_mode="HTML")
        except Exception:
            pass


# --- Native Telegram message reactions (❤️ / 🔥 / 👍 -> like, 👎 -> dislike) ---

LIKE_REACTION_EMOJIS: frozenset[str] = frozenset(
    {"❤", "❤‍🔥", "🔥", "👍", "😍", "🥰", "🤩", "💯", "👏", "🎉", "⚡", "💘"}
)
DISLIKE_REACTION_EMOJIS: frozenset[str] = frozenset({"👎", "💔", "🤮", "💩", "🤬"})


def _norm_emoji(emoji: str) -> str:
    return emoji.replace("\ufe0f", "")


def _extract_emojis(reactions: list[Any] | None) -> set[str]:
    out: set[str] = set()
    for r in reactions or ():
        if isinstance(r, ReactionTypeEmoji) and r.emoji:
            out.add(_norm_emoji(r.emoji))
    return out


async def _sync_track_markup(bot: Bot, chat_id: int, message_id: int, track_id: int, liked: bool) -> None:
    try:
        await bot.edit_message_reply_markup(
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=track_keyboard(track_id, liked=liked),
        )
    except Exception:
        pass


@router.message_reaction()
async def on_message_reaction(event: MessageReactionUpdated, bot: Bot, db: Database) -> None:
    tg_user = event.user
    if tg_user is None or tg_user.is_bot:
        return

    uid = tg_user.id
    user = await db.get_user(uid)
    if user is None:
        return
    if user.get("is_banned") and uid not in get_settings().admin_id_set:
        return

    rec = await db.get_delivered_message(event.chat.id, event.message_id)
    if not rec:
        return
    row = await db.get_cached_track_by_id(int(rec["track_id"]))
    if not row:
        return

    lang = user.get("lang") or "ru"
    track_id = int(row["id"])
    old_e = _extract_emojis(event.old_reaction)
    new_e = _extract_emojis(event.new_reaction)
    added = new_e - old_e
    removed = old_e - new_e

    if added & LIKE_REACTION_EMOJIS:
        changed = await apply_track_like(db, user_id=uid, lang=lang, row=row, liked=True)
        if not rec["is_channel"]:
            await _sync_track_markup(bot, event.chat.id, event.message_id, track_id, liked=True)
        await db.touch_user(uid)
        log.debug("Reaction like user=%s track=%s changed=%s", uid, track_id, changed)
    elif added & DISLIKE_REACTION_EMOJIS:
        changed = await apply_track_dislike(db, user_id=uid, lang=lang, row=row)
        if not rec["is_channel"]:
            await _sync_track_markup(bot, event.chat.id, event.message_id, track_id, liked=False)
        await db.touch_user(uid)
        log.debug("Reaction dislike user=%s track=%s changed=%s", uid, track_id, changed)
    elif (removed & LIKE_REACTION_EMOJIS) and not (new_e & LIKE_REACTION_EMOJIS):
        changed = await apply_track_like(db, user_id=uid, lang=lang, row=row, liked=False)
        if not rec["is_channel"]:
            await _sync_track_markup(bot, event.chat.id, event.message_id, track_id, liked=False)
        await db.touch_user(uid)
        log.debug("Reaction unlike user=%s track=%s changed=%s", uid, track_id, changed)


@router.message_reaction_count()
async def on_channel_reaction_count(event: MessageReactionCountUpdated, db: Database) -> None:
    rec = await db.get_delivered_message(event.chat.id, event.message_id)
    if not rec or not rec["is_channel"]:
        return

    uid = int(rec["user_id"])
    user = await db.get_user(uid)
    if user is None:
        return
    if user.get("is_banned") and uid not in get_settings().admin_id_set:
        return

    row = await db.get_cached_track_by_id(int(rec["track_id"]))
    if not row:
        return

    lang = user.get("lang") or "ru"
    active: set[str] = set()
    for rc in event.reactions or ():
        if rc.total_count > 0 and isinstance(rc.type, ReactionTypeEmoji) and rc.type.emoji:
            active.add(_norm_emoji(rc.type.emoji))

    if active & LIKE_REACTION_EMOJIS:
        changed = await apply_track_like(db, user_id=uid, lang=lang, row=row, liked=True)
        log.debug("Channel reaction like owner=%s track=%s changed=%s", uid, row["id"], changed)
    elif active & DISLIKE_REACTION_EMOJIS:
        changed = await apply_track_dislike(db, user_id=uid, lang=lang, row=row)
        log.debug("Channel reaction dislike owner=%s track=%s changed=%s", uid, row["id"], changed)
    elif not active:
        changed = await apply_track_like(db, user_id=uid, lang=lang, row=row, liked=False)
        log.debug("Channel reaction clear->unlike owner=%s track=%s changed=%s", uid, row["id"], changed)
