"""Playlist imports (Yandex/Spotify/YouTube & .txt/.csv), parallel fast batches, search inside playlist, sync new tracks, channel export & sharing."""

from __future__ import annotations

import asyncio
import html
import logging
import secrets
import time
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.app_api import invalidate_app_user_cache
from bot.db import Database
from bot.delivery import deliver_track
from bot.guard import ServerOverloadedError, server_guard
from bot.i18n import ALL_MENU_LABELS, t
from bot.matching import fingerprint
from bot.net import _is_batch, set_batch_mode
from bot.parsers import (
    ParsedPlaylist,
    is_supported_music_url,
    parse_spreadsheet_bytes,
    parse_text_playlist,
    parse_url,
)

log = logging.getLogger(__name__)
router = Router(name="imports")

BATCH_SMALL = 10
BATCH_LARGE = 25
PARALLEL_WORKERS = 3

# Per-user interactive states
_awaiting_channel: dict[int, int] = {}  # user_id -> playlist_id
_searching_playlist: dict[int, int] = {}  # user_id -> playlist_id
_active_exports: set[int] = set()  # playlist_id
_cancel_batches: set[str] = set()  # batch_token
# Short-lived tokens for "Download all new / found" buttons: token -> (ts, pl_id, list[item_id])
_item_groups: dict[str, tuple[float, int, list[int]]] = {}


def _save_item_group(pl_id: int, item_ids: list[int]) -> str:
    now = time.monotonic()
    for k, (ts, _, _) in list(_item_groups.items()):
        if now - ts > 3600:
            _item_groups.pop(k, None)
    tok = secrets.token_hex(4)
    _item_groups[tok] = (now, pl_id, item_ids[:25])
    return tok


_SOURCE_BADGES: dict[str, tuple[str, str]] = {
    "yandex": ("🟡 Яндекс", "🟡 Yandex"),
    "vk": ("🔵 VK", "🔵 VK"),
    "spotify": ("🟢 Spotify", "🟢 Spotify"),
    "youtube": ("🔴 YouTube", "🔴 YouTube"),
    "soundcloud": ("🟠 SoundCloud", "🟠 SoundCloud"),
    "txt": ("📄 TXT", "📄 TXT"),
    "csv": ("📊 CSV", "📊 CSV"),
    "xlsx": ("📊 Excel", "📊 Excel"),
    "xls": ("📊 Excel", "📊 Excel"),
    "ods": ("📊 Таблица", "📊 Sheet"),
    "table": ("📊 Таблица", "📊 Sheet"),
    "gsheet": ("📗 Google Таблица", "📗 Google Sheet"),
    "favorites": ("❤️ Любимые", "❤️ Favorites"),
    "blend": ("🤝 Blend", "🤝 Blend"),
    "shared": ("🔗 Друг", "🔗 Shared"),
    "deezer_release": ("🆕 Релиз", "🆕 Release"),
}


def _source_badge(source: str, lang: str = "ru") -> str:
    pair = _SOURCE_BADGES.get(source or "")
    if not pair:
        return "📂"
    return pair[1] if lang == "en" else pair[0]


def _playlist_button_label(p: dict[str, Any], lang: str = "ru") -> str:
    src = str(p.get("source") or "")
    title = str(p.get("title") or "")
    if src == "favorites":
        return f"{title[:34]} ({p['total_count']})"
    badge = _source_badge(src, lang)
    return f"{badge} • {title[:26]} ({p['delivered_offset']}/{p['total_count']})"


