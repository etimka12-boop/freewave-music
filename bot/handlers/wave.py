"""My Wave, Daily Mix, New Releases radar, and Taste Profile handlers."""

from __future__ import annotations

import asyncio
import html
import logging
import time
from collections import OrderedDict
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from bot.cards import (
    fetch_cover_bytes,
    fetch_covers_bulk,
    render_album_card,
    render_mix_card,
    render_release_card,
    render_taste_card,
    render_wave_card,
)
from bot.catalog import ReleaseInfo, deezer_album_tracks
from bot.db import Database
from bot.delivery import deliver_track
from bot.i18n import ALL_MENU_LABELS, t
from bot.matching import artist_key, fingerprint
from bot.mixer import build_crossfade_mix
from bot.recs import (
    build_daily_mix,
    build_taste_profile,
    compute_blend,
    find_new_releases,
    get_profile_style_breakdown,
    get_profile_tags,
    join_wave_mode,
    next_wave_batch,
    replenish_wave_picks,
    split_wave_mode,
)

log = logging.getLogger(__name__)
router = Router(name="wave")

# Bounded per-user ephemeral UI caches for instant carousel navigation & DJ crossfade stitching
_RELEASE_FEED_CACHE: dict[int, tuple[float, list[ReleaseInfo]]] = {}
_LAST_WAVE_BATCH: dict[int, list[dict[str, Any]]] = {}
_SLIDE_RENDER_CACHE: OrderedDict[tuple[str, int, int, str], tuple[bytes, str]] = OrderedDict()
_SLIDE_CACHE_MAX = 40
_BG_PREFETCH_TASKS: set[asyncio.Task[Any]] = set()


def _cache_set(store: dict[int, Any], uid: int, value: Any, max_users: int = 64) -> None:
    store.pop(uid, None)
    store[uid] = value
    while len(store) > max_users:
        store.pop(next(iter(store)), None)


def _vibe_label(lang: str, vibe: str) -> str:
    key = f"wave_vibe_{vibe or 'auto'}"
    return t(lang, key)


def _wave_panel_kb(lang: str, active_mode: str) -> InlineKeyboardMarkup:
    base_mode, active_vibe = split_wave_mode(active_mode)

    def _mark_mode(mode_key: str, label_key: str) -> str:
        lbl = t(lang, label_key)
        return f"• {lbl} •" if base_mode == mode_key else lbl

    def _mark_vibe(vibe_key: str, label_key: str) -> str:
        lbl = t(lang, label_key)
        return f"• {lbl} •" if active_vibe == vibe_key else lbl

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_more_wave"), callback_data="wave:next")],
            [
                InlineKeyboardButton(text=_mark_mode("balance", "btn_mode_balance"), callback_data="wave:mode:balance"),
                InlineKeyboardButton(text=_mark_mode("discovery", "btn_mode_discovery"), callback_data="wave:mode:discovery"),
                InlineKeyboardButton(text=_mark_mode("familiar", "btn_mode_familiar"), callback_data="wave:mode:familiar"),
            ],
            [
                InlineKeyboardButton(text=_mark_vibe("", "wave_vibe_auto"), callback_data="wave:vibe:auto"),
                InlineKeyboardButton(text=_mark_vibe("drive", "wave_vibe_drive"), callback_data="wave:vibe:drive"),
                InlineKeyboardButton(text=_mark_vibe("chill", "wave_vibe_chill"), callback_data="wave:vibe:chill"),
                InlineKeyboardButton(text=_mark_vibe("deep", "wave_vibe_deep"), callback_data="wave:vibe:deep"),
            ],
            [InlineKeyboardButton(text=t(lang, "btn_dj_mix"), callback_data="wave:djmix")],
        ]
    )


def _mode_label(lang: str, mode: str, seed_text: str = "") -> str:
    base_mode, _ = split_wave_mode(mode)
    if base_mode == "seed" and seed_text:
        return t(lang, "wave_mode_seed", seed=seed_text)
    return t(lang, f"wave_mode_{base_mode}" if base_mode in ("balance", "discovery", "familiar") else "wave_mode_balance")


