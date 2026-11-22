"""My Wave, Daily Mix, New Releases radar, and Taste Profile handlers."""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.catalog import deezer_album_tracks
from bot.db import Database
from bot.delivery import deliver_track
from bot.i18n import ALL_MENU_LABELS, t
from bot.recs import build_daily_mix, build_taste_profile, compute_blend, find_new_releases, get_profile_tags, next_wave_batch

log = logging.getLogger(__name__)
router = Router(name="wave")


def _wave_panel_kb(lang: str, active_mode: str) -> InlineKeyboardMarkup:
    def _mark(mode_key: str, label_key: str) -> str:
        lbl = t(lang, label_key)
        return f"• {lbl} •" if active_mode == mode_key else lbl

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_more_wave"), callback_data="wave:next")],
            [
                InlineKeyboardButton(text=_mark("balance", "btn_mode_balance"), callback_data="wave:mode:balance"),
                InlineKeyboardButton(text=_mark("discovery", "btn_mode_discovery"), callback_data="wave:mode:discovery"),
                InlineKeyboardButton(text=_mark("familiar", "btn_mode_familiar"), callback_data="wave:mode:familiar"),
            ],
        ]
    )


def _mode_label(lang: str, mode: str, seed_text: str = "") -> str:
    if mode == "seed" and seed_text:
        return t(lang, "wave_mode_seed", seed=seed_text)
    return t(lang, f"wave_mode_{mode}" if mode in ("balance", "discovery", "familiar") else "wave_mode_balance")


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

    delivered = 0
    sem = asyncio.Semaphore(3)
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

    try:
        await status_msg.delete()
    except Exception:
        pass

    if delivered == 0:
        await bot.send_message(chat_id, t(lang, "wave_empty"), parse_mode="HTML")
        return

    sess = await db.get_wave_session(uid)
    s_lbl = f"{sess['seed_artist']} — {sess['seed_title']}" if sess and sess.get("seed_artist") else seed_text
    await bot.send_message(
        chat_id,
        t(lang, "wave_panel", mode=html.escape(_mode_label(lang, active_mode, s_lbl))),
        parse_mode="HTML",
        reply_markup=_wave_panel_kb(lang, active_mode),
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
    mode = cb.data.split(":")[-1]  # type: ignore[union-attr]
    await cb.answer()
    if cb.message:
        await run_wave(bot, db, chat_id=cb.message.chat.id, user_row=user_row, mode=mode)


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

    sub = f": {', '.join(tags[:3])}" if tags else ""
    await status.edit_text(t(lang, "mix_header", subtitle=html.escape(sub)), parse_mode="HTML")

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


@router.message(Command("releases"))
@router.message(F.text.in_(ALL_MENU_LABELS["releases"]))
async def cmd_releases(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    prof = await build_taste_profile(db, uid)
    if prof.empty:
        await message.answer(t(lang, "releases_empty_profile"), parse_mode="HTML")
        return

    status = await message.answer(t(lang, "releases_checking"), parse_mode="HTML")
    rels = await find_new_releases(db, uid, days=14, only_unseen=False)
    if not rels:
        await status.edit_text(t(lang, "releases_none"), parse_mode="HTML")
        return

    rows = [
        [
            InlineKeyboardButton(
                text=t(lang, "btn_get_release", artist=r.artist, title=r.title, date=r.release_date)[:62],
                callback_data=f"rel:alb:{r.album_id}",
            )
        ]
        for r in rels[:10]
    ]
    await status.edit_text(
        t(lang, "releases_header"),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await db.mark_releases_seen(uid, [r.release_key for r in rels])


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

    # Single or small EP (<= 6 tracks): deliver right away; larger album: save as playlist for batched delivery
    if len(tracks) <= 6:
        for tr in tracks:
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
                await asyncio.sleep(0.5)
            except PermissionError as e:
                await cb.message.answer(str(e))
                break
            except Exception as e:
                log.warning("release track failed: %s", e)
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


async def _render_taste(db: Database, user_row: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    prof = await build_taste_profile(db, uid)
    top_a = prof.top_artists(6)
    tags = await get_profile_tags(prof, limit=5, db=db) if top_a else []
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
    return text, _taste_kb(lang, mix_on, rel_on)


@router.message(Command("taste"))
@router.message(F.text.in_(ALL_MENU_LABELS["taste"]))
async def cmd_taste(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    text, kb = await _render_taste(db, user_row)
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
        text, kb = await _render_taste(db, user_row)
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "taste:lang")
async def cb_taste_lang(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    from bot.handlers.start import main_menu_keyboard

    new_lang = "en" if (user_row.get("lang") or "ru") == "ru" else "ru"
    await db.set_user_lang(cb.from_user.id, new_lang)
    user_row["lang"] = new_lang
    await cb.answer()
    if cb.message:
        text, kb = await _render_taste(db, user_row)
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        await cb.message.answer(t(new_lang, "lang_set"), parse_mode="HTML", reply_markup=main_menu_keyboard(new_lang))