def playlist_card_kb(
    lang: str,
    pl_id: int,
    offset: int,
    total: int,
    *,
    has_source_url: bool = True,
    allow_delete: bool = True,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if offset < total:
        next10 = min(total, offset + BATCH_SMALL)
        batch_row = [
            InlineKeyboardButton(
                text=t(lang, "btn_next_10", next_from=offset + 1, next_to=next10),
                callback_data=f"pl:next:{pl_id}:{BATCH_SMALL}",
            )
        ]
        if total - offset > BATCH_SMALL:
            next25 = min(total, offset + BATCH_LARGE)
            batch_row.append(
                InlineKeyboardButton(
                    text=t(lang, "btn_next_25", next_from=offset + 1, next_to=next25),
                    callback_data=f"pl:next:{pl_id}:{BATCH_LARGE}",
                )
            )
        rows.append(batch_row)

    if offset > 0 and total > 0:
        rows.append(
            [InlineKeyboardButton(text=t(lang, "btn_reset_pl"), callback_data=f"pl:reset:{pl_id}")]
        )

    action_row = [InlineKeyboardButton(text=t(lang, "btn_find_in_pl"), callback_data=f"pl:find:{pl_id}")]
    if has_source_url:
        action_row.append(InlineKeyboardButton(text=t(lang, "btn_sync_pl"), callback_data=f"pl:sync:{pl_id}"))
    rows.append(action_row)

    mid_row = [InlineKeyboardButton(text=t(lang, "btn_share_playlist"), callback_data=f"pl:share:{pl_id}")]
    if offset < total:
        mid_row.insert(0, InlineKeyboardButton(text=t(lang, "btn_to_channel"), callback_data=f"pl:chan:{pl_id}"))
    rows.append(mid_row)

    rows.append([InlineKeyboardButton(text=t(lang, "btn_import_other"), callback_data="pl:import_guide")])

    bottom_row = [InlineKeyboardButton(text=t(lang, "btn_back_playlists"), callback_data="pl:list")]
    if allow_delete:
        bottom_row.append(
            InlineKeyboardButton(text=t(lang, "btn_del_playlist"), callback_data=f"pl:delask:{pl_id}")
        )
    rows.append(bottom_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _pl_has_sync_url(pl: dict[str, Any]) -> bool:
    url = str(pl.get("source_url") or "")
    return url.startswith("http://") or url.startswith("https://")


async def _send_playlists_menu(target: Message, db: Database, user_row: dict[str, Any], *, edit: bool = False) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    pls = await db.list_playlists(uid, limit=20)
    import_btn = [InlineKeyboardButton(text=t(lang, "btn_import_other"), callback_data="pl:import_guide")]
    if not pls:
        kb = InlineKeyboardMarkup(inline_keyboard=[import_btn])
        if edit:
            await target.edit_text(t(lang, "playlists_empty"), parse_mode="HTML", reply_markup=kb)
        else:
            await target.answer(t(lang, "playlists_empty"), parse_mode="HTML", reply_markup=kb)
        return
    total_tracks = sum(int(p.get("total_count") or 0) for p in pls)
    rows = []
    for p in pls:
        is_fav = str(p.get("source") or "") == "favorites"
        row = [
            InlineKeyboardButton(
                text=_playlist_button_label(p, lang)[:52 if not is_fav else 62],
                callback_data=f"pl:open:{p['id']}",
            )
        ]
        if not is_fav:
            row.append(
                InlineKeyboardButton(
                    text="🗑",
                    callback_data=f"pl:delask:{p['id']}",
                )
            )
        rows.append(row)
    rows.append(import_btn)
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    header = t(lang, "playlists_header", count=len(pls), tracks=total_tracks)
    if edit:
        await target.edit_text(header, parse_mode="HTML", reply_markup=kb)
    else:
        await target.answer(header, parse_mode="HTML", reply_markup=kb)


async def _send_playlist_card(
    target: Message,
    lang: str,
    pl: dict[str, Any],
    *,
    edit: bool = False,
) -> None:
    pl_id = int(pl["id"])
    badge = _source_badge(str(pl.get("source") or ""), lang)
    src_line = "" if pl.get("source") == "favorites" else f"Площадка: <b>{badge}</b>\n" if lang == "ru" else f"Source: <b>{badge}</b>\n"
    delivered_lbl = "Выдано" if lang == "ru" else "Delivered"
    text = (
        f"📂 <b>{html.escape(pl['title'])}</b>\n"
        f"{src_line}"
        f"{delivered_lbl}: <b>{pl['delivered_offset']} / {pl['total_count']}</b>"
    )
    kb = playlist_card_kb(
        lang,
        pl_id,
        int(pl["delivered_offset"]),
        int(pl["total_count"]),
        has_source_url=_pl_has_sync_url(pl),
        allow_delete=str(pl.get("source") or "") != "favorites",
    )
    if edit:
        await target.edit_text(text, parse_mode="HTML", reply_markup=kb)
    else:
        await target.answer(text, parse_mode="HTML", reply_markup=kb)


async def _register_parsed_playlist(
    message: Message,
    bot: Bot,
    db: Database,
    user_row: dict[str, Any],
    parsed: ParsedPlaylist,
) -> None:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))

    if not parsed.items:
        await message.answer(t(lang, "import_empty"), parse_mode="HTML")
        return

    # Single track link -> deliver immediately!
    if len(parsed.items) == 1:
        it = parsed.items[0]
        wait = await message.answer(
            t(lang, "downloading", artist=html.escape(it.artist), title=html.escape(it.title)),
            parse_mode="HTML",
        )
        try:
            await deliver_track(
                bot, db,
                chat_id=message.chat.id, user_id=uid, lang=lang,
                artist=it.artist, title=it.title, album=it.album,
                duration_s=it.duration_s, catalog_ref=it.catalog_ref,
                record_event_kind="play", is_admin=is_admin,
            )
            await wait.delete()
        except Exception as e:
            await wait.edit_text(
                t(lang, "download_failed", artist=html.escape(it.artist), title=html.escape(it.title), reason=html.escape(str(e))),
                parse_mode="HTML",
            )
        return

    pl_id = await db.create_playlist(
        uid,
        parsed.title,
        parsed.source,
        parsed.source_url,
        [
            {
                "artist": x.artist,
                "title": x.title,
                "album": x.album,
                "duration_s": x.duration_s,
                "catalog_ref": x.catalog_ref,
            }
            for x in parsed.items
        ],
    )

    invalidate_app_user_cache(uid)
    await message.answer(
        t(lang, "import_ready", title=html.escape(parsed.title), count=len(parsed.items)),
        parse_mode="HTML",
        reply_markup=playlist_card_kb(
            lang,
            pl_id,
            0,
            len(parsed.items),
            has_source_url=parsed.source_url.startswith(("http://", "https://")),
        ),
    )


