"""Track search handler and audio message inline reactions (❤️ / 👎 / 🌊 / 🔄)."""

from __future__ import annotations

import asyncio
import html
import logging
import math
import secrets
import time
from dataclasses import dataclass, field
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

from bot.catalog import CatalogArtist, CatalogTrack, deezer_artist_top, deezer_search_artists, deezer_search_tracks
from bot.config import get_settings
from bot.db import Database
from bot.delivery import apply_track_dislike, apply_track_like, deliver_track, track_keyboard
from bot.guard import ServerOverloadedError, server_guard
from bot.handlers.wave import run_wave
from bot.i18n import ALL_MENU_LABELS, t
from bot.matching import clean_artist, fingerprint, similarity_ratio, translit_norm
from bot.net import _is_batch, set_batch_mode
from bot.providers.base import TrackQuery
from bot.providers.hitmoz import hitmoz_provider

log = logging.getLogger(__name__)
router = Router(name="search")

_ARTIST_PAGE_SIZE = 10


@dataclass
class _SearchSession:
    created_ts: float
    query: str
    tracks: list[CatalogTrack]
    artist_name: str = ""
    artist_id: str = ""
    artist_tracks: list[CatalogTrack] = field(default_factory=list)


# Short-lived in-memory search result cache: token -> _SearchSession
_search_cache: dict[str, _SearchSession] = {}
_ALL_MENU_STRINGS = {lbl for grp in ALL_MENU_LABELS.values() for lbl in grp}


def _prune_search_cache() -> None:
    cutoff = time.monotonic() - 1800
    for k, sess in list(_search_cache.items()):
        if sess.created_ts < cutoff:
            _search_cache.pop(k, None)


def _fmt_dur(dur_s: int) -> str:
    if not dur_s:
        return ""
    m, s = divmod(dur_s, 60)
    return f" [{m}:{s:02d}]"


