"""Parsers for Yandex Music, VK Music, Spotify, YouTube, SoundCloud links, and .txt/.csv playlists."""

from __future__ import annotations

import asyncio
import csv
import html as hlib
import io
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import yt_dlp

from bot.config import get_settings
from bot.net import http_hub, request_with_retry

log = logging.getLogger(__name__)

_YANDEX_HOST_RE = re.compile(r"^(?:www\.|m\.)?music\.yandex\.[a-z]{2,3}$", re.I)
_VK_HOSTS = {"vk.com", "www.vk.com", "m.vk.com", "vk.ru", "www.vk.ru", "m.vk.ru", "vk.cc", "music.vk.com"}
_VK_PL_PATH_RE = re.compile(r"^/music/(?:playlist|album)/(-?\d+)_(\d+)(?:_([a-zA-Z0-9]+))?", re.I)
_VK_Z_PL_RE = re.compile(r"audio_playlist(-?\d+)_(\d+)(?:[/|_]([a-zA-Z0-9]+))?", re.I)
_VK_AUDIOS_RE = re.compile(r"^/audios(-?\d+)$", re.I)
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_YM_PL_UUID_RE = re.compile(rf"^(?:[a-z]{{2}}\.)?{_UUID}$", re.I)
_SPOTIFY_PATH_RE = re.compile(r"^/(?:intl-[a-z-]+/)?(?:embed/)?(playlist|album|track)/([A-Za-z0-9]{10,})", re.I)
_NEXT_DATA_RE = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
_SC_HOSTS = {"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com", "on.soundcloud.com", "soundcloud.app.goo.gl"}
_SC_SHORT_HOSTS = {"on.soundcloud.com", "soundcloud.app.goo.gl"}
_SC_SCRIPT_RE = re.compile(r'https://a-v2\.sndcdn\.com/assets/[^"\'>\s]+\.js')
_SC_CID_RE = re.compile(r'client_id\s*:\s*["\']([A-Za-z0-9]{20,64})["\']')
_SC_EDITION_RE = re.compile(
    r"\s*[\(\[]\s*(?:prod\.?(?:\s+by)?\s+[^)\]]+|official\s+(?:audio|video)|lyric\s+video|free\s+(?:download|dl))\s*[\)\]]",
    re.I,
)
_SC_DESKTOP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*",
    "Accept-Language": "en-US,en;q=0.9",
}
_SC_CID_TTL = 3600.0
_sc_client_id: str = ""
_sc_client_id_ts: float = 0.0
_sc_cid_lock = asyncio.Lock()
_URL_RE = re.compile(r"https?://\S+", re.I)

_LINE_PREFIX_RE = re.compile(r"^\s*(?:\d{1,4}\s*[.)]\s*|[-•*]\s+)")
_DASH_SPLIT_RE = re.compile(r"^(?P<artist>.+?)\s+[-–—]\s+(?P<title>.+)$")
_YT_TOPIC_RE = re.compile(r"\s*-\s*(?:Topic|Тема)\s*$", re.I)


@dataclass
class ParsedTrack:
    artist: str
    title: str
    album: str = ""
    duration_s: int = 0
    catalog_ref: str = ""


@dataclass
class ParsedPlaylist:
    title: str
    source: str  # yandex | spotify | youtube | soundcloud | vk | txt
    source_url: str
    items: list[ParsedTrack]


def extract_first_url(text: str) -> str | None:
    m = _URL_RE.search(text or "")
    return m.group(0).rstrip(".,;:!?)»\"'") if m else None


def is_supported_music_url(text: str) -> bool:
    url = extract_first_url(text)
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return bool(
        _YANDEX_HOST_RE.match(host)
        or host in _VK_HOSTS
        or host in {"open.spotify.com", "play.spotify.com", "spotify.link", "spotify.app.link"}
        or host in _YT_HOSTS
        or host in _SC_HOSTS
        or (host == "docs.google.com" and "/spreadsheets/" in (urlparse(url).path or "").lower())
    )


# --- Yandex Music (no token required for public playlists, albums, tracks) ---


def _ym_track_to_parsed(track: Any, album_fallback: str = "") -> ParsedTrack | None:
    if track is None or not getattr(track, "title", None):
        return None
    ttype = getattr(track, "type", None)
    if ttype and ttype not in ("music", "asmr"):
        return None
    title = str(track.title).strip()
    ver = (getattr(track, "version", None) or "").strip()
    if ver and ver.lower() not in title.lower():
        title = f"{title} ({ver})"
    artists = [str(a.name).strip() for a in (getattr(track, "artists", None) or []) if getattr(a, "name", None)]
    artist = ", ".join(artists)
    if not artist:
        return None
    albums = getattr(track, "albums", None) or []
    album = album_fallback or (str(albums[0].title).strip() if albums and getattr(albums[0], "title", None) else "")
    dur_ms = getattr(track, "duration_ms", None) or 0
    tid = getattr(track, "id", None)
    return ParsedTrack(
        artist=artist,
        title=title,
        album=album,
        duration_s=round(dur_ms / 1000) if dur_ms else 0,
        catalog_ref=f"ym:{tid}" if tid else "",
    )


