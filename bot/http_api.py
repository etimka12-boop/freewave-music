"""HTTP API server for native FreeWave mobile and desktop clients."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import time
from typing import Any

from aiogram import Bot
from aiohttp import web

from bot.app_api import register_app_api_routes
from bot.config import get_settings
from bot.db import Database
from bot.delivery import track_keyboard

log = logging.getLogger(__name__)

_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def _json_response(data: dict[str, Any], status: int = 200) -> web.Response:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    resp = web.Response(text=body, status=status, content_type="application/json")
    if len(body) >= 512:
        resp.enable_compression()
    return resp


_LOGGED_API_PREFIXES = (
    "/api/app/auth/",
    "/api/app/me",
    "/api/app/home",
    "/api/app/playlists",
    "/api/app/favorites",
    "/api/app/wave/",
    "/api/app/stream",
)


@web.middleware
async def _security_headers_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    t0 = time.monotonic()
    path = request.path
    remote = (request.remote or "?").split("%", 1)[0]
    try:
        resp = await handler(request)
    except web.HTTPException as ex:
        ex.headers.setdefault("X-Content-Type-Options", "nosniff")
        ex.headers.setdefault("X-Frame-Options", "DENY")
        ex.headers.setdefault("Referrer-Policy", "no-referrer")
        if path.startswith("/api/") and ex.status >= 400:
            ms = int((time.monotonic() - t0) * 1000)
            log.warning("api %s %s %s -> %d (%dms)", remote, request.method, path, ex.status, ms)
        raise
    except Exception:
        ms = int((time.monotonic() - t0) * 1000)
        log.exception("api %s %s %s -> 500 (%dms)", remote, request.method, path, ms)
        raise
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    status = getattr(resp, "status", 200)
    if path.startswith("/api/"):
        ms = int((time.monotonic() - t0) * 1000)
        clen = getattr(resp, "content_length", None)
        if status >= 400:
            log.warning("api %s %s %s -> %d len=%s (%dms)", remote, request.method, path, status, clen, ms)
        elif any(path.startswith(p) for p in _LOGGED_API_PREFIXES):
            log.info("api %s %s %s -> %d len=%s (%dms)", remote, request.method, path, status, clen, ms)
    return resp


def _is_allowed_ip(remote: str | None) -> bool:
    if not remote:
        return False
    host = remote.split("%", 1)[0].strip()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or (ip.version == 4 and ip in _TAILSCALE_NET)


async def _sync_tg_markup(
    bot: Bot,
    db: Database,
    *,
    user_id: int,
    track_id: int,
    liked: bool,
) -> None:
    if track_id <= 0:
        return
    try:
        msgs = await db.list_delivered_messages_for_track(user_id, track_id, limit=3)
        kb = track_keyboard(track_id, liked=liked)
        for m in msgs:
            try:
                await asyncio.wait_for(
                    bot.edit_message_reply_markup(
                        chat_id=int(m["chat_id"]),
                        message_id=int(m["message_id"]),
                        reply_markup=kb,
                    ),
                    timeout=5.0,
                )
            except Exception:
                pass
    except Exception as e:
        log.debug("http_api markup sync failed: %r", e)


async def _load_user_and_lang(db: Database, uid: int) -> tuple[dict[str, Any], str]:
    user_row = await db.get_user(uid)
    if not user_row:
        user_row = {"telegram_id": uid, "lang": "ru", "is_admin": 1}
    return user_row, (user_row.get("lang") or "ru")


async def _read_json(request: web.Request) -> dict[str, Any]:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def create_http_app(bot: Bot, db: Database) -> web.Application:
    """Build aiohttp web.Application exposing /health and /api/app/* routes."""
    app = web.Application(middlewares=[_security_headers_middleware], client_max_size=24 * 1024 * 1024)

    async def handle_health(_request: web.Request) -> web.Response:
        return _json_response({"ok": True, "app": "FreeWave"})

    app.router.add_get("/health", handle_health)
    register_app_api_routes(
        app,
        bot,
        db,
        check_ip_fn=_is_allowed_ip,
        json_resp_fn=_json_response,
        read_json_fn=_read_json,
        load_user_fn=_load_user_and_lang,
        sync_markup_fn=_sync_tg_markup,
    )
    return app


async def start_http_api(bot: Bot, db: Database) -> web.AppRunner | None:
    """Start FreeWave HTTP API server if enabled; returns AppRunner or None."""
    settings = get_settings()
    if not settings.app_api_enabled:
        return None

    app = create_http_app(bot, db)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=2.0)
    await runner.setup()
    site = web.TCPSite(runner, settings.app_api_host, settings.app_api_port)
    await site.start()
    log.info("FreeWave HTTP API listening on %s:%d", settings.app_api_host, settings.app_api_port)
    return runner
