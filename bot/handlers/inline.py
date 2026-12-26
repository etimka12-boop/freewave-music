"""Inline mode (@YourMusicBot <query> in any Telegram chat): instant cached audio + live Deezer/Hitmoz cards."""

from __future__ import annotations

import asyncio
import html
import logging
import secrets
import time
from typing import Any

from aiogram import Bot, Router
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedAudio,
    InputTextMessageContent,
)

from bot.catalog import CatalogTrack, deezer_search_tracks
from bot.db import Database
from bot.i18n import t
from bot.matching import fingerprint
from bot.providers.base import TrackQuery
from bot.providers.hitmoz import hitmoz_provider

log = logging.getLogger(__name__)
router = Router(name="inline")

# Short-lived token cache for uncached inline articles -> deep-link ?start=inl_<tok>
_inline_picks: dict[str, tuple[float, CatalogTrack]] = {}


def pop_or_get_inline_pick(tok: str) -> CatalogTrack | None:
    entry = _inline_picks.get(tok)
    if not entry:
        return None
    if time.monotonic() - entry[0] > 7200:
        _inline_picks.pop(tok, None)
        return None
    return entry[1]


def _remember_pick(tr: CatalogTrack) -> str:
    now = time.monotonic()
    if len(_inline_picks) > 500:
        cutoff = now - 3600
        for k, (ts, _) in list(_inline_picks.items()):
            if ts < cutoff:
                _inline_picks.pop(k, None)
    tok = secrets.token_hex(4)
    _inline_picks[tok] = (now, tr)
    return tok


def _fmt_mmss(dur_s: int) -> str:
    if not dur_s:
        return ""
    m, s = divmod(int(dur_s), 60)
    return f"{m}:{s:02d}"


@router.inline_query()
async def on_inline_query(inline_query: InlineQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    query = (inline_query.query or "").strip()
    lang = (user_row or {}).get("lang") or "ru"
    me = await bot.get_me()

    results: list[InlineQueryResultCachedAudio | InlineQueryResultArticle] = []
    seen_fps: set[str] = set()

    # 1. Instant cached audio from Telegram track_cache (sent natively into any chat!)
    cached = await db.search_cached_tracks(query, limit=12 if not query else 8)
    for row in cached:
        fid = (row.get("file_id") or "").strip()
        if not fid:
            continue
        fp = row["fingerprint"]
        seen_fps.add(fp)
        dur = _fmt_mmss(int(row.get("duration_s") or 0))
        meta = " • ".join(p for p in [dur, f"{row['bitrate_kbps']}k" if row.get("bitrate_kbps") else "", f"@{me.username}"] if p)
        results.append(
            InlineQueryResultCachedAudio(
                id=f"c_{row['id']}",
                audio_file_id=fid,
                caption=f"🎵 <b>{html.escape(row['artist'])}</b> — {html.escape(row['title'])}\n<code>{html.escape(meta)}</code>",
                parse_mode="HTML",
            )
        )

    # 2. If user typed a query, supplement with live Deezer + Hitmoz cards linking directly to download in bot
    if len(query) >= 2 and len(results) < 15:
        dz_res, hm_res = await asyncio.gather(
            deezer_search_tracks(query, limit=6),
            hitmoz_provider.search(TrackQuery(artist="", title=query), limit=6),
            return_exceptions=True,
        )
        live_tracks: list[CatalogTrack] = []
        if isinstance(dz_res, list):
            live_tracks.extend(dz_res)
        if isinstance(hm_res, list):
            for c in hm_res:
                live_tracks.append(
                    CatalogTrack(
                        ref="",
                        artist=c.artist,
                        title=c.title,
                        duration_s=c.duration_s or 0,
                        cover_url=c.cover_url,
                        source="hitmoz",
                    )
                )

        for tr in live_tracks:
            fp = fingerprint(tr.artist, tr.title)
            if fp in seen_fps:
                continue
            seen_fps.add(fp)
            tok = _remember_pick(tr)
            deep_url = f"https://t.me/{me.username}?start=inl_{tok}"
            dur = _fmt_mmss(tr.duration_s)
            desc = f"{tr.artist} • {dur}" if dur else tr.artist
            kb = InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text=t(lang, "inline_dl_btn"), url=deep_url)]]
            )
            results.append(
                InlineQueryResultArticle(
                    id=f"a_{tok}",
                    title=f"{tr.artist} — {tr.title}",
                    description=desc,
                    thumbnail_url=tr.cover_url or None,
                    input_message_content=InputTextMessageContent(
                        message_text=t(lang, "inline_card_text", artist=html.escape(tr.artist), title=html.escape(tr.title)),
                        parse_mode="HTML",
                    ),
                    reply_markup=kb,
                )
            )
            if len(results) >= 15:
                break

    await inline_query.answer(results, cache_time=30, is_personal=False)