def _parse_yandex_sync(url: str, token: str = "") -> ParsedPlaylist:
    from yandex_music import Client

    tok = (token or "").strip()
    client = Client(tok).init() if tok else Client()

    if (url or "").strip().lower() in ("yandex:likes", "ym:likes", "likes"):
        if not tok:
            raise ValueError("Для загрузки «Мне нравится» из Яндекса нужен OAuth-токен Яндекс Музыки")
        liked = client.users_likes_tracks()
        raw_tracks = getattr(liked, "tracks", None) or (liked if isinstance(liked, list) else [])
        tids: list[str] = []
        for short in raw_tracks:
            tid = getattr(short, "id", None) or getattr(short, "track_id", None)
            aid = getattr(short, "album_id", None)
            if tid:
                tids.append(f"{tid}:{aid}" if aid else str(tid))
        items = _fetch_ym_ids(client, tids)
        if not items:
            raise ValueError("В разделе «Мне нравится» Яндекс Музыки не найдено треков")
        return ParsedPlaylist(title="Мне нравится (Яндекс)", source="yandex", source_url="yandex:likes", items=items)

    p = urlparse(url)
    parts = [x for x in p.path.split("/") if x]

    # 1. Old playlist: /users/<owner>/playlists/<kind>
    if len(parts) >= 4 and parts[0] == "users" and parts[2] == "playlists" and parts[3].isdigit():
        owner, kind = parts[1], int(parts[3])
        pl = client.users_playlists(kind, owner)
        if pl is None:
            raise ValueError("Плейлист Яндекс Музыки не найден или закрыт (для закрытого нужен OAuth-токен)")
        raw_tracks = pl.fetch_tracks() if hasattr(pl, "fetch_tracks") else (pl.tracks or [])
        items = _hydrate_ym_tracks(client, raw_tracks)
        return ParsedPlaylist(title=pl.title or "Яндекс Музыка", source="yandex", source_url=url, items=items)

    # 2. New playlist: /playlists/<uuid|lk.uuid|ar.uuid>
    if len(parts) >= 2 and parts[0] == "playlists" and _YM_PL_UUID_RE.match(parts[1]):
        pl_uuid = parts[1]
        pl = client.playlist(pl_uuid) if hasattr(client, "playlist") else None
        if pl is None:
            # Direct public endpoint fallback for UUID playlists
            data = client._request.get(f"{client.base_url}/playlist/{pl_uuid}")  # noqa: SLF001
            title = (data or {}).get("title") or "Яндекс Музыка"
            raw_list = (data or {}).get("tracks") or []
            tids = []
            for row in raw_list:
                tid = row.get("id") or (row.get("track") or {}).get("id")
                aid = row.get("albumId") or ((row.get("track") or {}).get("albums") or [{}])[0].get("id")
                if tid:
                    tids.append(f"{tid}:{aid}" if aid else str(tid))
            items = _fetch_ym_ids(client, tids)
            return ParsedPlaylist(title=title, source="yandex", source_url=url, items=items)
        raw_tracks = pl.fetch_tracks() if hasattr(pl, "fetch_tracks") else (pl.tracks or [])
        items = _hydrate_ym_tracks(client, raw_tracks)
        return ParsedPlaylist(title=pl.title or "Яндекс Музыка", source="yandex", source_url=url, items=items)

    # 3. Single track: /album/<aid>/track/<tid> or /track/<tid>
    if len(parts) >= 4 and parts[0] == "album" and parts[2] == "track" and parts[3].isdigit():
        items = _fetch_ym_ids(client, [f"{parts[3]}:{parts[1]}"])
        name = f"{items[0].artist} — {items[0].title}" if items else "Трек Яндекс Музыки"
        return ParsedPlaylist(title=name, source="yandex", source_url=url, items=items)
    if len(parts) >= 2 and parts[0] == "track" and parts[1].isdigit():
        items = _fetch_ym_ids(client, [parts[1]])
        name = f"{items[0].artist} — {items[0].title}" if items else "Трек Яндекс Музыки"
        return ParsedPlaylist(title=name, source="yandex", source_url=url, items=items)

    # 4. Album: /album/<aid>
    if len(parts) >= 2 and parts[0] == "album" and parts[1].isdigit():
        alb = client.albums_with_tracks(int(parts[1]))
        if alb is None:
            raise ValueError("Альбом Яндекс Музыки не найден")
        alb_title = alb.title or "Альбом Яндекс Музыки"
        items = []
        for vol in alb.volumes or []:
            for tr in vol:
                pt = _ym_track_to_parsed(tr, album_fallback=alb_title)
                if pt:
                    items.append(pt)
        return ParsedPlaylist(title=alb_title, source="yandex", source_url=url, items=items)

    raise ValueError("Неподдерживаемая ссылка Яндекс Музыки (нужен плейлист, альбом или трек)")


def _fetch_ym_ids(client: Any, tids: list[str]) -> list[ParsedTrack]:
    items: list[ParsedTrack] = []
    for i in range(0, len(tids), 150):
        chunk = tids[i : i + 150]
        for tr in client.tracks(chunk) or []:
            pt = _ym_track_to_parsed(tr)
            if pt:
                items.append(pt)
    return items


def _hydrate_ym_tracks(client: Any, raw_tracks: list[Any]) -> list[ParsedTrack]:
    items: list[ParsedTrack] = []
    missing_ids: list[str] = []
    for short in raw_tracks:
        tr = getattr(short, "track", None) or short
        pt = _ym_track_to_parsed(tr)
        if pt:
            items.append(pt)
        else:
            tid = getattr(short, "id", None) or getattr(short, "track_id", None)
            aid = getattr(short, "album_id", None)
            if tid:
                missing_ids.append(f"{tid}:{aid}" if aid else str(tid))
    if missing_ids:
        items.extend(_fetch_ym_ids(client, missing_ids))
    return items


