"""Full-featured FreeWave HTTP API on :8098 for native mobile & desktop clients.

Shares the exact SQLite library, ❤️ Favorites, playlists, My Wave recommendations,
and cached audio pipeline with the Telegram bot. Heavy audio & cover caches stay
inside DATA_DIR/app_cache with automatic LRU pruning.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import time
import urllib.parse
from collections import OrderedDict, deque
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiohttp import web

try:
    from PIL import Image
    _HAS_PIL = True
except ImportError:
    Image = None  # type: ignore[assignment]
    _HAS_PIL = False

from bot.connect_hub import ConnectHub
from bot.catalog import (
    deezer_album_detail,
    deezer_album_meta,
    deezer_album_tracks,
    deezer_artist_top,
    deezer_editorial_releases,
    deezer_enrich,
    deezer_search_album_id,
    deezer_search_artists,
    deezer_search_tracks,
    deezer_track_album_id,
)
from bot.config import get_settings
from bot.db import Database
from bot.delivery import apply_track_dislike, apply_track_like
from bot.i18n import BRAND_NAME
from bot.matching import (
    artist_key,
    clean_title,
    extract_artist_keys,
    fingerprint,
    has_cyrillic,
    primary_artist_name,
    score_candidate,
    similarity_ratio,
)
from bot.parsers import (
    is_supported_music_url,
    parse_spreadsheet_bytes,
    parse_text_playlist,
    parse_url,
)
from bot.net import http_hub, set_batch_mode
from bot.providers.base import TrackQuery
from bot.providers.hitmoz import hitmoz_provider
from bot.providers.muzofond import muzofond_provider
from bot.providers.pipeline import fetch_uncensored_track
from bot.recs import build_taste_profile, find_new_releases, next_wave_batch, warm_wave_pool_bg

log = logging.getLogger(__name__)

_DEFAULT_AUDIO_CACHE_GB = 8.0
_COVER_CACHE_MAX_BYTES = 150 * 1024 * 1024   # 150 MB LRU cap inside DATA_DIR/app_cache
_COVER_MAX_BYTES = 5 * 1024 * 1024           # 5 MB max single cover fetch
_COVER_TARGET_PX = 320                       # Compact 320x320 retina thumbnail
_COVER_JPEG_QUALITY = 80
_COVER_RECOMPRESS_THRESHOLD = 28 * 1024
_COVER_RAM_MAX_ITEMS = 300
_CACHE_TTL_SEC = 120.0
_HOME_WARM_COOLDOWN_SEC = 600.0
_WAN_AUTH_WINDOW_SEC = 300.0                 # 5-min sliding window for failed session auth
_WAN_AUTH_MAX_FAILS = 8                      # 8 bad attempts -> 15-min lockout
_WAN_AUTH_BAN_SEC = 900.0
_CODE_AUTH_WINDOW_SEC = 600.0                # 10-min sliding window for failed 6-digit code login
_CODE_AUTH_MAX_FAILS = 5                     # 5 bad guesses -> 30-min lockout
_CODE_AUTH_BAN_SEC = 1800.0
_RATE_MAX_TRACKED = 2000

_COVER_ALLOWED_DOMAIN_SUFFIXES = (
    "dzcdn.net",
    "deezer.com",
    "googleusercontent.com",
    "ggpht.com",
    "ytimg.com",
    "sndcdn.com",
    "yandex.net",
    "mzstatic.com",
    "scdn.co",
    "spotifycdn.com",
    "userapi.com",
    "vkuseraudio.net",
)


class _IpWindowGuard:
    """Bounded per-IP sliding-window rate limiter & optional temporary lockout."""

    def __init__(self, window_sec: float, max_hits: int, ban_sec: float = 0.0) -> None:
        self.window_sec = window_sec
        self.max_hits = max_hits
        self.ban_sec = ban_sec
        self._hits: dict[str, deque[float]] = {}
        self._bans: dict[str, float] = {}

    def _prune(self, now: float) -> None:
        if len(self._bans) >= _RATE_MAX_TRACKED:
            for ip in [k for k, exp in self._bans.items() if exp <= now]:
                self._bans.pop(ip, None)
            while len(self._bans) >= _RATE_MAX_TRACKED:
                self._bans.pop(next(iter(self._bans)), None)
        if len(self._hits) >= _RATE_MAX_TRACKED:
            for ip in [k for k, q in self._hits.items() if not q or (now - q[-1]) >= self.window_sec]:
                self._hits.pop(ip, None)
            while len(self._hits) >= _RATE_MAX_TRACKED:
                self._hits.pop(next(iter(self._hits)), None)

    def is_banned(self, ip: str, now: float | None = None) -> bool:
        if self.ban_sec <= 0:
            return False
        t = time.monotonic() if now is None else now
        exp = self._bans.get(ip, 0.0)
        if exp > t:
            return True
        if exp:
            self._bans.pop(ip, None)
        return False

    def clear(self, ip: str) -> None:
        self._hits.pop(ip, None)
        self._bans.pop(ip, None)

    def record(self, ip: str, now: float | None = None) -> bool:
        """Record an event/attempt. Returns True if limit reached (and banned if ban_sec > 0)."""
        t = time.monotonic() if now is None else now
        if self.is_banned(ip, t):
            return True
        self._prune(t)
        q = self._hits.get(ip)
        if q is None:
            q = deque()
            self._hits[ip] = q
        while q and (t - q[0]) >= self.window_sec:
            q.popleft()
        q.append(t)
        if len(q) >= self.max_hits:
            if self.ban_sec > 0:
                self._hits.pop(ip, None)
                self._bans[ip] = t + self.ban_sec
            return True
        return False

_FP_LOCKS: dict[str, asyncio.Lock] = {}
_COVER_LOCKS: dict[str, asyncio.Lock] = {}

_WAVE_MODES: list[dict[str, str]] = [
    {"id": "balance", "title": "Поток", "subtitle": "Умный баланс вкуса", "accent": "crimson"},
    {"id": "balance:drive", "title": "Драйв", "subtitle": "Энергия и бас", "accent": "orange"},
    {"id": "balance:chill", "title": "Чилл", "subtitle": "Спокойный грув", "accent": "teal"},
    {"id": "balance:deep", "title": "Ночь", "subtitle": "Глубокая атмосфера", "accent": "indigo"},
    {"id": "discovery", "title": "Открытия", "subtitle": "Свежие находки", "accent": "violet"},
]


def _fp_lock(fp: str) -> asyncio.Lock:
    lock = _FP_LOCKS.get(fp)
    if lock is None:
        lock = asyncio.Lock()
        _FP_LOCKS[fp] = lock
    return lock


def _cover_lock(key: str) -> asyncio.Lock:
    lock = _COVER_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _COVER_LOCKS[key] = lock
    return lock


_LAST_PRUNE_AT: dict[str, float] = {}
_USER_CACHE_INVALIDATORS: list[Callable[[int, int | None], None]] = []


def invalidate_app_user_cache(user_id: int, playlist_id: int | None = None) -> None:
    """Immediately clear in-memory Home/Playlists caches for user_id after bot-side changes."""
    for fn in list(_USER_CACHE_INVALIDATORS):
        try:
            fn(user_id, playlist_id)
        except Exception:
            pass


def _prune_dir_lru(directory: Path, max_bytes: int) -> None:
    """Keep cache directory within max_bytes by deleting oldest-accessed files first (60s throttled)."""
    key = str(directory)
    now = time.monotonic()
    if now - _LAST_PRUNE_AT.get(key, 0.0) < 60.0:
        return
    _LAST_PRUNE_AT[key] = now
    try:
        entries = []
        total = 0
        for p in directory.iterdir():
            if not p.is_file() or p.name.endswith(".part"):
                continue
            st = p.stat()
            total += st.st_size
            entries.append((st.st_mtime, st.st_size, p))
        if total <= max_bytes:
            return
        entries.sort(key=lambda x: x[0])
        for _, sz, p in entries:
            if total <= max_bytes * 0.85:
                break
            try:
                p.unlink(missing_ok=True)
                total -= sz
            except OSError:
                pass
    except Exception as e:
        log.debug("cache LRU prune skipped for %s: %r", directory, e)


def _resize_cover_jpeg(raw_bytes: bytes) -> bytes:
    """Downscale cover art to crisp 320x320 progressive JPEG (~10-18 KB) for fast mobile loading."""
    if not _HAS_PIL or Image is None or not raw_bytes:
        return raw_bytes
    try:
        with Image.open(BytesIO(raw_bytes)) as im:
            im = im.convert("RGB")
            if im.width > _COVER_TARGET_PX or im.height > _COVER_TARGET_PX:
                im.thumbnail((_COVER_TARGET_PX, _COVER_TARGET_PX), Image.Resampling.LANCZOS)
            out = BytesIO()
            im.save(out, format="JPEG", quality=_COVER_JPEG_QUALITY, optimize=True, progressive=True)
            data = out.getvalue()
            if data and (len(data) < len(raw_bytes) or im.width <= _COVER_TARGET_PX):
                return data
    except Exception:
        pass
    return raw_bytes


_DNS_PUBLIC_CACHE: dict[str, tuple[float, bool]] = {}


def _is_allowed_cover_url(raw_url: str) -> bool:
    """Allow only official music CDN cover URLs (pure zero-I/O SSRF allowlist)."""
    if len(raw_url) > 512:
        return False
    try:
        parsed = urllib.parse.urlparse(raw_url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.username or parsed.password or parsed.port not in (None, 80, 443):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".local"):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return any(host == suf or host.endswith("." + suf) for suf in _COVER_ALLOWED_DOMAIN_SUFFIXES)


async def _verify_cover_host_public(raw_url: str) -> bool:
    """Off-loop cached DNS resolution guard before outbound cover HTTP fetch."""
    host = (urllib.parse.urlparse(raw_url).hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    now_m = time.monotonic()
    cached = _DNS_PUBLIC_CACHE.get(host)
    if cached is not None and (now_m - cached[0]) < 1800.0:
        return cached[1]
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None, 0, socket.SOCK_STREAM)
        for res in infos:
            addr = res[4][0]
            ip_obj = ipaddress.ip_address(addr.split("%", 1)[0])
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                _DNS_PUBLIC_CACHE[host] = (now_m, False)
                return False
        _DNS_PUBLIC_CACHE[host] = (now_m, True)
        return True
    except Exception:
        # Domain already verified against CDN allowlist; proxied fetch goes through sing-box
        _DNS_PUBLIC_CACHE[host] = (now_m, True)
        return True


def _safe_int(raw: Any, default: int, *, min_val: int, max_val: int) -> int:
    try:
        val = int(raw if raw not in (None, "") else default)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, val))


def _normalize_artist_title(artist: str, title: str) -> tuple[str, str]:
    a = (artist or "").strip()[:160]
    t = (title or "").strip()[:160]
    if not a and t:
        for sep in (" — ", " – ", " - "):
            if sep in t:
                left, right = t.split(sep, 1)
                if left.strip() and right.strip():
                    a, t = left.strip()[:160], right.strip()[:160]
                    break
    return a, t


def _extract_token(request: web.Request) -> str:
    auth_hdr = request.headers.get("Authorization", "").strip()
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        if tok:
            return tok
    hdr = request.headers.get("X-Token", "").strip()
    if hdr:
        return hdr
    return request.query.get("token", "").strip()


_RELEASES_RAM: dict[int, dict[str, Any]] = {}
_RELEASES_LOCKS: dict[int, asyncio.Lock] = {}


def _releases_today_str() -> str:
    s = get_settings()
    try:
        return datetime.now(ZoneInfo(s.timezone)).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def _releases_file_path(user_id: int) -> Path:
    rdir = get_settings().data_dir / "app_cache" / "releases"
    rdir.mkdir(parents=True, exist_ok=True)
    return rdir / f"user_{user_id}.json"


def _read_releases_disk(user_id: int) -> dict[str, Any] | None:
    p = _releases_file_path(user_id)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("releases"), list):
            _RELEASES_RAM[user_id] = data
            return data
    except Exception:
        pass
    return None


def _serialize_release_item(r: Any) -> dict[str, Any]:
    cov = str(getattr(r, "cover_url", "") or "").strip()
    art = str(getattr(r, "artist", "") or "").strip()
    ttl = str(getattr(r, "title", "") or "").strip()
    if cov and _is_allowed_cover_url(cov):
        proxy = f"/api/app/cover?{urllib.parse.urlencode({'url': cov})}"
    elif art or ttl:
        proxy = f"/api/app/cover?{urllib.parse.urlencode({'artist': art, 'title': ttl})}"
    else:
        proxy = ""
    return {
        "album_id": str(getattr(r, "album_id", "") or ""),
        "release_key": str(getattr(r, "release_key", "") or ""),
        "artist": art,
        "artist_id": str(getattr(r, "artist_id", "") or ""),
        "title": ttl,
        "record_type": str(getattr(r, "record_type", "") or "single"),
        "release_date": str(getattr(r, "release_date", "") or ""),
        "track_count": int(getattr(r, "track_count", 0) or 0),
        "cover_url": cov,
        "cover_proxy_path": proxy,
        "match_reason": str(getattr(r, "match_reason", "") or "artist"),
    }


async def refresh_daily_releases_cache(db: Database, user_id: int) -> dict[str, Any]:
    """Build & persist daily personalized + editorial new releases cache for a user."""
    lock = _RELEASES_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _RELEASES_LOCKS[user_id] = lock

    async with lock:
        today_str = _releases_today_str()
        existing = _RELEASES_RAM.get(user_id) or await asyncio.to_thread(_read_releases_disk, user_id)

        rels: list[Any] = []
        try:
            rels = await asyncio.wait_for(
                find_new_releases(db, user_id, days=45, only_unseen=False, limit=20),
                timeout=22.0,
            )
        except Exception as e:
            log.debug("refresh_daily_releases_cache find_new_releases failed (%s): %r", user_id, e)

        seen_aids = {str(getattr(r, "album_id", "") or "") for r in rels if getattr(r, "album_id", "")}
        if len(rels) < 6:
            try:
                ed = await asyncio.wait_for(deezer_editorial_releases(limit=16), timeout=10.0)
                for r in ed:
                    aid = str(getattr(r, "album_id", "") or "")
                    if aid and aid not in seen_aids:
                        seen_aids.add(aid)
                        rels.append(r)
            except Exception as e:
                log.debug("refresh_daily_releases_cache editorial fallback failed: %r", e)

        rels.sort(
            key=lambda r: (
                str(getattr(r, "release_date", "") or ""),
                1 if getattr(r, "match_reason", "") == "artist" else 0,
            ),
            reverse=True,
        )
        items_out = [_serialize_release_item(r) for r in rels[:18]]

        # Keep existing non-empty cache if temporary upstream outage produced 0 releases
        if not items_out and existing and existing.get("releases"):
            return existing

        payload: dict[str, Any] = {
            "updated_date": today_str,
            "updated_at": int(time.time()),
            "releases": items_out,
        }
        dest = _releases_file_path(user_id)
        part = dest.with_suffix(".json.part")
        raw_txt = json.dumps(payload, ensure_ascii=False)
        await asyncio.to_thread(part.write_text, raw_txt, "utf-8")
        os.replace(part, dest)
        _RELEASES_RAM[user_id] = payload
        return payload


def register_app_api_routes(
    app: web.Application,
    bot: Bot,
    db: Database,
    *,
    check_ip_fn: Any,
    json_resp_fn: Any,
    read_json_fn: Any,
    load_user_fn: Any,
    sync_markup_fn: Any,
) -> Callable[[int], None]:
    """Register /api/app/* routes for the native FreeWave consumer clients; returns cache invalidator."""
    settings = get_settings()
    audio_cache_gb = max(1.0, float(getattr(settings, "app_audio_cache_gb", _DEFAULT_AUDIO_CACHE_GB) or _DEFAULT_AUDIO_CACHE_GB))
    audio_cache_max_bytes = int(audio_cache_gb * 1024 * 1024 * 1024)
    audio_dir = settings.data_dir / "app_cache" / "audio"
    cover_dir = settings.data_dir / "app_cache" / "covers"
    audio_dir.mkdir(parents=True, exist_ok=True)
    cover_dir.mkdir(parents=True, exist_ok=True)

    session_guard = _IpWindowGuard(_WAN_AUTH_WINDOW_SEC, _WAN_AUTH_MAX_FAILS, _WAN_AUTH_BAN_SEC)
    code_guard = _IpWindowGuard(_CODE_AUTH_WINDOW_SEC, _CODE_AUTH_MAX_FAILS, _CODE_AUTH_BAN_SEC)
    search_guard = _IpWindowGuard(60.0, 31)
    wave_guard = _IpWindowGuard(60.0, 21)
    stream_guard = _IpWindowGuard(60.0, 240)
    prefetch_guard = _IpWindowGuard(60.0, 120)
    public_info_guard = _IpWindowGuard(60.0, 60)
    cached_bot_username = ""
    session_ram_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    prefetch_sem = asyncio.Semaphore(2)
    failed_audio_until: OrderedDict[str, float] = OrderedDict()
    stream_touch_at: OrderedDict[str, float] = OrderedDict()
    hq_upgrade_sem = asyncio.Semaphore(1)
    cover_warm_sem = asyncio.Semaphore(4)
    cover_resolve_sem = asyncio.Semaphore(4)
    cover_ram: OrderedDict[str, bytes] = OrderedDict()
    missing_cover_ram: OrderedDict[str, float] = OrderedDict()
    upgrade_tried_fps: OrderedDict[str, float] = OrderedDict()
    home_cache: dict[int, tuple[float, dict[str, Any]]] = {}
    playlists_cache: dict[int, tuple[float, list[dict[str, Any]]]] = {}
    favorites_cache: dict[tuple[int, int, int], tuple[float, dict[str, Any]]] = {}
    playlist_detail_cache: dict[tuple[int, int, int, int], tuple[float, dict[str, Any]]] = {}
    enriched_pl_covers: dict[int, list[str]] = {}
    album_tracks_cache: dict[str, tuple[float, dict[str, Any]]] = {}
    inflight_audio_tasks: dict[str, asyncio.Task[Path | None]] = {}
    user_wave_queues: dict[int, list[dict[str, Any]]] = {}
    wave_locks: dict[int, asyncio.Lock] = {}
    releases_refreshing: set[int] = set()
    warmed_user_at: dict[int, float] = {}
    background_tasks: set[asyncio.Task[Any]] = set()

    def _wave_lock(uid: int) -> asyncio.Lock:
        lock = wave_locks.get(uid)
        if lock is None:
            lock = asyncio.Lock()
            wave_locks[uid] = lock
        return lock

    def _spawn_bg(coro: Any, *, name: str) -> None:
        task = asyncio.create_task(coro, name=name)
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

    def _invalidate_user_cache(user_id: int, playlist_id: int | None = None) -> None:
        home_cache.pop(user_id, None)
        playlists_cache.pop(user_id, None)
        if playlist_id is not None:
            enriched_pl_covers.pop(playlist_id, None)
        for k in [k for k in favorites_cache if k[0] == user_id]:
            favorites_cache.pop(k, None)
        for k in [k for k in playlist_detail_cache if k[0] == user_id]:
            playlist_detail_cache.pop(k, None)

    _USER_CACHE_INVALIDATORS[:] = [_invalidate_user_cache]

    def _ram_cover_get(key: str) -> bytes | None:
        data = cover_ram.get(key)
        if data is not None:
            cover_ram.move_to_end(key)
        return data

    def _ram_cover_put(key: str, data: bytes) -> None:
        if not data:
            return
        cover_ram[key] = data
        cover_ram.move_to_end(key)
        while len(cover_ram) > _COVER_RAM_MAX_ITEMS:
            cover_ram.popitem(last=False)

    async def _get_or_fetch_cover(raw_url: str) -> tuple[str, bytes] | None:
        key = hashlib.sha1(raw_url.encode("utf-8")).hexdigest()
        cached = _ram_cover_get(key)
        if cached is not None:
            return key, cached

        dest = cover_dir / f"{key}.jpg"

        async def _load_disk_resized() -> bytes | None:
            if not (dest.is_file() and dest.stat().st_size > 256):
                return None
            raw = await asyncio.to_thread(dest.read_bytes)
            if len(raw) > _COVER_RECOMPRESS_THRESHOLD:
                resized = await asyncio.to_thread(_resize_cover_jpeg, raw)
                if 256 <= len(resized) < len(raw):
                    part = cover_dir / f"{key}.jpg.part"
                    await asyncio.to_thread(part.write_bytes, resized)
                    await asyncio.to_thread(os.replace, part, dest)
                    raw = resized
            await asyncio.to_thread(os.utime, dest, None)
            _ram_cover_put(key, raw)
            return raw

        disk_data = await _load_disk_resized()
        if disk_data is not None:
            return key, disk_data

        async with _cover_lock(key):
            cached = _ram_cover_get(key)
            if cached is not None:
                return key, cached
            disk_data = await _load_disk_resized()
            if disk_data is not None:
                return key, disk_data
            if not await _verify_cover_host_public(raw_url):
                return None
            try:
                if http_hub.is_direct_cover_url(raw_url):
                    r = await http_hub.get_direct_first(raw_url, retries=0, timeout=5.0, follow_redirects=False)
                else:
                    r = await http_hub.proxied.get(raw_url, timeout=8.0, follow_redirects=False)
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = str(r.headers.get("location") or "").strip()
                    if loc:
                        redir = urllib.parse.urljoin(raw_url, loc)
                        if _is_allowed_cover_url(redir) and await _verify_cover_host_public(redir):
                            if http_hub.is_direct_cover_url(redir):
                                r = await http_hub.get_direct_first(redir, retries=0, timeout=5.0, follow_redirects=False)
                            else:
                                r = await http_hub.proxied.get(redir, timeout=8.0, follow_redirects=False)
                ctype = str(r.headers.get("content-type") or "").lower().split(";", 1)[0].strip()
                if (
                    r.status_code != 200
                    or not ctype.startswith("image/")
                    or not (256 <= len(r.content) <= _COVER_MAX_BYTES)
                ):
                    return None
                final_bytes = await asyncio.to_thread(_resize_cover_jpeg, r.content)
                part = cover_dir / f"{key}.jpg.part"
                await asyncio.to_thread(part.write_bytes, final_bytes)
                await asyncio.to_thread(os.replace, part, dest)
                _ram_cover_put(key, final_bytes)
                _spawn_bg(asyncio.to_thread(_prune_dir_lru, cover_dir, _COVER_CACHE_MAX_BYTES), name="app_prune_lru")
                return key, final_bytes
            except Exception as e:
                log.debug("app_api cover fetch failed (%s): %r", raw_url[:60], e)
                return None

    def _warm_covers_bg(urls: list[str]) -> None:
        todo: list[str] = []
        seen: set[str] = set()
        for raw in urls:
            u = (raw or "").strip()
            if not u or u in seen or not _is_allowed_cover_url(u):
                continue
            seen.add(u)
            key = hashlib.sha1(u.encode("utf-8")).hexdigest()
            if key in cover_ram:
                continue
            todo.append(u)
            if len(todo) >= 16:
                break
        if not todo:
            return

        async def _runner() -> None:
            async def _one(u: str) -> None:
                async with cover_warm_sem:
                    try:
                        await _get_or_fetch_cover(u)
                    except Exception:
                        pass
            await asyncio.gather(*(_one(u) for u in todo))

        _spawn_bg(_runner(), name="app_warm_covers")

    def _enrich_playlist_covers_bg(user_id: int, missing: list[tuple[int, dict[str, Any]]]) -> None:
        items = [(pid, dict(it)) for pid, it in missing[:4] if pid not in enriched_pl_covers]
        if not items:
            return

        async def _runner() -> None:
            updated = False

            async def _one(pid: int, item: dict[str, Any]) -> None:
                nonlocal updated
                try:
                    enr = await asyncio.wait_for(deezer_enrich(str(item["artist"]), str(item["title"])), timeout=3.0)
                    if enr and enr.cover_url:
                        enriched_pl_covers[pid] = [f"/api/app/cover?{urllib.parse.urlencode({'url': enr.cover_url})}"]
                        updated = True
                except Exception:
                    pass

            await asyncio.gather(*(_one(pid, it) for pid, it in items))
            if updated:
                _invalidate_user_cache(user_id)

        _spawn_bg(_runner(), name=f"app_enrich_pl_{user_id}")

    def _remote_ip(request: web.Request) -> str:
        return (request.remote or "unknown").split("%", 1)[0].strip() or "unknown"

    async def _require_session(request: web.Request) -> tuple[dict[str, Any] | None, web.Response | None]:
        remote_ip = _remote_ip(request)
        is_local = bool(check_ip_fn(request.remote))
        if not is_local and session_guard.is_banned(remote_ip):
            return None, json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)

        got = _extract_token(request)
        now_m = time.monotonic()
        cached_s = session_ram_cache.get(got) if got else None
        if cached_s is not None and now_m < cached_s[0]:
            sess = cached_s[1]
        else:
            sess = await db.verify_app_session(got)
            if sess is not None and got:
                if len(session_ram_cache) > 256:
                    session_ram_cache.clear()
                session_ram_cache[got] = (now_m + 300.0, sess)
        if sess is None:
            if not is_local and session_guard.record(remote_ip):
                log.warning("FreeWave WAN session auth lockout: banned %s for %ds", remote_ip, int(_WAN_AUTH_BAN_SEC))
                return None, json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
            return None, json_resp_fn({"ok": False, "error": "unauthorized"}, status=401)

        session_guard.clear(remote_ip)
        return sess, None

    async def _liked_fp_set(user_id: int) -> set[str]:
        cur = await db.conn.execute(
            """
            SELECT e.fingerprint
            FROM user_events e
            JOIN (
                SELECT fingerprint, MAX(id) AS max_id
                FROM user_events
                WHERE user_id = ? AND kind IN ('like', 'unlike', 'dislike')
                GROUP BY fingerprint
            ) latest ON e.id = latest.max_id
            WHERE e.kind = 'like'
            """,
            (user_id,),
        )
        return {str(r[0]) for r in await cur.fetchall()}

    async def _cache_map_by_fps(fps: list[str]) -> dict[str, dict[str, Any]]:
        clean = list(dict.fromkeys(fp for fp in fps if fp))
        if not clean:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for i in range(0, len(clean), 200):
            chunk = clean[i : i + 200]
            ph = ",".join("?" for _ in chunk)
            cur = await db.conn.execute(
                f"SELECT * FROM track_cache WHERE fingerprint IN ({ph})",
                chunk,
            )
            for r in await cur.fetchall():
                d = dict(r)
                out[str(d["fingerprint"])] = d
        return out

    def _serialize_track(
        *,
        artist: str,
        title: str,
        album: str = "",
        duration_s: int = 0,
        catalog_ref: str = "",
        cover_url: str = "",
        cached: dict[str, Any] | None = None,
        liked_fps: set[str] | None = None,
        fp_override: str = "",
    ) -> dict[str, Any]:
        a, t = _normalize_artist_title(artist, title)
        fp = fp_override or (str(cached.get("fingerprint") or "") if cached else "") or fingerprint(a, t)
        tid = int(cached.get("id") or 0) if cached else 0
        c_ref = str((cached or {}).get("catalog_ref") or catalog_ref or "")
        c_cover = str(cover_url or (cached or {}).get("cover_url") or "")
        c_dur = int(duration_s or (cached or {}).get("duration_s") or 0)
        c_br = int((cached or {}).get("bitrate_kbps") or 320)
        c_src = str((cached or {}).get("source") or ("cache" if tid else "catalog"))
        c_unc = bool((cached or {}).get("is_uncensored", 1))
        c_alb = str(album or (cached or {}).get("album") or "")
        if tid > 0:
            stream_path = f"/api/app/stream?track_id={tid}"
        else:
            qs = urllib.parse.urlencode(
                {
                    "artist": a,
                    "title": t,
                    "catalog_ref": c_ref,
                    "duration_s": c_dur,
                    "cover_url": c_cover,
                }
            )
            stream_path = f"/api/app/stream?{qs}"
        if c_cover and _is_allowed_cover_url(c_cover):
            cover_proxy = f"/api/app/cover?{urllib.parse.urlencode({'url': c_cover})}"
        elif a or t:
            cover_proxy = f"/api/app/cover?{urllib.parse.urlencode({'artist': a, 'title': t})}"
        else:
            cover_proxy = ""
        return {
            "id": tid,
            "fingerprint": fp,
            "artist": a or "Unknown",
            "title": t or "Unknown",
            "album": c_alb,
            "duration_s": c_dur,
            "bitrate_kbps": c_br,
            "source": c_src,
            "is_uncensored": c_unc,
            "catalog_ref": c_ref,
            "cover_url": c_cover,
            "cover_proxy_path": cover_proxy,
            "stream_path": stream_path,
            "liked": fp in (liked_fps or set()),
        }

    async def _stats_summary(user_id: int) -> dict[str, int]:
        cur1 = await db.conn.execute("SELECT COUNT(*) FROM track_cache")
        cached_tracks = int((await cur1.fetchone())[0])
        fav_id = await db.get_or_create_favorites_playlist(user_id)
        cur2 = await db.conn.execute("SELECT COUNT(*) FROM playlist_items WHERE playlist_id = ?", (fav_id,))
        fav_count = int((await cur2.fetchone())[0])
        cur3 = await db.conn.execute("SELECT COUNT(*) FROM playlists WHERE user_id = ?", (user_id,))
        pl_count = int((await cur3.fetchone())[0])
        inbox_unseen = await db.count_unseen_shared(user_id)
        return {
            "cached_tracks": cached_tracks,
            "favorites_count": fav_count,
            "playlists_count": pl_count,
            "inbox_unseen": inbox_unseen,
        }

    # --- Auth & Profile Endpoints ---

    async def handle_auth_exchange(request: web.Request) -> web.Response:
        remote_ip = _remote_ip(request)
        if code_guard.is_banned(remote_ip):
            return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)

        data = await read_json_fn(request)
        code = str(data.get("code") or "").strip()
        device_name = str(data.get("device_name") or "iPhone").strip()[:48] or "iPhone"
        if not re.fullmatch(r"\d{6}", code):
            if code_guard.record(remote_ip):
                log.warning("FreeWave code auth lockout: banned %s for %ds", remote_ip, int(_CODE_AUTH_BAN_SEC))
                return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
            return json_resp_fn({"ok": False, "error": "invalid_code"}, status=401)

        user_row = await db.consume_app_login_code(code)
        if user_row is None:
            if code_guard.record(remote_ip):
                log.warning("FreeWave code auth lockout: banned %s for %ds", remote_ip, int(_CODE_AUTH_BAN_SEC))
                return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
            return json_resp_fn({"ok": False, "error": "invalid_code"}, status=401)

        code_guard.clear(remote_ip)
        user_id = int(user_row["telegram_id"])
        sess_token = await db.create_app_session(user_id, device_name=device_name)
        resp = json_resp_fn(
            {
                "ok": True,
                "token": sess_token,
                "user": {
                    "name": str(user_row.get("first_name") or user_row.get("username") or "Listener"),
                    "username": str(user_row.get("username") or ""),
                },
            }
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp

    async def handle_me(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        stats = await _stats_summary(user_id)
        return json_resp_fn(
            {
                "ok": True,
                "user": {
                    "name": str(sess.get("first_name") or sess.get("username") or "Listener"),
                    "username": str(sess.get("username") or ""),
                },
                "stats": stats,
            }
        )

    async def handle_auth_logout(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        tok = _extract_token(request)
        if tok:
            session_ram_cache.pop(tok, None)
        await db.revoke_app_session(tok)
        return json_resp_fn({"ok": True})

    # --- Library, Search & Streaming Endpoints ---

    async def handle_public_info(request: web.Request) -> web.Response:
        nonlocal cached_bot_username
        remote_ip = _remote_ip(request)
        if public_info_guard.record(remote_ip):
            return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
        if not cached_bot_username:
            try:
                me = await bot.get_me()
                cached_bot_username = str(getattr(me, "username", "") or "").lstrip("@")
            except Exception as e:
                log.debug("app_api public_info bot.get_me failed: %r", e)
        return json_resp_fn({
            "ok": True,
            "app_name": str(BRAND_NAME.get("default") or "FreeWave"),
            "bot_username": cached_bot_username,
            "auth_mode": "telegram_code",
        })

    async def handle_health(request: web.Request) -> web.Response:
        _, err = await _require_session(request)
        if err:
            return err
        return json_resp_fn({"ok": True})

    def _sniff_audio_ext(path: Path, fallback: str = ".mp3") -> str:
        try:
            with path.open("rb") as fh:
                head = fh.read(12)
            if len(head) >= 8 and head[4:8] == b"ftyp":
                return ".m4a"
            if head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
                return ".mp3"
        except Exception:
            pass
        return fallback if fallback in (".mp3", ".m4a") else ".mp3"

    def _existing_audio(fp_key: str) -> Path | None:
        for ext in (".mp3", ".m4a"):
            p = audio_dir / f"{fp_key}{ext}"
            if p.is_file() and p.stat().st_size > 8192:
                return p
        return None

    async def _ensure_audio_file(
        *,
        track_id: int = 0,
        artist: str = "",
        title: str = "",
        catalog_ref: str = "",
        cover_url: str = "",
        duration_s: int = 0,
        tg_only: bool = False,
    ) -> Path | None:
        row = await db.get_cached_track_by_id(track_id) if track_id > 0 else None
        a, t = _normalize_artist_title(artist, title)
        if row:
            a = str(row["artist"])
            t = str(row["title"])
            fp = str(row["fingerprint"])
            catalog_ref = str(row.get("catalog_ref") or catalog_ref)
            cover_url = str(row.get("cover_url") or cover_url)
            duration_s = int(row.get("duration_s") or duration_s)
        else:
            if not t and not a:
                return None
            fp = fingerprint(a, t)
            row = await db.get_cached_track(fp)
            if row:
                catalog_ref = str(row.get("catalog_ref") or catalog_ref)
                cover_url = str(row.get("cover_url") or cover_url)
                duration_s = int(row.get("duration_s") or duration_s)

        local_file = _existing_audio(fp)
        if local_file is not None:
            if not tg_only and row is not None:
                _maybe_upgrade_low_bitrate_bg(row)
            return local_file

        if not tg_only:
            existing_task = inflight_audio_tasks.get(fp)
            if existing_task is not None and not existing_task.done():
                return await asyncio.shield(existing_task)

        async def _download_locked() -> Path | None:
            async with _fp_lock(fp):
                local_inner = _existing_audio(fp)
                if local_inner is not None:
                    if not tg_only and row is not None:
                        _maybe_upgrade_low_bitrate_bg(row)
                    return local_inner

                cur_dur = duration_s
                cur_cov = cover_url
                cur_ref = catalog_ref

                row_kbps = int((row or {}).get("bitrate_kbps") or 0)
                row_src = str((row or {}).get("source") or "").strip().lower()
                # Skip slow Telegram re-download for low-quality/YouTube legacy rows so direct 320k mirror wins immediately
                tg_worthy = bool(row and row.get("file_id")) and (
                    tg_only or (row_kbps >= 256 and row_src not in ("ytdlp", "yt_reupload", "soundcloud"))
                )
                if tg_worthy and row and row.get("file_id"):
                    part: Path | None = None
                    try:
                        tg_file = await asyncio.wait_for(bot.get_file(str(row["file_id"])), timeout=3.5)
                        src_ext = Path(tg_file.file_path or "").suffix.lower()
                        if src_ext not in (".mp3", ".m4a"):
                            src_ext = ".mp3"
                        dest = audio_dir / f"{fp}{src_ext}"
                        part = audio_dir / f"{fp}{src_ext}.part"
                        await asyncio.wait_for(
                            bot.download_file(tg_file.file_path, destination=str(part)),
                            timeout=8.0,
                        )
                        if part.is_file() and part.stat().st_size > 8192:
                            real_ext = _sniff_audio_ext(part, src_ext)
                            dest = audio_dir / f"{fp}{real_ext}"
                            await asyncio.to_thread(os.replace, part, dest)
                            _spawn_bg(asyncio.to_thread(_prune_dir_lru, audio_dir, audio_cache_max_bytes), name="app_prune_lru")
                            if not tg_only and row is not None:
                                _maybe_upgrade_low_bitrate_bg(row)
                            return dest
                        part.unlink(missing_ok=True)
                    except Exception as e:
                        if part is not None:
                            part.unlink(missing_ok=True)
                        log.warning("app_api TG get_file failed (%s - %s), falling back: %r", a, t, e)

                if tg_only:
                    return None

                t_fetch0 = time.perf_counter()
                try:
                    prep = await fetch_uncensored_track(
                        a,
                        t,
                        duration_s=cur_dur or None,
                        cover_url=cur_cov,
                        catalog_ref=cur_ref,
                        embed_tags=False,
                    )
                    log.info(
                        "app_api audio ready: %s - %s [%sk/%s] in %.2fs",
                        prep.artist,
                        prep.title,
                        prep.bitrate_kbps,
                        prep.source,
                        time.perf_counter() - t_fetch0,
                    )
                except Exception:
                    failed_audio_until[fp] = time.monotonic() + 180.0
                    while len(failed_audio_until) > 500:
                        failed_audio_until.popitem(last=False)
                    raise
                failed_audio_until.pop(fp, None)
                ext = _sniff_audio_ext(prep.file_path, prep.file_path.suffix.lower())
                dest = audio_dir / f"{fp}{ext}"
                await asyncio.to_thread(os.replace, prep.file_path, dest)
                if prep.thumb_path is not None:
                    prep.thumb_path.unlink(missing_ok=True)
                if not (row and row.get("file_id")):
                    await db.save_cached_track(
                        fingerprint=fp,
                        catalog_ref=prep.catalog_ref or cur_ref,
                        artist=prep.artist,
                        title=prep.title,
                        album=prep.album,
                        duration_s=prep.duration_s,
                        bitrate_kbps=prep.bitrate_kbps,
                        source=prep.source,
                        source_url=prep.source_url,
                        is_uncensored=prep.is_uncensored,
                        file_id="",
                        storage_chat_id=None,
                        storage_msg_id=None,
                        cover_url=prep.cover_url or cur_cov,
                    )
                _spawn_bg(asyncio.to_thread(_prune_dir_lru, audio_dir, audio_cache_max_bytes), name="app_prune_lru")
                return dest

        if tg_only:
            return await _download_locked()

        dl_task = asyncio.create_task(_download_locked(), name=f"audio_dl_{fp[:10]}")
        inflight_audio_tasks[fp] = dl_task
        dl_task.add_done_callback(lambda t, k=fp: inflight_audio_tasks.pop(k, None) if inflight_audio_tasks.get(k) is t else None)
        return await asyncio.shield(dl_task)

    def _maybe_upgrade_low_bitrate_bg(row: dict[str, Any] | None) -> None:
        if not row:
            return
        fp = str(row.get("fingerprint") or "").strip()
        kbps = int(row.get("bitrate_kbps") or 0)
        src = str(row.get("source") or "").strip().lower()
        # Upgrade any non-320k track (<256k, even hitmoz 192k!) AND any lossy YouTube/SoundCloud track (even legacy fake-320k ytdlp!)
        needs_hq = (kbps < 256) or (src in ("ytdlp", "yt_reupload", "soundcloud"))
        if not fp or not needs_hq:
            return
        if fp in upgrade_tried_fps:
            return
        upgrade_tried_fps[fp] = time.monotonic()
        while len(upgrade_tried_fps) > 1000:
            upgrade_tried_fps.popitem(last=False)

        async def _upgrader() -> None:
            await asyncio.sleep(3.0)
            from bot.net import _is_batch
            tok_b = set_batch_mode(True)
            try:
                await _run_upgrader()
            finally:
                _is_batch.reset(tok_b)

        async def _run_upgrader() -> None:
            async with hq_upgrade_sem:
                a = str(row.get("artist") or "").strip()
                t = str(row.get("title") or "").strip()
                if not (a and t):
                    return
                q = TrackQuery(
                    artist=a,
                    title=t,
                    album=str(row.get("album") or "").strip(),
                    duration_s=int(row.get("duration_s") or 0) or None,
                    explicit=False,
                    is_ru=has_cyrillic(a) or has_cyrillic(t),
                    cover_url=str(row.get("cover_url") or "").strip(),
                    catalog_ref=str(row.get("catalog_ref") or "").strip(),
                )
                try:
                    hm_c, mf_c = await asyncio.gather(
                        asyncio.wait_for(hitmoz_provider.search(q, limit=8), timeout=6.0),
                        asyncio.wait_for(muzofond_provider.search(q, limit=8), timeout=6.0),
                        return_exceptions=True,
                    )
                    cands = []
                    if isinstance(hm_c, list):
                        cands.extend(hm_c)
                    if isinstance(mf_c, list):
                        cands.extend(mf_c)
                except Exception:
                    return
                if not cands:
                    return
                # Probe real HEAD bitrates in parallel (capped at 2s)
                async def _up_probe(c):
                    try:
                        est = await (muzofond_provider.probe_real_bitrate(c) if c.provider == "muzofond" else hitmoz_provider.probe_real_bitrate(c))
                        if est:
                            c.bitrate_kbps = est
                    except Exception:
                        pass
                p_tasks = [asyncio.create_task(_up_probe(c)) for c in cands[:4]]
                if p_tasks:
                    _, pend = await asyncio.wait(p_tasks, timeout=2.0)
                    for pt in pend:
                        pt.cancel()
                s = get_settings()
                best_cand = None
                best_score = 0.0
                for c in cands:
                    if (c.bitrate_kbps or 0) < 256:
                        continue
                    sc, unc = score_candidate(
                        q_artist=q.artist,
                        q_title=q.title,
                        q_duration_s=q.duration_s,
                        q_explicit=q.explicit,
                        q_is_ru=q.is_ru,
                        c_artist=c.artist,
                        c_title=c.title,
                        c_duration_s=c.duration_s,
                        c_upload_date=c.upload_date,
                        c_bitrate_kbps=c.bitrate_kbps,
                        c_provider=c.provider,
                        original_before=s.original_before,
                    )
                    if unc and sc >= 0.86 and sc > best_score:
                        best_cand = c
                        best_score = sc
                if best_cand is None:
                    return

                try:
                    prep = await asyncio.wait_for(
                        fetch_uncensored_track(
                            a,
                            t,
                            album=q.album,
                            duration_s=q.duration_s,
                            cover_url=q.cover_url,
                            catalog_ref="",
                            embed_tags=False,
                        ),
                        timeout=25.0,
                    )
                except Exception:
                    return

                if prep.bitrate_kbps < 256 or prep.source not in ("hitmoz", "muzofond"):
                    prep.file_path.unlink(missing_ok=True)
                    if prep.thumb_path is not None:
                        prep.thumb_path.unlink(missing_ok=True)
                    return

                async with _fp_lock(fp):
                    ext = prep.file_path.suffix.lower()
                    if ext not in (".mp3", ".m4a"):
                        ext = ".mp3"
                    dest = audio_dir / f"{fp}{ext}"
                    for old_ext in (".mp3", ".m4a"):
                        if old_ext != ext:
                            (audio_dir / f"{fp}{old_ext}").unlink(missing_ok=True)
                    await asyncio.to_thread(os.replace, prep.file_path, dest)
                    if prep.thumb_path is not None:
                        prep.thumb_path.unlink(missing_ok=True)
                    await db.save_cached_track(
                        fingerprint=fp,
                        catalog_ref=str(row.get("catalog_ref") or prep.catalog_ref or ""),
                        artist=a,
                        title=t,
                        album=str(row.get("album") or prep.album or ""),
                        duration_s=prep.duration_s or int(row.get("duration_s") or 0),
                        bitrate_kbps=prep.bitrate_kbps,
                        source=prep.source,
                        source_url=prep.source_url,
                        is_uncensored=prep.is_uncensored,
                        file_id="",
                        storage_chat_id=None,
                        storage_msg_id=None,
                        cover_url=str(row.get("cover_url") or prep.cover_url or ""),
                    )
                    _spawn_bg(asyncio.to_thread(_prune_dir_lru, audio_dir, audio_cache_max_bytes), name="app_prune_lru")
                    log.info(
                        "app_api HQ upgrade %s - %s: %sk/%s -> %sk/%s",
                        a, t, kbps, src, prep.bitrate_kbps, prep.source,
                    )

        _spawn_bg(_upgrader(), name=f"app_hq_up_{fp[:10]}")

    def _prefetch_tracks_bg(items: list[dict[str, Any]], *, tg_only: bool = False) -> int:
        queued_items: list[dict[str, Any]] = []
        seen_fps: set[str] = set()
        for it in items:
            tid = _safe_int(it.get("track_id") or it.get("id"), 0, min_val=0, max_val=100_000_000)
            a, t = _normalize_artist_title(str(it.get("artist") or ""), str(it.get("title") or ""))
            fp = str(it.get("fingerprint") or "").strip() or (fingerprint(a, t) if (a or t) else "")
            if not fp or fp in seen_fps or _existing_audio(fp) is not None:
                continue
            if failed_audio_until.get(fp, 0.0) > time.monotonic():
                continue
            in_t = inflight_audio_tasks.get(fp)
            if in_t is not None and not in_t.done():
                continue
            seen_fps.add(fp)
            queued_items.append(
                {
                    "track_id": tid,
                    "artist": a,
                    "title": t,
                    "catalog_ref": str(it.get("catalog_ref") or "").strip()[:160],
                    "cover_url": str(it.get("cover_url") or "").strip()[:512],
                    "duration_s": _safe_int(it.get("duration_s"), 0, min_val=0, max_val=86400),
                }
            )
            if len(queued_items) >= (8 if tg_only else 4):
                break
        if not queued_items:
            return 0

        async def _one(item: dict[str, Any]) -> None:
            from bot.net import _is_batch
            tok_b = set_batch_mode(True)
            try:
                async with prefetch_sem:
                    try:
                        await _ensure_audio_file(
                            track_id=item["track_id"],
                            artist=item["artist"],
                            title=item["title"],
                            catalog_ref=item["catalog_ref"],
                            cover_url=item["cover_url"],
                            duration_s=item["duration_s"],
                            tg_only=tg_only,
                        )
                    except Exception:
                        pass
            finally:
                _is_batch.reset(tok_b)

        async def _runner() -> None:
            await asyncio.gather(*(_one(item) for item in queued_items))

        _spawn_bg(_runner(), name="app_prefetch_audio")
        return len(queued_items)

    def _prefetch_wave_ahead(user_id: int, fp: str) -> None:
        if not fp:
            return
        wq = user_wave_queues.get(user_id)
        if not wq:
            return
        for idx, it in enumerate(wq):
            if str(it.get("fingerprint") or "") == fp:
                ahead = wq[idx + 1 : idx + 5]
                if ahead:
                    _prefetch_tracks_bg(ahead, tg_only=False)
                break

    def _fill_playlist_covers(
        items: list[dict[str, Any]],
        cache_map: dict[str, dict[str, Any]],
        warm_urls: list[str] | None = None,
    ) -> list[str]:
        covers: list[str] = []
        for it in items:
            a = str(it.get("artist") or "").strip()
            t = str(it.get("title") or "").strip()
            cov = str((cache_map.get(fingerprint(a, t)) or {}).get("cover_url") or "").strip()
            if cov and _is_allowed_cover_url(cov):
                if warm_urls is not None:
                    warm_urls.append(cov)
                pc = f"/api/app/cover?{urllib.parse.urlencode({'url': cov})}"
                if pc not in covers:
                    covers.append(pc)
            if len(covers) >= 4:
                return covers
        for it in items:
            a = str(it.get("artist") or "").strip()
            t = str(it.get("title") or "").strip()
            if not (a or t):
                continue
            pc = f"/api/app/cover?{urllib.parse.urlencode({'artist': a, 'title': t})}"
            if pc not in covers:
                covers.append(pc)
            if len(covers) >= 4:
                break
        return covers

    def _load_releases_sync_or_spawn(user_id: int) -> dict[str, Any]:
        today_str = _releases_today_str()
        data = _RELEASES_RAM.get(user_id) or _read_releases_disk(user_id)
        needs_refresh = (
            data is None
            or not data.get("releases")
            or str(data.get("updated_date") or "") != today_str
        )
        if needs_refresh and user_id not in releases_refreshing:
            releases_refreshing.add(user_id)

            async def _rel_bg() -> None:
                try:
                    fresh = await refresh_daily_releases_cache(db, user_id)
                    _warm_covers_bg([str(r.get("cover_url") or "") for r in fresh.get("releases", [])[:12]])
                    _invalidate_user_cache(user_id)
                except Exception as e:
                    log.debug("bg releases refresh failed (%s): %r", user_id, e)
                finally:
                    releases_refreshing.discard(user_id)

            _spawn_bg(_rel_bg(), name=f"app_rel_{user_id}")
        return data or {"updated_date": "", "updated_at": 0, "releases": []}

    async def handle_home(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])

        now_m = time.monotonic()
        cached_entry = home_cache.get(user_id)
        if cached_entry is not None and (now_m - cached_entry[0]) < _CACHE_TTL_SEC:
            payload = dict(cached_entry[1])
            rel_data = _load_releases_sync_or_spawn(user_id)
            payload["new_releases"] = rel_data.get("releases", [])
            payload["releases_updated_date"] = rel_data.get("updated_date", "")
            cover_urls = [
                *(str(t.get("cover_url") or "") for t in payload.get("recent", [])[:8]),
                *(str(t.get("cover_url") or "") for t in payload.get("favorites_preview", [])[:8]),
                *(str(r.get("cover_url") or "") for r in payload.get("new_releases", [])[:8]),
            ]
            _warm_covers_bg(cover_urls)
            _spawn_bg(warm_wave_pool_bg(db, user_id), name=f"app_warm_wave_{user_id}")
            if (now_m - warmed_user_at.get(user_id, 0.0)) >= _HOME_WARM_COOLDOWN_SEC:
                warmed_user_at[user_id] = now_m
                _prefetch_tracks_bg(
                    [*payload.get("favorites_preview", [])[:3], *payload.get("recent", [])[:3]],
                    tg_only=True,
                )
            return json_resp_fn(payload)

        stats, liked_fps, playlists_raw, fav_id, prof = await asyncio.gather(
            _stats_summary(user_id),
            _liked_fp_set(user_id),
            db.list_playlists(user_id, limit=30),
            db.get_or_create_favorites_playlist(user_id),
            build_taste_profile(db, user_id),
        )

        # Recent unique plays/likes
        cur_rec = await db.conn.execute(
            """
            SELECT artist, title, fingerprint, catalog_ref, MAX(ts) AS max_ts
            FROM user_events
            WHERE user_id = ? AND kind IN ('play', 'like')
            GROUP BY fingerprint
            ORDER BY max_ts DESC
            LIMIT 16
            """,
            (user_id,),
        )
        rec_rows = [dict(r) for r in await cur_rec.fetchall()]

        # Favorites preview (newest first)
        cur_fav = await db.conn.execute(
            "SELECT * FROM playlist_items WHERE playlist_id = ? ORDER BY position DESC, id DESC LIMIT 12",
            (fav_id,),
        )
        fav_rows = [dict(r) for r in await cur_fav.fetchall()]

        # Collect preview covers per playlist (first 4 items per playlist)
        pl_preview_rows: dict[int, list[dict[str, Any]]] = {}
        all_fps: list[str] = [str(r["fingerprint"]) for r in rec_rows]
        for r in fav_rows:
            all_fps.append(fingerprint(r["artist"], r["title"]))
        for pl in playlists_raw:
            pid = int(pl["id"])
            order_sql = "ORDER BY position DESC, id DESC" if pl.get("source") == "favorites" else "ORDER BY position ASC, id ASC"
            cur_pi = await db.conn.execute(
                f"SELECT artist, title FROM playlist_items WHERE playlist_id = ? {order_sql} LIMIT 6",
                (pid,),
            )
            items = [dict(x) for x in await cur_pi.fetchall()]
            pl_preview_rows[pid] = items
            for it in items:
                all_fps.append(fingerprint(it["artist"], it["title"]))

        cache_map = await _cache_map_by_fps(all_fps)

        recent = [
            _serialize_track(
                artist=str(r["artist"]),
                title=str(r["title"]),
                catalog_ref=str(r.get("catalog_ref") or ""),
                cached=cache_map.get(str(r["fingerprint"])),
                liked_fps=liked_fps,
                fp_override=str(r["fingerprint"]),
            )
            for r in rec_rows
        ]

        favorites_preview = []
        for r in fav_rows:
            fp = fingerprint(r["artist"], r["title"])
            favorites_preview.append(
                _serialize_track(
                    artist=str(r["artist"]),
                    title=str(r["title"]),
                    album=str(r.get("album") or ""),
                    duration_s=int(r.get("duration_s") or 0),
                    catalog_ref=str(r.get("catalog_ref") or ""),
                    cached=cache_map.get(fp),
                    liked_fps=liked_fps,
                    fp_override=fp,
                )
            )

        playlists_out = []
        missing_cover_pids: list[tuple[int, dict[str, Any]]] = []
        for pl in playlists_raw:
            pid = int(pl["id"])
            covers = _fill_playlist_covers(pl_preview_rows.get(pid, []), cache_map)
            if not covers and pid in enriched_pl_covers:
                covers = list(enriched_pl_covers[pid])
            pl_obj = {
                "id": pid,
                "title": str(pl["title"]),
                "source": str(pl.get("source") or "custom"),
                "total_count": int(pl.get("total_count") or 0),
                "has_source_url": bool(str(pl.get("source_url") or "").strip()),
                "share_code": str(pl.get("share_code") or ""),
                "covers": covers,
            }
            playlists_out.append(pl_obj)
            if not covers and pl_preview_rows.get(pid):
                missing_cover_pids.append((pid, pl_preview_rows[pid][0]))

        if missing_cover_pids:
            _enrich_playlist_covers_bg(user_id, missing_cover_pids)

        # Single bulk query for top artist fallback covers (eliminates 12 LIKE scans)
        top_names = prof.top_artists(12)
        meta_bulk = await db.get_artist_meta_bulk([artist_key(n) for n in top_names], max_age_days=60)
        cur_ac_bulk = await db.conn.execute(
            "SELECT LOWER(artist) AS a_low, cover_url FROM track_cache WHERE cover_url != '' ORDER BY hits DESC LIMIT 400"
        )
        ac_rows = [(str(r[0] or ""), str(r[1] or "")) for r in await cur_ac_bulk.fetchall()]
        top_artists_out = []
        rel_data = _load_releases_sync_or_spawn(user_id)
        cover_warm_urls: list[str] = [
            *(str(t.get("cover_url") or "") for t in recent[:8]),
            *(str(t.get("cover_url") or "") for t in favorites_preview[:8]),
            *(str(r.get("cover_url") or "") for r in rel_data.get("releases", [])[:8]),
        ]
        for name in top_names:
            ak = artist_key(name)
            meta = meta_bulk.get(ak) or {}
            dz_id = str(meta.get("deezer_id") or "")
            nlow = name.lower()
            cov_url = next((cu for alow, cu in ac_rows if nlow in alow and _is_allowed_cover_url(cu)), "")
            if cov_url:
                cover_warm_urls.append(cov_url)
                pic_proxy = f"/api/app/cover?{urllib.parse.urlencode({'url': cov_url})}"
            else:
                pic_proxy = f"/api/app/cover?{urllib.parse.urlencode({'artist': name})}" if name else ""
            top_artists_out.append(
                {
                    "artist_id": dz_id or "0",
                    "name": name,
                    "nb_fan": 0,
                    "picture_url": cov_url,
                    "picture_proxy_path": pic_proxy,
                }
            )

        payload = {
            "ok": True,
            "stats": stats,
            "wave_modes": _WAVE_MODES,
            "recent": recent,
            "favorites_preview": favorites_preview,
            "playlists": playlists_out,
            "top_artists": top_artists_out,
            "new_releases": rel_data.get("releases", []),
            "releases_updated_date": rel_data.get("updated_date", ""),
        }
        home_cache[user_id] = (time.monotonic(), payload)
        _warm_covers_bg(cover_warm_urls)
        _spawn_bg(warm_wave_pool_bg(db, user_id), name=f"app_warm_wave_{user_id}")
        if (now_m - warmed_user_at.get(user_id, 0.0)) >= _HOME_WARM_COOLDOWN_SEC:
            warmed_user_at[user_id] = now_m
            _prefetch_tracks_bg([*favorites_preview[:3], *recent[:3]], tg_only=True)
        return json_resp_fn(payload)

    async def handle_favorites(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        offset = _safe_int(request.query.get("offset"), 0, min_val=0, max_val=100000)
        limit = _safe_int(request.query.get("limit"), 50, min_val=1, max_val=200)
        fav_key = (user_id, offset, limit)
        cached_fav = favorites_cache.get(fav_key)
        if cached_fav is not None and (time.monotonic() - cached_fav[0]) < _CACHE_TTL_SEC:
            return json_resp_fn(cached_fav[1])
        fav_id = await db.get_or_create_favorites_playlist(user_id)
        cur_tot = await db.conn.execute("SELECT COUNT(*) FROM playlist_items WHERE playlist_id = ?", (fav_id,))
        total = int((await cur_tot.fetchone())[0])
        cur = await db.conn.execute(
            "SELECT * FROM playlist_items WHERE playlist_id = ? ORDER BY position DESC, id DESC LIMIT ? OFFSET ?",
            (fav_id, limit, offset),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        fps = [fingerprint(r["artist"], r["title"]) for r in rows]
        cache_map, liked_fps = await asyncio.gather(_cache_map_by_fps(fps), _liked_fp_set(user_id))
        tracks = [
            _serialize_track(
                artist=str(r["artist"]),
                title=str(r["title"]),
                album=str(r.get("album") or ""),
                duration_s=int(r.get("duration_s") or 0),
                catalog_ref=str(r.get("catalog_ref") or ""),
                cached=cache_map.get(fingerprint(r["artist"], r["title"])),
                liked_fps=liked_fps,
            )
            for r in rows
        ]
        payload = {"ok": True, "playlist_id": fav_id, "total": total, "offset": offset, "tracks": tracks}
        if len(favorites_cache) > 128:
            favorites_cache.clear()
        favorites_cache[fav_key] = (time.monotonic(), payload)
        _warm_covers_bg([str(t.get("cover_url") or "") for t in tracks[:16]])
        if offset == 0 and tracks:
            _prefetch_tracks_bg(tracks[:2], tg_only=False)
        return json_resp_fn(payload)

    async def handle_playlists(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])

        now_m = time.monotonic()
        cached_pl = playlists_cache.get(user_id)
        if cached_pl is not None and (now_m - cached_pl[0]) < _CACHE_TTL_SEC:
            return json_resp_fn({"ok": True, "playlists": cached_pl[1]})

        pls = await db.list_playlists(user_id, limit=40)
        all_fps: list[str] = []
        preview_map: dict[int, list[dict[str, Any]]] = {}
        for pl in pls:
            pid = int(pl["id"])
            order_sql = "ORDER BY position DESC, id DESC" if pl.get("source") == "favorites" else "ORDER BY position ASC, id ASC"
            cur = await db.conn.execute(
                f"SELECT artist, title FROM playlist_items WHERE playlist_id = ? {order_sql} LIMIT 6",
                (pid,),
            )
            items = [dict(x) for x in await cur.fetchall()]
            preview_map[pid] = items
            for it in items:
                all_fps.append(fingerprint(it["artist"], it["title"]))
        cache_map = await _cache_map_by_fps(all_fps)
        out = []
        missing_cover_pids: list[tuple[int, dict[str, Any]]] = []
        warm_covs: list[str] = []
        for pl in pls:
            pid = int(pl["id"])
            covers = _fill_playlist_covers(preview_map.get(pid, []), cache_map, warm_covs)
            if not covers and pid in enriched_pl_covers:
                covers = list(enriched_pl_covers[pid])
            out.append(
                {
                    "id": pid,
                    "title": str(pl["title"]),
                    "source": str(pl.get("source") or "custom"),
                    "total_count": int(pl.get("total_count") or 0),
                    "has_source_url": bool(str(pl.get("source_url") or "").strip()),
                    "share_code": str(pl.get("share_code") or ""),
                    "covers": covers,
                }
            )
            if not covers and preview_map.get(pid):
                missing_cover_pids.append((pid, preview_map[pid][0]))

        if missing_cover_pids:
            _enrich_playlist_covers_bg(user_id, missing_cover_pids)
        playlists_cache[user_id] = (time.monotonic(), out)
        _warm_covers_bg(warm_covs)
        return json_resp_fn({"ok": True, "playlists": out})

    async def handle_playlist_detail(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            pid = int(request.match_info["playlist_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid playlist_id"}, status=400)
        pl = await db.get_playlist(pid, user_id=user_id)
        if not pl:
            return json_resp_fn({"ok": False, "error": "not found"}, status=404)
        offset = _safe_int(request.query.get("offset"), 0, min_val=0, max_val=100000)
        limit = _safe_int(request.query.get("limit"), 100, min_val=1, max_val=200)
        pl_key = (user_id, pid, offset, limit)
        cached_pld = playlist_detail_cache.get(pl_key)
        if cached_pld is not None and (time.monotonic() - cached_pld[0]) < _CACHE_TTL_SEC:
            return json_resp_fn(cached_pld[1])
        order_sql = "ORDER BY position DESC, id DESC" if pl.get("source") == "favorites" else "ORDER BY position ASC, id ASC"
        cur = await db.conn.execute(
            f"SELECT * FROM playlist_items WHERE playlist_id = ? {order_sql} LIMIT ? OFFSET ?",
            (pid, limit, offset),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        fps = [fingerprint(r["artist"], r["title"]) for r in rows]
        cache_map, liked_fps = await asyncio.gather(_cache_map_by_fps(fps), _liked_fp_set(user_id))
        tracks = [
            _serialize_track(
                artist=str(r["artist"]),
                title=str(r["title"]),
                album=str(r.get("album") or ""),
                duration_s=int(r.get("duration_s") or 0),
                catalog_ref=str(r.get("catalog_ref") or ""),
                cached=cache_map.get(fingerprint(r["artist"], r["title"])),
                liked_fps=liked_fps,
            )
            for r in rows
        ]
        payload = {
            "ok": True,
            "playlist": {
                "id": pid,
                "title": str(pl["title"]),
                "source": str(pl.get("source") or "custom"),
                "total_count": int(pl.get("total_count") or len(rows)),
                "has_source_url": bool(str(pl.get("source_url") or "").strip()),
                "share_code": str(pl.get("share_code") or ""),
                "covers": [t["cover_proxy_path"] for t in tracks if t["cover_proxy_path"]][:4],
            },
            "offset": offset,
            "tracks": tracks,
        }
        if len(playlist_detail_cache) > 256:
            playlist_detail_cache.clear()
        playlist_detail_cache[pl_key] = (time.monotonic(), payload)
        _warm_covers_bg([str(t.get("cover_url") or "") for t in tracks[:16]])
        if offset == 0 and tracks:
            _prefetch_tracks_bg(tracks[:2], tg_only=False)
        return json_resp_fn(payload)

    async def handle_search(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        if search_guard.record(_remote_ip(request)):
            return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
        q = (request.query.get("q") or "").strip()[:120]
        if not q:
            return json_resp_fn({"ok": True, "query": "", "artists": [], "tracks": []})

        artists_res, dz_tracks, cached_rows, liked_fps = await asyncio.gather(
            deezer_search_artists(q, limit=6),
            deezer_search_tracks(q, limit=18),
            db.search_cached_tracks(q, limit=12),
            _liked_fp_set(user_id),
        )

        # Deduplicate tracks preserving cache metadata first and Deezer art
        raw_items: list[tuple[str, str, str, int, str, str]] = []
        seen_fps: set[str] = set()
        for r in cached_rows:
            fp = str(r["fingerprint"])
            if fp not in seen_fps:
                seen_fps.add(fp)
                raw_items.append(
                    (
                        str(r["artist"]),
                        str(r["title"]),
                        str(r.get("album") or ""),
                        int(r.get("duration_s") or 0),
                        str(r.get("catalog_ref") or ""),
                        str(r.get("cover_url") or ""),
                    )
                )
        for tr in dz_tracks:
            fp = fingerprint(tr.artist, tr.title)
            if fp not in seen_fps:
                seen_fps.add(fp)
                raw_items.append(
                    (
                        tr.artist,
                        tr.title,
                        tr.album,
                        int(tr.duration_s or 0),
                        tr.ref,
                        tr.cover_url,
                    )
                )

        cache_map = await _cache_map_by_fps(list(seen_fps))
        tracks_out = [
            _serialize_track(
                artist=a,
                title=t,
                album=alb,
                duration_s=dur,
                catalog_ref=ref,
                cover_url=cov,
                cached=cache_map.get(fingerprint(a, t)),
                liked_fps=liked_fps,
            )
            for (a, t, alb, dur, ref, cov) in raw_items[:25]
        ]

        artists_out = [
            {
                "artist_id": a.artist_id,
                "name": a.name,
                "nb_fan": int(a.nb_fan or 0),
                "picture_url": a.picture_url,
                "picture_proxy_path": (
                    f"/api/app/cover?{urllib.parse.urlencode({'url': a.picture_url})}"
                    if a.picture_url
                    else ""
                ),
            }
            for a in artists_res
        ]
        _warm_covers_bg([
            *(str(a.get("picture_url") or "") for a in artists_out[:6]),
            *(str(t.get("cover_url") or "") for t in tracks_out[:12]),
        ])
        return json_resp_fn(
            {"ok": True, "query": q, "artists": artists_out, "tracks": tracks_out}
        )

    async def handle_artist_detail(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        aid = (request.match_info.get("artist_id") or "").strip()[:48]
        if aid == "0":
            aid = ""
        name_hint = (request.query.get("name") or "").strip()[:120]

        artist_meta: dict[str, Any] = {
            "artist_id": aid or "0",
            "name": name_hint or "Исполнитель",
            "nb_fan": 0,
            "picture_url": "",
            "picture_proxy_path": "",
        }
        candidate_artists = []
        if not aid and name_hint:
            search_q = name_hint
            found = await deezer_search_artists(search_q, limit=5)
            if not found:
                prim = primary_artist_name(name_hint)
                if prim and prim.lower() != name_hint.lower():
                    search_q = prim
                    found = await deezer_search_artists(search_q, limit=5)
            if found:
                q_ak = artist_key(search_q)
                exact_or_close = [
                    a for a in found
                    if (q_ak and artist_key(a.name) == q_ak) or similarity_ratio(search_q, a.name) >= 0.80
                ]
                exact_or_close.sort(key=lambda a: int(a.nb_fan or 0), reverse=True)
                rest = [a for a in found if a not in exact_or_close]
                candidate_artists = exact_or_close + rest
                best = candidate_artists[0]
                aid = best.artist_id
                artist_meta["artist_id"] = aid or "0"
                artist_meta["name"] = best.name
                artist_meta["nb_fan"] = int(best.nb_fan or 0)
                artist_meta["picture_url"] = best.picture_url
        elif aid and name_hint:
            found = await deezer_search_artists(name_hint, limit=3)
            matched = next((a for a in found if a.artist_id == aid), None)
            if matched:
                artist_meta["name"] = matched.name
                artist_meta["nb_fan"] = int(matched.nb_fan or 0)
                artist_meta["picture_url"] = matched.picture_url

        dz_tracks = await deezer_artist_top(aid, limit=40) if aid else []
        if not dz_tracks and len(candidate_artists) > 1:
            q_ak = artist_key(name_hint or artist_meta["name"])
            for cand in candidate_artists[1:]:
                if (q_ak and artist_key(cand.name) == q_ak) or similarity_ratio(name_hint, cand.name) >= 0.80:
                    cand_tracks = await deezer_artist_top(cand.artist_id, limit=40)
                    if cand_tracks:
                        aid = cand.artist_id
                        artist_meta["artist_id"] = aid or "0"
                        artist_meta["name"] = cand.name
                        artist_meta["nb_fan"] = int(cand.nb_fan or 0)
                        artist_meta["picture_url"] = cand.picture_url
                        dz_tracks = cand_tracks
                        break

        target_ak = artist_key(artist_meta["name"])
        hint_ak = artist_key(name_hint)
        if not dz_tracks and (name_hint or artist_meta["name"] != "Исполнитель"):
            search_term = name_hint or artist_meta["name"]
            searched = await deezer_search_tracks(search_term, limit=30)
            dz_tracks = [
                tr for tr in searched
                if (aid and str(tr.artist_id) == str(aid))
                or (target_ak and target_ak in extract_artist_keys(tr.artist))
                or (hint_ak and hint_ak in extract_artist_keys(tr.artist))
                or similarity_ratio(artist_meta["name"], tr.artist) >= 0.72
            ]

        # Prioritize primary tracks by this artist and deduplicate remixes/reuploads by clean title
        primary_list = [
            tr for tr in dz_tracks
            if (aid and str(tr.artist_id) == str(aid))
            or (target_ak and artist_key(tr.artist) == target_ak)
            or (hint_ak and artist_key(tr.artist) == hint_ak)
        ]
        feat_list = [tr for tr in dz_tracks if tr not in primary_list]
        ordered_tracks = primary_list + feat_list

        deduped_tracks = []
        seen_fps: set[str] = set()
        seen_titles: set[str] = set()
        for tr in ordered_tracks:
            fp = fingerprint(tr.artist, tr.title)
            ct = clean_title(tr.title)
            if fp in seen_fps or (ct and ct in seen_titles):
                continue
            seen_fps.add(fp)
            if ct:
                seen_titles.add(ct)
            deduped_tracks.append(tr)
            if len(deduped_tracks) >= 25:
                break

        fps = [fingerprint(tr.artist, tr.title) for tr in deduped_tracks]
        cache_map, liked_fps = await asyncio.gather(_cache_map_by_fps(fps), _liked_fp_set(user_id))
        tracks_out = [
            _serialize_track(
                artist=tr.artist,
                title=tr.title,
                album=tr.album,
                duration_s=int(tr.duration_s or 0),
                catalog_ref=tr.ref,
                cover_url=tr.cover_url,
                cached=cache_map.get(fingerprint(tr.artist, tr.title)),
                liked_fps=liked_fps,
            )
            for tr in deduped_tracks
        ]

        # Merge/fallback to local SQLite track_cache & playlist_items (underground/RU artists & Deezer misses)
        if len(tracks_out) < 25:
            patterns: list[str] = []
            for raw_q in (name_hint, artist_meta["name"] if artist_meta["name"] != "Исполнитель" else "", primary_artist_name(name_hint)):
                low_q = (raw_q or "").strip().lower()
                if low_q and low_q not in patterns:
                    patterns.append(low_q)

            def _matches_artist(row_artist: str) -> bool:
                row_keys = set(extract_artist_keys(row_artist))
                row_ak = artist_key(row_artist)
                if target_ak and (target_ak in row_keys or row_ak == target_ak):
                    return True
                if hint_ak and (hint_ak in row_keys or row_ak == hint_ak):
                    return True
                return bool(name_hint and name_hint.lower() in row_artist.lower())

            if patterns:
                like_clauses = " OR ".join("LOWER(artist) LIKE ?" for _ in patterns[:2])
                like_params = [f"%{p}%" for p in patterns[:2]]
                cur_tc = await db.conn.execute(
                    f"SELECT * FROM track_cache WHERE {like_clauses} ORDER BY hits DESC LIMIT 60",
                    like_params,
                )
                for r in await cur_tc.fetchall():
                    row = dict(r)
                    r_art = str(row.get("artist") or "")
                    r_tit = str(row.get("title") or "")
                    if not _matches_artist(r_art):
                        continue
                    fp = str(row.get("fingerprint") or fingerprint(r_art, r_tit))
                    ct = clean_title(r_tit)
                    if fp in seen_fps or (ct and ct in seen_titles):
                        continue
                    seen_fps.add(fp)
                    if ct:
                        seen_titles.add(ct)
                    tracks_out.append(
                        _serialize_track(
                            artist=r_art,
                            title=r_tit,
                            album=str(row.get("album") or ""),
                            duration_s=int(row.get("duration_s") or 0),
                            catalog_ref=str(row.get("catalog_ref") or ""),
                            cover_url=str(row.get("cover_url") or ""),
                            cached=row,
                            liked_fps=liked_fps,
                            fp_override=fp,
                        )
                    )
                    if len(tracks_out) >= 25:
                        break

            if not tracks_out and patterns:
                like_clauses_pi = " OR ".join("LOWER(pi.artist) LIKE ?" for _ in patterns[:2])
                like_params_pi = [user_id, *(f"%{p}%" for p in patterns[:2])]
                cur_pi = await db.conn.execute(
                    f"""
                    SELECT DISTINCT pi.artist, pi.title, pi.album, pi.duration_s, pi.catalog_ref
                    FROM playlist_items pi
                    JOIN playlists p ON p.id = pi.playlist_id
                    WHERE p.user_id = ? AND ({like_clauses_pi})
                    LIMIT 30
                    """,
                    like_params_pi,
                )
                pi_rows = [dict(r) for r in await cur_pi.fetchall()]
                pi_filtered = [r for r in pi_rows if _matches_artist(str(r.get("artist") or ""))]
                pi_fps = [fingerprint(str(r["artist"]), str(r["title"])) for r in pi_filtered]
                pi_cache = await _cache_map_by_fps(pi_fps) if pi_fps else {}
                for r in pi_filtered:
                    r_art = str(r.get("artist") or "")
                    r_tit = str(r.get("title") or "")
                    fp = fingerprint(r_art, r_tit)
                    ct = clean_title(r_tit)
                    if fp in seen_fps or (ct and ct in seen_titles):
                        continue
                    seen_fps.add(fp)
                    if ct:
                        seen_titles.add(ct)
                    tracks_out.append(
                        _serialize_track(
                            artist=r_art,
                            title=r_tit,
                            album=str(r.get("album") or ""),
                            duration_s=int(r.get("duration_s") or 0),
                            catalog_ref=str(r.get("catalog_ref") or ""),
                            cached=pi_cache.get(fp),
                            liked_fps=liked_fps,
                            fp_override=fp,
                        )
                    )
                    if len(tracks_out) >= 25:
                        break

        if not artist_meta["picture_url"] and tracks_out:
            first_cov = next((t["cover_url"] for t in tracks_out if t["cover_url"]), "")
            artist_meta["picture_url"] = first_cov
        if artist_meta["picture_url"] and _is_allowed_cover_url(artist_meta["picture_url"]):
            artist_meta["picture_proxy_path"] = (
                f"/api/app/cover?{urllib.parse.urlencode({'url': artist_meta['picture_url']})}"
            )
        elif artist_meta["name"] and artist_meta["name"] != "Исполнитель":
            artist_meta["picture_proxy_path"] = (
                f"/api/app/cover?{urllib.parse.urlencode({'artist': artist_meta['name']})}"
            )
        _warm_covers_bg([artist_meta["picture_url"], *(str(t.get("cover_url") or "") for t in tracks_out[:12])])
        return json_resp_fn({"ok": True, "artist": artist_meta, "tracks": tracks_out})

    async def handle_wave_next(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        if wave_guard.record(_remote_ip(request)):
            return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
        data = await read_json_fn(request)
        mode = data.get("mode")
        if mode is not None:
            mode = str(mode).strip()[:40] or None
        seed_artist = str(data.get("seed_artist") or "").strip()[:160]
        seed_title = str(data.get("seed_title") or "").strip()[:160]
        count = _safe_int(data.get("count"), 10, min_val=3, max_val=20)

        async with _wave_lock(user_id):
            picks, active_mode = await next_wave_batch(
                db,
                user_id,
                mode=mode,
                seed_artist=seed_artist,
                seed_title=seed_title,
                batch_size=count,
            )
        fps = [fingerprint(p["artist"], p["title"]) for p in picks]
        cache_map, liked_fps = await asyncio.gather(_cache_map_by_fps(fps), _liked_fp_set(user_id))
        tracks = [
            _serialize_track(
                artist=str(p["artist"]),
                title=str(p["title"]),
                album=str(p.get("album") or ""),
                duration_s=int(p.get("duration_s") or 0),
                catalog_ref=str(p.get("catalog_ref") or ""),
                cover_url=str(p.get("cover_url") or ""),
                cached=cache_map.get(fingerprint(p["artist"], p["title"])),
                liked_fps=liked_fps,
            )
            for p in picks
        ]
        # Instant Wave start: if track #0 isn't cached on SSD yet, promote the first already-cached non-liked track
        if tracks:
            def _promote_cached_first() -> None:
                if _existing_audio(str(tracks[0].get("fingerprint") or "")) is None:
                    _promo_lim = min(len(tracks), 3) if active_mode == "seed" else len(tracks)
                    for idx in range(1, _promo_lim):
                        if bool(tracks[idx].get("liked")):
                            continue
                        if _existing_audio(str(tracks[idx].get("fingerprint") or "")) is not None:
                            cached_first = tracks.pop(idx)
                            tracks.insert(0, cached_first)
                            break

            await asyncio.to_thread(_promote_cached_first)

        merged_wq: list[dict[str, Any]] = []
        seen_wq: set[str] = set()
        for it in (user_wave_queues.get(user_id, []) + tracks):
            wfp = str(it.get("fingerprint") or "")
            if wfp and wfp not in seen_wq:
                seen_wq.add(wfp)
                merged_wq.append(it)
        user_wave_queues[user_id] = merged_wq[-40:]

        _warm_covers_bg([str(t.get("cover_url") or "") for t in tracks[:10]])
        _prefetch_tracks_bg(tracks[:4], tg_only=False)
        return json_resp_fn({"ok": True, "mode": active_mode, "tracks": tracks})

    async def handle_app_like(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        artist, title = _normalize_artist_title(str(data.get("artist") or ""), str(data.get("title") or ""))
        mode = str(data.get("mode") or "toggle").lower()[:16]
        track_id = _safe_int(data.get("track_id"), 0, min_val=0, max_val=100_000_000)
        row = await db.get_cached_track_by_id(track_id) if track_id > 0 else None
        if not row and (artist or title):
            fp = fingerprint(artist, title)
            row = await db.get_cached_track(fp)
        if not row:
            fp = fingerprint(artist, title)
            row = {
                "id": 0,
                "fingerprint": fp,
                "artist": artist or "Unknown",
                "title": title or "Unknown",
                "album": str(data.get("album") or "")[:160],
                "duration_s": _safe_int(data.get("duration_s"), 0, min_val=0, max_val=86400),
                "catalog_ref": str(data.get("catalog_ref") or "")[:160],
            }
        fp = str(row["fingerprint"])
        _, lang = await load_user_fn(db, user_id)
        if mode == "like":
            target_liked = True
        elif mode == "unlike":
            target_liked = False
        else:
            target_liked = not await db.is_liked(user_id, fp)
        await apply_track_like(db, user_id=user_id, lang=lang, row=row, liked=target_liked)
        _invalidate_user_cache(user_id)
        tid = int(row.get("id") or 0)
        asyncio.create_task(
            sync_markup_fn(bot, db, user_id=user_id, track_id=tid, liked=target_liked),
            name="app_sync_like_markup",
        )
        return json_resp_fn({"ok": True, "liked": target_liked, "disliked": False, "track_id": tid})

    async def handle_app_dislike(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        artist, title = _normalize_artist_title(str(data.get("artist") or ""), str(data.get("title") or ""))
        track_id = _safe_int(data.get("track_id"), 0, min_val=0, max_val=100_000_000)
        if track_id == 0 and artist.strip().lower() in ("", "unknown") and title.strip().lower() in ("", "unknown"):
            return json_resp_fn({"ok": True, "liked": False, "disliked": False, "track_id": 0})
        row = await db.get_cached_track_by_id(track_id) if track_id > 0 else None
        if not row and (artist or title):
            row = await db.get_cached_track(fingerprint(artist, title))
        if not row:
            row = {
                "id": 0,
                "fingerprint": fingerprint(artist, title),
                "artist": artist or "Unknown",
                "title": title or "Unknown",
                "album": str(data.get("album") or "")[:160],
                "duration_s": _safe_int(data.get("duration_s"), 0, min_val=0, max_val=86400),
                "catalog_ref": str(data.get("catalog_ref") or "")[:160],
            }
        _, lang = await load_user_fn(db, user_id)
        await apply_track_dislike(db, user_id=user_id, lang=lang, row=row)
        _invalidate_user_cache(user_id)
        tid = int(row.get("id") or 0)
        asyncio.create_task(
            sync_markup_fn(bot, db, user_id=user_id, track_id=tid, liked=False),
            name="app_sync_dislike_markup",
        )
        return json_resp_fn({"ok": True, "liked": False, "disliked": True, "track_id": tid})

    async def handle_play_event(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        artist, title = _normalize_artist_title(str(data.get("artist") or ""), str(data.get("title") or ""))
        if not (artist or title):
            return json_resp_fn({"ok": False, "error": "missing track"}, status=400)
        fp = fingerprint(artist, title)
        await db.add_event(
            user_id,
            fp,
            artist,
            title,
            "play",
            catalog_ref=str(data.get("catalog_ref") or "")[:160],
        )
        _invalidate_user_cache(user_id)
        _prefetch_wave_ahead(user_id, fp)
        return json_resp_fn({"ok": True, "fingerprint": fp})

    async def handle_prefetch(request: web.Request) -> web.Response:
        _, err = await _require_session(request)
        if err:
            return err
        if prefetch_guard.record(_remote_ip(request)):
            return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)
        data = await read_json_fn(request)
        raw_tracks = data.get("tracks")
        if not isinstance(raw_tracks, list):
            return json_resp_fn({"ok": True, "queued": 0})
        items = [it for it in raw_tracks[:4] if isinstance(it, dict)]
        queued = _prefetch_tracks_bg(items, tg_only=False)
        return json_resp_fn({"ok": True, "queued": queued})

    async def handle_stream(request: web.Request) -> web.StreamResponse:
        sess, err = await _require_session(request)
        if err:
            return err
        if stream_guard.record(_remote_ip(request)):
            return json_resp_fn({"ok": False, "error": "too_many_requests"}, status=429)

        track_id = _safe_int(request.query.get("track_id"), 0, min_val=0, max_val=100_000_000)
        artist = request.query.get("artist", "")
        title = request.query.get("title", "")
        if track_id <= 0 and not (artist.strip() or title.strip()):
            return json_resp_fn({"ok": False, "error": "track_id or artist/title required"}, status=400)

        log_artist, log_title = _normalize_artist_title(artist, title)
        fp_chk = ""
        if track_id > 0 and not (log_artist or log_title):
            cached_row = await db.get_cached_track_by_id(track_id)
            if cached_row:
                log_artist = str(cached_row.get("artist") or "")
                log_title = str(cached_row.get("title") or "")
                fp_chk = str(cached_row.get("fingerprint") or "")
        elif log_artist or log_title:
            fp_chk = fingerprint(log_artist, log_title)

        raw_cover_q = request.query.get("cover_url", "").strip()[:512]
        if fp_chk:
            # Fast-fail repeated bursts within 15s of a hard fetch failure so clients skip cleanly
            if failed_audio_until.get(fp_chk, 0.0) - 165.0 > time.monotonic() and _existing_audio(fp_chk) is None:
                return json_resp_fn({"ok": False, "error": "stream temporarily unavailable"}, status=502)
        try:
            local_file = await asyncio.wait_for(
                _ensure_audio_file(
                    track_id=track_id,
                    artist=artist,
                    title=title,
                    catalog_ref=request.query.get("catalog_ref", "").strip()[:160],
                    cover_url=raw_cover_q if _is_allowed_cover_url(raw_cover_q) else "",
                    duration_s=_safe_int(request.query.get("duration_s"), 0, min_val=0, max_val=86400),
                    tg_only=False,
                ),
                timeout=28.0,
            )
        except Exception as exc:
            log.warning("app_api stream fetch failed (%s - %s): %r", log_artist, log_title, exc)
            local_file = None
        if local_file is None or not local_file.is_file():
            return json_resp_fn({"ok": False, "error": "stream unavailable"}, status=502)

        touch_key = f"{int(sess['user_id']) if sess else 0}:{local_file.stem}"
        now_touch = time.monotonic()
        if (now_touch - stream_touch_at.get(touch_key, 0.0)) >= 30.0:
            stream_touch_at[touch_key] = now_touch
            while len(stream_touch_at) > 512:
                stream_touch_at.popitem(last=False)
            if sess is not None:
                _prefetch_wave_ahead(int(sess["user_id"]), local_file.stem)
            os.utime(local_file, None)
        real_ext = _sniff_audio_ext(local_file, local_file.suffix.lower())
        mime = "audio/mp4" if real_ext == ".m4a" else "audio/mpeg"
        return web.FileResponse(
            local_file,
            headers={
                "Content-Type": mime,
                "Accept-Ranges": "bytes",
                "Cache-Control": "private, max-age=86400",
            },
        )

    async def _get_or_resolve_meta_cover(artist_q: str, title_q: str) -> tuple[str, bytes] | None:
        a, t = _normalize_artist_title(artist_q, title_q)
        if not (a or t):
            return None
        fp = fingerprint(a, t) if t else ""
        meta_key = f"fp:{fp}" if fp else f"art:{artist_key(a)}"
        key = hashlib.sha1(meta_key.encode("utf-8")).hexdigest()

        cached = _ram_cover_get(key)
        if cached is not None:
            return key, cached
        dest = cover_dir / f"{key}.jpg"
        if dest.is_file() and dest.stat().st_size > 256:
            raw = await asyncio.to_thread(dest.read_bytes)
            os.utime(dest, None)
            _ram_cover_put(key, raw)
            return key, raw

        now_m = time.monotonic()
        miss_at = missing_cover_ram.get(meta_key, 0.0)
        if miss_at and (now_m - miss_at) < 1800.0:
            return None

        async with _cover_lock(f"meta:{key}"):
            cached = _ram_cover_get(key)
            if cached is not None:
                return key, cached
            if dest.is_file() and dest.stat().st_size > 256:
                raw = await asyncio.to_thread(dest.read_bytes)
                os.utime(dest, None)
                _ram_cover_put(key, raw)
                return key, raw
            miss_at = missing_cover_ram.get(meta_key, 0.0)
            if miss_at and (time.monotonic() - miss_at) < 1800.0:
                return None

            row = await db.get_cached_track(fp) if fp else None
            found_url = str((row or {}).get("cover_url") or "").strip()
            if not _is_allowed_cover_url(found_url):
                found_url = ""

            if not found_url:
                async with cover_resolve_sem:
                    if t:
                        try:
                            enr = await asyncio.wait_for(deezer_enrich(a, t), timeout=4.0)
                            if enr and _is_allowed_cover_url(enr.cover_url):
                                found_url = enr.cover_url
                        except Exception:
                            pass
                    if not found_url and a:
                        prim = primary_artist_name(a) or a
                        try:
                            found_art = await asyncio.wait_for(deezer_search_artists(prim, limit=1), timeout=4.0)
                            if found_art and _is_allowed_cover_url(found_art[0].picture_url):
                                found_url = found_art[0].picture_url
                        except Exception:
                            pass

            if not found_url or not _is_allowed_cover_url(found_url):
                missing_cover_ram[meta_key] = time.monotonic()
                while len(missing_cover_ram) > 1000:
                    missing_cover_ram.popitem(last=False)
                return None

            res = await _get_or_fetch_cover(found_url)
            if res is None:
                missing_cover_ram[meta_key] = time.monotonic()
                while len(missing_cover_ram) > 1000:
                    missing_cover_ram.popitem(last=False)
                return None

            _, img_bytes = res
            part = cover_dir / f"{key}.jpg.part"
            await asyncio.to_thread(part.write_bytes, img_bytes)
            os.replace(part, dest)
            _ram_cover_put(key, img_bytes)
            if fp and row is not None and not str(row.get("cover_url") or "").strip():
                try:
                    await db.conn.execute(
                        "UPDATE track_cache SET cover_url = ? WHERE fingerprint = ? AND (cover_url IS NULL OR trim(cover_url) = '')",
                        (found_url, fp),
                    )
                    await db.conn.commit()
                except Exception:
                    pass
            return key, img_bytes

    async def handle_cover(request: web.Request) -> web.StreamResponse:
        _, err = await _require_session(request)
        if err:
            return err
        raw_url = (request.query.get("url") or "").strip()
        artist_q = (request.query.get("artist") or "").strip()[:160]
        title_q = (request.query.get("title") or "").strip()[:160]

        if raw_url:
            if not _is_allowed_cover_url(raw_url):
                return json_resp_fn({"ok": False, "error": "invalid cover url"}, status=400)
            key = hashlib.sha1(raw_url.encode("utf-8")).hexdigest()
            etag_hdr = (request.headers.get("If-None-Match") or "").strip()
            if etag_hdr and etag_hdr.replace("W/", "").strip().strip('"') == key:
                return web.Response(
                    status=304,
                    headers={"ETag": f'"{key}"', "Cache-Control": "public, max-age=2592000, immutable"},
                )
            res = await _get_or_fetch_cover(raw_url)
        elif artist_q or title_q:
            a_norm, t_norm = _normalize_artist_title(artist_q, title_q)
            meta_key = f"fp:{fingerprint(a_norm, t_norm)}" if t_norm else f"art:{artist_key(a_norm)}"
            key = hashlib.sha1(meta_key.encode("utf-8")).hexdigest()
            etag_hdr = (request.headers.get("If-None-Match") or "").strip()
            if etag_hdr and etag_hdr.replace("W/", "").strip().strip('"') == key:
                return web.Response(
                    status=304,
                    headers={"ETag": f'"{key}"', "Cache-Control": "public, max-age=604800"},
                )
            res = await _get_or_resolve_meta_cover(artist_q, title_q)
        else:
            return json_resp_fn({"ok": False, "error": "invalid cover query"}, status=400)

        if res is None:
            return json_resp_fn({"ok": False, "error": "cover fetch failed"}, status=404)

        resp_key, img_bytes = res
        return web.Response(
            body=img_bytes,
            headers={
                "Content-Type": "image/jpeg",
                "ETag": f'"{resp_key}"',
                "Cache-Control": "public, max-age=2592000, immutable" if raw_url else "public, max-age=604800",
            },
        )

    async def handle_releases(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        force = (request.query.get("refresh") or "").strip() == "1"
        today_str = _releases_today_str()
        data = None if force else (_RELEASES_RAM.get(user_id) or await asyncio.to_thread(_read_releases_disk, user_id))
        if (
            data is None
            or not data.get("releases")
            or str(data.get("updated_date") or "") != today_str
        ):
            data = await refresh_daily_releases_cache(db, user_id)
            _invalidate_user_cache(user_id)
        _warm_covers_bg([str(r.get("cover_url") or "") for r in data.get("releases", [])[:12]])
        return json_resp_fn(
            {
                "ok": True,
                "updated_date": str(data.get("updated_date") or today_str),
                "releases": data.get("releases", []),
            }
        )

    async def _serialize_album_detail(
        user_id: int,
        aid: str,
        rel_hint: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now_m = time.monotonic()
        alb_cached = album_tracks_cache.get(aid)
        if alb_cached is not None and (now_m - alb_cached[0]) < 3600.0:
            raw_meta = alb_cached[1]
        else:
            dz_detail = await deezer_album_detail(aid)
            if not dz_detail:
                return None
            raw_meta = {
                "title": dz_detail["title"],
                "artist": dz_detail["artist"],
                "release_date": dz_detail.get("release_date") or "",
                "record_type": dz_detail.get("record_type") or "album",
                "cover_url": dz_detail.get("cover_url") or "",
                "raw_tracks": [
                    {
                        "artist": tr.artist,
                        "title": tr.title,
                        "album": tr.album or dz_detail["title"],
                        "duration_s": int(tr.duration_s or 0),
                        "catalog_ref": tr.ref,
                        "cover_url": tr.cover_url or dz_detail.get("cover_url") or "",
                    }
                    for tr in dz_detail["tracks"][:50]
                ],
            }
            if len(album_tracks_cache) > 128:
                album_tracks_cache.pop(next(iter(album_tracks_cache)), None)
            album_tracks_cache[aid] = (now_m, raw_meta)

        fps = [fingerprint(it["artist"], it["title"]) for it in raw_meta["raw_tracks"]]
        cache_map, liked_fps = await asyncio.gather(_cache_map_by_fps(fps), _liked_fp_set(user_id))
        tracks_out = [
            _serialize_track(
                artist=it["artist"],
                title=it["title"],
                album=it["album"],
                duration_s=it["duration_s"],
                catalog_ref=it["catalog_ref"],
                cover_url=it["cover_url"],
                cached=cache_map.get(fingerprint(it["artist"], it["title"])),
                liked_fps=liked_fps,
            )
            for it in raw_meta["raw_tracks"]
        ]
        cov_url = str((rel_hint or {}).get("cover_url") or raw_meta.get("cover_url") or "")
        cov_proxy = (
            f"/api/app/cover?{urllib.parse.urlencode({'url': cov_url})}"
            if cov_url and _is_allowed_cover_url(cov_url)
            else f"/api/app/cover?{urllib.parse.urlencode({'artist': raw_meta['artist'], 'title': raw_meta['title']})}"
        )
        _warm_covers_bg([cov_url, *(str(t.get("cover_url") or "") for t in tracks_out[:8])])
        saved_pl = await db.find_playlist_by_source_url(user_id, f"https://www.deezer.com/album/{aid}")
        return {
            "ok": True,
            "album_id": aid,
            "title": str((rel_hint or {}).get("title") or raw_meta["title"]),
            "artist": str((rel_hint or {}).get("artist") or raw_meta["artist"]),
            "release_date": str((rel_hint or {}).get("release_date") or raw_meta.get("release_date") or ""),
            "record_type": str((rel_hint or {}).get("record_type") or raw_meta.get("record_type") or ("album" if len(tracks_out) > 3 else "single")),
            "cover_proxy_path": cov_proxy,
            "saved_playlist_id": int(saved_pl["id"]) if saved_pl else 0,
            "tracks": tracks_out,
        }

    async def handle_release_detail(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        aid = re.sub(r"[^0-9]", "", (request.match_info.get("album_id") or "").strip())[:24]
        if not aid:
            return json_resp_fn({"ok": False, "error": "invalid album_id"}, status=400)

        rel_hint = None
        cached_rel_data = _RELEASES_RAM.get(user_id) or _read_releases_disk(user_id)
        if cached_rel_data:
            rel_hint = next(
                (r for r in cached_rel_data.get("releases", []) if str(r.get("album_id") or "") == aid),
                None,
            )

        out = await _serialize_album_detail(user_id, aid, rel_hint=rel_hint)
        if out is None:
            return json_resp_fn({"ok": False, "error": "album not found"}, status=404)
        return json_resp_fn(out)

    async def handle_track_album(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        a, t = _normalize_artist_title(
            request.query.get("artist", ""),
            request.query.get("title", ""),
        )
        alb_hint = (request.query.get("album") or "").strip()[:160]
        ref = (request.query.get("catalog_ref") or "").strip()[:160]

        if not (a or t or alb_hint or ref):
            return json_resp_fn({"ok": False, "error": "track params required"}, status=400)

        aid = ""
        if ref.startswith("dz:"):
            aid = await deezer_track_album_id(ref.split(":", 1)[1])

        if not aid and (a or t):
            cands = await deezer_search_tracks(f"{primary_artist_name(a) or a} {t}".strip(), limit=6)
            best_sc = 0.0
            for tr in cands:
                if not tr.album_id:
                    continue
                t_sim = similarity_ratio(t, tr.title) if t else 1.0
                a_sim = similarity_ratio(a, tr.artist) if a else 1.0
                sc = 0.4 * a_sim + 0.6 * t_sim
                if t_sim >= 0.68 and sc > best_sc:
                    best_sc = sc
                    aid = tr.album_id

        if not aid and (alb_hint or t):
            aid = await deezer_search_album_id(f"{primary_artist_name(a) or a} {alb_hint or t}".strip())

        if not aid:
            return json_resp_fn({"ok": False, "error": "album not found"}, status=404)

        out = await _serialize_album_detail(user_id, aid)
        if out is None:
            return json_resp_fn({"ok": False, "error": "album not found"}, status=404)
        return json_resp_fn(out)

    app.router.add_post("/api/app/auth/exchange", handle_auth_exchange)
    app.router.add_get("/api/app/me", handle_me)
    app.router.add_post("/api/app/auth/logout", handle_auth_logout)
    app.router.add_get("/api/app/public_info", handle_public_info)
    app.router.add_get("/api/app/health", handle_health)
    app.router.add_get("/api/app/home", handle_home)
    app.router.add_get("/api/app/favorites", handle_favorites)
    app.router.add_get("/api/app/playlists", handle_playlists)
    async def handle_playlist_delete(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            pid = int(request.match_info["playlist_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid playlist_id"}, status=400)
        pl = await db.get_playlist(pid, user_id=user_id)
        if not pl:
            return json_resp_fn({"ok": False, "error": "not found"}, status=404)
        if str(pl.get("source") or "") == "favorites":
            return json_resp_fn({"ok": False, "error": "cannot delete favorites"}, status=400)
        deleted = await db.delete_playlist(pid, user_id)
        _invalidate_user_cache(user_id, pid)
        return json_resp_fn({"ok": True, "deleted": bool(deleted), "playlist_id": pid})

    async def handle_playlist_like_all(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            pid = int(request.match_info["playlist_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid playlist_id"}, status=400)
        pl = await db.get_playlist(pid, user_id=user_id)
        if not pl:
            return json_resp_fn({"ok": False, "error": "not found"}, status=404)
        if str(pl.get("source") or "") == "favorites":
            fav_items = await db.get_all_playlist_items(pid)
            return json_resp_fn({"ok": True, "added": 0, "total": len(fav_items), "favorites_count": len(fav_items)})
        items = await db.get_all_playlist_items(pid)
        added, fav_total = await db.add_tracks_to_favorites_batch(user_id, items)
        _invalidate_user_cache(user_id)
        return json_resp_fn({"ok": True, "added": added, "total": len(items), "favorites_count": fav_total})

    async def handle_favorites_batch(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        raw_tracks = data.get("tracks")
        if not isinstance(raw_tracks, list) or not raw_tracks:
            return json_resp_fn({"ok": False, "error": "empty tracks"}, status=400)
        cleaned: list[dict[str, Any]] = []
        for item in raw_tracks[:3000]:
            if not isinstance(item, dict):
                continue
            a, t = _normalize_artist_title(str(item.get("artist") or ""), str(item.get("title") or ""))
            if not (a or t):
                continue
            cleaned.append(
                {
                    "artist": a,
                    "title": t,
                    "album": str(item.get("album") or "")[:160],
                    "duration_s": _safe_int(item.get("duration_s"), 0, min_val=0, max_val=86400),
                    "catalog_ref": str(item.get("catalog_ref") or "")[:160],
                }
            )
        if not cleaned:
            return json_resp_fn({"ok": False, "error": "no valid tracks"}, status=400)
        added, fav_total = await db.add_tracks_to_favorites_batch(user_id, cleaned)
        _invalidate_user_cache(user_id)
        return json_resp_fn({"ok": True, "added": added, "total": len(cleaned), "favorites_count": fav_total})

    async def handle_playlist_save(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        aid = re.sub(r"[^0-9]", "", str(data.get("album_id") or "").strip())[:24]
        mode = str(data.get("mode") or "toggle").strip().lower()
        if mode not in ("toggle", "save", "remove"):
            mode = "toggle"

        source = str(data.get("source") or ("deezer_release" if aid else "custom")).strip()[:32] or "custom"
        if source == "favorites":
            source = "custom"
        source_url = str(data.get("source_url") or (f"https://www.deezer.com/album/{aid}" if aid else "")).strip()[:300]
        title = str(data.get("title") or "").strip()[:120]

        existing = await db.find_playlist_by_source_url(user_id, source_url) if source_url else None
        if existing is None and title:
            existing = await db.find_playlist_by_source_and_title(user_id, source, title)

        if existing is not None:
            pid = int(existing["id"])
            if mode in ("remove", "toggle"):
                if str(existing.get("source") or "") == "favorites":
                    return json_resp_fn({"ok": False, "error": "cannot delete favorites"}, status=400)
                await db.delete_playlist(pid, user_id)
                _invalidate_user_cache(user_id, pid)
                return json_resp_fn({"ok": True, "saved": False, "playlist_id": 0, "removed_id": pid})
            return json_resp_fn(
                {
                    "ok": True,
                    "saved": True,
                    "playlist_id": pid,
                    "already_exists": True,
                    "playlist": {
                        "id": pid,
                        "title": str(existing["title"]),
                        "source": str(existing.get("source") or source),
                        "total_count": int(existing.get("total_count") or 0),
                        "has_source_url": bool(str(existing.get("source_url") or "").strip()),
                        "share_code": str(existing.get("share_code") or ""),
                        "covers": [],
                    },
                }
            )

        if mode == "remove":
            return json_resp_fn({"ok": True, "saved": False, "playlist_id": 0, "removed_id": 0})

        raw_tracks = data.get("tracks")
        cleaned: list[dict[str, Any]] = []
        covers_out: list[str] = []
        if isinstance(raw_tracks, list) and raw_tracks:
            for item in raw_tracks[:500]:
                if not isinstance(item, dict):
                    continue
                a, t = _normalize_artist_title(str(item.get("artist") or ""), str(item.get("title") or ""))
                if not (a or t):
                    continue
                cov_p = str(item.get("cover_proxy_path") or "").strip()
                cov_u = str(item.get("cover_url") or "").strip()
                if not cov_p and cov_u and _is_allowed_cover_url(cov_u):
                    cov_p = f"/api/app/cover?{urllib.parse.urlencode({'url': cov_u})}"
                if cov_p and cov_p not in covers_out and len(covers_out) < 4:
                    covers_out.append(cov_p)
                cleaned.append(
                    {
                        "artist": a,
                        "title": t,
                        "album": str(item.get("album") or "")[:160],
                        "duration_s": _safe_int(item.get("duration_s"), 0, min_val=0, max_val=86400),
                        "catalog_ref": str(item.get("catalog_ref") or "")[:160],
                    }
                )

        if (not cleaned or not title) and aid:
            alb_detail = await _serialize_album_detail(user_id, aid)
            if alb_detail:
                if not title:
                    art_n = str(alb_detail.get("artist") or "").strip()
                    alb_n = str(alb_detail.get("title") or "").strip()
                    title = f"{art_n} — {alb_n}" if (art_n and alb_n) else (alb_n or f"Альбом {aid}")
                if not cleaned:
                    for it in alb_detail.get("tracks", [])[:500]:
                        cov_p = str(it.get("cover_proxy_path") or "").strip()
                        if cov_p and cov_p not in covers_out and len(covers_out) < 4:
                            covers_out.append(cov_p)
                        cleaned.append(
                            {
                                "artist": str(it.get("artist") or ""),
                                "title": str(it.get("title") or ""),
                                "album": str(it.get("album") or "")[:160],
                                "duration_s": int(it.get("duration_s") or 0),
                                "catalog_ref": str(it.get("catalog_ref") or "")[:160],
                            }
                        )
                if not covers_out and alb_detail.get("cover_proxy_path"):
                    covers_out.append(str(alb_detail["cover_proxy_path"]))

        if not cleaned:
            return json_resp_fn({"ok": False, "error": "empty tracks"}, status=400)
        if not title:
            title = f"{cleaned[0]['artist']} — {cleaned[0]['album'] or cleaned[0]['title']}"[:120]

        new_pid = await db.create_playlist(user_id, title[:120], source, source_url, cleaned)
        _invalidate_user_cache(user_id)
        return json_resp_fn(
            {
                "ok": True,
                "saved": True,
                "playlist_id": new_pid,
                "already_exists": False,
                "playlist": {
                    "id": new_pid,
                    "title": title[:120],
                    "source": source,
                    "total_count": len(cleaned),
                    "has_source_url": bool(source_url),
                    "share_code": "",
                    "covers": covers_out[:4],
                },
            }
        )

    app.router.add_get("/api/app/playlists/{playlist_id}", handle_playlist_detail)
    app.router.add_post("/api/app/playlists/save", handle_playlist_save)
    app.router.add_post("/api/app/playlists/{playlist_id}/like_all", handle_playlist_like_all)
    app.router.add_post("/api/app/favorites/batch", handle_favorites_batch)
    app.router.add_delete("/api/app/playlists/{playlist_id}", handle_playlist_delete)
    app.router.add_post("/api/app/playlists/{playlist_id}/delete", handle_playlist_delete)
    app.router.add_get("/api/app/releases", handle_releases)
    app.router.add_get("/api/app/releases/{album_id}", handle_release_detail)
    app.router.add_get("/api/app/track/album", handle_track_album)
    app.router.add_get("/api/app/search", handle_search)
    app.router.add_get("/api/app/artist", handle_artist_detail)
    app.router.add_get("/api/app/artist/", handle_artist_detail)
    app.router.add_get("/api/app/artist/{artist_id}", handle_artist_detail)
    app.router.add_post("/api/app/wave/next", handle_wave_next)
    app.router.add_post("/api/app/prefetch", handle_prefetch)
    app.router.add_post("/api/app/like", handle_app_like)
    app.router.add_post("/api/app/dislike", handle_app_dislike)
    app.router.add_post("/api/app/play_event", handle_play_event)
    app.router.add_get("/api/app/stream", handle_stream)
    connect_hub = ConnectHub()

    async def handle_connect_register(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        try:
            body = await request.json()
        except Exception:
            return json_resp_fn({"ok": False, "error": "invalid_json"}, status=400)
        if not isinstance(body, dict):
            return json_resp_fn({"ok": False, "error": "invalid_json"}, status=400)
        did = str(body.get("device_id") or "").strip()
        if not did:
            return json_resp_fn({"ok": False, "error": "device_id_required"}, status=400)
        ver, cmds = connect_hub.register(
            int(sess["user_id"]),
            device_id=did,
            name=str(body.get("name") or "Windows PC"),
            platform=str(body.get("platform") or "windows"),
            can_receive=bool(body.get("can_receive", True)),
            state=body.get("state"),
        )
        return json_resp_fn({
            "ok": True,
            "version": ver,
            "server_time": time.time(),
            "commands": cmds,
        })

    async def handle_connect_unregister(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        try:
            body = await request.json()
        except Exception:
            body = {}
        did = str((body if isinstance(body, dict) else {}).get("device_id") or "").strip()
        removed = connect_hub.unregister(int(sess["user_id"]), did) if did else False
        return json_resp_fn({"ok": True, "removed": removed})

    async def handle_connect_poll(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        did = (request.query.get("device_id") or "").strip()
        if not did:
            return json_resp_fn({"ok": False, "error": "device_id_required"}, status=400)
        timeout = _safe_int(request.query.get("timeout"), 20, min_val=1, max_val=25)
        uid = int(sess["user_id"])
        cmds = await connect_hub.poll_commands(uid, did, timeout=float(timeout))
        return json_resp_fn({
            "ok": True,
            "registered": connect_hub.is_registered(uid, did),
            "commands": cmds,
            "server_time": time.time(),
        })

    async def handle_connect_devices(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        raw_wait = request.query.get("wait_version")
        wait_ver: int | None = None
        if raw_wait is not None and raw_wait.strip() != "":
            try:
                wait_ver = int(raw_wait)
            except ValueError:
                wait_ver = None
        timeout = _safe_int(request.query.get("timeout"), 15, min_val=1, max_val=20)
        ver, devices = await connect_hub.wait_devices(
            int(sess["user_id"]),
            wait_version=wait_ver,
            timeout=float(timeout),
        )
        return json_resp_fn({
            "ok": True,
            "version": ver,
            "server_time": time.time(),
            "devices": devices,
        })

    async def handle_connect_command(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        try:
            body = await request.json()
        except Exception:
            return json_resp_fn({"ok": False, "error": "invalid_json"}, status=400)
        if not isinstance(body, dict):
            return json_resp_fn({"ok": False, "error": "invalid_json"}, status=400)
        target_id = str(body.get("target_device_id") or "").strip()
        action = str(body.get("action") or "").strip()
        if not target_id or not action:
            return json_resp_fn({"ok": False, "error": "target_and_action_required"}, status=400)
        try:
            cmd = connect_hub.send_command(
                int(sess["user_id"]),
                target_device_id=target_id,
                action=action,
                payload=body.get("payload"),
                from_device=str(body.get("from_device") or ""),
            )
        except ValueError as exc:
            return json_resp_fn({"ok": False, "error": str(exc)}, status=400)
        if cmd is None:
            return json_resp_fn({"ok": False, "error": "device_offline"}, status=404)
        return json_resp_fn({
            "ok": True,
            "command_id": cmd["id"],
            "server_time": time.time(),
        })

    def _format_user_display(row: dict[str, Any], fallback_id: int = 0) -> str:
        fn = str(row.get("first_name") or "").strip()
        un = str(row.get("username") or "").strip().lstrip("@")
        if fn and un:
            return f"{fn} (@{un})"
        if fn:
            return fn
        if un:
            return f"@{un}"
        uid_val = int(row.get("telegram_id") or row.get("sender_id") or fallback_id or 0)
        return f"Слушатель #{uid_val}" if uid_val else "Слушатель"

    def _parsed_items_to_rows(parsed: Any) -> list[dict[str, Any]]:
        rows_out: list[dict[str, Any]] = []
        for it in (getattr(parsed, "items", None) or [])[:5000]:
            a, t = _normalize_artist_title(str(getattr(it, "artist", "") or ""), str(getattr(it, "title", "") or ""))
            if not (a or t):
                continue
            rows_out.append(
                {
                    "artist": a,
                    "title": t,
                    "album": str(getattr(it, "album", "") or "")[:160],
                    "duration_s": _safe_int(getattr(it, "duration_s", 0), 0, min_val=0, max_val=86400),
                    "catalog_ref": str(getattr(it, "catalog_ref", "") or "")[:160],
                }
            )
        return rows_out

    async def _build_playlist_summary(user_id: int, pid: int) -> dict[str, Any]:
        pl = await db.get_playlist(pid, user_id=user_id)
        if not pl:
            return {"id": pid, "title": "Плейлист", "source": "custom", "total_count": 0, "has_source_url": False, "share_code": "", "covers": []}
        order_sql = "ORDER BY position DESC, id DESC" if pl.get("source") == "favorites" else "ORDER BY position ASC, id ASC"
        cur = await db.conn.execute(
            f"SELECT artist, title FROM playlist_items WHERE playlist_id = ? {order_sql} LIMIT 6",
            (pid,),
        )
        prev_items = [dict(x) for x in await cur.fetchall()]
        fps = [fingerprint(x["artist"], x["title"]) for x in prev_items]
        cache_map = await _cache_map_by_fps(fps)
        covers = _fill_playlist_covers(prev_items, cache_map)
        return {
            "id": pid,
            "title": str(pl["title"]),
            "source": str(pl.get("source") or "custom"),
            "total_count": int(pl.get("total_count") or 0),
            "has_source_url": bool(str(pl.get("source_url") or "").strip()),
            "share_code": str(pl.get("share_code") or ""),
            "covers": covers,
        }

    async def handle_playlist_import(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)

        url = str(data.get("url") or "").strip()[:500]
        # Security: yandex_token stays strictly in memory for this call and is NEVER logged or persisted.
        yandex_token = str(data.get("yandex_token") or data.get("token") or "").strip()[:512]
        yandex_likes = bool(data.get("yandex_likes"))
        share_code = str(data.get("share_code") or "").strip().upper()[:24]
        custom_title = str(data.get("title") or "").strip()[:120]
        raw_text = str(data.get("text") or "").strip()
        filename = str(data.get("filename") or "").strip()[:180]
        file_b64 = str(data.get("file_base64") or "").strip()

        if share_code or (url and re.fullmatch(r"[A-Za-z0-9]{6,16}", url)):
            code = share_code or url.upper()
            src_pl = await db.get_playlist_by_share_code(code)
            if not src_pl:
                return json_resp_fn({"ok": False, "error": "Плейлист по такому коду не найден"}, status=404)
            new_pid, _, items = await db.clone_playlist(int(src_pl["id"]), user_id)
            _invalidate_user_cache(user_id)
            summary = await _build_playlist_summary(user_id, new_pid)
            return json_resp_fn({"ok": True, "playlist_id": new_pid, "imported_count": len(items), "playlist": summary})

        parsed = None
        try:
            if file_b64:
                if len(file_b64) > 22 * 1024 * 1024:
                    return json_resp_fn({"ok": False, "error": "Файл слишком большой (максимум 16 МБ)"}, status=413)
                try:
                    raw_bytes = base64.b64decode(file_b64, validate=False)
                except Exception:
                    return json_resp_fn({"ok": False, "error": "Некорректные данные файла"}, status=400)
                if len(raw_bytes) > 16 * 1024 * 1024:
                    return json_resp_fn({"ok": False, "error": "Файл слишком большой (максимум 16 МБ)"}, status=413)
                ext = Path(filename or "import.txt").suffix.lower()
                stem = Path(filename or "Импорт").stem.strip()[:120] or "Импорт"
                effective_title = custom_title or stem
                if ext in (".txt", ".csv", ".tsv", ".m3u", ".m3u8", ""):
                    decoded = ""
                    for enc in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
                        try:
                            decoded = raw_bytes.decode(enc)
                            break
                        except Exception:
                            continue
                    if not decoded.strip():
                        return json_resp_fn({"ok": False, "error": "Файл пустой или неизвестная кодировка"}, status=400)
                    parsed = parse_text_playlist(decoded, title=effective_title)
                elif ext in (".xlsx", ".xls", ".ods"):
                    parsed = await asyncio.to_thread(parse_spreadsheet_bytes, raw_bytes, ext.lstrip("."), effective_title)
                else:
                    return json_resp_fn({"ok": False, "error": "Поддерживаются .txt, .csv, .xlsx, .xls, .ods и .m3u"}, status=400)
            elif yandex_likes or url:
                target_url = "yandex:likes" if yandex_likes else url
                parsed = await parse_url(target_url, yandex_token=yandex_token)
            elif raw_text:
                if is_supported_music_url(raw_text) and "\n" not in raw_text.strip():
                    parsed = await parse_url(raw_text.strip(), yandex_token=yandex_token)
                else:
                    parsed = parse_text_playlist(raw_text, title=custom_title or "Импорт из текста")
            else:
                return json_resp_fn({"ok": False, "error": "Укажи ссылку, код, текст или файл"}, status=400)
        except ValueError as exc:
            return json_resp_fn({"ok": False, "error": str(exc)}, status=400)
        except Exception:
            return json_resp_fn({"ok": False, "error": "Не удалось распарсить плейлист"}, status=400)
        finally:
            yandex_token = ""

        rows = _parsed_items_to_rows(parsed)
        if not rows:
            return json_resp_fn({"ok": False, "error": "В источнике не найдено ни одного трека"}, status=400)
        final_title = (custom_title or str(getattr(parsed, "title", "") or "") or "Импорт")[:120]
        src_name = str(getattr(parsed, "source", "custom") or "custom")[:32]
        src_url = str(getattr(parsed, "source_url", "") or "")[:300]
        new_pid = await db.create_playlist(user_id, final_title, src_name, src_url, rows)
        await db.ensure_playlist_share_code(new_pid, user_id)
        _invalidate_user_cache(user_id)
        summary = await _build_playlist_summary(user_id, new_pid)
        return json_resp_fn({"ok": True, "playlist_id": new_pid, "imported_count": len(rows), "playlist": summary})

    async def handle_playlist_sync(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            pid = int(request.match_info["playlist_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid playlist_id"}, status=400)
        pl = await db.get_playlist(pid, user_id=user_id)
        if not pl:
            return json_resp_fn({"ok": False, "error": "not found"}, status=404)
        source_url = str(pl.get("source_url") or "").strip()
        if not source_url or source_url.startswith("share:"):
            return json_resp_fn({"ok": False, "error": "У плейлиста нет внешней ссылки для синхронизации"}, status=400)
        data = await read_json_fn(request)
        yandex_token = str(data.get("yandex_token") or data.get("token") or "").strip()[:512]
        try:
            parsed = await parse_url(source_url, yandex_token=yandex_token)
        except ValueError as exc:
            return json_resp_fn({"ok": False, "error": str(exc)}, status=400)
        except Exception:
            return json_resp_fn({"ok": False, "error": "Не удалось обновить плейлист по ссылке"}, status=400)
        finally:
            yandex_token = ""
        rows = _parsed_items_to_rows(parsed)
        if not rows:
            return json_resp_fn({"ok": False, "error": "Источник вернул пустой список"}, status=400)
        brand_new, moved, removed = await db.sync_playlist_items(pid, rows)
        _invalidate_user_cache(user_id, pid)
        summary = await _build_playlist_summary(user_id, pid)
        return json_resp_fn(
            {
                "ok": True,
                "playlist_id": pid,
                "added": len(brand_new),
                "moved": len(moved),
                "removed": int(removed),
                "total_count": int(summary.get("total_count") or len(rows)),
                "playlist": summary,
            }
        )

    async def handle_playlist_clone_code(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        code = str(data.get("code") or "").strip().upper()[:24]
        if not code:
            return json_resp_fn({"ok": False, "error": "Укажи код плейлиста"}, status=400)
        src = await db.get_playlist_by_share_code(code)
        if not src:
            return json_resp_fn({"ok": False, "error": "Плейлист по этому коду не найден"}, status=404)
        new_pid, _, items = await db.clone_playlist(int(src["id"]), user_id)
        _invalidate_user_cache(user_id)
        summary = await _build_playlist_summary(user_id, new_pid)
        return json_resp_fn({"ok": True, "playlist_id": new_pid, "imported_count": len(items), "playlist": summary})

    async def handle_playlist_share_code(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            pid = int(request.match_info["playlist_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid playlist_id"}, status=400)
        code = await db.ensure_playlist_share_code(pid, user_id)
        if not code:
            return json_resp_fn({"ok": False, "error": "not found"}, status=404)
        _invalidate_user_cache(user_id, pid)
        return json_resp_fn({"ok": True, "playlist_id": pid, "share_code": code})

    async def handle_users_list(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        rows = await db.list_shareable_users(user_id, limit=50)
        users_out = [
            {
                "user_id": int(r["telegram_id"]),
                "username": str(r.get("username") or ""),
                "first_name": str(r.get("first_name") or ""),
                "display_name": _format_user_display(r),
            }
            for r in rows
        ]
        return json_resp_fn({"ok": True, "users": users_out})

    async def handle_share_track(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        recipient_id = _safe_int(data.get("recipient_id"), 0, min_val=0, max_val=10**12)
        if recipient_id <= 0 or recipient_id == user_id:
            return json_resp_fn({"ok": False, "error": "Выбери другого получателя"}, status=400)
        rec_user = await db.get_user(recipient_id)
        if not rec_user or rec_user.get("is_banned"):
            return json_resp_fn({"ok": False, "error": "Получатель недоступен"}, status=404)
        artist, title = _normalize_artist_title(str(data.get("artist") or ""), str(data.get("title") or ""))
        if not (artist or title):
            return json_resp_fn({"ok": False, "error": "Не указан трек"}, status=400)
        note = str(data.get("note") or "").strip()[:200]
        cov_u = str(data.get("cover_url") or "").strip()
        if cov_u and not _is_allowed_cover_url(cov_u):
            cov_u = ""
        payload = {
            "artist": artist,
            "title": title,
            "album": str(data.get("album") or "")[:160],
            "duration_s": _safe_int(data.get("duration_s"), 0, min_val=0, max_val=86400),
            "catalog_ref": str(data.get("catalog_ref") or "")[:160],
            "cover_url": cov_u,
        }
        sid = await db.create_shared_item(
            sender_id=user_id,
            recipient_id=recipient_id,
            kind="track",
            title=title or "Трек",
            subtitle=artist or "Неизвестный артист",
            payload=payload,
            note=note,
        )
        _invalidate_user_cache(recipient_id)
        return json_resp_fn({"ok": True, "shared_id": sid})

    async def handle_share_playlist(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        recipient_id = _safe_int(data.get("recipient_id"), 0, min_val=0, max_val=10**12)
        pid = _safe_int(data.get("playlist_id"), 0, min_val=0, max_val=10**12)
        if recipient_id <= 0 or recipient_id == user_id or pid <= 0:
            return json_resp_fn({"ok": False, "error": "Укажи получателя и плейлист"}, status=400)
        rec_user = await db.get_user(recipient_id)
        if not rec_user or rec_user.get("is_banned"):
            return json_resp_fn({"ok": False, "error": "Получатель недоступен"}, status=404)
        pl = await db.get_playlist(pid, user_id=user_id)
        if not pl:
            return json_resp_fn({"ok": False, "error": "Плейлист не найден"}, status=404)
        code = await db.ensure_playlist_share_code(pid, user_id)
        all_items = await db.get_all_playlist_items(pid)
        snapshot = [
            {
                "artist": str(it.get("artist") or ""),
                "title": str(it.get("title") or ""),
                "album": str(it.get("album") or "")[:160],
                "duration_s": int(it.get("duration_s") or 0),
                "catalog_ref": str(it.get("catalog_ref") or "")[:160],
            }
            for it in all_items[:120]
        ]
        summary = await _build_playlist_summary(user_id, pid)
        note = str(data.get("note") or "").strip()[:200]
        payload = {
            "playlist_id": pid,
            "share_code": code or "",
            "title": str(pl["title"]),
            "source": str(pl.get("source") or "custom"),
            "total_count": int(pl.get("total_count") or len(all_items)),
            "covers": list(summary.get("covers") or []),
            "tracks": snapshot,
        }
        sid = await db.create_shared_item(
            sender_id=user_id,
            recipient_id=recipient_id,
            kind="playlist",
            title=str(pl["title"]),
            subtitle=f"{int(pl.get('total_count') or len(all_items))} треков",
            payload=payload,
            note=note,
        )
        _invalidate_user_cache(recipient_id)
        return json_resp_fn({"ok": True, "shared_id": sid, "share_code": code or ""})

    async def handle_inbox_list(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        raw_rows = await db.list_shared_inbox(user_id, limit=50)
        all_fps: list[str] = []
        parsed_rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for r in raw_rows:
            try:
                p = json.loads(str(r.get("payload_json") or "{}"))
            except Exception:
                p = {}
            if not isinstance(p, dict):
                p = {}
            if r.get("kind") == "track" and (p.get("artist") or p.get("title")):
                all_fps.append(fingerprint(str(p.get("artist") or ""), str(p.get("title") or "")))
            parsed_rows.append((r, p))

        cache_map, liked_fps = await asyncio.gather(_cache_map_by_fps(all_fps), _liked_fp_set(user_id))
        items_out: list[dict[str, Any]] = []
        unseen = 0
        for r, p in parsed_rows:
            if not int(r.get("seen") or 0):
                unseen += 1
            kind = str(r.get("kind") or "track")
            sender_name = _format_user_display(
                {"first_name": r.get("sender_first_name"), "username": r.get("sender_username"), "sender_id": r.get("sender_id")}
            )
            track_obj = None
            playlist_obj = None
            if kind == "track":
                fp = fingerprint(str(p.get("artist") or ""), str(p.get("title") or ""))
                cached_row = cache_map.get(fp)
                if cached_row is None and p.get("cover_url"):
                    cached_row = {"cover_url": str(p.get("cover_url") or "")}
                track_obj = _serialize_track(
                    artist=str(p.get("artist") or ""),
                    title=str(p.get("title") or ""),
                    album=str(p.get("album") or ""),
                    duration_s=int(p.get("duration_s") or 0),
                    catalog_ref=str(p.get("catalog_ref") or ""),
                    cached=cached_row,
                    liked_fps=liked_fps,
                    fp_override=fp,
                )
            elif kind == "playlist":
                playlist_obj = {
                    "id": _safe_int(p.get("playlist_id"), 0, min_val=0, max_val=10**12),
                    "title": str(p.get("title") or r.get("title") or "Плейлист"),
                    "source": str(p.get("source") or "shared"),
                    "total_count": _safe_int(p.get("total_count"), 0, min_val=0, max_val=10**6),
                    "has_source_url": False,
                    "share_code": str(p.get("share_code") or ""),
                    "covers": list(p.get("covers") or [])[:4],
                }
            items_out.append(
                {
                    "id": int(r["id"]),
                    "kind": kind,
                    "sender_id": int(r["sender_id"]),
                    "sender_name": sender_name,
                    "title": str(r.get("title") or ""),
                    "subtitle": str(r.get("subtitle") or ""),
                    "note": str(r.get("note") or ""),
                    "seen": bool(r.get("seen")),
                    "created_at": int(r.get("created_at") or 0),
                    "track": track_obj,
                    "playlist": playlist_obj,
                }
            )
        return json_resp_fn({"ok": True, "items": items_out, "unseen_count": unseen})

    async def handle_inbox_seen(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        data = await read_json_fn(request)
        iid = _safe_int(data.get("item_id"), 0, min_val=0, max_val=10**12)
        await db.mark_shared_seen(user_id, item_id=(iid if iid > 0 else None))
        _invalidate_user_cache(user_id)
        return json_resp_fn({"ok": True, "inbox_unseen": await db.count_unseen_shared(user_id)})

    async def handle_inbox_accept(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            item_id = int(request.match_info["item_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid item_id"}, status=400)
        row = await db.get_shared_item(item_id, user_id)
        if not row:
            return json_resp_fn({"ok": False, "error": "not found"}, status=404)
        try:
            p = json.loads(str(row.get("payload_json") or "{}"))
        except Exception:
            p = {}
        kind = str(row.get("kind") or "track")
        new_pid = 0
        if kind == "track":
            a, t = _normalize_artist_title(str(p.get("artist") or ""), str(p.get("title") or ""))
            if not (a or t):
                return json_resp_fn({"ok": False, "error": "invalid track"}, status=400)
            await db.add_tracks_to_favorites_batch(
                user_id,
                [
                    {
                        "artist": a,
                        "title": t,
                        "album": str(p.get("album") or "")[:160],
                        "duration_s": _safe_int(p.get("duration_s"), 0, min_val=0, max_val=86400),
                        "catalog_ref": str(p.get("catalog_ref") or "")[:160],
                    }
                ],
            )
        elif kind == "playlist":
            code = str(p.get("share_code") or "").strip().upper()
            src_pl = await db.get_playlist_by_share_code(code) if code else None
            if src_pl:
                new_pid, _, _ = await db.clone_playlist(int(src_pl["id"]), user_id)
            else:
                snap = [
                    {
                        "artist": str(it.get("artist") or ""),
                        "title": str(it.get("title") or ""),
                        "album": str(it.get("album") or "")[:160],
                        "duration_s": _safe_int(it.get("duration_s"), 0, min_val=0, max_val=86400),
                        "catalog_ref": str(it.get("catalog_ref") or "")[:160],
                    }
                    for it in (p.get("tracks") or [])
                    if isinstance(it, dict) and (it.get("artist") or it.get("title"))
                ]
                if not snap:
                    return json_resp_fn({"ok": False, "error": "Плейлист пуст или был удалён"}, status=400)
                new_pid = await db.create_playlist(
                    user_id,
                    str(p.get("title") or row.get("title") or "Общий плейлист")[:120],
                    "shared",
                    f"share:{code}" if code else "",
                    snap,
                )
        await db.mark_shared_seen(user_id, item_id=item_id)
        _invalidate_user_cache(user_id)
        return json_resp_fn({"ok": True, "kind": kind, "playlist_id": new_pid})

    async def handle_inbox_delete(request: web.Request) -> web.Response:
        sess, err = await _require_session(request)
        if err:
            return err
        assert sess is not None
        user_id = int(sess["user_id"])
        try:
            item_id = int(request.match_info["item_id"])
        except (KeyError, ValueError):
            return json_resp_fn({"ok": False, "error": "invalid item_id"}, status=400)
        deleted = await db.delete_shared_item(item_id, user_id)
        _invalidate_user_cache(user_id)
        return json_resp_fn({"ok": True, "deleted": deleted})

    app.router.add_get("/api/app/cover", handle_cover)
    app.router.add_post("/api/app/playlists/import", handle_playlist_import)
    app.router.add_post("/api/app/playlists/clone_code", handle_playlist_clone_code)
    app.router.add_post("/api/app/playlists/{playlist_id}/sync", handle_playlist_sync)
    app.router.add_post("/api/app/playlists/{playlist_id}/share_code", handle_playlist_share_code)
    app.router.add_get("/api/app/users", handle_users_list)
    app.router.add_post("/api/app/share/track", handle_share_track)
    app.router.add_post("/api/app/share/playlist", handle_share_playlist)
    app.router.add_get("/api/app/inbox", handle_inbox_list)
    app.router.add_post("/api/app/inbox/seen", handle_inbox_seen)
    app.router.add_post("/api/app/inbox/{item_id}/accept", handle_inbox_accept)
    app.router.add_post("/api/app/inbox/{item_id}/delete", handle_inbox_delete)
    app.router.add_post("/api/app/connect/register", handle_connect_register)
    app.router.add_post("/api/app/connect/unregister", handle_connect_unregister)
    app.router.add_get("/api/app/connect/poll", handle_connect_poll)
    app.router.add_get("/api/app/connect/devices", handle_connect_devices)
    app.router.add_post("/api/app/connect/command", handle_connect_command)
    return _invalidate_user_cache