def _same_artist(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if clean_artist(a) == clean_artist(b):
        return True
    ta, tb = translit_norm(clean_artist(a)), translit_norm(clean_artist(b))
    return (bool(ta) and ta == tb) or similarity_ratio(a, b) >= 0.84


def _detect_best_artist(
    query: str,
    dz_artists: list[CatalogArtist],
    dz_tracks: list[CatalogTrack],
    hm_tracks: list[CatalogTrack],
) -> tuple[CatalogArtist | None, bool]:
    """Return (best_artist, open_direct) distinguishing artist queries from track/title queries."""
    has_dash = " - " in query or " — " in query or " – " in query
    q_norm = clean_artist(query)
    q_tr = translit_norm(query)
    title_match_in_tracks = any(similarity_ratio(query, tr.title) >= 0.88 for tr in (dz_tracks[:3] + hm_tracks[:3]))

    recent_tracks = dz_tracks[:6] + hm_tracks[:6]
    scored: list[tuple[tuple[bool, bool, bool, int], CatalogArtist, int]] = []
    for a in dz_artists:
        sim_raw = similarity_ratio(query, a.name)
        a_tr = translit_norm(a.name)
        sim_tr = similarity_ratio(q_tr, a_tr) if (q_tr and a_tr) else 0.0
        if max(sim_raw, sim_tr) < 0.82:
            continue
        exact_name = (clean_artist(a.name) == q_norm) or (bool(q_tr) and a_tr == q_tr)
        hits = sum(
            1
            for tr in recent_tracks
            if (a.artist_id and str(tr.artist_id) == a.artist_id) or _same_artist(a.name, tr.artist)
        )
        key = (
            exact_name and (a.nb_fan >= 500 or hits >= 2),
            exact_name,
            hits >= 2,
            a.nb_fan,
        )
        scored.append((key, a, hits))

    best: CatalogArtist | None = None
    best_hits = 0
    if scored:
        scored.sort(key=lambda item: item[0], reverse=True)
        _, best, best_hits = scored[0]

    if best is not None:
        title_block = title_match_in_tracks and best_hits == 0 and best.nb_fan < 10_000
        open_direct = (
            not has_dash
            and not title_block
            and (best.nb_fan >= 500 or best_hits >= 2 or (best.nb_fan >= 100 and best_hits >= 1))
        )
        if open_direct:
            return best, True

    if best is None and not has_dash and not title_match_in_tracks:
        matched_hm = [tr for tr in hm_tracks if similarity_ratio(query, tr.artist) >= 0.82]
        if len(matched_hm) >= 3:
            return CatalogArtist(artist_id="", name=matched_hm[0].artist), True

    if best is not None and best.nb_fan >= 500:
        return best, False
    for tr in dz_tracks:
        if tr.artist_id:
            return CatalogArtist(artist_id=tr.artist_id, name=tr.artist), False
    return None, False


async def _load_artist_top_tracks(
    artist_id: str,
    artist_name: str,
    hm_tracks: list[CatalogTrack],
) -> list[CatalogTrack]:
    """Load artist top tracks from Deezer (primary first) + Hitmoz underground fallback."""
    out: list[CatalogTrack] = []
    seen_fp: set[str] = set()

    def _add(tr: CatalogTrack) -> None:
        fp = fingerprint(tr.artist, tr.title)
        if fp and fp not in seen_fp:
            seen_fp.add(fp)
            out.append(tr)

    if artist_id:
        dz_top = await deezer_artist_top(artist_id, limit=30, primary_only=False)
        primary = [t for t in dz_top if str(t.artist_id) == str(artist_id)]
        feats = [t for t in dz_top if str(t.artist_id) != str(artist_id)]
        for t in primary + feats:
            _add(t)

    if len(out) < 8:
        extra_hm = [t for t in hm_tracks if similarity_ratio(artist_name, t.artist) >= 0.78 or _same_artist(artist_name, t.artist)]
        if not extra_hm:
            try:
                cands = await hitmoz_provider.search(TrackQuery(artist=artist_name, title=""), limit=12)
                extra_hm = [
                    CatalogTrack(
                        ref="",
                        artist=c.artist,
                        title=c.title,
                        duration_s=c.duration_s or 0,
                        cover_url=c.cover_url,
                        source="hitmoz",
                    )
                    for c in cands
                    if similarity_ratio(artist_name, c.artist) >= 0.75 or _same_artist(artist_name, c.artist)
                ]
            except Exception:
                extra_hm = []
        for t in extra_hm:
            _add(t)

    return out[:30]


def _render_artist_card(lang: str, tok: str, sess: _SearchSession, page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    total = len(sess.artist_tracks)
    pages = max(1, math.ceil(total / _ARTIST_PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    start = page * _ARTIST_PAGE_SIZE
    end = min(total, start + _ARTIST_PAGE_SIZE)
    slice_tracks = sess.artist_tracks[start:end]

    artist_low = sess.artist_name.strip().lower()
    rows: list[list[InlineKeyboardButton]] = []
    for i, tr in enumerate(slice_tracks):
        g_idx = start + i
        if tr.artist.strip().lower() == artist_low:
            label = f"{g_idx + 1}. 🎵 {tr.title}{_fmt_dur(tr.duration_s)}"
        else:
            label = f"{g_idx + 1}. 🎵 {tr.artist} — {tr.title}{_fmt_dur(tr.duration_s)}"
        rows.append([InlineKeyboardButton(text=label[:62], callback_data=f"apick:{tok}:{g_idx}")])

    if pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀️", callback_data=f"artp:{tok}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="artnoop"))
        if page + 1 < pages:
            nav.append(InlineKeyboardButton(text="▶️", callback_data=f"artp:{tok}:{page + 1}"))
        rows.append(nav)

    dl_cnt = min(5, len(slice_tracks))
    act_row: list[InlineKeyboardButton] = []
    if dl_cnt > 0:
        act_row.append(InlineKeyboardButton(text=t(lang, "btn_artist_dl5", count=dl_cnt), callback_data=f"artdl:{tok}:{page}"))
    act_row.append(InlineKeyboardButton(text=t(lang, "btn_artist_wave"), callback_data=f"artw:{tok}"))
    rows.append(act_row)

    if sess.tracks:
        rows.append([InlineKeyboardButton(text=t(lang, "btn_back_track_search"), callback_data=f"arttr:{tok}")])

    text = t(
        lang,
        "artist_top_header",
        artist=html.escape(sess.artist_name),
        total=total,
        page=page + 1,
        pages=pages,
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _render_track_search_card(lang: str, tok: str, sess: _SearchSession) -> tuple[str, InlineKeyboardMarkup]:
    rows = [
        [
            InlineKeyboardButton(
                text=f"🎵 {r.artist} — {r.title}{_fmt_dur(r.duration_s)}"[:62],
                callback_data=f"pick:{tok}:{idx}",
            )
        ]
        for idx, r in enumerate(sess.tracks)
    ]
    if sess.artist_name:
        rows.append(
            [
                InlineKeyboardButton(
                    text=t(lang, "btn_artist_top", artist=sess.artist_name[:32]),
                    callback_data=f"artopen:{tok}",
                )
            ]
        )
    return t(lang, "search_header", query=html.escape(sess.query)), InlineKeyboardMarkup(inline_keyboard=rows)


async def _run_search(message: Message, query: str, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    status = await message.answer(t(lang, "searching", query=html.escape(query)), parse_mode="HTML")

    dz_res, dz_art_res, hm_res = await asyncio.gather(
        deezer_search_tracks(query, limit=6),
        deezer_search_artists(query, limit=5),
        hitmoz_provider.search(TrackQuery(artist="", title=query), limit=8),
        return_exceptions=True,
    )
    dz_tracks: list[CatalogTrack] = dz_res if isinstance(dz_res, list) else []
    dz_artists: list[CatalogArtist] = dz_art_res if isinstance(dz_art_res, list) else []
    hm_tracks: list[CatalogTrack] = []
    if isinstance(hm_res, list):
        hm_tracks = [
            CatalogTrack(
                ref="",
                artist=c.artist,
                title=c.title,
                duration_s=c.duration_s or 0,
                cover_url=c.cover_url,
                source="hitmoz",
            )
            for c in hm_res
        ]

    # Deduplicate by fingerprint, preserving Deezer canonical entries first + adding unique Hitmoz hits
    unique: list[CatalogTrack] = []
    seen_fp: set[str] = set()
    for r in dz_tracks + hm_tracks:
        fp = fingerprint(r.artist, r.title)
        if fp not in seen_fp:
            seen_fp.add(fp)
            unique.append(r)
        if len(unique) >= 8:
            break

    best_artist, open_direct = _detect_best_artist(query, dz_artists, dz_tracks, hm_tracks)
    artist_tracks: list[CatalogTrack] = []
    if open_direct and best_artist is not None:
        artist_tracks = await _load_artist_top_tracks(best_artist.artist_id, best_artist.name, hm_tracks)

    if not unique and not artist_tracks:
        await status.edit_text(t(lang, "search_empty", query=html.escape(query)), parse_mode="HTML")
        return

    _prune_search_cache()
    tok = secrets.token_hex(4)
    sess = _SearchSession(
        created_ts=time.monotonic(),
        query=query,
        tracks=unique,
        artist_name=best_artist.name if best_artist else "",
        artist_id=best_artist.artist_id if best_artist else "",
        artist_tracks=artist_tracks,
    )
    _search_cache[tok] = sess

    if artist_tracks:
        text, kb = _render_artist_card(lang, tok, sess, page=0)
    else:
        text, kb = _render_track_search_card(lang, tok, sess)
    await status.edit_text(text, parse_mode="HTML", reply_markup=kb)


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


async def _deliver_picked_track(
    cb: CallbackQuery,
    bot: Bot,
    db: Database,
    user_row: dict[str, Any],
    tr: CatalogTrack,
) -> None:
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


@router.callback_query(F.data.startswith("pick:"))
async def cb_pick_track(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3:
        await cb.answer()
        return
    tok, idx_s = parts[1], parts[2]
    sess = _search_cache.get(tok)
    if not sess or not idx_s.isdigit() or int(idx_s) >= len(sess.tracks):
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    await _deliver_picked_track(cb, bot, db, user_row, sess.tracks[int(idx_s)])


@router.callback_query(F.data.startswith("apick:"))
async def cb_pick_artist_track(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3:
        await cb.answer()
        return
    tok, idx_s = parts[1], parts[2]
    sess = _search_cache.get(tok)
    if not sess or not idx_s.isdigit() or int(idx_s) >= len(sess.artist_tracks):
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    await _deliver_picked_track(cb, bot, db, user_row, sess.artist_tracks[int(idx_s)])


@router.callback_query(F.data.startswith("artopen:"))
async def cb_open_artist_card(cb: CallbackQuery, user_row: dict[str, Any]) -> None:
    tok = (cb.data or "").split(":", 1)[-1]
    sess = _search_cache.get(tok)
    if not sess or not sess.artist_name or not cb.message:
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    lang = user_row.get("lang") or "ru"
    if not sess.artist_tracks:
        await cb.answer("Загружаю топ треков…")
        sess.artist_tracks = await _load_artist_top_tracks(sess.artist_id, sess.artist_name, sess.tracks)
    else:
        await cb.answer()
    if not sess.artist_tracks:
        return
    text, kb = _render_artist_card(lang, tok, sess, page=0)
    try:
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        pass


@router.callback_query(F.data.startswith("artp:"))
async def cb_artist_page(cb: CallbackQuery, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await cb.answer()
        return
    tok, page = parts[1], int(parts[2])
    sess = _search_cache.get(tok)
    if not sess or not sess.artist_tracks or not cb.message:
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    lang = user_row.get("lang") or "ru"
    await cb.answer()
    text, kb = _render_artist_card(lang, tok, sess, page=page)
    try:
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        pass


@router.callback_query(F.data.startswith("arttr:"))
async def cb_artist_to_track_search(cb: CallbackQuery, user_row: dict[str, Any]) -> None:
    tok = (cb.data or "").split(":", 1)[-1]
    sess = _search_cache.get(tok)
    if not sess or not sess.tracks or not cb.message:
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    lang = user_row.get("lang") or "ru"
    await cb.answer()
    text, kb = _render_track_search_card(lang, tok, sess)
    try:
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        pass


@router.callback_query(F.data.startswith("artw:"))
async def cb_artist_wave(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    tok = (cb.data or "").split(":", 1)[-1]
    sess = _search_cache.get(tok)
    if not sess or not sess.artist_name or not cb.message:
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    seed_title = sess.artist_tracks[0].title if sess.artist_tracks else (sess.tracks[0].title if sess.tracks else "")
    if not seed_title:
        await cb.answer("Нет трека для старта волны", show_alert=True)
        return
    await cb.answer()
    await run_wave(
        bot,
        db,
        chat_id=cb.message.chat.id,
        user_row=user_row,
        mode="seed",
        seed_artist=sess.artist_name,
        seed_title=seed_title,
    )


@router.callback_query(F.data.startswith("artdl:"))
async def cb_artist_download_batch(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await cb.answer()
        return
    tok, page = parts[1], int(parts[2])
    sess = _search_cache.get(tok)
    if not sess or not sess.artist_tracks or not cb.message:
        await cb.answer("Результаты устарели — повторите поиск", show_alert=True)
        return
    start = page * _ARTIST_PAGE_SIZE
    batch = sess.artist_tracks[start : start + 5]
    if not batch:
        await cb.answer()
        return

    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    await cb.answer()
    try:
        server_guard.try_enter_batch(uid, lang)
    except ServerOverloadedError as e:
        await cb.message.answer(str(e), parse_mode="HTML")
        return

    status = await cb.message.answer(
        t(lang, "artist_dl_start", count=len(batch), artist=html.escape(sess.artist_name)),
        parse_mode="HTML",
    )
    sent = 0
    quota_hit = False
    state_lock = asyncio.Lock()
    sem = asyncio.Semaphore(3)

    async def _worker(tr: CatalogTrack) -> None:
        nonlocal sent, quota_hit
        async with sem:
            if quota_hit:
                return
            try:
                await deliver_track(
                    bot,
                    db,
                    chat_id=cb.message.chat.id,  # type: ignore[union-attr]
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
                async with state_lock:
                    sent += 1
            except PermissionError as e:
                async with state_lock:
                    if not quota_hit:
                        quota_hit = True
                        await bot.send_message(cb.message.chat.id, str(e))  # type: ignore[union-attr]
            except Exception as e:
                log.warning("artist batch item failed (%s - %s): %s", tr.artist, tr.title, e)

    btok = set_batch_mode(True)
    try:
        await asyncio.gather(*(_worker(tr) for tr in batch))
    finally:
        _is_batch.reset(btok)
        server_guard.leave_batch(uid)

    try:
        await status.edit_text(
            t(lang, "artist_dl_done", sent=sent, count=len(batch), artist=html.escape(sess.artist_name)),
            parse_mode="HTML",
        )
    except Exception:
        pass


@router.callback_query(F.data == "artnoop")
async def cb_artist_noop(cb: CallbackQuery) -> None:
    await cb.answer()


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