# --- Spotify public embed parser ---


async def _parse_spotify(url: str) -> ParsedPlaylist:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if host in {"spotify.link", "spotify.app.link"}:
        r = await request_with_retry(http_hub.proxied, "GET", url, retries=1)
        url = str(r.url)
        p = urlparse(url)
    m = _SPOTIFY_PATH_RE.match(p.path)
    if not m:
        raise ValueError("Неподдерживаемая ссылка Spotify")
    kind, sid = m.group(1).lower(), m.group(2)
    embed_url = f"https://open.spotify.com/embed/{kind}/{sid}"
    r = await request_with_retry(http_hub.proxied, "GET", embed_url, retries=2)
    if r.status_code != 200:
        raise ValueError(f"Spotify вернул HTTP {r.status_code}")
    nm = _NEXT_DATA_RE.search(r.text)
    if not nm:
        raise ValueError("Не удалось разобрать страницу Spotify")
    data = json.loads(nm.group(1))
    entity = (((data.get("props") or {}).get("pageProps") or {}).get("state") or {}).get("data", {}).get("entity") or {}
    pl_title = (entity.get("name") or entity.get("title") or "Spotify").strip()
    items: list[ParsedTrack] = []

    if kind == "track":
        artists = ", ".join(a.get("name", "") for a in (entity.get("artists") or []) if a.get("name"))
        if artists and pl_title:
            items.append(
                ParsedTrack(
                    artist=artists,
                    title=pl_title,
                    duration_s=round((entity.get("duration") or 0) / 1000),
                )
            )
    else:
        for row in entity.get("trackList") or []:
            t = (row.get("title") or "").strip()
            a = (row.get("subtitle") or "").strip().replace("\xa0", " ")
            if a and t:
                items.append(
                    ParsedTrack(
                        artist=a,
                        title=t,
                        duration_s=round((row.get("duration") or 0) / 1000),
                    )
                )
    return ParsedPlaylist(title=pl_title, source="spotify", source_url=url, items=items)


# --- YouTube / YouTube Music flat playlist parser ---


def _parse_youtube_sync(url: str) -> ParsedPlaylist:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "proxy": get_settings().proxy_url or None,
        "playlistend": 250,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise ValueError("Не удалось прочитать ссылку YouTube")
    entries = info.get("entries") or [info]
    pl_title = (info.get("title") or "YouTube").strip()
    items: list[ParsedTrack] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        raw_title = (e.get("title") or "").strip()
        if not raw_title or raw_title in ("[Deleted video]", "[Private video]"):
            continue
        artist = (e.get("artist") or e.get("creator") or "").strip()
        track = (e.get("track") or "").strip()
        if artist and track:
            a, t = artist, track
        elif m := _DASH_SPLIT_RE.match(raw_title):
            a, t = m.group("artist").strip(), m.group("title").strip()
        else:
            uploader = _YT_TOPIC_RE.sub("", (e.get("uploader") or e.get("channel") or "").strip())
            a, t = uploader or "Unknown", raw_title
        items.append(ParsedTrack(artist=a, title=t, duration_s=int(e.get("duration") or 0)))
    return ParsedPlaylist(title=pl_title, source="youtube", source_url=url, items=items)


# --- VK Music public playlists, albums & open user audios (no auth required) ---


def _extract_vk_target(url: str) -> tuple[str, str, str, str]:
    """Return (kind: 'playlist'|'audios', owner_id, playlist_id, access_hash)."""
    p = urlparse(url)
    qs = parse_qs(p.query)
    # 1. /music/playlist/<owner>_<id>[_<hash>] or /music/album/<owner>_<id>[_<hash>]
    if m := _VK_PL_PATH_RE.match(p.path):
        ah = m.group(3) or (qs.get("access_hash") or [""])[0]
        return "playlist", m.group(1), m.group(2), ah
    # 2. ?z=audio_playlist<owner>_<id>[/<hash>] or ?act=audio_playlist<owner>_<id>
    for raw_val in (qs.get("z") or []) + (qs.get("act") or []) + [p.path, p.fragment]:
        val = unquote(raw_val or "")
        if m := _VK_Z_PL_RE.search(val):
            ah = m.group(3) or (qs.get("access_hash") or [""])[0]
            return "playlist", m.group(1), m.group(2), ah
    # 3. /audios<owner_id> (open profile/community audio list)
    if m := _VK_AUDIOS_RE.match(p.path):
        return "audios", m.group(1), "-1", ""
    raise ValueError("Неподдерживаемая ссылка VK Музыки (пришли ссылку на публичный плейлист, альбом или открытые аудио)")


