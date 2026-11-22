"""Admin commands: invite links, access mode, users/ban, storage channel, stats, and branding/avatar."""

from __future__ import annotations

import html
import time
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.branding import apply_bot_branding, generate_avatar
from bot.config import get_settings
from bot.db import Database
from bot.guard import server_guard
from bot.i18n import BRAND_DESCRIPTION, BRAND_NAME, BRAND_SHORT_DESC

router = Router(name="admin")
_awaiting_storage_admin: set[int] = set()


def _is_admin(user_row: dict[str, Any] | None, uid: int) -> bool:
    return uid in get_settings().admin_id_set or bool(user_row and user_row.get("is_admin"))


async def _admin_panel_text(bot: Bot, db: Database) -> str:
    st = await db.stats()
    open_mode = await db.is_open_mode()
    storage_id = await db.get_storage_channel_id()
    mode_str = "🌍 Открытый (все могут войти)" if open_mode else "🔒 По инвайт-ссылке"
    storage_str = f"<code>{storage_id}</code> (copyMessage)" if storage_id else "не задан (режим file_id)"
    me = await bot.get_me()
    return (
        f"🛠 <b>Админ-панель @{me.username}</b>\n\n"
        f"• Режим доступа: <b>{mode_str}</b>\n"
        f"• Канал-хранилище: {storage_str}\n"
        f"• Ресурсы сервера: <code>{server_guard.status_line()}</code>\n"
        f"• Пользователей: <b>{st['users']}</b> (активных 24ч: {st['active_24h']})\n"
        f"• Активных инвайтов: <b>{st['active_invites']}</b>\n"
        f"• Кэш треков: <b>{st['cached_tracks']}</b> (выдач: {st['cache_hits']})\n"
        f"• Плейлистов: <b>{st['playlists']}</b> • Событий вкуса: <b>{st['events']}</b>\n\n"
        "<b>Команды:</b>\n"
        "<code>/invite [лимит=1] [дней=7] [заметка]</code> — создать инвайт-ссылку\n"
        "<code>/invites</code> — список и отзыв инвайтов\n"
        "<code>/users</code> — пользователи (<code>/ban ID</code>, <code>/unban ID</code>)\n"
        "<code>/mode</code> — переключить инвайт / открытый режим\n"
        "<code>/set_storage</code> — привязать канал-хранилище кэша\n"
        "<code>/set_wallets</code> — задать крипто-кошельки для /donate\n"
        "<code>/brand</code> — обновить RU/EN описания и получить аватар для BotFather"
    )


def _admin_keyboard(open_mode: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="➕ Инвайт (1 раз / 7д)", callback_data="adm:inv:1:7"),
                InlineKeyboardButton(text="➕ Инвайт (10 раз / 30д)", callback_data="adm:inv:10:30"),
            ],
            [
                InlineKeyboardButton(
                    text="🔒 Включить инвайты" if open_mode else "🌍 Открыть для всех",
                    callback_data="adm:toggle_mode",
                ),
                InlineKeyboardButton(text="🎨 Брендинг + Аватар", callback_data="adm:brand"),
            ],
        ]
    )


@router.message(Command("admin", "stats"))
async def cmd_admin(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    open_mode = await db.is_open_mode()
    await message.answer(
        await _admin_panel_text(bot, db),
        parse_mode="HTML",
        reply_markup=_admin_keyboard(open_mode),
    )


@router.message(Command("invite"))
async def cmd_invite(
    message: Message, command: CommandObject, bot: Bot, db: Database, user_row: dict[str, Any]
) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    parts = (command.args or "").split(maxsplit=2)
    max_uses = int(parts[0]) if len(parts) >= 1 and parts[0].isdigit() else 1
    days = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 7
    note = parts[2] if len(parts) >= 3 else ""
    inv = await db.create_invite(message.from_user.id, max_uses=max_uses, days=days, note=note)  # type: ignore[union-attr]
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=inv_{inv['code']}"
    exp_str = f"{days} дн." if days > 0 else "бессрочно"
    await message.answer(
        f"🎟 <b>Инвайт создан</b>\n\n"
        f"Ссылка:\n<code>{link}</code>\n\n"
        f"Код: <code>{inv['code']}</code> • Лимит: <b>{max_uses}</b> • Срок: <b>{exp_str}</b>"
        + (f"\nЗаметка: {html.escape(note)}" if note else ""),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("adm:inv:"))
async def cb_quick_invite(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, cb.from_user.id):
        await cb.answer("Forbidden", show_alert=True)
        return
    _, _, uses_s, days_s = cb.data.split(":")  # type: ignore[union-attr]
    inv = await db.create_invite(cb.from_user.id, max_uses=int(uses_s), days=int(days_s))
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=inv_{inv['code']}"
    await cb.answer("Инвайт создан")
    if cb.message:
        await cb.message.answer(
            f"🎟 <b>Новая инвайт-ссылка</b> (лимит {uses_s}, {days_s} дн.):\n<code>{link}</code>",
            parse_mode="HTML",
        )


@router.message(Command("invites"))
async def cmd_invites(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    rows = await db.list_invites(20)
    if not rows:
        await message.answer("Инвайтов пока нет. Создай через <code>/invite</code>.", parse_mode="HTML")
        return
    me = await bot.get_me()
    now = int(time.time())
    lines = ["🎟 <b>Инвайты:</b>\n"]
    kb_rows = []
    for r in rows:
        active = (not r["revoked"]) and r["used_count"] < r["max_uses"] and (not r["expires_at"] or r["expires_at"] > now)
        icon = "🟢" if active else "⚪"
        note = f" — {html.escape(r['note'])}" if r["note"] else ""
        lines.append(
            f"{icon} <code>{r['code']}</code> ({r['used_count']}/{r['max_uses']}){note}\n"
            f"   <code>https://t.me/{me.username}?start=inv_{r['code']}</code>"
        )
        if active:
            kb_rows.append([InlineKeyboardButton(text=f"🚫 Отозвать {r['code']}", callback_data=f"adm:rev:{r['code']}")])
    await message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows[:8]) if kb_rows else None,
    )


