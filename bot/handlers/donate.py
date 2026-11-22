"""Voluntary donations via Telegram Stars (XTR) and crypto wallets (from DB or wallets.txt)."""

from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

from bot.config import get_settings
from bot.db import Database
from bot.i18n import ALL_MENU_LABELS, t

log = logging.getLogger(__name__)
router = Router(name="donate")

STAR_AMOUNTS = (25, 50, 100, 250, 500)


def _wallets_file() -> Path:
    return get_settings().data_dir / "wallets.txt"


async def _load_wallets_text(db: Database) -> str:
    # Prefer kv_settings ('donate_wallets'), fallback to <DATA_DIR>/wallets.txt
    val = (await db.get_kv("donate_wallets") or "").strip()
    if val:
        return val
    wf = _wallets_file()
    if wf.is_file():
        return wf.read_text(encoding="utf-8", errors="ignore").strip()
    return ""


def _format_wallets_html(raw: str) -> str:
    """Format 'LABEL: ADDRESS' lines with tap-to-copy <code> blocks."""
    out: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            label, addr = line.split(":", 1)
            label, addr = label.strip(), addr.strip()
            if label and addr:
                out.append(f"• <b>{html.escape(label)}:</b>\n  <code>{html.escape(addr)}</code>")
                continue
        out.append(f"<code>{html.escape(line)}</code>")
    return "\n".join(out)


def _donate_kb(lang: str, has_wallets: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="⭐ 25", callback_data="don:stars:25"),
            InlineKeyboardButton(text="⭐ 50", callback_data="don:stars:50"),
            InlineKeyboardButton(text="⭐ 100", callback_data="don:stars:100"),
        ],
        [
            InlineKeyboardButton(text="⭐ 250", callback_data="don:stars:250"),
            InlineKeyboardButton(text="⭐ 500", callback_data="don:stars:500"),
        ],
    ]
    if has_wallets:
        rows.append([InlineKeyboardButton(text=t(lang, "donate_wallets_btn"), callback_data="don:wallets")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("donate", "support"))
@router.message(F.text.in_(ALL_MENU_LABELS["donate"]))
async def cmd_donate(message: Message, db: Database, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    wallets = await _load_wallets_text(db)
    await message.answer(
        t(lang, "donate_intro"),
        parse_mode="HTML",
        reply_markup=_donate_kb(lang, has_wallets=bool(wallets)),
    )


@router.callback_query(F.data == "don:back")
async def cb_donate_back(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    wallets = await _load_wallets_text(db)
    await cb.answer()
    if cb.message:
        await cb.message.edit_text(
            t(lang, "donate_intro"),
            parse_mode="HTML",
            reply_markup=_donate_kb(lang, has_wallets=bool(wallets)),
        )


@router.callback_query(F.data == "don:wallets")
async def cb_donate_wallets(cb: CallbackQuery, db: Database, user_row: dict[str, Any]) -> None:
    lang = user_row.get("lang") or "ru"
    raw = await _load_wallets_text(db)
    await cb.answer()
    if not cb.message:
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "donate_back_btn"), callback_data="don:back")]]
    )
    if not raw:
        await cb.message.edit_text(t(lang, "donate_wallets_empty"), parse_mode="HTML", reply_markup=kb)
        return
    body = _format_wallets_html(raw)
    await cb.message.edit_text(
        t(lang, "donate_wallets_header", body=body),
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("don:stars:"))
async def cb_donate_stars(cb: CallbackQuery, bot: Bot, user_row: dict[str, Any]) -> None:
    amt_s = (cb.data or "").split(":")[-1]
    if not amt_s.isdigit() or int(amt_s) not in STAR_AMOUNTS:
        await cb.answer()
        return
    stars = int(amt_s)
    lang = user_row.get("lang") or "ru"
    await cb.answer()
    if not cb.message:
        return
    await bot.send_invoice(
        chat_id=cb.message.chat.id,
        title=t(lang, "donate_invoice_title", stars=stars),
        description=t(lang, "donate_invoice_desc"),
        payload=f"donate_xtr_{stars}",
        provider_token="",  # Empty string is required by Telegram Bot API for Stars (XTR)
        currency="XTR",
        prices=[LabeledPrice(label=f"{stars} ⭐", amount=stars)],
    )


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(message: Message, bot: Bot, db: Database, user_row: dict[str, Any]) -> None:
    pay = message.successful_payment
    assert pay is not None
    uid = int(user_row["telegram_id"])
    lang = user_row.get("lang") or "ru"
    stars = int(pay.total_amount)
    await db.record_donation(uid, pay.currency, stars, payload=pay.invoice_payload, grant_days=30)
    await message.answer(t(lang, "donate_thanks", stars=stars), parse_mode="HTML")

    # Notify admins directly in Telegram (external admin panels can also read the donations table)
    uname = f"@{user_row['username']}" if user_row.get("username") else html.escape(user_row.get("first_name") or "user")
    for aid in get_settings().admin_id_set:
        if aid == uid:
            continue
        try:
            await bot.send_message(
                aid,
                f"💝 <b>Новый донат!</b> {uname} (<code>{uid}</code>) отправил <b>{stars} ⭐</b>",
                parse_mode="HTML",
            )
        except Exception:
            pass


# --- Admin command to set/update public donation wallet addresses directly from Telegram ---


@router.message(Command("set_wallets"))
async def cmd_set_wallets(message: Message, command: CommandObject, db: Database, user_row: dict[str, Any]) -> None:
    uid = message.from_user.id  # type: ignore[union-attr]
    if uid not in get_settings().admin_id_set and not user_row.get("is_admin"):
        return
    arg = (command.args or "").strip()
    if not arg:
        cur = await _load_wallets_text(db)
        preview = f"\n\nТекущие:\n{_format_wallets_html(cur)}" if cur else ""
        await message.answer(
            "🪙 <b>Настройка кошельков для /donate</b>\n\n"
            "Пришли команду с публичными адресами (каждый с новой строки):\n"
            "<pre>/set_wallets\nTON: UQ...\nUSDT (TRC20): T...\nBTC: bc1...</pre>\n"
            "Удалить кошельки: <code>/set_wallets off</code>" + preview,
            parse_mode="HTML",
        )
        return
    if arg.lower() in ("off", "clear", "none"):
        await db.set_kv("donate_wallets", "")
        _wallets_file().unlink(missing_ok=True)
        await message.answer("✅ Крипто-кошельки скрыты (остались только Telegram Stars ⭐).")
        return
    await db.set_kv("donate_wallets", arg)
    _wallets_file().write_text(arg + "\n", encoding="utf-8")
    await message.answer(
        f"✅ <b>Кошельки сохранены и отображаются в /donate:</b>\n\n{_format_wallets_html(arg)}",
        parse_mode="HTML",
    )
