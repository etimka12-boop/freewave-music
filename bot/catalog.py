"""Catalog & metadata APIs: Deezer (canonical track/cover/releases/radio), Last.fm (similar/tags), YTM."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from bot.config import get_settings
from bot.matching import clean_artist, clean_title, similarity_ratio
from bot.net import http_hub, request_with_retry

log = logging.getLogger(__name__)

DEEZER_BASE = "https://api.deezer.com"
LASTFM_BASE = "https://ws.audioscrobbler.com/2.0/"
YTM_API_URL = "https://music.youtube.com/youtubei/v1/search?prettyPrint=false"
YTM_NEXT_URL = "https://music.youtube.com/youtubei/v1/next?prettyPrint=false"
YTM_CONTEXT = {
    "client": {
        "clientName": "WEB_REMIX",
        "clientVersion": "1.20260707.12.00",
        "hl": "ru",
        "gl": "RU",
    }
}


@dataclass
class CatalogTrack:
    ref: str  # dz:<id> or lfm:<...> or ytm:<id> or raw
    artist: str
    title: str
    album: str = ""
    duration_s: int = 0
    explicit: bool = False
    cover_url: str = ""
    artist_id: str = ""
    preview_url: str = ""
    source: str = "deezer"


@dataclass
class ReleaseInfo:
    release_key: str  # dz_alb:<id>
    artist: str
    artist_id: str
    title: str
    record_type: str  # album | single | ep
    release_date: str  # YYYY-MM-DD
    cover_url: str = ""
    album_id: str = ""


# --- Deezer API ---


def _parse_dz_track(obj: dict[str, Any]) -> CatalogTrack | None:
    tid = obj.get("id")
    title = (obj.get("title") or "").strip()
    artist_obj = obj.get("artist") or {}
    artist = (artist_obj.get("name") or "").strip()
    if not tid or not title or not artist:
        return None
    alb = obj.get("album") or {}
    cover = alb.get("cover_big") or alb.get("cover_medium") or alb.get("cover") or ""
    return CatalogTrack(
        ref=f"dz:{tid}",
        artist=artist,
        title=title,
        album=(alb.get("title") or "").strip(),
        duration_s=int(obj.get("duration") or 0),
        explicit=bool(obj.get("explicit_lyrics")),
        cover_url=cover,
        artist_id=str(artist_obj.get("id") or ""),
        preview_url=obj.get("preview") or "",
        source="deezer",
    )


async def deezer_search_tracks(query: str, limit: int = 8) -> list[CatalogTrack]:
    if not query.strip():
        return []
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            f"{DEEZER_BASE}/search/track",
            limiter=http_hub.deezer_limit,
            params={"q": query.strip(), "limit": limit},
            retries=2,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        out = []
        for item in data.get("data") or []:
            tr = _parse_dz_track(item)
            if tr:
                out.append(tr)
        return out
    except Exception as e:
        log.warning("deezer search failed for %r: %r", query, e)
        return []


async def deezer_enrich(artist: str, title: str) -> CatalogTrack | None:
    """Resolve canonical track metadata (duration, explicit flag, cover, artist_id) via Deezer."""
    tracks = await deezer_search_tracks(f"{artist} {title}", limit=5)
    best: tuple[float, CatalogTrack] | None = None
    for tr in tracks:
        a_sim = similarity_ratio(artist, tr.artist)
        t_sim = similarity_ratio(title, tr.title)
        if a_sim >= 0.72 and t_sim >= 0.72:
            sc = 0.45 * a_sim + 0.55 * t_sim
            if best is None or sc > best[0]:
                best = (sc, tr)
    return best[1] if best else None


async def deezer_search_artist_id(artist_name: str) -> tuple[str, str] | None:
    """Return (deezer_artist_id, canonical_name) or None."""
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            f"{DEEZER_BASE}/search/artist",
            limiter=http_hub.deezer_limit,
            params={"q": artist_name.strip(), "limit": 5},
            retries=2,
        )
        if r.status_code != 200:
            return None
        for item in r.json().get("data") or []:
            name = (item.get("name") or "").strip()
            if similarity_ratio(artist_name, name) >= 0.84:
                return str(item["id"]), name
    except Exception as e:
        log.debug("deezer_search_artist_id(%r) failed: %r", artist_name, e)
    return None


async def deezer_artist_radio(artist_id: str, limit: int = 15) -> list[CatalogTrack]:
    if not artist_id:
        return []
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            f"{DEEZER_BASE}/artist/{artist_id}/radio",
            limiter=http_hub.deezer_limit,
            params={"limit": limit},
            retries=1,
        )
        if r.status_code != 200:
            return []
        return [t for x in (r.json().get("data") or [])[:limit] if (t := _parse_dz_track(x))]
    except Exception as e:
        log.debug("deezer_artist_radio(%s) failed: %r", artist_id, e)
        return []


async def deezer_artist_top(artist_id: str, limit: int = 10) -> list[CatalogTrack]:
    if not artist_id:
        return []
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            f"{DEEZER_BASE}/artist/{artist_id}/top",
            limiter=http_hub.deezer_limit,
            params={"limit": limit},
            retries=1,
        )
        if r.status_code != 200:
            return []
        return [t for x in (r.json().get("data") or [])[:limit] if (t := _parse_dz_track(x))]
    except Exception:
        return []


async def deezer_artist_recent_releases(artist_id: str, artist_name: str, days: int = 14) -> list[ReleaseInfo]:
    if not artist_id:
        return []
    cutoff = date.today() - timedelta(days=days)
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            f"{DEEZER_BASE}/artist/{artist_id}/albums",
            limiter=http_hub.deezer_limit,
            params={"limit": 20},
            retries=1,
        )
        if r.status_code != 200:
            return []
        out: list[ReleaseInfo] = []
        for alb in r.json().get("data") or []:
            rdate_str = (alb.get("release_date") or "").strip()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", rdate_str):
                continue
            try:
                rd = date.fromisoformat(rdate_str)
            except ValueError:
                continue
            if rd < cutoff or rd > date.today() + timedelta(days=2):
                continue
            aid = str(alb.get("id") or "")
            title = (alb.get("title") or "").strip()
            if not aid or not title:
                continue
            out.append(
                ReleaseInfo(
                    release_key=f"dz_alb:{aid}",
                    artist=artist_name,
                    artist_id=artist_id,
                    title=title,
                    record_type=str(alb.get("record_type") or "single"),
                    release_date=rdate_str,
                    cover_url=alb.get("cover_big") or alb.get("cover_medium") or "",
                    album_id=aid,
                )
            )
        return out
    except Exception as e:
        log.debug("deezer_artist_recent_releases(%s) failed: %r", artist_id, e)
        return []


async def deezer_album_tracks(album_id: str) -> tuple[str, list[CatalogTrack]]:
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            f"{DEEZER_BASE}/album/{album_id}",
            limiter=http_hub.deezer_limit,
            retries=2,
        )
        if r.status_code != 200:
            return "", []
        data = r.json()
        alb_title = (data.get("title") or "").strip()
        cover = data.get("cover_big") or data.get("cover_medium") or ""
        artist_name = ((data.get("artist") or {}).get("name") or "").strip()
        tracks: list[CatalogTrack] = []
        for item in ((data.get("tracks") or {}).get("data") or []):
            tr = _parse_dz_track(item)
            if tr:
                if not tr.album:
                    tr.album = alb_title
                if not tr.cover_url:
                    tr.cover_url = cover
                tracks.append(tr)
        label = f"{artist_name} — {alb_title}" if artist_name and alb_title else alb_title
        return label, tracks
    except Exception as e:
        log.warning("deezer_album_tracks(%s) failed: %r", album_id, e)
        return "", []


# --- Last.fm API ---


async def lastfm_similar_tracks(artist: str, title: str, limit: int = 15) -> list[CatalogTrack]:
    key = get_settings().lastfm_api_key.strip()
    if not key:
        return []
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            LASTFM_BASE,
            limiter=http_hub.lastfm_limit,
            params={
                "method": "track.getSimilar",
                "artist": artist.strip(),
                "track": title.strip(),
                "api_key": key,
                "autocorrect": 1,
                "format": "json",
                "limit": limit,
            },
            retries=1,
        )
        if r.status_code != 200:
            return []
        rows = (r.json().get("similartracks") or {}).get("track") or []
        out: list[CatalogTrack] = []
        for row in rows:
            a = ((row.get("artist") or {}).get("name") or "").strip()
            t = (row.get("name") or "").strip()
            if a and t:
                out.append(
                    CatalogTrack(
                        ref=f"lfm:{clean_artist(a)}:{clean_title(t)}",
                        artist=a,
                        title=t,
                        duration_s=int(row.get("duration") or 0),
                        source="lastfm",
                    )
                )
        return out
    except Exception as e:
        log.debug("lastfm_similar_tracks(%r, %r) failed: %r", artist, title, e)
        return []


async def lastfm_similar_artists(artist: str, limit: int = 10) -> list[str]:
    key = get_settings().lastfm_api_key.strip()
    if not key:
        return []
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            LASTFM_BASE,
            limiter=http_hub.lastfm_limit,
            params={
                "method": "artist.getSimilar",
                "artist": artist.strip(),
                "api_key": key,
                "autocorrect": 1,
                "format": "json",
                "limit": limit,
            },
            retries=1,
        )
        if r.status_code != 200:
            return []
        rows = (r.json().get("similarartists") or {}).get("artist") or []
        return [str(x["name"]).strip() for x in rows if x.get("name")]
    except Exception:
        return []


async def lastfm_top_tags(artist: str, title: str | None = None, limit: int = 5) -> list[str]:
    key = get_settings().lastfm_api_key.strip()
    if not key:
        return []
    method = "track.getTopTags" if title else "artist.getTopTags"
    params: dict[str, Any] = {
        "method": method,
        "artist": artist.strip(),
        "api_key": key,
        "autocorrect": 1,
        "format": "json",
    }
    if title:
        params["track"] = title.strip()
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "GET",
            LASTFM_BASE,
            limiter=http_hub.lastfm_limit,
            params=params,
            retries=1,
        )
        if r.status_code != 200:
            return []
        tags = (r.json().get("toptags") or {}).get("tag") or []
        ignored = {"seen live", "favorites", "favourite", "my favorite", "awesome", "love", "spotify", "albums i own"}
        out = []
        for tg in tags:
            name = (tg.get("name") or "").strip().lower()
            if name and len(name) <= 28 and name not in ignored:
                out.append(name)
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


# --- YouTube Music Radio (lightweight internal API via optional PROXY_URL) ---


def _ytm_runs_text(obj: dict[str, Any] | None) -> str:
    if not obj:
        return ""
    return "".join(str(r.get("text") or "") for r in (obj.get("runs") or [])).strip()


async def ytm_find_video_id(artist: str, title: str) -> str | None:
    hits = await ytm_search_songs(f"{artist} {title}", limit=1)
    return hits[0]["video_id"] if hits else None


def _parse_mmss(text: str) -> int | None:
    m = re.fullmatch(r"(\d+):(\d{2})", (text or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


async def ytm_search_songs(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Fast (~0.4s) YouTube Music inner-API song search returning video_id, artist, title, duration_s."""
    payload = {
        "context": YTM_CONTEXT,
        "query": query.strip(),
        "params": "EgWKAQIIAWoKEAkQBRAKEAMQBA==",  # Songs filter
    }
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "POST",
            YTM_API_URL,
            json=payload,
            retries=1,
            timeout=10.0,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _walk(node: Any) -> None:
            if len(out) >= limit:
                return
            if isinstance(node, dict):
                item = node.get("musicResponsiveListItemRenderer")
                if isinstance(item, dict):
                    vid = ""
                    # Find videoId inside overlay or playlistItemData
                    pid = (item.get("playlistItemData") or {}).get("videoId")
                    if isinstance(pid, str) and len(pid) == 11:
                        vid = pid
                    if not vid:
                        m = re.search(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', str(item))
                        if m:
                            vid = m.group(1)
                    if vid and vid not in seen:
                        cols = item.get("flexColumns") or []
                        t_txt = ""
                        a_txt = ""
                        dur_s = None
                        if len(cols) >= 1:
                            t_txt = _ytm_runs_text(
                                (cols[0].get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text")
                            )
                        if len(cols) >= 2:
                            runs = ((cols[1].get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text") or {}).get("runs") or []
                            segs = [str(x.get("text") or "").strip() for x in runs if str(x.get("text") or "").strip() not in ("", "•", " • ")]
                            if segs:
                                # Filter out leading "Song"/"Песня" and trailing duration
                                if segs and _parse_mmss(segs[-1]) is not None:
                                    dur_s = _parse_mmss(segs.pop())
                                if segs and segs[0].lower() in ("song", "video", "песня", "видео"):
                                    segs.pop(0)
                                if segs:
                                    a_txt = segs[0]
                        if t_txt:
                            seen.add(vid)
                            out.append({"video_id": vid, "artist": a_txt, "title": t_txt, "duration_s": dur_s})
                    return
                for v in node.values():
                    _walk(v)
            elif isinstance(node, list):
                for el in node:
                    _walk(el)

        _walk(data)
        return out
    except Exception:
        return []


async def ytm_radio(artist: str, title: str, limit: int = 15) -> list[CatalogTrack]:
    """Fetch YouTube Music radio queue (`RDAMVM<vid>`) for a seed track."""
    vid = await ytm_find_video_id(artist, title)
    if not vid:
        return []
    payload = {
        "context": YTM_CONTEXT,
        "videoId": vid,
        "playlistId": f"RDAMVM{vid}",
        "isAudioOnly": True,
    }
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "POST",
            YTM_NEXT_URL,
            json=payload,
            retries=1,
            timeout=15.0,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        out: list[CatalogTrack] = []

        def _parse_byline_artists(byline_obj: dict[str, Any] | None) -> str:
            runs = (byline_obj or {}).get("runs") or []
            if not runs:
                return ""
            parts: list[str] = []
            for run in runs:
                txt = str(run.get("text") or "")
                if "•" in txt:
                    break
                s = txt.strip()
                if not s or s.lower() in (",", "&", "и", "and"):
                    continue
                parts.append(s)
            if parts:
                return ", ".join(parts)
            by = _ytm_runs_text(byline_obj)
            return by.split("•")[0].strip() if by else ""

        def _walk(node: Any) -> None:
            if len(out) >= limit:
                return
            if isinstance(node, dict):
                item = node.get("playlistPanelVideoRenderer")
                if isinstance(item, dict):
                    t = _ytm_runs_text(item.get("title"))
                    a = _parse_byline_artists(item.get("longBylineText") or item.get("shortBylineText"))
                    dur_s = _parse_mmss(_ytm_runs_text(item.get("lengthText"))) or 0
                    v = item.get("videoId") or ""
                    if a and t and v != vid:
                        out.append(
                            CatalogTrack(
                                ref=f"ytm:{v}",
                                artist=a,
                                title=t,
                                duration_s=dur_s,
                                source="ytm_radio",
                            )
                        )
                    return
                for v in node.values():
                    _walk(v)
            elif isinstance(node, list):
                for el in node:
                    _walk(el)

        _walk(data)
        return out
    except Exception as e:
        log.debug("ytm_radio(%r, %r) failed: %r", artist, title, e)
        return []