# --- Parallel batch delivery engine (3 concurrent workers + live progress + stop button) ---


async def _deliver_items_parallel(
    *,
    bot: Bot,
    db: Database,
    chat_id: int,
    user_row: dict[str, Any],
    items: list[dict[str, Any]],
    status_msg: Message,
    start_num: int,
    total_count: int,
    pl_id: int | None = None,
    advance_offset: bool = False,
) -> tuple[int, int, int, bool]:
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    batch_tok = secrets.token_hex(4)
    stop_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_stop_batch"), callback_data=f"pl:stop:{batch_tok}")]]
    )
    end_num = start_num + len(items) - 1

    async def _update_status(done_cnt: int) -> None:
        try:
            await status_msg.edit_text(
                t(lang, "batch_progress", start=start_num, end=end_num, total=total_count, done=done_cnt, count=len(items)),
                parse_mode="HTML",
                reply_markup=stop_kb,
            )
        except Exception:
            pass

    await _update_status(0)

    sem = asyncio.Semaphore(PARALLEL_WORKERS)
    sent = 0
    failed = 0
    done = 0
    max_pos = start_num - 1
    quota_hit = False
    stopped = False
    state_lock = asyncio.Lock()

    async def _worker(it: dict[str, Any]) -> None:
        nonlocal sent, failed, done, max_pos, quota_hit, stopped
        async with sem:
            if batch_tok in _cancel_batches or quota_hit:
                stopped = batch_tok in _cancel_batches
                return
            try:
                await deliver_track(
                    bot, db,
                    chat_id=chat_id,
                    user_id=uid,
                    lang=lang,
                    artist=it["artist"],
                    title=it["title"],
                    album=it.get("album", ""),
                    duration_s=int(it.get("duration_s") or 0),
                    catalog_ref=it.get("catalog_ref", ""),
                    record_event_kind="",
                    is_admin=is_admin,
                )
                if it.get("id"):
                    await db.update_playlist_item_status(int(it["id"]), "sent")
                async with state_lock:
                    sent += 1
            except PermissionError as e:
                async with state_lock:
                    if not quota_hit:
                        quota_hit = True
                        await bot.send_message(chat_id, str(e))
                return
            except Exception as e:
                log.warning("parallel item failed (%s - %s): %s", it["artist"], it["title"], e)
                if it.get("id"):
                    await db.update_playlist_item_status(int(it["id"]), "failed")
                async with state_lock:
                    failed += 1
            async with state_lock:
                done += 1
                pos_after = int(it.get("position", 0)) + 1
                if pos_after > max_pos:
                    max_pos = pos_after
                if advance_offset and pl_id is not None:
                    await db.advance_playlist_offset(pl_id, max_pos)
                if done % 2 == 0 or done == len(items):
                    await _update_status(done)

    tok = set_batch_mode(True)
    try:
        await asyncio.gather(*(_worker(it) for it in items))
    finally:
        _is_batch.reset(tok)
        if batch_tok in _cancel_batches:
            stopped = True
            _cancel_batches.discard(batch_tok)

    return sent, failed, max_pos, stopped


# --- Link import (Yandex Music / Spotify / YouTube) ---


