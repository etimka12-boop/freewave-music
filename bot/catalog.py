"""Catalog & metadata APIs: Deezer (canonical track/cover/releases/radio), Last.fm (similar/tags), YTM."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from bot.config import get_settings
from bot.matching import clean_artist, clean_title, is_junk_recommendation, is_reupload_title, similarity_ratio, translit_norm
from bot.net import http_hub, request_with_retry

log = logging.getLogger(__name__)

DEEZER_BASE = "https://api.deezer.com"
LASTFM_BASE = "https://ws.audioscrobbler.com/2.0/"
YTM_API_URL = "https://music.youtube.com/youtubei/v1/search?prettyPrint=false"
YTM_NEXT_URL = "https://music.youtube.com/youtubei/v1/next?prettyPrint=false"
YTM_BROWSE_URL = "https://music.youtube.com/youtubei/v1/browse?prettyPrint=false"
YTM_CONTEXT = {
    "client": {
        "clientName": "WEB_REMIX",
        "clientVersion": "1.20260707.12.00",
        "hl": "ru",
        "gl": "RU",
    }
}
_YTM_MOOD_PREFIX: dict[str, str] = {
    "discover": "RDATiXv",
    "deep": "RDATpXv",
    "drive": "RDATmev",
    "workout": "RDATmZv",
    "chill": "RDATmXv",
    "focus": "RDATmav",
}
_LASTFM_BLOCKED_UNTIL: float = 0.0


@dataclass
class CatalogTrack:
    ref: str  # dz:<id> or lfm:<...> or ytm:<id> or raw
    artist: str
    title: str
    album: str = ""
    album_id: str = ""
    duration_s: int = 0
    explicit: bool = False
    cover_url: str = ""
    artist_id: str = ""
    preview_url: str = ""
    source: str = "deezer"


@dataclass
class CatalogArtist:
    artist_id: str
    name: str
    nb_fan: int = 0
    picture_url: str = ""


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
    track_count: int = 0
    match_reason: str = ""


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
        album_id=str(alb.get("id") or ""),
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
        r = await http_hub.get_direct_first(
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


_PROD_FEAT_RE = re.compile(r"\s*[\(\[](?:prod\.?|feat\.?|ft\.?)[^\)\]]*[\)\]]", re.IGNORECASE)
_SEED_BRACKET_RE = re.compile(
    r"\s*[\(\[](?:prod\.?|feat\.?|ft\.?|рифмы\s+и\s+панчи|low\s+bass[^\)\]]*|bonus\s+track|explicit)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_AI_FARM_LABEL_RE = re.compile(r"^\d{5,}\s+Records\s+DK\b", re.IGNORECASE)
_YTM_BLOCKED_VIDEO_TYPES = frozenset(
    {
        "MUSIC_VIDEO_TYPE_UGC",
        "MUSIC_VIDEO_TYPE_PRIVATELY_OWNED_TRACK",
        "MUSIC_VIDEO_TYPE_PODCAST_EPISODE",
    }
)


def is_ai_farm_label(label: str) -> bool:
    """Detect DistroKid auto-farm spam labels (e.g. '14082629 Records DK')."""
    return bool(_AI_FARM_LABEL_RE.match((label or "").strip()))


async def deezer_search_artist_id(
    artist_name: str,
    *,
    sample_titles: list[str] | None = None,
) -> tuple[str, str] | None:
    """Return (deezer_artist_id, canonical_name), verifying against sample tracks first to dodge homonyms."""
    if sample_titles:
        for raw_t in sample_titles[:2]:
            st = _PROD_FEAT_RE.sub("", str(raw_t or "")).strip()
            if not st:
                continue
            try:
                tracks = await deezer_search_tracks(f"{artist_name} {st}", limit=5)
                for tr in tracks:
                    if (
                        tr.artist_id
                        and similarity_ratio(artist_name, tr.artist) >= 0.78
                        and similarity_ratio(st, tr.title) >= 0.65
                    ):
                        return tr.artist_id, tr.artist
            except Exception:
                pass
    try:
        r = await http_hub.get_direct_first(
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


async def deezer_search_artists(query: str, limit: int = 5) -> list[CatalogArtist]:
    """Search Deezer artists with Cyrillic-to-Latin translit fallback (e.g. кизару -> Kizaru)."""
    q = (query or "").strip()
    if not q:
        return []

    async def _fetch(term: str) -> list[CatalogArtist]:
        try:
            r = await http_hub.get_direct_first(
                f"{DEEZER_BASE}/search/artist",
                limiter=http_hub.deezer_limit,
                params={"q": term, "limit": limit},
                retries=2,
            )
            if r.status_code != 200:
                return []
            out_items: list[CatalogArtist] = []
            for item in r.json().get("data") or []:
                aid = str(item.get("id") or "").strip()
                name = (item.get("name") or "").strip()
                if aid and name:
                    out_items.append(
                        CatalogArtist(
                            artist_id=aid,
                            name=name,
                            nb_fan=int(item.get("nb_fan") or 0),
                            picture_url=item.get("picture_big") or item.get("picture_medium") or "",
                        )
                    )
            return out_items
        except Exception as e:
            log.debug("deezer_search_artists(%r) failed: %r", term, e)
            return []

    artists = await _fetch(q)
    has_cyrillic = any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in q)
    q_clean = clean_artist(q)
    tr_q = translit_norm(q).strip()
    if has_cyrillic and not any(similarity_ratio(q, a.name) >= 0.85 for a in artists):
        if tr_q and tr_q != q.lower():
            seen_ids = {a.artist_id for a in artists}
            for extra in await _fetch(tr_q):
                if extra.artist_id not in seen_ids:
                    seen_ids.add(extra.artist_id)
                    artists.append(extra)

    artists.sort(
        key=lambda a: (
            (clean_artist(a.name) == q_clean) or (bool(tr_q) and translit_norm(a.name) == tr_q),
            round(max(similarity_ratio(q, a.name), similarity_ratio(tr_q, translit_norm(a.name)) if tr_q else 0.0), 2),
            a.nb_fan,
        ),
        reverse=True,
    )
    return artists[:limit]


async def deezer_artist_radio(artist_id: str, limit: int = 15) -> list[CatalogTrack]:
    if not artist_id:
        return []
    try:
        r = await http_hub.get_direct_first(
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


async def deezer_artist_top(
    artist_id: str,
    limit: int = 10,
    *,
    primary_only: bool = False,
) -> list[CatalogTrack]:
    if not artist_id:
        return []
    fetch_limit = min(50, max(limit * 3, 15)) if primary_only else limit
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/artist/{artist_id}/top",
            limiter=http_hub.deezer_limit,
            params={"limit": fetch_limit},
            retries=1,
        )
        if r.status_code != 200:
            return []
        tracks = [t for x in (r.json().get("data") or [])[:fetch_limit] if (t := _parse_dz_track(x))]
        if primary_only:
            tracks = [t for t in tracks if str(t.artist_id) == str(artist_id)]
        return tracks[:limit]
    except Exception:
        return []


async def deezer_artist_related(artist_id: str, limit: int = 12) -> list[tuple[str, str, int]]:
    """Return list of (artist_id, artist_name, nb_fan) for similar artists via free Deezer /related."""
    if not artist_id:
        return []
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/artist/{artist_id}/related",
            limiter=http_hub.deezer_limit,
            params={"limit": limit},
            retries=1,
        )
        if r.status_code != 200:
            return []
        out: list[tuple[str, str, int]] = []
        for item in (r.json().get("data") or [])[:limit]:
            aid = str(item.get("id") or "").strip()
            name = (item.get("name") or "").strip()
            if aid and name:
                out.append((aid, name, int(item.get("nb_fan") or 0)))
        return out
    except Exception as e:
        log.debug("deezer_artist_related(%s) failed: %r", artist_id, e)
        return []


_EDM_NOISE_WORDS: tuple[str, ...] = (
    "edm",
    "techno",
    "house",
    "club",
    "trance",
    "dubstep",
    "remix",
    "meditation",
    "sleep",
    "study",
)
_YTM_SUFFIX_RE = re.compile(
    r"\s*[\|\-–—]\s*(?:official\s+(?:audio|video|music\s+video|visualizer)|lyric\s+video|20\d{2})\b.*$",
    re.IGNORECASE,
)
_YTM_BRACKET_RE = re.compile(
    r"\s*[\(\[](?:official\s+(?:audio|video|music\s+video|visualizer)|audio|lyrics?)(?:[^\)\]]*)[\)\]]",
    re.IGNORECASE,
)


def _clean_ytm_title(artist: str, title: str) -> str:
    """Strip YouTube video noise ('| Official Audio | 2026', leading duplicate artist) from YTM track titles."""
    t = " ".join(str(title or "").split())
    if not t:
        return ""
    t = _YTM_BRACKET_RE.sub("", t)
    t = _YTM_SUFFIX_RE.sub("", t).strip()
    a_low = (artist or "").split(",")[0].strip().lower()
    for sep in (" – ", " — ", " - "):
        if sep in t:
            left, right = t.split(sep, 1)
            left_l = left.strip().lower()
            if a_low and (left_l.startswith(a_low) or a_low in left_l):
                if right.strip():
                    t = right.strip()
                break
    return " ".join(t.split())


async def deezer_style_playlist_tracks(
    query: str,
    *,
    limit_playlists: int = 2,
    limit_tracks: int = 18,
) -> list[CatalogTrack]:
    """Fetch curated tracks from Deezer playlists matching a genre/style/mood query."""
    q = query.strip()
    if not q:
        return []
    q_low = q.lower()
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/search/playlist",
            limiter=http_hub.deezer_limit,
            params={"q": q, "limit": max(6, limit_playlists * 3)},
            retries=1,
        )
        if r.status_code != 200:
            return []
        playlists = [
            p
            for p in (r.json().get("data") or [])
            if p.get("id")
            and int(p.get("nb_tracks") or 0) >= 12
            and not any(bad in str(p.get("title") or "").lower() and bad not in q_low for bad in _EDM_NOISE_WORDS)
        ][:limit_playlists]
        out: list[CatalogTrack] = []
        seen_refs: set[str] = set()
        per_pl = max(8, min(25, limit_tracks))
        for pl in playlists:
            pid = str(pl["id"])
            rp = await http_hub.get_direct_first(
                f"{DEEZER_BASE}/playlist/{pid}/tracks",
                limiter=http_hub.deezer_limit,
                params={"limit": per_pl},
                retries=1,
            )
            if rp.status_code != 200:
                continue
            for obj in rp.json().get("data") or []:
                tr = _parse_dz_track(obj)
                if tr and tr.ref not in seen_refs:
                    seen_refs.add(tr.ref)
                    out.append(tr)
                    if len(out) >= limit_tracks:
                        return out
        return out
    except Exception as e:
        log.debug("deezer_style_playlist_tracks(%r) failed: %r", q, e)
        return []


async def deezer_artist_recent_releases(artist_id: str, artist_name: str, days: int = 14) -> list[ReleaseInfo]:
    if not artist_id:
        return []
    cutoff = date.today() - timedelta(days=days)
    try:
        r = await http_hub.get_direct_first(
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
                    cover_url=alb.get("cover_xl") or alb.get("cover_big") or alb.get("cover_medium") or "",
                    album_id=aid,
                    track_count=int(alb.get("nb_tracks") or 0),
                )
            )
        return out
    except Exception as e:
        log.debug("deezer_artist_recent_releases(%s) failed: %r", artist_id, e)
        return []


async def deezer_editorial_releases(limit: int = 16) -> list[ReleaseInfo]:
    """Fetch fresh global editorial releases from Deezer as daily chart fallback."""
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/editorial/0/releases",
            limiter=http_hub.deezer_limit,
            params={"limit": max(1, min(limit, 30))},
            retries=1,
            timeout=6.0,
        )
        if r.status_code != 200:
            return []
        out: list[ReleaseInfo] = []
        seen: set[str] = set()
        for alb in r.json().get("data") or []:
            aid = str(alb.get("id") or "").strip()
            title = (alb.get("title") or "").strip()
            art_obj = alb.get("artist") or {}
            artist_name = str(art_obj.get("name") or "").strip()
            artist_id = str(art_obj.get("id") or "").strip()
            rdate_str = str(alb.get("release_date") or "").strip()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", rdate_str):
                rdate_str = date.today().isoformat()
            if not aid or not title or not artist_name or aid in seen:
                continue
            seen.add(aid)
            out.append(
                ReleaseInfo(
                    release_key=f"dz_alb:{aid}",
                    artist=artist_name,
                    artist_id=artist_id,
                    title=title,
                    record_type=str(alb.get("record_type") or "album"),
                    release_date=rdate_str,
                    cover_url=alb.get("cover_xl") or alb.get("cover_big") or alb.get("cover_medium") or "",
                    album_id=aid,
                    track_count=int(alb.get("nb_tracks") or 0),
                    match_reason="chart",
                )
            )
        out.sort(key=lambda x: x.release_date, reverse=True)
        return out
    except Exception as e:
        log.debug("deezer_editorial_releases failed: %r", e)
        return []


_DZ_ALBUM_META_CACHE: dict[str, dict[str, Any]] = {}
_DZ_ALBUM_META_CACHE_MAX = 256


async def deezer_album_meta(album_id: str) -> dict[str, Any] | None:
    """Fetch & cache Deezer /album/{id} metadata (genre_id, label, nb_tracks, fans, cover_url)."""
    aid = str(album_id or "").strip()
    if not aid:
        return None
    if aid in _DZ_ALBUM_META_CACHE:
        return _DZ_ALBUM_META_CACHE[aid]
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/album/{aid}",
            limiter=http_hub.deezer_limit,
            retries=1,
            timeout=5.0,
        )
        if r.status_code != 200:
            return None
        data = r.json()
        meta = {
            "genre_id": int(data.get("genre_id") or 0),
            "label": str(data.get("label") or ""),
            "nb_tracks": int(data.get("nb_tracks") or 0),
            "fans": int(data.get("fans") or 0),
            "cover_url": str(data.get("cover_xl") or data.get("cover_big") or data.get("cover_medium") or ""),
        }
        if len(_DZ_ALBUM_META_CACHE) >= _DZ_ALBUM_META_CACHE_MAX:
            _DZ_ALBUM_META_CACHE.pop(next(iter(_DZ_ALBUM_META_CACHE)), None)
        _DZ_ALBUM_META_CACHE[aid] = meta
        return meta
    except Exception as e:
        log.debug("deezer_album_meta(%s) failed: %r", aid, e)
        return None


async def deezer_album_tracks(album_id: str) -> tuple[str, list[CatalogTrack]]:
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/album/{album_id}",
            limiter=http_hub.deezer_limit,
            retries=2,
        )
        if r.status_code != 200:
            return "", []
        data = r.json()
        alb_title = (data.get("title") or "").strip()
        cover = data.get("cover_xl") or data.get("cover_big") or data.get("cover_medium") or ""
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


async def deezer_track_album_id(track_id: str) -> str:
    tid = re.sub(r"[^0-9]", "", str(track_id or "").strip())
    if not tid:
        return ""
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/track/{tid}",
            limiter=http_hub.deezer_limit,
            retries=1,
            timeout=5.0,
        )
        if r.status_code != 200:
            return ""
        alb = (r.json() or {}).get("album") or {}
        return str(alb.get("id") or "").strip()
    except Exception:
        return ""


async def deezer_search_album_id(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return ""
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/search/album",
            limiter=http_hub.deezer_limit,
            params={"q": q, "limit": 3},
            retries=1,
            timeout=5.0,
        )
        if r.status_code != 200:
            return ""
        data = (r.json() or {}).get("data") or []
        if data:
            return str(data[0].get("id") or "").strip()
        return ""
    except Exception:
        return ""


async def deezer_album_detail(album_id: str) -> dict[str, Any] | None:
    aid = re.sub(r"[^0-9]", "", str(album_id or "").strip())
    if not aid:
        return None
    try:
        r = await http_hub.get_direct_first(
            f"{DEEZER_BASE}/album/{aid}",
            limiter=http_hub.deezer_limit,
            retries=2,
            timeout=6.0,
        )
        if r.status_code != 200:
            return None
        data = r.json() or {}
        alb_title = str(data.get("title") or "").strip()
        art_obj = data.get("artist") or {}
        artist_name = str(art_obj.get("name") or "").strip()
        cover = str(data.get("cover_xl") or data.get("cover_big") or data.get("cover_medium") or "")
        tracks: list[CatalogTrack] = []
        for item in ((data.get("tracks") or {}).get("data") or []):
            tr = _parse_dz_track(item)
            if tr:
                if not tr.album:
                    tr.album = alb_title
                if not tr.album_id:
                    tr.album_id = aid
                if not tr.cover_url:
                    tr.cover_url = cover
                tracks.append(tr)
        if not tracks:
            return None
        return {
            "album_id": aid,
            "title": alb_title or tracks[0].album or "Альбом",
            "artist": artist_name or tracks[0].artist,
            "artist_id": str(art_obj.get("id") or ""),
            "release_date": str(data.get("release_date") or "").strip(),
            "record_type": str(data.get("record_type") or ("album" if len(tracks) > 3 else "single")),
            "cover_url": cover or tracks[0].cover_url,
            "tracks": tracks,
        }
    except Exception as e:
        log.debug("deezer_album_detail(%s) failed: %r", aid, e)
        return None


# --- Last.fm API ---


async def _lastfm_get(params: dict[str, Any]) -> dict[str, Any] | None:
    """Perform a Last.fm API GET with a 1-hour circuit breaker on HTTP 403."""
    global _LASTFM_BLOCKED_UNTIL
    if _LASTFM_BLOCKED_UNTIL > time.time():
        return None
    key = get_settings().lastfm_api_key.strip()
    if not key:
        return None
    req_params = {**params, "api_key": key, "autocorrect": 1, "format": "json"}
    r = await request_with_retry(
        http_hub.proxied,
        "GET",
        LASTFM_BASE,
        limiter=http_hub.lastfm_limit,
        params=req_params,
        retries=0,
    )
    if r.status_code == 403:
        _LASTFM_BLOCKED_UNTIL = time.time() + 3600.0
        log.warning("Last.fm API returned 403; pausing Last.fm calls for 1h")
        return None
    if r.status_code != 200:
        return None
    return r.json()


async def lastfm_similar_tracks(artist: str, title: str, limit: int = 15) -> list[CatalogTrack]:
    try:
        data = await _lastfm_get(
            {
                "method": "track.getSimilar",
                "artist": artist.strip(),
                "track": title.strip(),
                "limit": limit,
            }
        )
        if not data:
            return []
        rows = (data.get("similartracks") or {}).get("track") or []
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
    try:
        data = await _lastfm_get(
            {
                "method": "artist.getSimilar",
                "artist": artist.strip(),
                "limit": limit,
            }
        )
        if not data:
            return []
        rows = (data.get("similarartists") or {}).get("artist") or []
        return [str(x["name"]).strip() for x in rows if x.get("name")]
    except Exception:
        return []


async def lastfm_top_tags(artist: str, title: str | None = None, limit: int = 5) -> list[str]:
    method = "track.getTopTags" if title else "artist.getTopTags"
    params: dict[str, Any] = {"method": method, "artist": artist.strip()}
    if title:
        params["track"] = title.strip()
    try:
        data = await _lastfm_get(params)
        if not data:
            return []
        tags = (data.get("toptags") or {}).get("tag") or []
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


_YTM_VID_CACHE: dict[tuple[str, str], str] = {}
_YTM_VID_CACHE_MAX = 256


async def ytm_find_video_id(artist: str, title: str) -> str | None:
    clean_t = _SEED_BRACKET_RE.sub("", str(title or "")).strip() or _PROD_FEAT_RE.sub("", str(title or "")).strip() or str(title or "").strip()
    key = (clean_artist(artist), clean_title(clean_t))
    if key in _YTM_VID_CACHE:
        return _YTM_VID_CACHE[key]
    hits = await ytm_search_songs(f"{artist} {clean_t}", limit=4)
    best: tuple[float, str] | None = None
    for h in hits:
        a_sim = similarity_ratio(artist, h.get("artist") or "")
        t_sim = similarity_ratio(clean_t, h.get("title") or "")
        if (a_sim >= 0.58 and t_sim >= 0.52) or (a_sim >= 0.85 and t_sim >= 0.48):
            sc = 0.5 * a_sim + 0.5 * t_sim
            if best is None or sc > best[0]:
                best = (sc, h["video_id"])
    if best:
        vid = best[1]
        if len(_YTM_VID_CACHE) >= _YTM_VID_CACHE_MAX:
            _YTM_VID_CACHE.pop(next(iter(_YTM_VID_CACHE)), None)
        _YTM_VID_CACHE[key] = vid
        return vid
    return None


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
            timeout=6.0,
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


def _ytm_thumb_dims(node: dict[str, Any] | None) -> tuple[str, int, int]:
    thumbs = (node or {}).get("thumbnails") or []
    if not thumbs:
        return "", 0, 0
    best = max(thumbs, key=lambda x: int(x.get("width") or 0) * int(x.get("height") or 0))
    return str(best.get("url") or ""), int(best.get("width") or 0), int(best.get("height") or 0)


def _ytm_best_thumb(node: dict[str, Any] | None) -> str:
    return _ytm_thumb_dims(node)[0]


def _ytm_is_square(w: int, h: int) -> bool:
    return w > 0 and h > 0 and abs(w - h) <= max(4, int(max(w, h) * 0.08))


def _ytm_panel_music_video_type(item: dict[str, Any]) -> str:
    watch = (item.get("navigationEndpoint") or {}).get("watchEndpoint") or {}
    return str(
        ((watch.get("watchEndpointMusicSupportedConfigs") or {}).get("watchEndpointMusicConfig") or {}).get(
            "musicVideoType"
        )
        or ""
    )


def _ytm_list_music_video_type(item: dict[str, Any]) -> str:
    play = (
        ((item.get("overlay") or {}).get("musicItemThumbnailOverlayRenderer") or {})
        .get("content", {})
        .get("musicPlayButtonRenderer", {})
    )
    watch = (play.get("playNavigationEndpoint") or {}).get("watchEndpoint") or {}
    return str(
        ((watch.get("watchEndpointMusicSupportedConfigs") or {}).get("watchEndpointMusicConfig") or {}).get(
            "musicVideoType"
        )
        or ""
    )


def _ytm_parse_byline_artists(byline_obj: dict[str, Any] | None) -> str:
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


async def ytm_radio_with_context(
    artist: str,
    title: str,
    *,
    limit: int = 20,
    mood: str = "",
    atv_only: bool = False,
) -> dict[str, Any]:
    """Fetch YTM radio tracks (with optional mood chip), high-res covers, and Related tab browseId."""
    vid = await ytm_find_video_id(artist, title)
    if not vid:
        return {"tracks": [], "related_browse_id": "", "seed_vid": ""}

    prefixes = [_YTM_MOOD_PREFIX[mood]] if mood in _YTM_MOOD_PREFIX else []
    prefixes.append("RDAMVM")

    tracks: list[CatalogTrack] = []
    related_browse_id = ""
    for prefix in prefixes:
        payload = {
            "context": YTM_CONTEXT,
            "videoId": vid,
            "playlistId": f"{prefix}{vid}",
            "isAudioOnly": True,
        }
        try:
            r = await request_with_retry(
                http_hub.proxied,
                "POST",
                YTM_NEXT_URL,
                json=payload,
                retries=0 if prefix != "RDAMVM" else 1,
                timeout=7.0,
            )
            if r.status_code != 200:
                continue
            data = r.json()
            if not related_browse_id:
                tabs = (
                    (data.get("contents") or {})
                    .get("singleColumnMusicWatchNextResultsRenderer", {})
                    .get("tabbedRenderer", {})
                    .get("watchNextTabbedResultsRenderer", {})
                    .get("tabs", [])
                )
                for tab in tabs:
                    tr = tab.get("tabRenderer") or {}
                    bid = ((tr.get("endpoint") or {}).get("browseEndpoint") or {}).get("browseId") or ""
                    title_txt = str(tr.get("title") or "").lower()
                    if bid and ("похож" in title_txt or "related" in title_txt):
                        related_browse_id = bid
                        break
                if not related_browse_id and len(tabs) > 3:
                    tr3 = (tabs[3] or {}).get("tabRenderer") or {}
                    related_browse_id = ((tr3.get("endpoint") or {}).get("browseEndpoint") or {}).get("browseId") or ""

            parsed: list[CatalogTrack] = []

            def _walk(node: Any) -> None:
                if len(parsed) >= limit:
                    return
                if isinstance(node, dict):
                    item = node.get("playlistPanelVideoRenderer")
                    if isinstance(item, dict):
                        mvt = _ytm_panel_music_video_type(item)
                        if mvt in _YTM_BLOCKED_VIDEO_TYPES:
                            return
                        cover_url, tw, th = _ytm_thumb_dims(item.get("thumbnail"))
                        is_square = _ytm_is_square(tw, th)
                        if atv_only and mvt != "MUSIC_VIDEO_TYPE_ATV" and not (not mvt and is_square):
                            return
                        a = _ytm_parse_byline_artists(item.get("longBylineText") or item.get("shortBylineText"))
                        raw_t = _ytm_runs_text(item.get("title"))
                        if not atv_only:
                            if mvt == "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC" and not is_square:
                                return
                            if mvt != "MUSIC_VIDEO_TYPE_ATV" and is_reupload_title(a, raw_t):
                                return
                        t = _clean_ytm_title(a, raw_t)
                        dur_s = _parse_mmss(_ytm_runs_text(item.get("lengthText"))) or 0
                        v = item.get("videoId") or ""
                        if a and t and v != vid and not is_junk_recommendation(a, t, dur_s):
                            parsed.append(
                                CatalogTrack(
                                    ref=f"ytm:{v}",
                                    artist=a,
                                    title=t,
                                    duration_s=dur_s,
                                    cover_url=cover_url,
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
            if len(parsed) >= 3 or prefix == "RDAMVM":
                tracks = parsed
                break
        except Exception as e:
            log.debug("ytm_radio_with_context(%r, %r, %s) failed: %r", artist, title, prefix, e)

    return {"tracks": tracks, "related_browse_id": related_browse_id, "seed_vid": vid}


async def ytm_related_tracks_and_artists(
    browse_id: str,
    *,
    track_limit: int = 20,
    artist_limit: int = 10,
) -> tuple[list[CatalogTrack], list[str]]:
    """Fetch YTM Watch Next 'Похожие' tab ('Similar tracks' + 'Similar artists')."""
    if not browse_id:
        return [], []
    try:
        r = await request_with_retry(
            http_hub.proxied,
            "POST",
            YTM_BROWSE_URL,
            json={"context": YTM_CONTEXT, "browseId": browse_id},
            retries=1,
            timeout=6.0,
        )
        if r.status_code != 200:
            return [], []
        data = r.json()
        sections = (
            (data.get("contents") or {})
            .get("sectionListRenderer", {})
            .get("contents", [])
        )
        tracks: list[CatalogTrack] = []
        artists: list[str] = []
        for sec in sections:
            shelf = sec.get("musicCarouselShelfRenderer") or {}
            if not shelf:
                continue
            for item_wrap in shelf.get("contents") or []:
                li = item_wrap.get("musicResponsiveListItemRenderer")
                if isinstance(li, dict) and len(tracks) < track_limit:
                    mvt = _ytm_list_music_video_type(li)
                    if mvt in _YTM_BLOCKED_VIDEO_TYPES:
                        continue
                    cols = li.get("flexColumns") or []
                    a = _ytm_parse_byline_artists((cols[1].get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text")) if len(cols) > 1 else ""
                    raw_t = _ytm_runs_text((cols[0].get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text")) if len(cols) > 0 else ""
                    if mvt != "MUSIC_VIDEO_TYPE_ATV" and is_reupload_title(a, raw_t):
                        continue
                    t = _clean_ytm_title(a, raw_t)
                    vid = (li.get("playlistItemData") or {}).get("videoId") or ""
                    thumb = _ytm_best_thumb(((li.get("thumbnail") or {}).get("musicThumbnailRenderer") or {}).get("thumbnail"))
                    if a and t and vid and not is_junk_recommendation(a, t, 0):
                        tracks.append(
                            CatalogTrack(
                                ref=f"ytm:{vid}",
                                artist=a,
                                title=t,
                                cover_url=thumb,
                                source="ytm_related",
                            )
                        )
                    continue
                two = item_wrap.get("musicTwoRowItemRenderer")
                if isinstance(two, dict) and len(artists) < artist_limit:
                    nav_bid = (((two.get("navigationEndpoint") or {}).get("browseEndpoint") or {}).get("browseId")) or ""
                    name = _ytm_runs_text(two.get("title")).strip()
                    if name and (not nav_bid or nav_bid.startswith("UC")):
                        artists.append(name)
        return tracks, artists
    except Exception as e:
        log.debug("ytm_related_tracks_and_artists(%s) failed: %r", browse_id, e)
        return [], []


async def ytm_radio(artist: str, title: str, limit: int = 15) -> list[CatalogTrack]:
    """Fetch YouTube Music radio queue (`RDAMVM<vid>`) for a seed track."""
    res = await ytm_radio_with_context(artist, title, limit=limit)
    return res["tracks"]