async def _parse_vk(url: str) -> ParsedPlaylist:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if host == "vk.cc":
        r_redir = await request_with_retry(http_hub.direct, "GET", url, retries=1)
        url = str(r_redir.url)

    kind, owner_id, pl_id, access_hash = _extract_vk_target(url)
    headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://vk.com",
        "Referer": url,
    }
    items: list[ParsedTrack] = []
    pl_title = "VK Музыка"
    offset = 0

    for _page in range(5):
        data: dict[str, str] = {
            "al": "1",
            "act": "load_section",
            "type": "playlist",
            "owner_id": owner_id,
            "playlist_id": pl_id,
            "is_loading_all": "1",
            "offset": str(offset),
        }
        if access_hash:
            data["access_hash"] = access_hash
        r = await request_with_retry(
            http_hub.direct,
            "POST",
            "https://vk.com/al_audio.php?act=load_section",
            headers=headers,
            data=data,
            retries=2,
            timeout=15.0,
        )
        if r.status_code != 200:
            raise ValueError(f"VK вернул HTTP {r.status_code}")
        try:
            # VK al_audio.php responds in windows-1251; r.text decodes charset properly
            payload = json.loads(r.text).get("payload") or []
        except Exception as e:
            raise ValueError(f"Не удалось прочитать ответ VK: {e}") from e

        body = payload[1][0] if len(payload) > 1 and isinstance(payload[1], list) and payload[1] else None
        if not isinstance(body, dict):
            if items:
                break
            raise ValueError("Плейлист VK закрыт настройками приватности или не найден")

        if body.get("title"):
            pl_title = hlib.unescape(str(body["title"])).strip() or pl_title

        rows = body.get("list") or []
        if not rows:
            break
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            aid = str(row[0] or "")
            oid = str(row[1] or "")
            title = hlib.unescape(str(row[3] or "")).strip()
            artist = hlib.unescape(str(row[4] or "")).strip()
            dur_s = int(row[5] or 0) if str(row[5] or "").isdigit() else 0
            sub = hlib.unescape(str(row[16] or "")).strip() if len(row) > 16 and row[16] else ""
            if sub and sub.lower() not in title.lower():
                title = f"{title} ({sub})"
            if artist and title:
                items.append(
                    ParsedTrack(
                        artist=artist,
                        title=title,
                        album=pl_title if "/album/" in url else "",
                        duration_s=dur_s,
                        catalog_ref=f"vk:{oid}_{aid}" if aid and oid else "",
                    )
                )

        if not body.get("hasMore") or len(items) >= 2000:
            break
        nxt = body.get("nextOffset")
        if not nxt or int(nxt) <= offset:
            break
        offset = int(nxt)

    return ParsedPlaylist(title=pl_title, source="vk", source_url=url, items=items)


async def _get_sc_client_id(*, force_refresh: bool = False) -> str:
    """Extract and cache a desktop SoundCloud API v2 client_id."""
    global _sc_client_id, _sc_client_id_ts
    now = time.monotonic()
    if not force_refresh and _sc_client_id and (now - _sc_client_id_ts < _SC_CID_TTL):
        return _sc_client_id

    async with _sc_cid_lock:
        now = time.monotonic()
        if not force_refresh and _sc_client_id and (now - _sc_client_id_ts < _SC_CID_TTL):
            return _sc_client_id

        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            "https://soundcloud.com/",
            retries=2,
            timeout=15.0,
            headers=_SC_DESKTOP_HEADERS,
        )
        r.raise_for_status()
        scripts = list(dict.fromkeys(_SC_SCRIPT_RE.findall(r.text)))
        for script_url in reversed(scripts):
            try:
                sr = await http_hub.proxied.get(script_url, headers=_SC_DESKTOP_HEADERS, timeout=12.0)
                if sr.status_code != 200:
                    continue
                m = _SC_CID_RE.search(sr.text)
                if m:
                    _sc_client_id = m.group(1)
                    _sc_client_id_ts = time.monotonic()
                    return _sc_client_id
            except Exception:
                continue

    raise ValueError("Не удалось получить client_id SoundCloud — попробуй позже")


async def _sc_api_get(endpoint: str, params: dict[str, Any] | None = None) -> Any:
    """Call SoundCloud API v2 with automatic 401 client_id refresh."""
    url = endpoint if endpoint.startswith("http") else f"https://api-v2.soundcloud.com{endpoint}"
    base_params = dict(params or {})

    for attempt in range(2):
        cid = await _get_sc_client_id(force_refresh=(attempt > 0))
        req_params = {**base_params, "client_id": cid}
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            url,
            retries=2,
            timeout=15.0,
            headers=_SC_DESKTOP_HEADERS,
            params=req_params,
        )
        if r.status_code in (401, 403) and attempt == 0:
            log.info("SoundCloud client_id rejected (%s), refreshing", r.status_code)
            continue
        if r.status_code == 404:
            raise ValueError("Плейлист или трек SoundCloud не найден (возможно, он приватный или удалён)")
        r.raise_for_status()
        return r.json()

    raise ValueError("Ошибка авторизации SoundCloud API")