@router.message(F.text.func(lambda s: bool(s) and is_supported_music_url(s)))
async def on_music_url(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    _searching_playlist.pop(message.from_user.id, None)  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    status = await message.answer(t(lang, "import_parsing"), parse_mode="HTML")
    try:
        parsed = await parse_url(message.text or "")
    except Exception as e:
        await status.edit_text(t(lang, "import_error", error=html.escape(str(e))), parse_mode="HTML")
        return
    await status.delete()
    await _register_parsed_playlist(message, bot, db, user_row, parsed)


# --- .txt / .csv file import ---


@router.message(F.document)
async def on_document_import(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    doc = message.document
    assert doc is not None
    lang = user_row.get("lang") or "ru"
    fname = (doc.file_name or "playlist.txt").strip()
    ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
    if ext not in ("txt", "csv", "tsv", "xlsx", "xlsm", "xls", "ods", "m3u", "m3u8"):
        if ext in ("numbers", "docx", "doc", "pdf", "json", "xml"):
            await message.answer(
                t(
                    lang,
                    "import_error",
                    error=f".{ext} не поддерживается — пришли таблицу в .xlsx, .xls, .ods, .csv, .tsv или .txt",
                ),
                parse_mode="HTML",
            )
        return
    if (doc.file_size or 0) > 15 * 1024 * 1024:
        await message.answer(t(lang, "import_error", error="файл больше 15 МБ"), parse_mode="HTML")
        return

    status = await message.answer(t(lang, "import_parsing"), parse_mode="HTML")
    try:
        buf = await bot.download(doc)
        raw_bytes = buf.read() if buf else b""
        title = fname.rsplit(".", 1)[0][:80]
        parsed = await asyncio.to_thread(parse_spreadsheet_bytes, raw_bytes, ext, title)
    except Exception as e:
        await status.edit_text(t(lang, "import_error", error=html.escape(str(e))), parse_mode="HTML")
        return
    await status.delete()
    if not parsed.items:
        await message.answer(
            t(
                lang,
                "import_error",
                error="в таблице не найдено треков — нужны колонки «Исполнитель» и «Название» или строки вида «Артист - Трек»",
            ),
            parse_mode="HTML",
        )
        return
    await _register_parsed_playlist(message, bot, db, user_row, parsed)


# --- Multi-line pasted tracklist (3+ lines with "Artist - Title") ---


@router.message(F.text.func(lambda s: bool(s) and s.count("\n") >= 2 and not s.startswith("/")))
async def on_multiline_list(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parsed = parse_text_playlist(message.text or "", title="Текстовый список")
    if len(parsed.items) < 2:
        return
    await _register_parsed_playlist(message, bot, db, user_row, parsed)


# --- Playlists menu & navigation ---


@router.message(Command("playlists"))
@router.message(F.text.in_(ALL_MENU_LABELS["playlists"]))
async def cmd_playlists(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    _searching_playlist.pop(message.from_user.id, None)  # type: ignore[union-attr]
    await _send_playlists_menu(message, db, user_row, edit=False)


@router.callback_query(F.data == "pl:list")
async def cb_playlists_back(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    _searching_playlist.pop(cb.from_user.id, None)
    await cb.answer()
    if cb.message:
        await _send_playlists_menu(cb.message, db, user_row, edit=True)


@router.callback_query(F.data == "pl:import_guide")
async def cb_import_guide(cb: CallbackQuery, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    await cb.answer()
    if cb.message:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_back_playlists"), callback_data="pl:list")]]
        )
        await cb.message.edit_text(t(lang, "import_other_guide"), parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("pl:open:"))
async def cb_open_playlist(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    _searching_playlist.pop(cb.from_user.id, None)
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=cb.from_user.id)
    if not pl:
        await cb.answer("Not found", show_alert=True)
        return
    await cb.answer()
    if cb.message:
        await _send_playlist_card(cb.message, lang, pl, edit=True)


@router.callback_query(F.data.startswith("pl:reset:"))
async def cb_reset_playlist(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    _searching_playlist.pop(cb.from_user.id, None)
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    ok = await db.reset_playlist_progress(pl_id, cb.from_user.id)
    if not ok:
        await cb.answer("Not found", show_alert=True)
        return
    pl = await db.get_playlist(pl_id, user_id=cb.from_user.id)
    await cb.answer(t(lang, "pl_reset_done"))
    if pl and cb.message:
        try:
            await _send_playlist_card(cb.message, lang, pl, edit=True)
        except Exception:
            pass


@router.callback_query(F.data.startswith("pl:delask:"))
@router.callback_query(F.data.startswith("pl:del:"))
async def cb_del_playlist_ask(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not pl:
        await cb.answer("Плейлист уже удалён" if lang == "ru" else "Playlist already deleted", show_alert=True)
        if cb.message:
            await _send_playlists_menu(cb.message, db, user_row, edit=True)
        return
    if str(pl.get("source") or "") == "favorites":
        await cb.answer("«Любимые» удалить нельзя" if lang == "ru" else "Favorites cannot be deleted", show_alert=True)
        return
    await cb.answer()
    title = html.escape(str(pl["title"]))
    cnt = int(pl.get("total_count") or 0)
    if lang == "ru":
        prompt = (
            f"🗑 <b>Удалить плейлист «{title}»?</b>\n\n"
            f"Треков внутри: <b>{cnt}</b>.\n"
            "Он сразу исчезнет и в боте, и в приложении FreeWave."
        )
        btn_ok, btn_cancel = "🗑 Да, удалить", "↩️ Отмена"
    else:
        prompt = (
            f"🗑 <b>Delete playlist '{title}'?</b>\n\n"
            f"Tracks inside: <b>{cnt}</b>.\n"
            "It will be removed from both the bot and the FreeWave app immediately."
        )
        btn_ok, btn_cancel = "🗑 Yes, delete", "↩️ Cancel"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=btn_ok, callback_data=f"pl:delok:{pl_id}"),
                InlineKeyboardButton(text=btn_cancel, callback_data="pl:list"),
            ]
        ]
    )
    if cb.message:
        await cb.message.edit_text(prompt, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("pl:delok:"))
async def cb_del_playlist_confirm(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    deleted = await db.delete_playlist(pl_id, uid)
    invalidate_app_user_cache(uid, pl_id)
    msg = (
        ("🗑 Плейлист удалён" if deleted else "Уже удалён")
        if lang == "ru"
        else ("🗑 Playlist deleted" if deleted else "Already deleted")
    )
    await cb.answer(msg)
    if cb.message:
        await _send_playlists_menu(cb.message, db, user_row, edit=True)


@router.callback_query(F.data.startswith("pl:stop:"))
async def cb_stop_batch(cb: CallbackQuery) -> None:
    tok = cb.data.split(":")[-1]  # type: ignore[union-attr]
    _cancel_batches.add(tok)
    await cb.answer("⏹ Останавливаю…")


# --- Fast parallel batch delivery (+10 or +25 tracks) ---


@router.callback_query(F.data.startswith("pl:next:"))
async def cb_next_batch(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    pl_id = int(parts[2])
    batch_sz = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else BATCH_SMALL
    batch_sz = min(max(batch_sz, 1), 30)

    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not pl or not cb.message:
        await cb.answer("Not found", show_alert=True)
        return

    offset = int(pl["delivered_offset"])
    total = int(pl["total_count"])
    if offset >= total:
        await cb.answer()
        await cb.message.answer(
            t(lang, "import_all_done", title=html.escape(pl["title"])),
            parse_mode="HTML",
            reply_markup=playlist_card_kb(lang, pl_id, offset, total, has_source_url=_pl_has_sync_url(pl)),
        )
        return

    await cb.answer()
    try:
        server_guard.try_enter_batch(uid, lang)
    except ServerOverloadedError as e:
        await cb.message.answer(str(e), parse_mode="HTML")
        return

    items = await db.get_playlist_slice(pl_id, offset, batch_sz)
    status = await cb.message.answer(
        t(lang, "import_batch_start", start=offset + 1, end=min(total, offset + len(items)), total=total),
        parse_mode="HTML",
    )

    try:
        sent, failed, processed, stopped = await _deliver_items_parallel(
            bot=bot,
            db=db,
            chat_id=cb.message.chat.id,
            user_row=user_row,
            items=items,
            status_msg=status,
            start_num=offset + 1,
            total_count=total,
            pl_id=pl_id,
            advance_offset=True,
        )
    finally:
        server_guard.leave_batch(uid)

    msg_key = "batch_stopped" if stopped else "import_batch_done"
    delivered_now, total_now = await db.recount_playlist_progress(pl_id)
    await status.edit_text(
        t(lang, msg_key, sent=sent, failed=failed, offset=delivered_now, total=total_now),
        parse_mode="HTML",
        reply_markup=playlist_card_kb(lang, pl_id, delivered_now, total_now, has_source_url=_pl_has_sync_url(pl)),
    )


# --- Search inside a playlist ---


@router.callback_query(F.data.startswith("pl:find:"))
async def cb_find_in_playlist(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=cb.from_user.id)
    if not pl or not cb.message:
        await cb.answer("Not found", show_alert=True)
        return
    _searching_playlist[cb.from_user.id] = pl_id
    await cb.answer()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}")]]
    )
    await cb.message.answer(
        t(lang, "pl_find_prompt", title=html.escape(pl["title"]), total=pl["total_count"]),
        parse_mode="HTML",
        reply_markup=kb,
    )


_ALL_MENU_STRINGS = {lbl for grp in ALL_MENU_LABELS.values() for lbl in grp}


@router.message(
    F.from_user.id.func(lambda uid: uid in _searching_playlist)
    & F.text.func(lambda s: bool(s) and not s.startswith("/") and s not in _ALL_MENU_STRINGS)
)
async def on_playlist_search_query(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    uid = message.from_user.id  # type: ignore[union-attr]
    pl_id = _searching_playlist.pop(uid, None)
    if not pl_id:
        return
    lang = user_row.get("lang") or "ru"
    query = (message.text or "").strip()
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not pl:
        return

    hits = await db.search_playlist_items(pl_id, query, limit=12)
    back_row = [
        InlineKeyboardButton(text=t(lang, "btn_find_in_pl"), callback_data=f"pl:find:{pl_id}"),
        InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}"),
    ]
    if not hits:
        await message.answer(
            t(lang, "pl_find_empty", title=html.escape(pl["title"]), query=html.escape(query)),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[back_row]),
        )
        return

    rows = [
        [
            InlineKeyboardButton(
                text=f"🎵 {h['artist']} — {h['title']}"[:62],
                callback_data=f"pl:item:{pl_id}:{h['id']}",
            )
        ]
        for h in hits
    ]
    if len(hits) > 1:
        gtok = _save_item_group(pl_id, [int(h["id"]) for h in hits[:10]])
        rows.append(
            [
                InlineKeyboardButton(
                    text=t(lang, "btn_dl_found_tracks", count=min(len(hits), 10)),
                    callback_data=f"pl:grp:{gtok}",
                )
            ]
        )
    rows.append(back_row)
    await message.answer(
        t(lang, "pl_find_results", title=html.escape(pl["title"]), query=html.escape(query)),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("pl:item:"))
async def cb_download_single_playlist_item(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    parts = (cb.data or "").split(":")
    pl_id, item_id = int(parts[2]), int(parts[3])
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    pl = await db.get_playlist(pl_id, user_id=uid)
    it = await db.get_playlist_item(pl_id, item_id) if pl else None
    if not it or not cb.message:
        await cb.answer("Not found", show_alert=True)
        return
    await cb.answer()
    wait = await cb.message.answer(
        t(lang, "downloading", artist=html.escape(it["artist"]), title=html.escape(it["title"])),
        parse_mode="HTML",
    )
    try:
        await deliver_track(
            bot, db,
            chat_id=cb.message.chat.id,
            user_id=uid,
            lang=lang,
            artist=it["artist"],
            title=it["title"],
            album=it.get("album", ""),
            duration_s=int(it.get("duration_s") or 0),
            catalog_ref=it.get("catalog_ref", ""),
            record_event_kind="play",
            is_admin=is_admin,
        )
        await db.update_playlist_item_status(item_id, "sent")
        await wait.delete()
    except Exception as e:
        await wait.edit_text(
            t(lang, "download_failed", artist=html.escape(it["artist"]), title=html.escape(it["title"]), reason=html.escape(str(e))),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith("pl:grp:"))
async def cb_download_item_group(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    tok = cb.data.split(":")[-1]  # type: ignore[union-attr]
    entry = _item_groups.get(tok)
    if not entry or not cb.message:
        await cb.answer("Список устарел — повторите действие", show_alert=True)
        return
    _, pl_id, item_ids = entry
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not pl:
        await cb.answer("Not found", show_alert=True)
        return
    items = await db.get_playlist_items_by_ids(pl_id, item_ids)
    if not items:
        await cb.answer("Empty", show_alert=True)
        return

    await cb.answer()
    status = await cb.message.answer(
        t(lang, "import_batch_start", start=1, end=len(items), total=len(items)),
        parse_mode="HTML",
    )
    sent, failed, _, stopped = await _deliver_items_parallel(
        bot=bot,
        db=db,
        chat_id=cb.message.chat.id,
        user_row=user_row,
        items=items,
        status_msg=status,
        start_num=1,
        total_count=len(items),
        pl_id=pl_id,
        advance_offset=False,
    )
    msg_key = "batch_stopped" if stopped else "import_batch_done"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}")]]
    )
    await status.edit_text(
        t(lang, msg_key, sent=sent, failed=failed, offset=sent + failed, total=len(items)),
        parse_mode="HTML",
        reply_markup=kb,
    )


# --- Sync newly added tracks from Yandex / Spotify / YouTube source URL ---


@router.callback_query(F.data.startswith("pl:sync:"))
async def cb_sync_playlist(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not pl or not cb.message:
        await cb.answer("Not found", show_alert=True)
        return
    if not _pl_has_sync_url(pl):
        await cb.answer(t(lang, "pl_sync_no_url"), show_alert=True)
        return

    await cb.answer()
    status = await cb.message.answer(t(lang, "pl_syncing", title=html.escape(pl["title"])), parse_mode="HTML")
    try:
        parsed = await parse_url(pl["source_url"])
    except Exception as e:
        await status.edit_text(t(lang, "import_error", error=html.escape(str(e))), parse_mode="HTML")
        return

    brand_new, moved_top, removed_cnt = await db.sync_playlist_items(
        pl_id,
        [
            {
                "artist": x.artist,
                "title": x.title,
                "album": x.album,
                "duration_s": x.duration_s,
                "catalog_ref": x.catalog_ref,
            }
            for x in parsed.items
        ],
    )
    invalidate_app_user_cache(uid, pl_id)
    # Put combined list in exact top-down playlist order (brand new + re-liked tracks moved to top)
    highlighted = sorted(brand_new + moved_top, key=lambda x: int(x["position"]))
    pl_updated = await db.get_playlist(pl_id, user_id=uid) or pl
    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}")]]
    )
    if not highlighted:
        extra = f" (удалено: {removed_cnt})" if removed_cnt else ""
        await status.edit_text(
            t(lang, "pl_sync_none", title=html.escape(pl["title"]), total=pl_updated["total_count"]) + extra,
            parse_mode="HTML",
            reply_markup=back_kb,
        )
        return

    new_ids = {int(x["id"]) for x in brand_new}
    lines = []
    for x in highlighted[:12]:
        tag = "🆕" if int(x["id"]) in new_ids else "⬆️"
        lines.append(f"{tag} <b>#{int(x['position']) + 1}</b> {html.escape(x['artist'])} — {html.escape(x['title'])}")
    if len(highlighted) > 12:
        lines.append(f"<i>… +{len(highlighted) - 12}</i>")

    gtok = _save_item_group(pl_id, [int(x["id"]) for x in highlighted[:25]])
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_dl_new_tracks", count=min(len(highlighted), 25)), callback_data=f"pl:grp:{gtok}")],
            [InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}")],
        ]
    )
    await status.edit_text(
        t(lang, "pl_sync_found", title=html.escape(pl["title"]), count=len(highlighted), preview="\n".join(lines)),
        parse_mode="HTML",
        reply_markup=kb,
    )