@router.callback_query(F.data.startswith("adm:rev:"))
async def cb_revoke(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, cb.from_user.id):
        await cb.answer("Forbidden", show_alert=True)
        return
    code = cb.data.split(":")[-1]  # type: ignore[union-attr]
    await db.revoke_invite(code)
    await cb.answer(f"Инвайт {code} отозван", show_alert=True)


@router.message(Command("mode"))
async def cmd_mode(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    new_open = not await db.is_open_mode()
    await db.set_kv("open_mode", "1" if new_open else "0")
    label = "🌍 Открытый режим (вход без инвайта)" if new_open else "🔒 Закрытый режим (строго по инвайт-ссылке)"
    await message.answer(f"✅ Режим доступа переключён: <b>{label}</b>", parse_mode="HTML")


@router.callback_query(F.data == "adm:toggle_mode")
async def cb_toggle_mode(cb: CallbackQuery, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, cb.from_user.id):
        await cb.answer("Forbidden", show_alert=True)
        return
    new_open = not await db.is_open_mode()
    await db.set_kv("open_mode", "1" if new_open else "0")
    await cb.answer("Режим обновлён")
    if cb.message:
        await cb.message.edit_text(
            await _admin_panel_text(bot, db),
            parse_mode="HTML",
            reply_markup=_admin_keyboard(new_open),
        )


@router.message(Command("users"))
async def cmd_users(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    users = await db.list_users(30)
    lines = [f"👥 <b>Пользователи ({len(users)}):</b>\n"]
    for u in users:
        uname = f"@{u['username']}" if u["username"] else html.escape(u["first_name"] or "user")
        flags = []
        if u["is_admin"]:
            flags.append("admin")
        if u["is_banned"]:
            flags.append("BANNED")
        if u["invite_code"]:
            flags.append(f"inv:{u['invite_code']}")
        fl = f" [{', '.join(flags)}]" if flags else ""
        lines.append(f"• <code>{u['telegram_id']}</code> {uname} ({u['lang']}){fl}")
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("ban", "unban"))
async def cmd_ban(message: Message, command: CommandObject, db: Database, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    arg = (command.args or "").strip()
    if not arg.isdigit():
        await message.answer("Использование: <code>/ban 123456789</code>", parse_mode="HTML")
        return
    target = int(arg)
    if target in get_settings().admin_id_set:
        await message.answer("Нельзя забанить главного админа.")
        return
    ban = (message.text or "").startswith("/ban")
    await db.set_user_ban(target, ban)
    await message.answer(f"{'⛔ Забанен' if ban else '✅ Разбанен'}: <code>{target}</code>", parse_mode="HTML")


async def _bind_storage_channel(message: Message, bot: Bot, db: Database, cid: int) -> None:
    try:
        test_msg = await bot.send_message(cid, "🎵 FreeWave storage channel connected.")
        await bot.delete_message(cid, test_msg.message_id)
    except Exception as e:
        await message.answer(
            f"❌ Бот не может писать в канал <code>{cid}</code>: {html.escape(str(e))}\n"
            "Убедись, что бот добавлен админом канала с правом публикации и удаления сообщений.",
            parse_mode="HTML",
        )
        return
    await db.set_kv("storage_channel_id", str(cid))
    await message.answer(
        f"✅ <b>Канал-хранилище привязан:</b> <code>{cid}</code>\n"
        "Все новые треки будут сохраняться туда и раздаваться через <code>copyMessage</code> "
        "(кэш переживёт даже смену токена бота).",
        parse_mode="HTML",
    )


@router.message(Command("set_storage"))
async def cmd_set_storage(message: Message, command: CommandObject, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    uid = message.from_user.id  # type: ignore[union-attr]
    if not _is_admin(user_row, uid):
        return
    arg = (command.args or "").strip()
    if arg.lower() in ("off", "clear", "none"):
        _awaiting_storage_admin.discard(uid)
        await db.set_kv("storage_channel_id", "")
        await message.answer("✅ Канал-хранилище отключён (работаем через прямой кэш file_id).")
        return
    if arg.lstrip("-").isdigit():
        _awaiting_storage_admin.discard(uid)
        await _bind_storage_channel(message, bot, db, int(arg))
        return
    # No ID passed -> enter effortless "forward any post from your private channel" mode!
    _awaiting_storage_admin.add(uid)
    me = await bot.get_me()
    await message.answer(
        "📦 <b>Привязка закрытого канала-хранилища (резервка кэша)</b>\n\n"
        "1. Создай новый <b>частный (приватный)</b> Telegram-канал (например «FreeWave Storage»).\n"
        f"2. Добавь <code>@{me.username}</code> в администраторы канала (право публиковать и удалять сообщения).\n"
        "3. Напиши в этом канале любое сообщение (хоть точку) и <b>перешли его сюда</b> (либо введи <code>/set_storage -100...</code>).",
        parse_mode="HTML",
    )


@router.message(
    F.from_user.id.func(lambda uid: uid in _awaiting_storage_admin)
    & (F.forward_from_chat | F.text.regexp(r"^-100\d{6,}$"))
)
async def on_admin_storage_forward(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    uid = message.from_user.id  # type: ignore[union-attr]
    if not _is_admin(user_row, uid):
        _awaiting_storage_admin.discard(uid)
        return
    cid = message.forward_from_chat.id if message.forward_from_chat else int((message.text or "").strip())
    _awaiting_storage_admin.discard(uid)
    await _bind_storage_channel(message, bot, db, cid)


async def _send_branding_pack(chat_id: int, bot: Bot) -> None:
    report = await apply_bot_branding(bot)
    avatar_path = generate_avatar()
    me = await bot.get_me()
    bot_handle = f"@{me.username}" if me.username else "твоего бота"
    summary = (
        "🎨 <b>Брендинг RU / EN применён через Telegram Bot API</b>\n"
        f"<code>{html.escape(', '.join(report))}</code>\n\n"
        f"<b>RU Name:</b> {html.escape(BRAND_NAME['ru'])}\n"
        f"<b>EN Name:</b> {html.escape(BRAND_NAME['en'])}\n"
        f"<b>RU Short:</b> {html.escape(BRAND_SHORT_DESC['ru'])}\n"
        f"<b>EN Short:</b> {html.escape(BRAND_SHORT_DESC['en'])}\n\n"
        "🖼 <b>Аватар бота</b> прикреплён ниже. Telegram API не разрешает боту менять собственный аватар — "
        f"просто перешли это фото в <b>@BotFather → /setuserpic → {html.escape(bot_handle)}</b>."
    )
    await bot.send_message(chat_id, summary, parse_mode="HTML")
    await bot.send_photo(
        chat_id,
        FSInputFile(avatar_path),
        caption="Аватар FreeWave (1024×1024 PNG) → перешли в @BotFather (/setuserpic)",
    )
    await bot.send_message(
        chat_id,
        f"<b>Полное описание (RU):</b>\n<pre>{html.escape(BRAND_DESCRIPTION['ru'])}</pre>\n\n"
        f"<b>Full Description (EN):</b>\n<pre>{html.escape(BRAND_DESCRIPTION['en'])}</pre>",
        parse_mode="HTML",
    )


@router.message(Command("brand"))
async def cmd_brand(message: Message, bot: Bot, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, message.from_user.id):  # type: ignore[union-attr]
        return
    await _send_branding_pack(message.chat.id, bot)


@router.callback_query(F.data == "adm:brand")
async def cb_brand(cb: CallbackQuery, bot: Bot, user_row: dict[str, Any]) -> None:
    if not _is_admin(user_row, cb.from_user.id):
        await cb.answer("Forbidden", show_alert=True)
        return
    await cb.answer("Применяю брендинг…")
    if cb.message:
        await _send_branding_pack(cb.message.chat.id, bot)
