"""Parsers for Yandex Music links, Spotify links, YouTube links, and .txt/.csv playlists."""

from __future__ import annotations

import asyncio
import csv
import html as hlib
import io
import json
import logging
import re
from dataclasses import dataclass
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
    source: str  # yandex | spotify | youtube | txt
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


def _parse_yandex_sync(url: str) -> ParsedPlaylist:
    from yandex_music import Client

    p = urlparse(url)
    parts = [x for x in p.path.split("/") if x]
    client = Client()

    # 1. Old playlist: /users/<owner>/playlists/<kind>
    if len(parts) >= 4 and parts[0] == "users" and parts[2] == "playlists" and parts[3].isdigit():
        owner, kind = parts[1], int(parts[3])
        pl = client.users_playlists(kind, owner)
        if pl is None:
            raise ValueError("Плейлист Яндекс Музыки не найден или закрыт")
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


async def parse_url(url: str) -> ParsedPlaylist:
    clean = extract_first_url(url) or url.strip()
    host = (urlparse(clean).hostname or "").lower()
    if _YANDEX_HOST_RE.match(host):
        return await asyncio.to_thread(_parse_yandex_sync, clean)
    if host in _VK_HOSTS:
        return await _parse_vk(clean)
    if host in {"open.spotify.com", "play.spotify.com", "spotify.link", "spotify.app.link"}:
        return await _parse_spotify(clean)
    if host in _YT_HOSTS:
        return await asyncio.to_thread(_parse_youtube_sync, clean)
    raise ValueError("Поддерживаются ссылки Яндекс Музыки, VK Музыки, Spotify и YouTube")


# --- .txt / .csv / multi-line paste parser ---


def parse_text_playlist(raw: str, title: str = "Мой плейлист") -> ParsedPlaylist:
    """Parse Exportify CSV, Yandex TXT exports, or plain 'Artist - Title' line lists."""
    text = (raw or "").lstrip("\ufeff").strip()
    if not text:
        return ParsedPlaylist(title=title, source="txt", source_url="", items=[])

    # Detect CSV with headers (e.g. Exportify: Track Name, Artist Name(s), Album Name, Duration (ms))
    first_line = text.splitlines()[0].lower()
    if ("," in first_line or ";" in first_line) and any(
        k in first_line for k in ("track name", "artist", "исполнитель", "название")
    ):
        delim = ";" if first_line.count(";") > first_line.count(",") else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        items: list[ParsedTrack] = []
        for row in reader:
            low = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            artist = (
                low.get("artist name(s)")
                or low.get("artist name")
                or low.get("artist")
                or low.get("artists")
                or low.get("исполнитель")
                or ""
            )
            track = (
                low.get("track name")
                or low.get("title")
                or low.get("track")
                or low.get("название")
                or ""
            )
            album = low.get("album name") or low.get("album") or low.get("альбом") or ""
            dur_ms = low.get("duration (ms)") or low.get("duration_ms") or ""
            dur_s = round(int(dur_ms) / 1000) if dur_ms.isdigit() else 0
            if artist and track:
                items.append(ParsedTrack(artist=artist, title=track, album=album, duration_s=dur_s))
        if items:
            return ParsedPlaylist(title=title, source="txt", source_url="", items=items[:500])

    # Plain line-by-line list: "1. Artist — Title" or "Artist - Title"
    items = []
    for line in text.splitlines():
        line = _LINE_PREFIX_RE.sub("", line.strip())
        if not line or line.startswith("#") or len(line) < 3:
            continue
        # Remove trailing duration like " 3:45" or " [3:45]"
        line = re.sub(r"\s*[\(\[]?\d{1,2}:\d{2}[\)\]]?\s*$", "", line).strip()
        if m := _DASH_SPLIT_RE.match(line):
            items.append(ParsedTrack(artist=m.group("artist").strip(), title=m.group("title").strip()))
        elif "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            if len(parts) >= 2:
                items.append(ParsedTrack(artist=parts[0], title=parts[1]))
    return ParsedPlaylist(title=title, source="txt", source_url="", items=items[:500])