def _sc_track_to_parsed(t: dict[str, Any]) -> ParsedTrack | None:
    """Convert SoundCloud API v2 track JSON into ParsedTrack (Go+ uses full_duration without sc: ref)."""
    raw_title = (t.get("title") or "").strip()
    if not raw_title:
        return None

    pub_meta = t.get("publisher_metadata") or {}
    pub_artist = (pub_meta.get("artist") or "").strip()
    user_name = ((t.get("user") or {}).get("username") or "").strip()

    artist = pub_artist
    title = raw_title
    m = _DASH_SPLIT_RE.match(raw_title)
    if m:
        split_artist = m.group("artist").strip()
        split_title = m.group("title").strip()
        if not pub_artist or pub_artist.casefold() in split_artist.casefold():
            artist = split_artist
            title = split_title

    title = _SC_EDITION_RE.sub("", title).strip() or raw_title
    if not artist:
        artist = user_name or "Unknown Artist"

    dur_ms = t.get("full_duration") or t.get("duration") or 0
    duration_s = max(0, int(dur_ms) // 1000)
    album = (pub_meta.get("album_title") or "").strip()

    policy = str(t.get("policy") or "").upper()
    monetization = str(t.get("monetization_model") or "").upper()
    is_go_plus = (
        policy == "SNIPPET"
        or monetization == "SUB_HIGH_TIER"
        or bool(t.get("full_duration") and t.get("duration") and int(t["full_duration"]) > int(t["duration"]) + 5000)
    )
    permalink_url = (t.get("permalink_url") or "").strip()
    can_direct_sc = not is_go_plus and policy != "BLOCK" and bool(permalink_url)
    catalog_ref = f"sc:{permalink_url}" if can_direct_sc else ""

    return ParsedTrack(
        artist=artist,
        title=title,
        album=album,
        duration_s=duration_s,
        catalog_ref=catalog_ref,
    )


async def _sc_hydrate_tracks(track_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Hydrate stub track IDs via /tracks?ids=... in chunks of 50."""
    hydrated: dict[int, dict[str, Any]] = {}
    for idx in range(0, len(track_ids), 50):
        chunk = track_ids[idx : idx + 50]
        if not chunk:
            continue
        data = await _sc_api_get("/tracks", {"ids": ",".join(str(tid) for tid in chunk)})
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    hydrated[int(item["id"])] = item
    return hydrated


async def _sc_paginate_collection(endpoint: str, limit_items: int = 400) -> list[dict[str, Any]]:
    """Fetch paginated SoundCloud API v2 collection entries."""
    out: list[dict[str, Any]] = []
    next_url: str | None = endpoint
    params: dict[str, Any] | None = {"limit": 100, "linked_partitioning": 1}

    while next_url and len(out) < limit_items:
        data = await _sc_api_get(next_url, params)
        params = None  # next_href already carries query parameters
        if not isinstance(data, dict):
            break
        batch = data.get("collection") or []
        if not batch:
            break
        out.extend(batch)
        next_url = data.get("next_href")

    return out[:limit_items]


async def _parse_soundcloud(url: str) -> ParsedPlaylist:
    parsed_u = urlparse(url)
    host = (parsed_u.hostname or "").lower()
    canonical = url
    if host in _SC_SHORT_HOSTS:
        r = await http_hub.proxied.get(url, headers=_SC_DESKTOP_HEADERS, follow_redirects=True, timeout=15.0)
        canonical = str(r.url)
        parsed_u = urlparse(canonical)
        host = (parsed_u.hostname or "").lower()

    if host not in _SC_HOSTS or host in _SC_SHORT_HOSTS:
        raise ValueError("Не удалось раскрыть короткую ссылку SoundCloud")

    # Normalize mobile domain and drop tracking query params while preserving secret /s-TOKEN path
    clean_url = parsed_u._replace(scheme="https", netloc="soundcloud.com", query="", fragment="").geturl()
    parts = [p for p in parsed_u.path.split("/") if p]

    if len(parts) == 2 and parts[1].lower() in {"tracks", "popular-tracks", "likes", "reposts"}:
        user_slug, section = parts[0], parts[1].lower()
        user_obj = await _sc_api_get("/resolve", {"url": f"https://soundcloud.com/{user_slug}"})
        if not isinstance(user_obj, dict) or not user_obj.get("id"):
            raise ValueError("Пользователь SoundCloud не найден")
        uid = int(user_obj["id"])
        uname = (user_obj.get("username") or user_slug).strip()
        endpoint_map = {
            "tracks": (f"/users/{uid}/tracks", f"{uname} — Треки"),
            "popular-tracks": (f"/users/{uid}/toptracks", f"{uname} — Популярное"),
            "likes": (f"/users/{uid}/track_likes", f"{uname} — Лайки"),
            "reposts": (f"/stream/users/{uid}/reposts", f"{uname} — Репосты"),
        }
        ep, pl_title = endpoint_map[section]
        raw_col = await _sc_paginate_collection(ep)
        raw_tracks = [
            entry.get("track") if isinstance(entry.get("track"), dict) else entry
            for entry in raw_col
            if isinstance(entry, dict) and (entry.get("track") or entry.get("kind") == "track")
        ]
    else:
        resolved = await _sc_api_get("/resolve", {"url": clean_url})
        if not isinstance(resolved, dict):
            raise ValueError("Не удалось прочитать страницу SoundCloud")
        kind = str(resolved.get("kind") or "").lower()

        if kind == "track":
            tr = _sc_track_to_parsed(resolved)
            if not tr:
                raise ValueError("Не удалось разобрать трек SoundCloud")
            return ParsedPlaylist(
                title=f"{tr.artist} — {tr.title}",
                source="soundcloud",
                source_url=clean_url,
                items=[tr],
            )
        if kind in {"playlist", "system-playlist"}:
            pl_title = (resolved.get("title") or "SoundCloud Playlist").strip()
            raw_tracks = list(resolved.get("tracks") or [])
            missing_ids = [
                int(t["id"]) for t in raw_tracks if isinstance(t, dict) and t.get("id") and not t.get("title")
            ]
            if missing_ids:
                hydrated = await _sc_hydrate_tracks(missing_ids)
                raw_tracks = [
                    hydrated.get(int(t["id"]), t) if isinstance(t, dict) and t.get("id") and not t.get("title") else t
                    for t in raw_tracks
                ]
        elif kind == "user":
            uid = int(resolved["id"])
            uname = (resolved.get("username") or "SoundCloud").strip()
            pl_title = f"{uname} — Треки"
            raw_tracks = await _sc_paginate_collection(f"/users/{uid}/tracks")
        else:
            raise ValueError("Неподдерживаемый тип ссылки SoundCloud")

    items: list[ParsedTrack] = []
    for raw_t in raw_tracks:
        if not isinstance(raw_t, dict):
            continue
        tr = _sc_track_to_parsed(raw_t)
        if tr:
            items.append(tr)
    if not items:
        raise ValueError("В плейлисте SoundCloud не найдено треков")
    return ParsedPlaylist(title=pl_title, source="soundcloud", source_url=clean_url, items=items)


async def parse_url(url: str, yandex_token: str = "") -> ParsedPlaylist:
    raw = (url or "").strip()
    if raw.lower() in ("yandex:likes", "ym:likes", "likes"):
        return await asyncio.to_thread(_parse_yandex_sync, "yandex:likes", yandex_token)
    clean = extract_first_url(raw) or raw
    host = (urlparse(clean).hostname or "").lower()
    if _YANDEX_HOST_RE.match(host):
        return await asyncio.to_thread(_parse_yandex_sync, clean, yandex_token)
    if host in _VK_HOSTS:
        return await _parse_vk(clean)
    if host in {"open.spotify.com", "play.spotify.com", "spotify.link", "spotify.app.link"}:
        return await _parse_spotify(clean)
    if host in _YT_HOSTS:
        return await asyncio.to_thread(_parse_youtube_sync, clean)
    if host in _SC_HOSTS:
        return await _parse_soundcloud(clean)
    if host == "docs.google.com" and "/spreadsheets/" in (urlparse(clean).path or "").lower():
        return await _parse_google_sheet(clean)
    raise ValueError("Поддерживаются ссылки Яндекс Музыки, VK Музыки, Spotify, YouTube, SoundCloud и Google Таблиц")


# --- .txt / .csv / .tsv / .xlsx / .xls / .ods / Google Sheets / multi-line paste parser ---

_ARTIST_HDR_EXACT = {
    "artist", "artists", "artist name", "artist name(s)", "artist(s)", "performer",
    "singer", "band", "author", "musician", "исполнитель", "исполнители", "артист",
    "артисты", "автор", "группа", "певец",
}
_ARTIST_HDR_SUB = ("artist", "performer", "исполнител", "артист", "автор")

_TITLE_HDR_EXACT = {
    "track", "tracks", "track name", "title", "song", "song name", "song title",
    "name", "название", "трек", "песня", "композиция", "название трека", "название песни",
    "имя трека",
}
_TITLE_HDR_SUB = ("track name", "song name", "song title", "title", "назван", "трек", "песн", "композиц")

_ALBUM_HDR_SUB = ("album", "альбом")
_DUR_HDR_SUB = ("duration", "длительн", "время", "length")
_COMBINED_HDR_SUB = ("artist - title", "артист - трек", "исполнитель - название")
_INDEX_HDR_EXACT = {"#", "№", "n", "no", "id", "index", "номер", "п/п", "№ п/п"}
_URL_VAL_RE = re.compile(r"^(https?://|spotify:|uri:|www\.)", re.I)
_DUR_VAL_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
_NUM_ONLY_RE = re.compile(r"^\d{1,6}[.)]?$")


def _norm_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return re.sub(r"\s+", " ", str(val)).strip()


def _parse_dur_cell(raw: str) -> int:
    s = raw.strip()
    if not s:
        return 0
    if s.isdigit():
        n = int(s)
        return round(n / 1000) if n > 3600 else n
    if ":" in s:
        parts = s.split(":")
        if all(p.isdigit() for p in parts):
            if len(parts) == 2:
                return int(parts[0]) * 60 + int(parts[1])
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    return 0


def _detect_header_columns(row: list[str]) -> tuple[int | None, int | None, int | None, int | None] | None:
    """Return (artist_idx, title_idx, album_idx, dur_idx) if row looks like a table header."""
    artist_idx: int | None = None
    title_idx: int | None = None
    album_idx: int | None = None
    dur_idx: int | None = None
    lows = [c.strip().lower() for c in row]

    for i, h in enumerate(lows):
        if not h:
            continue
        if h in _INDEX_HDR_EXACT or "uri" in h or "url" in h or "link" in h or "ссылк" in h or "id" == h:
            continue
        if artist_idx is None and (h in _ARTIST_HDR_EXACT or any(k in h for k in _ARTIST_HDR_SUB)):
            if not any(k in h for k in _ALBUM_HDR_SUB):
                artist_idx = i
                continue
        if title_idx is None and (h in _TITLE_HDR_EXACT or any(k in h for k in _TITLE_HDR_SUB)):
            if not any(k in h for k in _ALBUM_HDR_SUB) and "artist" not in h and "исполнител" not in h:
                title_idx = i
                continue
        if album_idx is None and any(k in h for k in _ALBUM_HDR_SUB):
            album_idx = i
            continue
        if dur_idx is None and any(k in h for k in _DUR_HDR_SUB):
            dur_idx = i
            continue

    if artist_idx is not None and title_idx is not None:
        return artist_idx, title_idx, album_idx, dur_idx
    return None


def _split_combined_cell(raw: str) -> tuple[str, str] | None:
    line = _LINE_PREFIX_RE.sub("", raw.strip())
    if not line or line.startswith("#") or len(line) < 3:
        return None
    line = re.sub(r"\s*[\(\[]?\d{1,2}:\d{2}[\)\]]?\s*$", "", line).strip()
    if m := _DASH_SPLIT_RE.match(line):
        a = m.group("artist").strip()
        t = m.group("title").strip()
        if a and t:
            return a, t
    return None


def parse_rows_playlist(rows: list[list[Any]], title: str = "Мой плейлист", source: str = "table") -> ParsedPlaylist:
    """Parse 2D spreadsheet rows (from Excel/ODS/CSV/TSV) with or without headers into ParsedPlaylist."""
    cleaned: list[list[str]] = []
    for r in rows:
        cells = [_norm_cell(c) for c in r]
        if any(cells):
            cleaned.append(cells)
    if not cleaned:
        return ParsedPlaylist(title=title, source=source, source_url="", items=[])

    # 1. Try finding a header row in the first 5 non-empty rows
    hdr_row_idx: int | None = None
    cols: tuple[int | None, int | None, int | None, int | None] | None = None
    for idx, row in enumerate(cleaned[:5]):
        found = _detect_header_columns(row)
        if found is not None:
            hdr_row_idx = idx
            cols = found
            break

    items: list[ParsedTrack] = []
    if cols is not None and hdr_row_idx is not None:
        a_i, t_i, alb_i, dur_i = cols
        assert a_i is not None and t_i is not None
        for row in cleaned[hdr_row_idx + 1 :]:
            artist = row[a_i] if a_i < len(row) else ""
            track = row[t_i] if t_i < len(row) else ""
            album = row[alb_i] if (alb_i is not None and alb_i < len(row)) else ""
            dur_s = _parse_dur_cell(row[dur_i]) if (dur_i is not None and dur_i < len(row)) else 0
            if artist and track and not _URL_VAL_RE.match(artist) and not _URL_VAL_RE.match(track):
                items.append(ParsedTrack(artist=artist, title=track, album=album, duration_s=dur_s))
        if items:
            return ParsedPlaylist(title=title, source=source, source_url="", items=items[:10000])

    # 2. Headerless or single-column table fallback
    # Skip first row if it looks like a single-cell or generic header
    start_idx = 0
    if cleaned:
        first_low = " ".join(c.lower() for c in cleaned[0])
        if any(k in first_low for k in ("исполнител", "артист", "назван", "track", "artist", "song", "песн")):
            if not _split_combined_cell(" ".join(cleaned[0])):
                start_idx = 1

    for row in cleaned[start_idx:]:
        # Filter out pure index / URL / duration cells to find text columns
        meaningful: list[str] = []
        dur_s = 0
        for ci, cell in enumerate(row):
            if not cell:
                continue
            if ci == 0 and _NUM_ONLY_RE.match(cell):
                continue
            if _URL_VAL_RE.match(cell):
                continue
            if _DUR_VAL_RE.match(cell):
                if not dur_s:
                    dur_s = _parse_dur_cell(cell)
                continue
            meaningful.append(cell)

        if not meaningful:
            continue
        if len(meaningful) == 1:
            pair = _split_combined_cell(meaningful[0])
            if pair:
                items.append(ParsedTrack(artist=pair[0], title=pair[1], duration_s=dur_s))
        else:
            # First check if cell 0 itself already contains "Artist - Title" (e.g. col0=Track string, col1=Genre/Notes)
            pair0 = _split_combined_cell(meaningful[0])
            if pair0 and (len(meaningful) == 2 and meaningful[1].isdigit()):
                items.append(ParsedTrack(artist=pair0[0], title=pair0[1], duration_s=dur_s))
            else:
                a, t_name = meaningful[0], meaningful[1]
                album = meaningful[2] if len(meaningful) >= 3 and not _NUM_ONLY_RE.match(meaningful[2]) else ""
                if a and t_name and not _NUM_ONLY_RE.match(a):
                    items.append(ParsedTrack(artist=a, title=t_name, album=album, duration_s=dur_s))

    return ParsedPlaylist(title=title, source=source, source_url="", items=items[:10000])


def _decode_text_bytes(raw_bytes: bytes) -> str:
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw_bytes.decode("utf-16", errors="ignore")
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="ignore")


def _extract_ods_rows(raw_bytes: bytes) -> list[list[str]]:
    import xml.etree.ElementTree as ET
    import zipfile

    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        xml_bytes = zf.read("content.xml")
    root = ET.fromstring(xml_bytes)
    ns_table = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    ns_text = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    out: list[list[str]] = []
    for table in root.iter(f"{ns_table}table"):
        for row_el in table.findall(f"{ns_table}table-row"):
            row_vals: list[str] = []
            for cell_el in row_el.findall(f"{ns_table}table-cell"):
                repeat = int(cell_el.attrib.get(f"{ns_table}number-columns-repeated", "1"))
                txt = " ".join("".join(p.itertext()).strip() for p in cell_el.findall(f"{ns_text}p")).strip()
                if repeat > 20 and not txt:
                    continue
                row_vals.extend([txt] * min(repeat, 20))
            if any(row_vals):
                out.append(row_vals)
        if out:
            break
    return out


def parse_spreadsheet_bytes(raw_bytes: bytes, ext: str, title: str = "Мой плейлист") -> ParsedPlaylist:
    """Parse uploaded .xlsx, .xls, .ods, .csv, .tsv, .txt, .m3u/.m3u8 files."""
    ext_l = (Path(ext).suffix or ext or "").lower().lstrip(".")
    if ext_l in ("xlsx", "xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            best: ParsedPlaylist | None = None
            for ws in wb.worksheets[:5]:
                rows = [list(r) for r in ws.iter_rows(max_row=10000, max_col=20, values_only=True)]
                parsed = parse_rows_playlist(rows, title=title, source="xlsx")
                if best is None or len(parsed.items) > len(best.items):
                    best = parsed
                if parsed.items:
                    break
            return best or ParsedPlaylist(title=title, source="xlsx", source_url="", items=[])
        finally:
            wb.close()

    if ext_l == "xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=raw_bytes)
        best = None
        for idx in range(min(book.nsheets, 5)):
            sh = book.sheet_by_index(idx)
            rows = [sh.row_values(r)[:20] for r in range(min(sh.nrows, 10000))]
            parsed = parse_rows_playlist(rows, title=title, source="xls")
            if best is None or len(parsed.items) > len(best.items):
                best = parsed
            if parsed.items:
                break
        return best or ParsedPlaylist(title=title, source="xls", source_url="", items=[])

    if ext_l == "ods":
        rows = _extract_ods_rows(raw_bytes)
        return parse_rows_playlist(rows, title=title, source="ods")

    text = _decode_text_bytes(raw_bytes)
    return parse_text_playlist(text, title=title)


async def _parse_google_sheet(url: str) -> ParsedPlaylist:
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", url)
    if not m:
        raise ValueError("Не удалось распознать ссылку на Google Таблицу")
    sheet_id = m.group(1)
    gid_m = re.search(r"[#?&]gid=(\d+)", url)
    export_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
    if gid_m:
        export_url += f"&gid={gid_m.group(1)}"
    r = await http_hub.proxied.get(export_url, timeout=15.0, follow_redirects=True)
    if r.status_code != 200 or "text/html" in (r.headers.get("content-type") or "").lower():
        raise ValueError("Google Таблица закрыта — открой доступ «Все, у кого есть ссылка»")
    parsed = parse_text_playlist(_decode_text_bytes(r.content), title="Google Таблица")
    parsed.source = "gsheet"
    parsed.source_url = url
    return parsed


def parse_text_playlist(raw: str, title: str = "Мой плейлист") -> ParsedPlaylist:
    """Parse Exportify/Excel CSV/TSV, Yandex TXT exports, M3U, or plain 'Artist - Title' line lists."""
    text = (raw or "").lstrip("\ufeff").strip()
    if not text:
        return ParsedPlaylist(title=title, source="txt", source_url="", items=[])

    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    has_extinf = any(ln.upper().startswith("#EXTINF:") for ln in raw_lines)
    if has_extinf:
        lines = []
        for ln in raw_lines:
            m = re.match(r"^#EXTINF:[^,]*,(.+)$", ln, re.I)
            if m and m.group(1).strip():
                lines.append(m.group(1).strip())
            elif (
                not ln.startswith("#")
                and "://" not in ln
                and not ln.startswith("/")
                and not re.search(r"\.(?:mp3|flac|m4a|ogg|wav|opus|aac)$", ln, re.I)
                and _split_combined_cell(ln) is not None
            ):
                lines.append(ln)
    else:
        lines = [ln for ln in raw_lines if not ln.startswith("#")]
    if not lines:
        return ParsedPlaylist(title=title, source="txt", source_url="", items=[])

    # Detect delimited tabular text (CSV with ',' or ';', TSV with '\t', or pipe '|')
    sample_lines = lines[:10]
    best_delim = None
    best_score = 0
    for d in (";", ",", "\t", "|"):
        counts = [ln.count(d) for ln in sample_lines]
        non_zero = sum(1 for c in counts if c >= 1)
        if non_zero >= max(1, len(sample_lines) // 2):
            score = non_zero * 10 + min(sum(counts), 40)
            if score > best_score:
                best_score = score
                best_delim = d

    if best_delim is not None:
        # Don't misclassify plain "Artist - Title, feat. X" lines as CSV unless delimiter is consistent or header matches
        first_low = lines[0].lower()
        has_hdr = _detect_header_columns(next(csv.reader([lines[0]], delimiter=best_delim), [])) is not None
        dash_hits = sum(1 for ln in sample_lines if _split_combined_cell(ln) is not None)
        if has_hdr or best_delim in (";", "\t", "|") or dash_hits < len(sample_lines) // 2:
            rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=best_delim))
            parsed = parse_rows_playlist(rows, title=title, source="csv")
            if parsed.items:
                return parsed

    # Plain line-by-line list: "1. Artist — Title" or "Artist - Title"
    items: list[ParsedTrack] = []
    for line in lines:
        pair = _split_combined_cell(line)
        if pair:
            items.append(ParsedTrack(artist=pair[0], title=pair[1]))
        elif "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            if len(parts) >= 2:
                items.append(ParsedTrack(artist=parts[0], title=parts[1]))
    return ParsedPlaylist(title=title, source="txt", source_url="", items=items[:10000])