async def run_wave(
    bot: Bot,
    db: Database,
    *,
    chat_id: int,
    user_row: dict[str, Any],
    mode: str | None = None,
    seed_artist: str = "",
    seed_title: str = "",
) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    seed_text = f"{seed_artist} — {seed_title}" if seed_artist and seed_title else ""

    status_msg = await bot.send_message(
        chat_id,
        t(lang, "wave_building", mode=html.escape(_mode_label(lang, mode or "balance", seed_text))),
        parse_mode="HTML",
    )
    picks, active_mode = await next_wave_batch(
        db, uid, mode=mode, seed_artist=seed_artist, seed_title=seed_title, batch_size=10
    )
    if not picks:
        await status_msg.edit_text(t(lang, "wave_empty"), parse_mode="HTML")
        return

    sess = await db.get_wave_session(uid)
    s_lbl = f"{sess['seed_artist']} — {sess['seed_title']}" if sess and sess.get("seed_artist") else seed_text
    _cache_set(_LAST_WAVE_BATCH, uid, picks)

    _, active_vibe = split_wave_mode(active_mode)
    mode_lbl = _mode_label(lang, active_mode, s_lbl)
    vibe_lbl = _vibe_label(lang, active_vibe)
    kb = _wave_panel_kb(lang, active_mode)

    # Render and show the dark-glass Wave Card IMMEDIATELY (~2-3s) before streaming tracks!
    async def _safe_covers() -> list[Any]:
        try:
            return await asyncio.wait_for(
                fetch_covers_bulk([p.get("cover_url", "") for p in picks if p.get("cover_url")], limit=4),
                timeout=3.5,
            )
        except Exception:
            return []

    prof = await build_taste_profile(db, uid)
    tags, covers = await asyncio.gather(get_profile_tags(prof, limit=4, db=db), _safe_covers())
    tags_line = ", ".join(f"#{tg}" for tg in tags) if tags else t(lang, "none_yet")
    caption = t(
        lang,
        "wave_panel_v2",
        mode=html.escape(mode_lbl),
        vibe=html.escape(vibe_lbl),
        tags=html.escape(tags_line),
    )
    try:
        card_bytes = await asyncio.to_thread(
            render_wave_card,
            picks,
            mode_label=mode_lbl,
            vibe=active_vibe,
            vibe_label=vibe_lbl.split(" ", 1)[-1],
            style_tags=tags,
            covers=covers,
            lang=lang,
        )
        await bot.send_photo(
            chat_id,
            photo=BufferedInputFile(card_bytes, filename="my_wave.jpg"),
            caption=caption,
            parse_mode="HTML",
        )
    except Exception as e:
        log.debug("wave card send fallback to text: %r", e)
        await bot.send_message(chat_id, caption, parse_mode="HTML")

    try:
        await status_msg.delete()
    except Exception:
        pass

    delivered = 0
    sem = asyncio.Semaphore(4)
    quota_hit = False

    async def _send_one(p: dict[str, Any]) -> None:
        nonlocal delivered, quota_hit
        async with sem:
            if quota_hit:
                return
            try:
                await deliver_track(
                    bot, db,
                    chat_id=chat_id,
                    user_id=uid,
                    lang=lang,
                    artist=p["artist"],
                    title=p["title"],
                    album=p.get("album", ""),
                    duration_s=p.get("duration_s", 0),
                    cover_url=p.get("cover_url", ""),
                    catalog_ref=p.get("catalog_ref", ""),
                    record_event_kind="wave_hit",
                    is_admin=is_admin,
                )
                delivered += 1
            except PermissionError as e:
                if not quota_hit:
                    quota_hit = True
                    await bot.send_message(chat_id, str(e))
            except Exception as e:
                log.warning("wave track delivery failed (%s - %s): %s", p["artist"], p["title"], e)

    await asyncio.gather(*(_send_one(p) for p in picks))

    if 0 < delivered < len(picks) and not quota_hit:
        backups = await replenish_wave_picks(db, uid, count=min(4, len(picks) - delivered))
        if backups:
            await asyncio.gather(*(_send_one(p) for p in backups))
            _cache_set(_LAST_WAVE_BATCH, uid, picks + backups)

    if delivered == 0:
        await bot.send_message(chat_id, t(lang, "wave_empty"), parse_mode="HTML")
        return

    # Send compact bottom control panel right under the delivered tracks
    await bot.send_message(
        chat_id,
        t(lang, "wave_controls_ready"),
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.message(Command("wave"))
@router.message(F.text.in_(ALL_MENU_LABELS["wave"]))
async def cmd_wave(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    await run_wave(bot, db, chat_id=message.chat.id, user_row=user_row)


@router.callback_query(F.data == "wave:next")
async def cb_wave_next(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    await cb.answer()
    if cb.message:
        await run_wave(bot, db, chat_id=cb.message.chat.id, user_row=user_row)


@router.callback_query(F.data.startswith("wave:mode:"))
async def cb_wave_mode(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    new_base = cb.data.split(":")[-1]  # type: ignore[union-attr]
    uid = int(user_row["telegram_id"])
    sess = await db.get_wave_session(uid)
    _, cur_vibe = split_wave_mode(sess["mode"] if sess else "balance")
    await cb.answer()
    if cb.message:
        await run_wave(
            bot,
            db,
            chat_id=cb.message.chat.id,
            user_row=user_row,
            mode=join_wave_mode(new_base, cur_vibe),
        )


@router.callback_query(F.data.startswith("wave:vibe:"))
async def cb_wave_vibe(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    vibe_raw = cb.data.split(":")[-1]  # type: ignore[union-attr]
    new_vibe = "" if vibe_raw == "auto" else vibe_raw
    uid = int(user_row["telegram_id"])
    sess = await db.get_wave_session(uid)
    cur_base, _ = split_wave_mode(sess["mode"] if sess else "balance")
    if cur_base == "seed":
        cur_base = "balance"
    await cb.answer()
    if cb.message:
        await run_wave(
            bot,
            db,
            chat_id=cb.message.chat.id,
            user_row=user_row,
            mode=join_wave_mode(cur_base, new_vibe),
        )


@router.callback_query(F.data == "wave:djmix")
async def cb_wave_djmix(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    if not cb.message:
        await cb.answer()
        return
    await cb.answer()
    batch = _LAST_WAVE_BATCH.get(uid)
    if not batch or len(batch) < 2:
        sess = await db.get_wave_session(uid)
        pool = list(sess["pool"]) if sess else []
        batch = pool[:5]
    if not batch or len(batch) < 2:
        await cb.message.answer(t(lang, "dj_mix_failed"), parse_mode="HTML")
        return

    status = await cb.message.answer(t(lang, "dj_mix_building"), parse_mode="HTML")
    mix = None
    try:
        mix = await build_crossfade_mix(batch, max_tracks=5)
        if mix is None:
            await status.edit_text(t(lang, "dj_mix_failed"), parse_mode="HTML")
            return
        chapters_txt = "\n".join(
            f"<code>{ts}</code>  <b>{html.escape(a)}</b> — {html.escape(ttl)}"
            for ts, a, ttl in mix.chapters
        )
        cap = t(lang, "dj_mix_caption", chapters=chapters_txt)
        await bot.send_audio(
            cb.message.chat.id,
            audio=FSInputFile(mix.file_path),
            thumbnail=FSInputFile(mix.thumb_path) if mix.thumb_path and mix.thumb_path.exists() else None,
            title="My Wave DJ Mix",
            performer="FreeWave DJ",
            duration=mix.duration_s,
            caption=cap,
            parse_mode="HTML",
        )
        try:
            await status.delete()
        except Exception:
            pass
    except Exception as e:
        log.warning("cb_wave_djmix failed: %r", e)
        try:
            await status.edit_text(t(lang, "dj_mix_failed"), parse_mode="HTML")
        except Exception:
            pass
    finally:
        if mix is not None:
            mix.cleanup()


@router.message(Command("mix"))
@router.message(F.text.in_(ALL_MENU_LABELS["mix"]))
async def cmd_mix(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))

    status = await message.answer(t(lang, "mix_building"), parse_mode="HTML")
    picks, tags = await build_daily_mix(db, uid, size=10)
    if not picks:
        await status.edit_text(t(lang, "wave_empty"), parse_mode="HTML")
        return

    sub = f": {', '.join(tags[:4])}" if tags else ""
    header_cap = t(lang, "mix_header", subtitle=html.escape(sub))
    covers = await fetch_covers_bulk([p.get("cover_url", "") for p in picks if p.get("cover_url")], limit=4)
    try:
        card_bytes = await asyncio.to_thread(render_mix_card, picks, style_tags=tags, covers=covers, lang=lang)
        await message.answer_photo(
            photo=BufferedInputFile(card_bytes, filename="daily_mix.jpg"),
            caption=header_cap,
            parse_mode="HTML",
        )
        await status.delete()
    except Exception:
        await status.edit_text(header_cap, parse_mode="HTML")

    sem = asyncio.Semaphore(3)
    quota_hit = False

    async def _send_mix(p: dict[str, Any]) -> None:
        nonlocal quota_hit
        async with sem:
            if quota_hit:
                return
            try:
                await deliver_track(
                    bot, db,
                    chat_id=message.chat.id,
                    user_id=uid,
                    lang=lang,
                    artist=p["artist"],
                    title=p["title"],
                    album=p.get("album", ""),
                    duration_s=p.get("duration_s", 0),
                    cover_url=p.get("cover_url", ""),
                    catalog_ref=p.get("catalog_ref", ""),
                    record_event_kind="wave_hit",
                    is_admin=is_admin,
                )
            except PermissionError as e:
                if not quota_hit:
                    quota_hit = True
                    await message.answer(str(e))
            except Exception as e:
                log.warning("mix track failed (%s - %s): %s", p["artist"], p["title"], e)

    await asyncio.gather(*(_send_mix(p) for p in picks))


def _release_carousel_kb(lang: str, rel: ReleaseInfo, idx: int, total: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if total > 1:
        prev_idx = (idx - 1) % total
        next_idx = (idx + 1) % total
        rows.append([
            InlineKeyboardButton(text="◀️", callback_data=f"rel:nav:{prev_idx}"),
            InlineKeyboardButton(text=f"{idx + 1} / {total}", callback_data="rel:noop"),
            InlineKeyboardButton(text="▶️", callback_data=f"rel:nav:{next_idx}"),
            InlineKeyboardButton(text="🔄", callback_data="rel:refresh"),
        ])
    else:
        rows.append([InlineKeyboardButton(text="🔄", callback_data="rel:refresh")])
    rows.append([
        InlineKeyboardButton(text=t(lang, "rel_btn_dl"), callback_data=f"rel:alb:{rel.album_id}"),
        InlineKeyboardButton(text=t(lang, "rel_btn_wave"), callback_data=f"rel:wav:{rel.album_id}"),
    ])
    rows.append([InlineKeyboardButton(text=t(lang, "rel_btn_mute"), callback_data=f"rel:mute:{idx}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_release_slide(lang: str, rel: ReleaseInfo, idx: int, total: int) -> tuple[bytes, str, InlineKeyboardMarkup]:
    from PIL import Image
    import io

    key = (rel.release_key, idx, total, lang)
    if key in _SLIDE_RENDER_CACHE:
        _SLIDE_RENDER_CACHE.move_to_end(key)
        c_bytes, c_cap = _SLIDE_RENDER_CACHE[key]
        return c_bytes, c_cap, _release_carousel_kb(lang, rel, idx, total)

    cover_img = None
    if rel.cover_url:
        raw = await fetch_cover_bytes(rel.cover_url)
        if raw:
            try:
                cover_img = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception:
                cover_img = None

    card_bytes = await asyncio.to_thread(
        render_release_card,
        artist=rel.artist,
        title=rel.title,
        record_type=rel.record_type,
        release_date=rel.release_date,
        track_count=rel.track_count,
        match_reason=rel.match_reason or "artist",
        index=idx,
        total=total,
        cover=cover_img,
        lang=lang,
    )
    reason = t(lang, "rel_reason_style" if rel.match_reason == "style" else "rel_reason_artist")
    count_part = f" • {rel.track_count} тр." if (rel.track_count and lang == "ru") else (f" • {rel.track_count} tracks" if rel.track_count else "")
    caption = t(
        lang,
        "rel_card_caption",
        artist=html.escape(rel.artist),
        title=html.escape(rel.title),
        reason=reason,
        rtype=html.escape(rel.record_type.upper()),
        date=html.escape(rel.release_date),
        count_part=count_part,
    )
    _SLIDE_RENDER_CACHE[key] = (card_bytes, caption)
    if len(_SLIDE_RENDER_CACHE) > _SLIDE_CACHE_MAX:
        _SLIDE_RENDER_CACHE.popitem(last=False)
    return card_bytes, caption, _release_carousel_kb(lang, rel, idx, total)


def _prefetch_adjacent_slides(rels: list[ReleaseInfo], idx: int, lang: str) -> None:
    total = len(rels)
    if total <= 1:
        return
    targets = [(idx + 1) % total]
    if total > 2:
        targets.append((idx - 1) % total)

    async def _worker() -> None:
        for ti in targets:
            try:
                await _render_release_slide(lang, rels[ti], ti, total)
            except Exception:
                pass

    task = asyncio.create_task(_worker())
    _BG_PREFETCH_TASKS.add(task)
    task.add_done_callback(_BG_PREFETCH_TASKS.discard)


@router.message(Command("releases"))
@router.message(F.text.in_(ALL_MENU_LABELS["releases"]))
async def cmd_releases(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    prof = await build_taste_profile(db, uid)
    if prof.empty:
        await message.answer(t(lang, "releases_empty_profile"), parse_mode="HTML")
        return

    cached = _RELEASE_FEED_CACHE.get(uid)
    if cached and (time.time() - cached[0] < 900) and cached[1]:
        rels = cached[1]
        status = None
    else:
        status = await message.answer(t(lang, "releases_checking"), parse_mode="HTML")
        rels = await find_new_releases(db, uid, days=14, only_unseen=False, limit=20)
        if not rels:
            await status.edit_text(t(lang, "releases_none"), parse_mode="HTML")
            return
        _cache_set(_RELEASE_FEED_CACHE, uid, (time.time(), rels))

    card_bytes, caption, kb = await _render_release_slide(lang, rels[0], 0, len(rels))
    _prefetch_adjacent_slides(rels, 0, lang)
    try:
        await message.answer_photo(
            photo=BufferedInputFile(card_bytes, filename="release_0.jpg"),
            caption=caption,
            parse_mode="HTML",
            reply_markup=kb,
        )
        if status is not None:
            await status.delete()
    except Exception:
        rows = [
            [
                InlineKeyboardButton(
                    text=t(lang, "btn_get_release", artist=r.artist, title=r.title, date=r.release_date)[:62],
                    callback_data=f"rel:alb:{r.album_id}",
                )
            ]
            for r in rels[:10]
        ]
        if status is not None:
            await status.edit_text(
                t(lang, "releases_header"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        else:
            await message.answer(
                t(lang, "releases_header"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
    await db.mark_releases_seen(uid, [r.release_key for r in rels])


@router.callback_query(F.data == "rel:noop")
async def cb_release_noop(cb: CallbackQuery) -> None:
    await cb.answer()


@router.callback_query(F.data == "rel:refresh")
async def cb_release_refresh(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    await cb.answer("🔄 Обновляю новинки…")
    _RELEASE_FEED_CACHE.pop(uid, None)
    for k in [k for k in _SLIDE_RENDER_CACHE if k[3] == lang]:
        _SLIDE_RENDER_CACHE.pop(k, None)
    rels = await find_new_releases(db, uid, days=14, only_unseen=False, limit=20)
    if not rels:
        if cb.message:
            await cb.message.answer(t(lang, "releases_none"), parse_mode="HTML")
        return
    _cache_set(_RELEASE_FEED_CACHE, uid, (time.time(), rels))
    card_bytes, caption, kb = await _render_release_slide(lang, rels[0], 0, len(rels))
    _prefetch_adjacent_slides(rels, 0, lang)
    if cb.message:
        try:
            await cb.message.edit_media(
                media=InputMediaPhoto(
                    media=BufferedInputFile(card_bytes, filename="release_0.jpg"),
                    caption=caption,
                    parse_mode="HTML",
                ),
                reply_markup=kb,
            )
        except Exception as e:
            log.debug("release refresh edit_media failed: %r", e)


@router.callback_query(F.data.startswith("rel:nav:"))
async def cb_release_nav(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    try:
        idx = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    except Exception:
        await cb.answer()
        return

    cached = _RELEASE_FEED_CACHE.get(uid)
    if cached and (time.time() - cached[0] < 7200) and cached[1]:
        rels = cached[1]
    else:
        rels = await find_new_releases(db, uid, days=14, only_unseen=False, limit=20)
        if not rels:
            await cb.answer(t(lang, "rel_expired"), show_alert=True)
            return
        _cache_set(_RELEASE_FEED_CACHE, uid, (time.time(), rels))

    idx = idx % len(rels)
    card_bytes, caption, kb = await _render_release_slide(lang, rels[idx], idx, len(rels))
    _prefetch_adjacent_slides(rels, idx, lang)
    await cb.answer()
    if cb.message:
        try:
            await cb.message.edit_media(
                media=InputMediaPhoto(
                    media=BufferedInputFile(card_bytes, filename=f"release_{idx}.jpg"),
                    caption=caption,
                    parse_mode="HTML",
                ),
                reply_markup=kb,
            )
        except Exception as e:
            log.debug("release carousel edit_media failed: %r", e)


@router.callback_query(F.data.startswith("rel:mute:"))
async def cb_release_mute(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    import json

    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    try:
        idx = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    except Exception:
        await cb.answer()
        return

    cached = _RELEASE_FEED_CACHE.get(uid)
    if not cached or not cached[1] or idx < 0 or idx >= len(cached[1]):
        await cb.answer(t(lang, "rel_expired"), show_alert=True)
        return

    rels = cached[1]
    target_rel = rels[idx]
    ak = artist_key(target_rel.artist)
    if ak:
        raw_muted = await db.get_kv(f"muted_rel_artists:{uid}")
        try:
            muted_list = list(json.loads(raw_muted)) if raw_muted else []
        except Exception:
            muted_list = []
        if ak not in muted_list:
            muted_list.append(ak)
            await db.set_kv(f"muted_rel_artists:{uid}", json.dumps(muted_list, ensure_ascii=False))

    remaining = [r for r in rels if artist_key(r.artist) != ak]
    for k in [k for k in _SLIDE_RENDER_CACHE if k[3] == lang]:
        _SLIDE_RENDER_CACHE.pop(k, None)

    await cb.answer(t(lang, "rel_muted_ok", artist=target_rel.artist))
    if not remaining:
        _RELEASE_FEED_CACHE.pop(uid, None)
        if cb.message:
            try:
                await cb.message.edit_caption(caption=t(lang, "releases_none"), parse_mode="HTML", reply_markup=None)
            except Exception:
                pass
        return

    _cache_set(_RELEASE_FEED_CACHE, uid, (cached[0], remaining))
    new_idx = idx % len(remaining)
    card_bytes, caption, kb = await _render_release_slide(lang, remaining[new_idx], new_idx, len(remaining))
    _prefetch_adjacent_slides(remaining, new_idx, lang)
    if cb.message:
        try:
            await cb.message.edit_media(
                media=InputMediaPhoto(
                    media=BufferedInputFile(card_bytes, filename=f"release_{new_idx}.jpg"),
                    caption=caption,
                    parse_mode="HTML",
                ),
                reply_markup=kb,
            )
        except Exception as e:
            log.debug("release mute edit_media failed: %r", e)


@router.callback_query(F.data.startswith("rel:wav:"))
async def cb_release_wave(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    album_id = cb.data.split(":")[-1]  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    await cb.answer()
    if not cb.message:
        return
    _, tracks = await deezer_album_tracks(album_id)
    if not tracks:
        await cb.message.answer(t(lang, "import_empty"), parse_mode="HTML")
        return
    lead = tracks[0]
    await run_wave(
        bot,
        db,
        chat_id=cb.message.chat.id,
        user_row=user_row,
        mode="seed",
        seed_artist=lead.artist,
        seed_title=lead.title,
    )


@router.callback_query(F.data.startswith("rel:alb:"))
async def cb_download_release(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    album_id = cb.data.split(":")[-1]  # type: ignore[union-attr]
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    await cb.answer("⬇️ Загружаю релиз…")
    if not cb.message:
        return

    label, tracks = await deezer_album_tracks(album_id)
    if not tracks:
        await cb.message.answer(t(lang, "import_empty"), parse_mode="HTML")
        return

    # Send sleek dark-glass Album Preview card before delivering tracks
    try:
        from PIL import Image
        import io

        cov_img = None
        if tracks[0].cover_url:
            raw = await fetch_cover_bytes(tracks[0].cover_url)
            if raw:
                cov_img = Image.open(io.BytesIO(raw)).convert("RGB")
        art_lbl, _, ttl_lbl = label.partition(" — ")
        card_bytes = await asyncio.to_thread(
            render_album_card,
            artist=art_lbl or tracks[0].artist,
            title=ttl_lbl or label,
            tracks=tracks,
            cover=cov_img,
            lang=lang,
        )
        await cb.message.answer_photo(
            photo=BufferedInputFile(card_bytes, filename="album.jpg"),
            caption=t(lang, "album_card_caption", label=html.escape(label)),
            parse_mode="HTML",
        )
    except Exception as e:
        log.debug("album card send skipped: %r", e)

    # Single or small EP (<= 6 tracks): deliver concurrently; larger album: save as playlist
    if len(tracks) <= 6:
        sem = asyncio.Semaphore(3)
        quota_hit = False

        async def _send_rel(tr: Any) -> None:
            nonlocal quota_hit
            async with sem:
                if quota_hit:
                    return
                try:
                    await deliver_track(
                        bot, db,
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
                except PermissionError as e:
                    if not quota_hit:
                        quota_hit = True
                        await cb.message.answer(str(e))  # type: ignore[union-attr]
                except Exception as e:
                    log.warning("release track failed: %s", e)

        await asyncio.gather(*(_send_rel(tr) for tr in tracks))
    else:
        from bot.handlers.imports import playlist_card_kb

        pl_id = await db.create_playlist(
            uid,
            label or "New Release",
            "deezer_release",
            f"https://www.deezer.com/album/{album_id}",
            [
                {
                    "artist": tr.artist,
                    "title": tr.title,
                    "album": tr.album,
                    "duration_s": tr.duration_s,
                    "catalog_ref": tr.ref,
                }
                for tr in tracks
            ],
        )
        await cb.message.answer(
            t(lang, "import_ready", title=html.escape(label), count=len(tracks)),
            parse_mode="HTML",
            reply_markup=playlist_card_kb(lang, pl_id, 0, len(tracks), has_source_url=False),
        )


def _taste_kb(lang: str, mix_on: bool, rel_on: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_blend"), callback_data="taste:blend")],
            [
                InlineKeyboardButton(
                    text=t(lang, "btn_toggle_mix", state=t(lang, "on" if mix_on else "off")),
                    callback_data="taste:toggle:daily_mix_enabled",
                )
            ],
            [
                InlineKeyboardButton(
                    text=t(lang, "btn_toggle_rel", state=t(lang, "on" if rel_on else "off")),
                    callback_data="taste:toggle:releases_enabled",
                )
            ],
            [
                InlineKeyboardButton(text=t(lang, "btn_switch_lang"), callback_data="taste:lang"),
            ],
        ]
    )


def _blend_bar(pct: int) -> str:
    filled = max(1, min(10, round(pct / 10)))
    return "█" * filled + "░" * (10 - filled)


def _blend_verdict(lang: str, pct: int) -> str:
    if lang == "en":
        if pct >= 85:
            return "Musical soulmates!"
        if pct >= 65:
            return "Great match — easy to share aux!"
        if pct >= 45:
            return "Interesting overlap with fresh discoveries"
        return "Different worlds — great for discovering new vibes"
    if pct >= 85:
        return "Музыкальные родственные души!"
    if pct >= 65:
        return "Отличное совпадение — можно смело делить колонку!"
    if pct >= 45:
        return "Хороший баланс общего и новых открытий"
    return "Разные миры — отличный шанс открыть друг другу новое"


async def _send_blend_invite(chat_id: int, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    code = await db.ensure_blend_code(uid)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=blend_{code}"
    await bot.send_message(chat_id, t(lang, "blend_invite_card", link=link), parse_mode="HTML")


async def handle_blend_link(
    message: Message,
    bot: Bot,
    db: Database,
    user_row: dict[str, Any],
    blend_code: str,
) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    owner = await db.get_user_by_blend_code(blend_code)
    if not owner:
        await message.answer(t(lang, "blend_not_found"), parse_mode="HTML")
        return
    owner_id = int(owner["telegram_id"])
    if owner_id == uid:
        await message.answer(t(lang, "blend_self"), parse_mode="HTML")
        return

    status = await message.answer(t(lang, "blend_building"), parse_mode="HTML")
    res = await compute_blend(db, owner_id, uid, size=10)
    if not res or not res["tracks"]:
        await status.edit_text(t(lang, "blend_need_taste"), parse_mode="HTML")
        return

    name_a = f"@{owner['username']}" if owner.get("username") else html.escape(owner.get("first_name") or "Friend")
    name_b = f"@{user_row['username']}" if user_row.get("username") else html.escape(user_row.get("first_name") or "You")
    pct = int(res["pct"])
    bar = _blend_bar(pct)
    verdict = _blend_verdict(lang, pct)
    artists_s = html.escape(", ".join(res["common_artists"])) if res["common_artists"] else t(lang, "none_yet")
    tags_s = html.escape(", ".join(res["common_tags"])) if res["common_tags"] else t(lang, "none_yet")
    tracks = res["tracks"]

    # Save shared Blend playlist for the opener so they can play/download all 10 in parallel
    pl_title = f"Blend: {owner.get('first_name') or 'Friend'} × {user_row.get('first_name') or 'Me'}"
    pl_b = await db.create_playlist(uid, pl_title, "blend", "", tracks)
    kb_b = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_play_blend", count=len(tracks)), callback_data=f"pl:next:{pl_b}:10")]
        ]
    )
    await status.edit_text(
        t(
            lang,
            "blend_card",
            a=name_a,
            b=name_b,
            bar=bar,
            pct=pct,
            verdict=verdict,
            artists=artists_s,
            tags=tags_s,
            count=len(tracks),
        ),
        parse_mode="HTML",
        reply_markup=kb_b,
    )

    # Also save a copy for the link owner and notify them quietly
    try:
        owner_lang = owner.get("lang") or "ru"
        pl_a = await db.create_playlist(owner_id, pl_title, "blend", "", tracks)
        kb_a = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t(owner_lang, "btn_play_blend", count=len(tracks)), callback_data=f"pl:next:{pl_a}:10")]
            ]
        )
        await bot.send_message(
            owner_id,
            t(
                owner_lang,
                "blend_friend_notify",
                friend=name_b,
                pct=pct,
                verdict=_blend_verdict(owner_lang, pct),
                count=len(tracks),
            ),
            parse_mode="HTML",
            reply_markup=kb_a,
        )
    except Exception as e:
        log.debug("could not notify blend owner %s: %r", owner_id, e)


@router.message(Command("blend"))
async def cmd_blend(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    await _send_blend_invite(message.chat.id, bot, db, user_row)


@router.callback_query(F.data == "taste:blend")
async def cb_taste_blend(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    await cb.answer()
    if cb.message:
        await _send_blend_invite(cb.message.chat.id, bot, db, user_row)


async def _render_taste(
    db: Database,
    user_row: dict[str, Any],
    *,
    with_card: bool = False,
) -> tuple[str, InlineKeyboardMarkup, bytes | None]:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    prof = await build_taste_profile(db, uid)
    top_a = prof.top_artists(6)
    tags, breakdown = await asyncio.gather(
        get_profile_tags(prof, limit=5, db=db) if top_a else asyncio.sleep(0, result=[]),
        get_profile_style_breakdown(prof, limit=5, db=db) if top_a else asyncio.sleep(0, result=[]),
    )
    artists_str = html.escape(", ".join(top_a)) if top_a else t(lang, "none_yet")
    tags_str = html.escape(", ".join(tags)) if tags else t(lang, "none_yet")
    mix_on = bool(user_row.get("daily_mix_enabled"))
    rel_on = bool(user_row.get("releases_enabled"))
    text = t(
        lang,
        "taste_card",
        likes=prof.likes_count,
        imports=prof.imports_count,
        dislikes=prof.dislikes_count,
        artists=artists_str,
        tags=tags_str,
        mix_sub=t(lang, "on" if mix_on else "off"),
        rel_sub=t(lang, "on" if rel_on else "off"),
    )
    kb = _taste_kb(lang, mix_on, rel_on)
    if not with_card:
        return text, kb, None

    cover_urls: list[str] = []
    for a, tr, _, _ in prof.top_tracks(8):
        fp = fingerprint(a, tr)
        rec = await db.get_cached_track(fp) if fp else None
        if rec and rec.get("cover_url"):
            cover_urls.append(str(rec["cover_url"]))
        if len(cover_urls) >= 4:
            break
    covers = await fetch_covers_bulk(cover_urls, limit=4) if cover_urls else []
    card_bytes = await asyncio.to_thread(
        render_taste_card,
        style_breakdown=breakdown,
        top_artists=top_a,
        likes_count=prof.likes_count,
        imports_count=prof.imports_count,
        covers=covers,
        lang=lang,
    )
    return text, kb, card_bytes


@router.message(Command("taste"))
@router.message(F.text.in_(ALL_MENU_LABELS["taste"]))
async def cmd_taste(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    text, kb, card_bytes = await _render_taste(db, user_row, with_card=True)
    if card_bytes:
        try:
            await message.answer_photo(
                photo=BufferedInputFile(card_bytes, filename="taste_dna.jpg"),
                caption=text,
                parse_mode="HTML",
                reply_markup=kb,
            )
            return
        except Exception as e:
            log.debug("taste card send fallback to text: %r", e)
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("taste:toggle:"))
async def cb_taste_toggle(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    col = cb.data.split(":")[-1]  # type: ignore[union-attr]
    if col not in ("daily_mix_enabled", "releases_enabled"):
        await cb.answer()
        return
    new_val = await db.toggle_user_flag(cb.from_user.id, col)
    user_row[col] = 1 if new_val else 0
    await cb.answer()
    if cb.message:
        text, kb, _ = await _render_taste(db, user_row, with_card=False)
        if cb.message.photo:
            await cb.message.edit_caption(caption=text, parse_mode="HTML", reply_markup=kb)
        else:
            await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "taste:lang")
async def cb_taste_lang(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    from bot.handlers.start import main_menu_keyboard

    new_lang = "en" if (user_row.get("lang") or "ru") == "ru" else "ru"
    await db.set_user_lang(cb.from_user.id, new_lang)
    user_row["lang"] = new_lang
    await cb.answer()
    if cb.message:
        is_photo = bool(cb.message.photo)
        text, kb, card_bytes = await _render_taste(db, user_row, with_card=is_photo)
        if is_photo and card_bytes:
            try:
                await cb.message.edit_media(
                    media=InputMediaPhoto(
                        media=BufferedInputFile(card_bytes, filename="taste_dna.jpg"),
                        caption=text,
                        parse_mode="HTML",
                    ),
                    reply_markup=kb,
                )
            except Exception:
                await cb.message.edit_caption(caption=text, parse_mode="HTML", reply_markup=kb)
        else:
            await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        await cb.message.answer(t(new_lang, "lang_set"), parse_mode="HTML", reply_markup=main_menu_keyboard(new_lang))
