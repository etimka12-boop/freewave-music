"""Start, invite activation, main menu keyboard, /help, and /lang handlers."""

from __future__ import annotations

from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from bot.config import get_settings
from bot.db import Database
from bot.i18n import (
    ALL_MENU_LABELS,
    BTN_DONATE,
    BTN_HELP,
    BTN_MIX,
    BTN_PLAYLISTS,
    BTN_RELEASES,
    BTN_SEARCH,
    BTN_TASTE,
    BTN_WAVE,
    detect_lang,
    t,
)

router = Router(name="start")


def main_menu_keyboard(lang: str) -> ReplyKeyboardMarkup:
    lg = lang if lang in ("ru", "en") else "ru"
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_SEARCH[lg]), KeyboardButton(text=BTN_WAVE[lg])],
            [KeyboardButton(text=BTN_MIX[lg]), KeyboardButton(text=BTN_RELEASES[lg])],
            [KeyboardButton(text=BTN_PLAYLISTS[lg]), KeyboardButton(text=BTN_TASTE[lg])],
            [KeyboardButton(text=BTN_DONATE[lg]), KeyboardButton(text=BTN_HELP[lg])],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def lang_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:set:ru"),
                InlineKeyboardButton(text="🇬🇧 English", callback_data="lang:set:en"),
            ]
        ]
    )


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    bot: Bot,
    db: Database,
    user_row: dict[str, Any] | None,
) -> None:
    tg = message.from_user
    assert tg is not None
    uid = tg.id
    is_admin = uid in get_settings().admin_id_set
    payload = (command.args or "").strip()
    default_lang = detect_lang(tg.language_code)

    if user_row is None:
        invite_code = ""
        if payload.lower().startswith("inv_"):
            invite_code = payload[4:].strip().upper()
        elif payload and len(payload) in (8, 9):
            invite_code = payload.strip().upper().replace("-", "")

        if is_admin or await db.is_open_mode():
            user_row = await db.upsert_user(
                uid,
                username=tg.username or "",
                first_name=tg.first_name or "",
                lang=default_lang,
                is_admin=is_admin,
            )
        elif invite_code:
            if not await db.consume_invite(invite_code):
                await message.answer(t(default_lang, "invite_invalid"), parse_mode="HTML")
                return
            user_row = await db.upsert_user(
                uid,
                username=tg.username or "",
                first_name=tg.first_name or "",
                lang=default_lang,
                is_admin=False,
                invite_code=invite_code,
            )
            await message.answer(t(default_lang, "invite_activated"), parse_mode="HTML")
        else:
            await message.answer(t(default_lang, "access_denied"), parse_mode="HTML")
            return
    elif user_row.get("is_banned") and not is_admin:
        await message.answer(t(user_row.get("lang") or "ru", "banned"), parse_mode="HTML")
        return

    lang = user_row.get("lang") or default_lang

    # Inline-search deep-link: https://t.me/<bot>?start=inl_<TOKEN>
    if payload.lower().startswith("inl_"):
        import html as hlib

        from bot.delivery import deliver_track
        from bot.handlers.inline import pop_or_get_inline_pick

        tr = pop_or_get_inline_pick(payload[4:].strip())
        if tr is not None:
            wait = await message.answer(
                t(lang, "downloading", artist=hlib.escape(tr.artist), title=hlib.escape(tr.title)),
                parse_mode="HTML",
                reply_markup=main_menu_keyboard(lang),
            )
            try:
                await deliver_track(
                    bot, db,
                    chat_id=message.chat.id,
                    user_id=int(user_row["telegram_id"]),
                    lang=lang,
                    artist=tr.artist,
                    title=tr.title,
                    album=tr.album,
                    duration_s=tr.duration_s,
                    cover_url=tr.cover_url,
                    catalog_ref=tr.ref,
                    record_event_kind="play",
                    is_admin=bool(user_row.get("is_admin")),
                )
                await wait.delete()
            except Exception as e:
                await wait.edit_text(
                    t(lang, "download_failed", artist=hlib.escape(tr.artist), title=hlib.escape(tr.title), reason=hlib.escape(str(e))),
                    parse_mode="HTML",
                )
            return

    # Spotify-Blend taste compatibility deep-link: https://t.me/<bot>?start=blend_<CODE>
    if payload.lower().startswith("blend_"):
        from bot.handlers.wave import handle_blend_link

        await handle_blend_link(message, bot, db, user_row, payload[6:].strip())
        return

    # Shared playlist deep-link: https://t.me/<bot>?start=pl_<SHARE_CODE>
    if payload.lower().startswith("pl_"):
        import html as hlib

        share_code = payload[3:].strip().upper()
        shared = await db.get_playlist_by_share_code(share_code)
        if not shared:
            await message.answer(t(lang, "share_not_found"), parse_mode="HTML", reply_markup=main_menu_keyboard(lang))
            return
        preview_items = await db.get_playlist_slice(int(shared["id"]), 0, 8)
        lines = [f"{i + 1}. {hlib.escape(it['artist'])} — {hlib.escape(it['title'])}" for i, it in enumerate(preview_items)]
        if int(shared["total_count"]) > len(preview_items):
            lines.append(f"<i>… +{int(shared['total_count']) - len(preview_items)}</i>")
        owner = f"@{shared['owner_username']}" if shared.get("owner_username") else hlib.escape(shared.get("owner_name") or "User")
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t(lang, "btn_clone_playlist"), callback_data=f"pl:clone:{share_code}")]
            ]
        )
        await message.answer(
            t(
                lang,
                "share_preview",
                author=owner,
                title=hlib.escape(shared["title"]),
                count=shared["total_count"],
                preview="\n".join(lines),
            ),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return

    await message.answer(t(lang, "welcome"), parse_mode="HTML", reply_markup=main_menu_keyboard(lang))


@router.message(Command("help"))
@router.message(F.text.in_(ALL_MENU_LABELS["help"]))
async def cmd_help(message: Message, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    await message.answer(t(lang, "help"), parse_mode="HTML", reply_markup=main_menu_keyboard(lang))


@router.message(Command("lang"))
async def cmd_lang(message: Message, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    await message.answer(t(lang, "lang_prompt"), reply_markup=lang_keyboard())


@router.callback_query(F.data.startswith("lang:set:"))
async def cb_set_lang(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    new_lang = cb.data.split(":")[-1]  # type: ignore[union-attr]
    if new_lang not in ("ru", "en"):
        await cb.answer()
        return
    await db.set_user_lang(cb.from_user.id, new_lang)
    await cb.answer()
    if cb.message:
        await cb.message.answer(
            t(new_lang, "lang_set"),
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(new_lang),
        )