# --- Share & clone playlists between friends ---


@router.callback_query(F.data.startswith("pl:share:"))
async def cb_share_playlist(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    pl = await db.get_playlist(pl_id, user_id=cb.from_user.id)
    if not pl:
        await cb.answer("Not found", show_alert=True)
        return
    code = await db.ensure_playlist_share_code(pl_id, cb.from_user.id)
    if not code:
        await cb.answer("Error", show_alert=True)
        return
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=pl_{code}"
    await cb.answer()
    if cb.message:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}")]]
        )
        await cb.message.answer(
            t(lang, "share_card", title=html.escape(pl["title"]), count=pl["total_count"], link=link),
            parse_mode="HTML",
            reply_markup=kb,
        )


@router.callback_query(F.data.startswith("pl:clone:"))
async def cb_clone_playlist(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    code = cb.data.split(":")[-1]  # type: ignore[union-attr]
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    src = await db.get_playlist_by_share_code(code)
    if not src:
        await cb.answer(t(lang, "share_not_found"), show_alert=True)
        return
    new_id, title, items = await db.clone_playlist(int(src["id"]), uid)
    invalidate_app_user_cache(uid)
    await cb.answer("✅")
    if cb.message:
        await cb.message.answer(
            t(lang, "share_cloned", title=html.escape(title), count=len(items)),
            parse_mode="HTML",
            reply_markup=playlist_card_kb(lang, new_id, 0, len(items), has_source_url=False),
        )


# --- Direct uploaded/forwarded audio files -> remember in taste profile ---


@router.message(F.audio)
async def on_uploaded_audio(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    aud = message.audio
    assert aud is not None
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    artist = (aud.performer or "").strip()
    title = (aud.title or "").strip()
    if not artist or not title:
        fname = (aud.file_name or "").rsplit(".", 1)[0]
        if " - " in fname:
            artist, title = [x.strip() for x in fname.split(" - ", 1)]
        elif " — " in fname:
            artist, title = [x.strip() for x in fname.split(" — ", 1)]
    if not artist or not title:
        return
    fp = fingerprint(artist, title)
    await db.add_event(uid, fp, artist, title, "like")
    if not await db.get_cached_track(fp):
        await db.save_cached_track(
            fingerprint=fp,
            catalog_ref="",
            artist=artist,
            title=title,
            album="",
            duration_s=int(aud.duration or 0),
            bitrate_kbps=0,
            source="user_upload",
            source_url=f"tg:{aud.file_unique_id}",
            is_uncensored=True,
            file_id=aud.file_id,
            storage_chat_id=None,
            storage_msg_id=None,
        )
    await message.reply(
        t(lang, "audio_memorized", artist=html.escape(artist), title=html.escape(title)),
        parse_mode="HTML",
    )


# --- Export playlist directly into user's own private Telegram channel ---


@router.callback_query(F.data.startswith("pl:chan:"))
async def cb_ask_channel(cb: CallbackQuery, bot: Bot, user_row: dict[str, Any]) -> None:
    pl_id = int(cb.data.split(":")[-1])  # type: ignore[union-attr]
    lang = user_row.get("lang") or "ru"
    _awaiting_channel[cb.from_user.id] = pl_id
    me = await bot.get_me()
    await cb.answer()
    if cb.message:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn_back_playlist"), callback_data=f"pl:open:{pl_id}")]]
        )
        await cb.message.answer(
            t(lang, "channel_link_prompt", bot_username=me.username),
            parse_mode="HTML",
            reply_markup=kb,
        )


async def _export_to_channel_bg(
    bot: Bot,
    db: Database,
    *,
    pl_id: int,
    channel_id: int,
    user_row: dict[str, Any],
    notify_chat_id: int,
) -> None:
    if pl_id in _active_exports:
        return
    _active_exports.add(pl_id)
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    is_admin = bool(user_row.get("is_admin"))
    tok = set_batch_mode(True)
    try:
        pl = await db.get_playlist(pl_id, user_id=uid)
        if not pl:
            return
        offset = int(pl["delivered_offset"])
        total = int(pl["total_count"])
        sent, failed = 0, 0
        sem = asyncio.Semaphore(PARALLEL_WORKERS)

        while offset < total:
            items = await db.get_playlist_slice(pl_id, offset, 15)
            if not items or not any(it.get("status") == "pending" for it in items):
                break
            quota_hit = False

            async def _send_one(it: dict[str, Any]) -> None:
                nonlocal sent, failed, quota_hit
                async with sem:
                    if quota_hit:
                        return
                    try:
                        await deliver_track(
                            bot, db,
                            chat_id=channel_id,
                            user_id=uid,
                            lang=lang,
                            artist=it["artist"],
                            title=it["title"],
                            album=it.get("album", ""),
                            duration_s=int(it.get("duration_s") or 0),
                            catalog_ref=it.get("catalog_ref", ""),
                            record_event_kind="",
                            include_buttons=False,
                            is_admin=is_admin,
                        )
                        await db.update_playlist_item_status(int(it["id"]), "sent")
                        sent += 1
                    except PermissionError as e:
                        if not quota_hit:
                            quota_hit = True
                            await bot.send_message(notify_chat_id, str(e))
                    except Exception as e:
                        log.debug("channel export item failed: %s", e)
                        await db.update_playlist_item_status(int(it["id"]), "failed")
                        failed += 1
                    await asyncio.sleep(1.2)

            await asyncio.gather(*(_send_one(it) for it in items))
            offset, total = await db.recount_playlist_progress(pl_id)
            if quota_hit:
                return
        await bot.send_message(
            notify_chat_id,
            t(lang, "import_batch_done", sent=sent, failed=failed, offset=offset, total=total),
            parse_mode="HTML",
        )
    finally:
        _is_batch.reset(tok)
        _active_exports.discard(pl_id)


@router.message(
    F.from_user.id.func(lambda uid: uid in _awaiting_channel)
    & (F.forward_from_chat | F.text.regexp(r"^-100\d{6,}$"))
)
async def on_channel_bind(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    uid = message.from_user.id  # type: ignore[union-attr]
    pl_id = _awaiting_channel.get(uid)
    if not pl_id:
        return
    lang = user_row.get("lang") or "ru"
    if message.forward_from_chat:
        channel_id = message.forward_from_chat.id
    else:
        channel_id = int((message.text or "").strip())

    try:
        probe = await bot.send_message(channel_id, "🎧 FreeWave")
        await bot.delete_message(channel_id, probe.message_id)
    except Exception:
        await message.answer(t(lang, "channel_error"), parse_mode="HTML")
        return

    _awaiting_channel.pop(uid, None)
    pl = await db.get_playlist(pl_id, user_id=uid)
    if not pl:
        return
    await db.set_playlist_channel(pl_id, channel_id)
    rem = max(0, int(pl["total_count"]) - int(pl["delivered_offset"]))
    await message.answer(
        t(lang, "channel_linked", title=html.escape(pl["title"]), remaining=rem),
        parse_mode="HTML",
    )
    asyncio.create_task(
        _export_to_channel_bg(
            bot, db, pl_id=pl_id, channel_id=channel_id, user_row=user_row, notify_chat_id=message.chat.id
        )
    )
