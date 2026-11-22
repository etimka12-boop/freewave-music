"""Access control middleware: invite-only gate, admin auto-registration, ban check, user injection."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, InlineQuery, Message, TelegramObject

from bot.config import get_settings
from bot.db import Database
from bot.i18n import detect_lang, t


class AccessMiddleware(BaseMiddleware):
    def __init__(self, db: Database) -> None:
        self.db = db

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = getattr(event, "from_user", None)
        if tg_user is None:
            return await handler(event, data)

        uid = tg_user.id
        is_admin = uid in get_settings().admin_id_set
        user = await self.db.get_user(uid)

        # Always let /start pass so invite deep-links (?start=inv_CODE) can be activated cleanly
        if isinstance(event, Message) and (event.text or "").startswith("/start"):
            data["db"] = self.db
            data["user_row"] = user
            return await handler(event, data)

        if user is None:
            if is_admin or await self.db.is_open_mode():
                user = await self.db.upsert_user(
                    uid,
                    username=tg_user.username or "",
                    first_name=tg_user.first_name or "",
                    lang=detect_lang(tg_user.language_code),
                    is_admin=is_admin,
                )
            else:
                lang = detect_lang(tg_user.language_code)
                if isinstance(event, Message):
                    await event.answer(t(lang, "access_denied"), parse_mode="HTML")
                elif isinstance(event, CallbackQuery):
                    await event.answer("Invite required", show_alert=True)
                elif isinstance(event, InlineQuery):
                    await event.answer([], cache_time=5)
                return None

        if user.get("is_banned") and not is_admin:
            lang = user.get("lang") or "ru"
            if isinstance(event, Message):
                await event.answer(t(lang, "banned"), parse_mode="HTML")
            elif isinstance(event, CallbackQuery):
                await event.answer(t(lang, "banned"), show_alert=True)
            elif isinstance(event, InlineQuery):
                await event.answer([], cache_time=5)
            return None

        if is_admin and not user.get("is_admin"):
            user = await self.db.upsert_user(
                uid,
                username=tg_user.username or "",
                first_name=tg_user.first_name or "",
                lang=user.get("lang") or "ru",
                is_admin=True,
            )
        else:
            await self.db.touch_user(uid)

        data["db"] = self.db
        data["user_row"] = user
        return await handler(event, data)
