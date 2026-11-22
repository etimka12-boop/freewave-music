"""Taste profile, adaptive My Wave v2, Daily Mix, Blend, and New Releases recommendation engine."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from bot.catalog import (
    CatalogTrack,
    ReleaseInfo,
    deezer_artist_radio,
    deezer_artist_recent_releases,
    deezer_artist_top,
    deezer_search_artist_id,
    lastfm_similar_artists,
    lastfm_similar_tracks,
    lastfm_top_tags,
    ytm_radio,
)
from bot.db import Database
from bot.matching import artist_key, extract_artist_keys, fingerprint, is_junk_recommendation, track_identity_keys

log = logging.getLogger(__name__)

# v2 weights: wave_hit is 0.0 so unrated impressions never poison taste!
EVENT_WEIGHTS: dict[str, float] = {
    "like": 4.0,
    "unlike": -2.0,
    "play": 1.2,
    "import": 1.0,
    "wave_hit": 0.0,
    "dislike": -7.5,
}

HALF_LIFE_DAYS = 35.0
ALGO_VERSION = 3

# In-memory cache of canonical identity keys across all user playlists, invalidated by DB signature
_PLAYLIST_KEYS_CACHE: dict[tuple[str, int], tuple[tuple[int, int, int], frozenset[str]]] = {}
_PLAYLIST_KEYS_CACHE_MAX = 128


async def _load_user_library_keys(db: Database, user_id: int) -> frozenset[str]:
    """Return canonical identity keys for every track in all user playlists (cached by DB signature)."""
    sig = await db.get_user_playlist_signature(user_id)
    if sig[0] == 0:
        return frozenset()
    cache_key = (str(db.path), user_id)
    cached = _PLAYLIST_KEYS_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    rows = await db.get_user_playlist_tracks(user_id)
    keys: set[str] = set()
    for artist, title in rows:
        keys.update(track_identity_keys(artist, title))
    frozen = frozenset(keys)
    if len(_PLAYLIST_KEYS_CACHE) >= _PLAYLIST_KEYS_CACHE_MAX and cache_key not in _PLAYLIST_KEYS_CACHE:
        _PLAYLIST_KEYS_CACHE.pop(next(iter(_PLAYLIST_KEYS_CACHE)), None)
    _PLAYLIST_KEYS_CACHE[cache_key] = (sig, frozen)
    return frozen


def _max_familiar_slots(count: int, ratio: float | None) -> int:
    if ratio is None:
        return count
    if ratio <= 0.0:
        return 0
    return int(count * ratio + 1e-9)

# Broad umbrella/noise tags excluded from positive/negative style affinity scoring
_GENERIC_TAGS: frozenset[str] = frozenset(
    {
        "rap",
        "hip-hop",
        "hip hop",
        "russian",
        "russian rap",
        "music",
        "pop",
        "rock",
        "electronic",
        "indie",
        "alternative",
        "govno",
        "seen live",
        "favorites",
        "favourite",
        "male vocalists",
        "female vocalists",
        "singer-songwriter",
        "all",
        "under 2000 listeners",
        "american",
        "usa",
        "uk",
        "2020s",
        "2010s",
    }
)


@dataclass
class TasteProfile:
    user_id: int
    likes_count: int = 0
    imports_count: int = 0
    dislikes_count: int = 0
    track_scores: dict[str, float] = field(default_factory=dict)
    track_meta: dict[str, tuple[str, str, str]] = field(default_factory=dict)  # fp -> (artist, title, catalog_ref)
    artist_scores: dict[str, float] = field(default_factory=dict)  # artist_key -> score
    artist_display: dict[str, str] = field(default_factory=dict)  # artist_key -> display name
    disliked_fps: set[str] = field(default_factory=set)
    disliked_keys: set[str] = field(default_factory=set)
    disliked_artists: set[str] = field(default_factory=set)
    disliked_artist_names: list[str] = field(default_factory=list)
    known_fps: set[str] = field(default_factory=set)  # explicitly liked / played / imported
    known_keys: set[str] = field(default_factory=set)  # canonical keys incl. all user playlists
    wave_shown_fps: set[str] = field(default_factory=set)
    recent_wave_keys: set[str] = field(default_factory=set)  # shown in Wave within last 48h
    recent_like_keys: set[str] = field(default_factory=set)  # liked within last 24h
    liked_fps: set[str] = field(default_factory=set)
    liked_artists: set[str] = field(default_factory=set)
    recent_likes: list[tuple[str, str, str, int]] = field(default_factory=list)  # newest first: (artist, title, ref, ts)
    last_feedback_ts: int = 0
    last_like_ts: int = 0
    artist_positives: Counter[str] = field(default_factory=Counter)
    artist_dislikes: Counter[str] = field(default_factory=Counter)
    artist_wave_shown: Counter[str] = field(default_factory=Counter)
    artist_wave_liked: Counter[str] = field(default_factory=Counter)
    source_weights: dict[str, float] = field(default_factory=dict)
    seed_quality: dict[str, float] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not any(v > 0 for v in self.track_scores.values())

    def is_known_track(self, artist: str, title: str, fp: str = "") -> bool:
        """True if track is already liked, played, imported, or saved in any of the user's playlists."""
        if fp and fp in self.known_fps:
            return True
        if not self.known_keys:
            return False
        return bool(track_identity_keys(artist, title) & self.known_keys)

    def is_track_disliked(self, artist: str, title: str, fp: str = "") -> bool:
        if fp and fp in self.disliked_fps:
            return True
        if not self.disliked_keys:
            return False
        return bool(track_identity_keys(artist, title) & self.disliked_keys)

    def is_artist_blocked(self, artist: str) -> bool:
        keys = extract_artist_keys(artist)
        if not keys:
            ak = artist_key(artist)
            return bool(ak and ak in self.disliked_artists)
        return any(k in self.disliked_artists for k in keys)

    def exposure_penalty(self, artist: str) -> float:
        """Soft penalty when Wave repeatedly showed an unknown artist and user never liked them."""
        keys = extract_artist_keys(artist) or ([artist_key(artist)] if artist_key(artist) else [])
        worst = 0.0
        for ak in keys:
            if ak in self.liked_artists or self.artist_positives[ak] > 0:
                continue
            shown = self.artist_wave_shown[ak]
            if shown >= 4 and self.artist_wave_liked[ak] == 0:
                worst = min(worst, -1.35)
            elif shown >= 2 and self.artist_wave_liked[ak] == 0:
                worst = min(worst, -min(0.85, 0.28 * (shown - 1)))
        return worst

    def top_tracks(self, limit: int = 12) -> list[tuple[str, str, str, float]]:
        ranked = sorted(
            (
                (fp, sc)
                for fp, sc in self.track_scores.items()
                if sc > 0 and fp not in self.disliked_fps and fp in self.known_fps
            ),
            key=lambda x: x[1],
            reverse=True,
        )
        out = []
        artist_cnt: Counter[str] = Counter()
        for fp, sc in ranked:
            a, t, ref = self.track_meta[fp]
            if self.is_artist_blocked(a):
                continue
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if artist_cnt[ak] >= 2:
                continue
            artist_cnt[ak] += 1
            out.append((a, t, ref, sc))
            if len(out) >= limit:
                break
        return out

    def top_artists(self, limit: int = 20) -> list[str]:
        ranked = sorted(
            ((ak, sc) for ak, sc in self.artist_scores.items() if sc > 0 and ak not in self.disliked_artists),
            key=lambda x: x[1],
            reverse=True,
        )
        return [self.artist_display[ak] for ak, _ in ranked[:limit] if ak in self.artist_display]


@dataclass
class _AffinityModel:
    pos_neighbors: dict[str, float] = field(default_factory=dict)
    neg_neighbors: dict[str, float] = field(default_factory=dict)
    tag_affinity: dict[str, float] = field(default_factory=dict)


def _compute_feedback_multipliers(
    events: list[dict[str, Any]],
    rec_meta: dict[str, tuple[list[str], list[str], int]],
) -> tuple[dict[str, float], dict[str, float]]:
    """Online Bayesian Beta(3, 3) reliability multipliers for discovery sources and seed artists."""
    src_pos: Counter[str] = Counter()
    src_neg: Counter[str] = Counter()
    seed_pos: Counter[str] = Counter()
    seed_neg: Counter[str] = Counter()

    # Use latest vote & its timestamp per fingerprint to avoid double-counting toggles or pre-existing likes
    latest_vote: dict[str, tuple[str, int]] = {}
    for ev in reversed(events):
        k = ev["kind"]
        if k in ("like", "unlike", "dislike"):
            latest_vote[ev["fingerprint"]] = (k, int(ev["ts"] or 0))

    for fp, (vote, vote_ts) in latest_vote.items():
        if vote not in ("like", "dislike") or fp not in rec_meta:
            continue
        sources, seed_artists, rec_ts = rec_meta[fp]
        # Only count feedback that happened when/after the recommendation was delivered
        if vote_ts < rec_ts - 2:
            continue
        for src in sources:
            if src == "favorites":
                continue
            if vote == "like":
                src_pos[src] += 1
            else:
                src_neg[src] += 1
        for sa in seed_artists:
            if vote == "like":
                seed_pos[sa] += 1
            else:
                seed_neg[sa] += 1

    src_mult: dict[str, float] = {}
    for src in set(src_pos) | set(src_neg):
        rate = (src_pos[src] + 3.0) / (src_pos[src] + src_neg[src] + 6.0)  # 0.5 prior
        src_mult[src] = max(0.45, min(1.45, rate / 0.5))

    seed_qual: dict[str, float] = {}
    for sa in set(seed_pos) | set(seed_neg):
        rate = (seed_pos[sa] + 2.5) / (seed_pos[sa] + seed_neg[sa] + 5.0)
        seed_qual[sa] = max(0.35, min(1.45, rate / 0.5))

    return src_mult, seed_qual


async def build_taste_profile(db: Database, user_id: int) -> TasteProfile:
    events, rec_meta, library_keys = await asyncio.gather(
        db.get_user_events(user_id, limit=2500),
        db.get_wave_rec_meta_map(user_id, limit=600),
        _load_user_library_keys(db, user_id),
    )
    now = time.time()
    prof = TasteProfile(user_id=user_id)
    prof.known_keys.update(library_keys)

    liked_state: dict[str, bool] = {}
    liked_ts: dict[str, int] = {}
    disliked_artist_order: list[tuple[int, str, str]] = []  # (ts, ak, display)

    # Events are returned newest-first; iterate chronologically for exact state transitions
    for ev in reversed(events):
        fp = ev["fingerprint"]
        artist = ev["artist"]
        title = ev["title"]
        kind = ev["kind"]
        ts = int(ev["ts"] or 0)
        eks = extract_artist_keys(artist)
        primary_ak = eks[0] if eks else artist_key(artist)
        age_days = max(0.0, (now - ts) / 86400.0)
        decay = 0.5 ** (age_days / HALF_LIFE_DAYS)
        id_keys = track_identity_keys(artist, title)

        prof.track_meta[fp] = (artist, title, ev.get("catalog_ref") or "")
        # Save clean display name for primary artist (split multi-artist names when needed)
        if primary_ak and primary_ak not in prof.artist_display:
            first_disp = artist.split(",")[0].split(" и ")[0].split(" feat")[0].strip() or artist
            prof.artist_display[primary_ak] = first_disp

        if kind == "like":
            liked_state[fp] = True
            liked_ts[fp] = ts
            prof.known_fps.add(fp)
            prof.known_keys.update(id_keys)
            prof.disliked_fps.discard(fp)
            prof.disliked_keys.difference_update(id_keys)
            prof.last_feedback_ts = max(prof.last_feedback_ts, ts)
            prof.last_like_ts = max(prof.last_like_ts, ts)
            if (now - ts) < 24 * 3600:
                prof.recent_like_keys.update(id_keys)
            for ak in eks:
                prof.artist_positives[ak] += 1
                prof.artist_wave_liked[ak] += 1
        elif kind == "unlike":
            liked_state[fp] = False
            prof.last_feedback_ts = max(prof.last_feedback_ts, ts)
        elif kind == "dislike":
            liked_state[fp] = False
            prof.disliked_fps.add(fp)
            prof.disliked_keys.update(id_keys)
            prof.dislikes_count += 1
            prof.last_feedback_ts = max(prof.last_feedback_ts, ts)
            if primary_ak:
                prof.artist_dislikes[primary_ak] += 1
                disliked_artist_order.append((ts, primary_ak, prof.artist_display.get(primary_ak, artist)))
            for co_ak in eks[1:]:
                prof.artist_dislikes[co_ak] += 1
        elif kind == "import":
            prof.imports_count += 1
            prof.known_fps.add(fp)
            prof.known_keys.update(id_keys)
            for ak in eks:
                prof.artist_positives[ak] += 1
        elif kind == "play":
            prof.known_fps.add(fp)
            prof.known_keys.update(id_keys)
            for ak in eks:
                prof.artist_positives[ak] += 1
        elif kind == "wave_hit":
            prof.wave_shown_fps.add(fp)
            if (now - ts) < 48 * 3600:
                prof.recent_wave_keys.update(id_keys)
            if primary_ak:
                prof.artist_wave_shown[primary_ak] += 1

        w = EVENT_WEIGHTS.get(kind, 0.0) * decay
        # Extra short-term mood boost for recent explicit likes (last ~72h)
        if kind == "like":
            age_h = max(0.0, (now - ts) / 3600.0)
            if age_h < 96.0:
                w += 2.2 * math.exp(-age_h / 36.0)

        if w != 0.0:
            prof.track_scores[fp] = prof.track_scores.get(fp, 0.0) + w
            for idx_a, ak in enumerate(eks):
                share = 0.70 if idx_a == 0 else 0.40
                prof.artist_scores[ak] = prof.artist_scores.get(ak, 0.0) + w * share

    # Finalize active likes & recent_likes (newest first)
    active_likes = [fp for fp, is_on in liked_state.items() if is_on and fp not in prof.disliked_fps]
    prof.liked_fps = set(active_likes)
    prof.likes_count = len(active_likes)
    for fp in active_likes:
        a, _, _ = prof.track_meta[fp]
        for ak in extract_artist_keys(a):
            prof.liked_artists.add(ak)

    recent_like_rows: list[tuple[str, str, str, int]] = []
    for fp in sorted(active_likes, key=lambda f: liked_ts.get(f, 0), reverse=True):
        a, t, ref = prof.track_meta[fp]
        recent_like_rows.append((a, t, ref, liked_ts.get(fp, 0)))
    prof.recent_likes = recent_like_rows[:30]

    # Logarithmic saturation so bulk imports don't drown explicit likes
    for fp, sc in list(prof.track_scores.items()):
        if sc > 3.5:
            prof.track_scores[fp] = 3.5 + 2.2 * math.log1p((sc - 3.5) / 2.2)
    for ak, sc in list(prof.artist_scores.items()):
        if sc > 5.0:
            prof.artist_scores[ak] = 5.0 + 2.5 * math.log1p((sc - 5.0) / 2.5)

    # Smart artist ban:
    # - Unknown artist (no likes/imports/plays): 1 dislike bans immediately!
    # - Known imported artist without active likes: 2 dislikes ban.
    # - Artist with active likes: 3 dislikes ban.
    for ak, cnt in prof.artist_dislikes.items():
        if cnt >= 1 and prof.artist_positives[ak] == 0 and ak not in prof.liked_artists:
            prof.disliked_artists.add(ak)
        elif cnt >= 2 and ak not in prof.liked_artists:
            prof.disliked_artists.add(ak)
        elif cnt >= 3:
            prof.disliked_artists.add(ak)

    # Unique disliked artist names (newest first) for Anti-Taste neighbor/tag clustering
    seen_da: set[str] = set()
    for _, ak, disp in sorted(disliked_artist_order, key=lambda x: x[0], reverse=True):
        if ak not in seen_da and ak not in prof.liked_artists:
            seen_da.add(ak)
            prof.disliked_artist_names.append(disp)
            if len(prof.disliked_artist_names) >= 14:
                break

    prof.source_weights, prof.seed_quality = _compute_feedback_multipliers(events, rec_meta)
    return prof


# --- Cached artist metadata (tags, similar artists, Deezer ID) ---


async def _ensure_artist_meta(
    db: Database | None,
    artist_names: list[str],
    *,
    fetch_deezer: bool = False,
    max_fetch: int = 10,
) -> dict[str, dict[str, Any]]:
    """Fetch artist tags / similar artists / Deezer ID with 30-day SQLite caching."""
    key_to_name: dict[str, str] = {}
    for raw in artist_names:
        if not raw:
            continue
        first = raw.split(",")[0].split(" и ")[0].split(" feat")[0].strip() or raw.strip()
        ak = (extract_artist_keys(first) or [artist_key(first)])[0]
        if ak and ak not in key_to_name:
            key_to_name[ak] = first

    if not key_to_name:
        return {}

    cached: dict[str, dict[str, Any]] = {}
    if db is not None:
        cached = await db.get_artist_meta_bulk(list(key_to_name.keys()), max_age_days=30)

    missing: list[tuple[str, str]] = []
    for ak, name in key_to_name.items():
        rec = cached.get(ak)
        if rec is None or (fetch_deezer and not rec.get("deezer_id")):
            missing.append((ak, name))

    if missing and max_fetch > 0:
        sem = asyncio.Semaphore(6)

        async def _fetch_one(ak: str, name: str) -> tuple[str, dict[str, Any]]:
            async with sem:
                existing = cached.get(ak)
                if existing and fetch_deezer and not existing.get("deezer_id"):
                    dz = await deezer_search_artist_id(name)
                    dz_id = dz[0] if dz else ""
                    rec = {
                        "artist_key": ak,
                        "display_name": name,
                        "tags": existing.get("tags", []),
                        "similar": existing.get("similar", []),
                        "deezer_id": dz_id,
                    }
                else:
                    coros: list[Any] = [lastfm_top_tags(name, limit=6), lastfm_similar_artists(name, limit=8)]
                    if fetch_deezer:
                        coros.append(deezer_search_artist_id(name))
                    res = await asyncio.gather(*coros, return_exceptions=True)
                    tags = res[0] if isinstance(res[0], list) else []
                    sims = res[1] if isinstance(res[1], list) else []
                    dz_id = ""
                    if fetch_deezer and len(res) > 2 and isinstance(res[2], tuple) and res[2]:
                        dz_id = res[2][0]
                    rec = {
                        "artist_key": ak,
                        "display_name": name,
                        "tags": tags,
                        "similar": sims,
                        "deezer_id": dz_id,
                    }
                if db is not None:
                    try:
                        await db.save_artist_meta(
                            artist_key=ak,
                            display_name=rec["display_name"],
                            tags=rec["tags"],
                            similar=rec["similar"],
                            deezer_id=rec["deezer_id"],
                        )
                    except Exception as e:
                        log.debug("save_artist_meta(%s) failed: %r", ak, e)
                return ak, rec

        fetched = await asyncio.gather(*(_fetch_one(ak, n) for ak, n in missing[:max_fetch]), return_exceptions=True)
        for item in fetched:
            if isinstance(item, tuple):
                cached[item[0]] = item[1]

    return cached


async def get_profile_tags(prof: TasteProfile, limit: int = 5, *, db: Database | None = None) -> list[str]:
    artists = prof.top_artists(6)
    if not artists:
        return []
    meta = await _ensure_artist_meta(db, artists, fetch_deezer=False, max_fetch=6)
    cnt: Counter[str] = Counter()
    for a in artists:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        for tg in (meta.get(ak) or {}).get("tags", [])[:4]:
            cnt[tg] += 1
    return [tg for tg, _ in cnt.most_common(limit)]


async def _build_affinity_model(
    db: Database,
    prof: TasteProfile,
) -> tuple[_AffinityModel, dict[str, dict[str, Any]]]:
    """Build positive/negative neighbor graph & specific-tag affinity from cached artist metadata."""
    # Positive anchors: prioritize recent likes + top artists
    pos_names: list[str] = []
    seen_pos: set[str] = set()
    for a, _, _, _ in prof.recent_likes[:8]:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        if ak and ak not in seen_pos and ak not in prof.disliked_artists:
            seen_pos.add(ak)
            pos_names.append(a.split(",")[0].split(" и ")[0].strip() or a)
    for a in prof.top_artists(10):
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        if ak and ak not in seen_pos:
            seen_pos.add(ak)
            pos_names.append(a)
        if len(pos_names) >= 12:
            break

    neg_names = list(prof.disliked_artist_names[:10])
    pos_meta, neg_meta = await asyncio.gather(
        _ensure_artist_meta(db, pos_names, fetch_deezer=False, max_fetch=10),
        _ensure_artist_meta(db, neg_names, fetch_deezer=False, max_fetch=10),
    )
    meta_map = {**pos_meta, **neg_meta}

    aff = _AffinityModel()
    pos_tag_w: Counter[str] = Counter()
    neg_tag_w: Counter[str] = Counter()

    for idx, name in enumerate(pos_names):
        ak = (extract_artist_keys(name) or [artist_key(name)])[0]
        rec = meta_map.get(ak)
        if not rec:
            continue
        w = 1.25 if ak in prof.liked_artists else max(0.55, 1.0 - idx * 0.05)
        for s_idx, sim in enumerate(rec.get("similar") or []):
            sak = (extract_artist_keys(sim) or [artist_key(sim)])[0]
            if sak and sak not in prof.disliked_artists:
                aff.pos_neighbors[sak] = aff.pos_neighbors.get(sak, 0.0) + w * max(0.4, 1.0 - s_idx * 0.08)
        for tg in rec.get("tags") or []:
            tgl = tg.lower().strip()
            if tgl and tgl not in _GENERIC_TAGS:
                pos_tag_w[tgl] += w

    for idx, name in enumerate(neg_names):
        ak = (extract_artist_keys(name) or [artist_key(name)])[0]
        rec = meta_map.get(ak)
        if not rec:
            continue
        # Recent dislikes carry stronger anti-cluster signal
        w = max(0.65, 1.3 - idx * 0.06)
        for s_idx, sim in enumerate(rec.get("similar") or []):
            sak = (extract_artist_keys(sim) or [artist_key(sim)])[0]
            if sak and sak not in prof.liked_artists:
                aff.neg_neighbors[sak] = aff.neg_neighbors.get(sak, 0.0) + w * max(0.45, 1.0 - s_idx * 0.07)
        for tg in rec.get("tags") or []:
            tgl = tg.lower().strip()
            if tgl and tgl not in _GENERIC_TAGS:
                neg_tag_w[tgl] += w

    for tg in set(pos_tag_w) | set(neg_tag_w):
        p_val = pos_tag_w[tg]
        n_val = neg_tag_w[tg] * 1.35
        raw = (p_val - n_val) / (p_val + n_val + 1.5)
        if abs(raw) >= 0.08:
            aff.tag_affinity[tg] = max(-1.0, min(1.0, raw))

    return aff, meta_map


def _score_candidate_affinity(
    artist: str,
    meta_map: dict[str, dict[str, Any]],
    aff: _AffinityModel,
    prof: TasteProfile,
) -> float:
    """Compute style, neighbor, negative-cluster, and exposure-fatigue adjustment for a candidate artist."""
    eks = extract_artist_keys(artist) or ([artist_key(artist)] if artist_key(artist) else [])
    if not eks:
        return 0.0

    delta = 0.0
    is_liked_art = any(k in prof.liked_artists for k in eks)
    is_known_pos = any(prof.artist_positives[k] > 0 for k in eks)

    if is_liked_art:
        delta += 0.22

    pos_n = max((aff.pos_neighbors.get(k, 0.0) for k in eks), default=0.0)
    neg_n = max((aff.neg_neighbors.get(k, 0.0) for k in eks), default=0.0)

    if pos_n > 0 and neg_n == 0:
        delta += min(0.45, 0.22 * pos_n)
    elif neg_n > 0 and not is_liked_art:
        if pos_n == 0 and not is_known_pos:
            # Pure toxic neighbor of a disliked artist (e.g. chanson/shanson cluster)
            delta -= min(0.95, 0.68 * neg_n)
        else:
            # Borderline artist connected to both liked & disliked clusters: balanced offset
            delta += min(0.28, 0.18 * pos_n) - min(0.45, 0.28 * neg_n)

    # Penalize known artists whose score went negative after a dislike
    min_art_sc = min((prof.artist_scores.get(k, 0.0) for k in eks), default=0.0)
    if min_art_sc < -1.0 and not is_liked_art:
        delta -= 0.60

    # Specific sub-genre tag alignment (if artist metadata is cached)
    primary_ak = eks[0]
    rec = meta_map.get(primary_ak)
    if rec and rec.get("tags") and aff.tag_affinity:
        matched = [aff.tag_affinity[tg.lower()] for tg in rec["tags"] if tg.lower() in aff.tag_affinity]
        if matched:
            avg_tag = sum(matched) / len(matched)
            delta += avg_tag * 0.42

    delta += prof.exposure_penalty(artist)
    return delta


def _rescore_pool(
    pool: list[dict[str, Any]],
    prof: TasteProfile,
    aff: _AffinityModel,
    meta_map: dict[str, dict[str, Any]],
    mode: str,
) -> list[dict[str, Any]]:
    """Idempotently recompute final score for every candidate in pool and sort descending."""
    cleaned: list[dict[str, Any]] = []
    for item in pool:
        fp = item["fp"]
        artist = item["artist"]
        title = item["title"]
        if prof.is_track_disliked(artist, title, fp) or prof.is_artist_blocked(artist):
            continue
        if is_junk_recommendation(artist, title, int(item.get("duration_s") or 0)):
            continue

        is_known = prof.is_known_track(artist, title, fp)
        item["familiar"] = is_known
        base = float(item.get("base_score", item.get("score", 0.5)))

        # Apply online Bayesian source multiplier dynamically
        srcs = item.get("sources") or []
        non_fav = [s for s in srcs if s != "favorites"]
        if non_fav:
            src_mult = sum(prof.source_weights.get(s, 1.0) for s in non_fav) / len(non_fav)
        else:
            src_mult = 1.0

        # Mode steering: prioritize fresh discoveries in balance/seed so known tracks stay a rare spice (<=1/10)
        mode_mult = 1.0
        if mode == "discovery" and is_known:
            mode_mult = 0.15
        elif mode in ("balance", "seed") and is_known:
            mode_mult = 0.65
        elif mode == "familiar" and not is_known:
            mode_mult = 0.35

        # Multi-source consensus bonus
        consensus = 0.18 * max(0, len(set(srcs)) - 1)
        aff_delta = _score_candidate_affinity(artist, meta_map, aff, prof)
        jitter = float(item.get("jitter", 0.0))

        # Soft cooldown penalty for tracks already served in Wave during the last 48h
        cooldown_penalty = 0.0
        if prof.recent_wave_keys and (track_identity_keys(artist, title) & prof.recent_wave_keys):
            cooldown_penalty = -0.80

        item["score"] = round(base * src_mult * mode_mult + consensus + aff_delta + jitter + cooldown_penalty, 4)
        cleaned.append(item)

    cleaned.sort(key=lambda x: x["score"], reverse=True)
    return cleaned


def _select_wave_seeds(prof: TasteProfile, *, count: int = 5) -> list[tuple[str, str]]:
    """Select diverse seeds: prioritize recent explicit likes + high-quality top tracks."""
    seeds: list[tuple[str, str]] = []
    used_artists: set[str] = set()

    # 1. Up to 3 seeds from explicit recent likes (most recent like is anchored first, others sampled)
    like_pool = [
        (a, t, ts)
        for a, t, _, ts in prof.recent_likes
        if not prof.is_artist_blocked(a) and not is_junk_recommendation(a, t)
    ]
    if like_pool:
        # Anchor freshest like from last 72h, shuffle remaining recent likes for variety
        now = time.time()
        head = like_pool[:1] if (now - like_pool[0][2]) < 72 * 3600 else []
        rest = like_pool[len(head) : 14]
        random.shuffle(rest)
        for a, t, _ in head + rest:
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if not ak or ak in used_artists:
                continue
            used_artists.add(ak)
            seeds.append((a.split(",")[0].split(" и ")[0].strip() or a, t))
            if len(seeds) >= min(3, count):
                break

    # 2. Fill remaining slots with quality-weighted top tracks (avoiding low-quality noisy seeds)
    candidates = prof.top_tracks(18)
    weighted: list[tuple[float, str, str, str]] = []
    for a, t, _, sc in candidates:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        if not ak or ak in used_artists or is_junk_recommendation(a, t):
            continue
        qual = prof.seed_quality.get(ak, 1.0)
        weighted.append((max(0.1, sc * qual) * random.uniform(0.65, 1.35), ak, a, t))
    weighted.sort(key=lambda x: x[0], reverse=True)
    for _, ak, a, t in weighted:
        if ak in used_artists:
            continue
        used_artists.add(ak)
        seeds.append((a.split(",")[0].split(" и ")[0].strip() or a, t))
        if len(seeds) >= count:
            break

    return seeds


async def _gather_candidates(
    db: Database,
    seeds: list[tuple[str, str]],
    top_artists: list[str],
    prof: TasteProfile,
    aff: _AffinityModel,
    meta_map: dict[str, dict[str, Any]],
    *,
    mode: str = "balance",
    light_boost_only: bool = False,
) -> list[dict[str, Any]]:
    """Query Last.fm, Deezer (deep cuts + radio + similar artists), and filtered YTM Radio in parallel."""
    tasks: list[Any] = []
    source_meta: list[tuple[str, float, str]] = []  # (src_name, base_weight, seed_artist_key)

    # 1. Last.fm similar tracks (cleanest cross-catalog source)
    for artist, title in seeds[:5]:
        sak = (extract_artist_keys(artist) or [artist_key(artist)])[0]
        tasks.append(lastfm_similar_tracks(artist, title, limit=12))
        source_meta.append(("lastfm_similar", 1.20, sak))

    # 2. YTM Radio (capped to top 3 seeds & filtered heavily so it never overwhelms pool)
    ytm_limit = 2 if light_boost_only else 3
    for artist, title in seeds[:ytm_limit]:
        sak = (extract_artist_keys(artist) or [artist_key(artist)])[0]
        tasks.append(ytm_radio(artist, title, limit=10))
        source_meta.append(("ytm_radio", 0.85, sak))

    if not light_boost_only:
        # Build priority artist list: recent liked artists first, then top artists
        prio_artists: list[str] = []
        seen_pa: set[str] = set()
        for a, _, _, _ in prof.recent_likes[:8]:
            first = a.split(",")[0].split(" и ")[0].strip() or a
            ak = (extract_artist_keys(first) or [artist_key(first)])[0]
            if ak and ak not in seen_pa and ak not in prof.disliked_artists:
                seen_pa.add(ak)
                prio_artists.append(first)
        for a in top_artists[:8]:
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if ak and ak not in seen_pa and ak not in prof.disliked_artists:
                seen_pa.add(ak)
                prio_artists.append(a)

        # Ensure cached Deezer IDs + similar artists for priority artists
        prio_meta = await _ensure_artist_meta(db, prio_artists[:7], fetch_deezer=True, max_fetch=6)
        meta_map.update(prio_meta)

        # 3. Liked / favorite artists' unheard top tracks ("Deep Cuts" — very low dislike rate!)
        if mode in ("balance", "familiar"):
            deep_cnt = 0
            for a in prio_artists[:7]:
                ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                dz_id = (meta_map.get(ak) or {}).get("deezer_id") or ""
                if dz_id:
                    tasks.append(deezer_artist_top(dz_id, limit=15))
                    source_meta.append(("liked_artist_top", 1.15, ak))
                    deep_cnt += 1
                    if deep_cnt >= 5:
                        break

        # 4. Deezer artist radio for top 3 artists
        radio_cnt = 0
        for a in prio_artists[:6]:
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            dz_id = (meta_map.get(ak) or {}).get("deezer_id") or ""
            if dz_id:
                tasks.append(deezer_artist_radio(dz_id, limit=15))
                source_meta.append(("deezer_radio", 0.95, ak))
                radio_cnt += 1
                if radio_cnt >= 3:
                    break

        # 5. Similar artists discovery (prioritizing neighbors of liked artists, excluding negative clusters)
        if mode in ("balance", "discovery") and prio_artists:
            sim_candidates: list[tuple[str, str]] = []  # (sim_name, seed_ak)
            seen_sim = set(seen_pa) | set(prof.disliked_artists)
            for a in prio_artists[:5]:
                ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                for sim_name in (meta_map.get(ak) or {}).get("similar", [])[:6]:
                    sak = (extract_artist_keys(sim_name) or [artist_key(sim_name)])[0]
                    if not sak or sak in seen_sim:
                        continue
                    # Skip pure negative neighbors before even hitting Deezer
                    if aff.neg_neighbors.get(sak, 0.0) > 0 and aff.pos_neighbors.get(sak, 0.0) == 0:
                        continue
                    seen_sim.add(sak)
                    sim_candidates.append((sim_name, ak))
                    if len(sim_candidates) >= 8:
                        break
                if len(sim_candidates) >= 8:
                    break

            if sim_candidates:
                sim_meta = await _ensure_artist_meta(
                    db, [n for n, _ in sim_candidates], fetch_deezer=True, max_fetch=8
                )
                meta_map.update(sim_meta)
                for sim_name, seed_ak in sim_candidates:
                    sak = (extract_artist_keys(sim_name) or [artist_key(sim_name)])[0]
                    dz_id = (meta_map.get(sak) or {}).get("deezer_id") or ""
                    if dz_id:
                        tasks.append(deezer_artist_top(dz_id, limit=10))
                        source_meta.append(("similar_artist_top", 1.05, seed_ak))

    fetched = await asyncio.gather(*tasks, return_exceptions=True)

    # Aggregate & deduplicate candidates by canonical identity keys (merges collab variants too)
    pool_map: dict[str, dict[str, Any]] = {}
    key_to_fp: dict[str, str] = {}
    for (src_name, weight, seed_ak), res in zip(source_meta, fetched, strict=False):
        if not isinstance(res, list):
            continue
        seed_mult = prof.seed_quality.get(seed_ak, 1.0) if seed_ak else 1.0
        for idx, tr in enumerate(res):
            if not isinstance(tr, CatalogTrack):
                continue
            if is_junk_recommendation(tr.artist, tr.title, tr.duration_s):
                continue
            fp = fingerprint(tr.artist, tr.title)
            if not fp or prof.is_track_disliked(tr.artist, tr.title, fp) or prof.is_artist_blocked(tr.artist):
                continue

            id_keys = track_identity_keys(tr.artist, tr.title)
            is_known = prof.is_known_track(tr.artist, tr.title, fp)
            # For liked_artist_top, focus strictly on unheard tracks of liked artists
            if src_name == "liked_artist_top" and is_known:
                continue

            rank_bonus = max(0.32, 1.0 - idx * 0.045)
            score_add = weight * seed_mult * rank_bonus

            canon_fp = next((key_to_fp[k] for k in id_keys if k in key_to_fp), fp)
            if canon_fp not in pool_map:
                pool_map[canon_fp] = {
                    "v": ALGO_VERSION,
                    "fp": canon_fp,
                    "artist": tr.artist,
                    "title": tr.title,
                    "album": tr.album,
                    "duration_s": tr.duration_s,
                    "cover_url": tr.cover_url,
                    "catalog_ref": tr.ref,
                    "familiar": is_known,
                    "base_score": round(score_add, 4),
                    "jitter": round(random.uniform(0.0, 0.14), 4),
                    "score": round(score_add, 4),
                    "sources": [src_name],
                    "seed_artists": [seed_ak] if seed_ak else [],
                }
            else:
                entry = pool_map[canon_fp]
                entry["familiar"] = bool(entry["familiar"] or is_known)
                entry["base_score"] = round(float(entry["base_score"]) + score_add * 0.65, 4)
                if src_name not in entry["sources"]:
                    entry["sources"].append(src_name)
                if seed_ak and seed_ak not in entry["seed_artists"]:
                    entry["seed_artists"].append(seed_ak)
                if tr.cover_url and not entry["cover_url"]:
                    entry["cover_url"] = tr.cover_url
                if tr.duration_s and not entry["duration_s"]:
                    entry["duration_s"] = tr.duration_s
            for k in id_keys:
                key_to_fp.setdefault(k, canon_fp)

    # Inject familiar favorites: generous in "familiar" mode, sparse & non-recent in "balance" (capped <=1/10 at pick)
    if not light_boost_only and mode in ("balance", "familiar"):
        fav_candidates = prof.top_tracks(24 if mode == "familiar" else 30)
        if mode == "balance":
            random.shuffle(fav_candidates)
        injected = 0
        fav_cap = 24 if mode == "familiar" else 10
        for a, t, ref, sc in fav_candidates:
            fp = fingerprint(a, t)
            if prof.is_track_disliked(a, t, fp) or prof.is_artist_blocked(a) or is_junk_recommendation(a, t):
                continue
            id_keys = track_identity_keys(a, t)
            # In balance mode, skip tracks the user just liked (<24h) or just heard in Wave (<48h)
            if mode == "balance" and (
                (prof.recent_like_keys and (id_keys & prof.recent_like_keys))
                or (prof.recent_wave_keys and (id_keys & prof.recent_wave_keys))
            ):
                continue
            boost = sc * (0.45 if mode == "familiar" else 0.15)
            canon_fp = next((key_to_fp[k] for k in id_keys if k in key_to_fp), fp)
            if canon_fp not in pool_map:
                pool_map[canon_fp] = {
                    "v": ALGO_VERSION,
                    "fp": canon_fp,
                    "artist": a,
                    "title": t,
                    "album": "",
                    "duration_s": 0,
                    "cover_url": "",
                    "catalog_ref": ref,
                    "familiar": True,
                    "base_score": round(boost, 4),
                    "jitter": round(random.uniform(0.0, 0.16), 4),
                    "score": round(boost, 4),
                    "sources": ["favorites"],
                    "seed_artists": [],
                }
                for k in id_keys:
                    key_to_fp.setdefault(k, canon_fp)
                injected += 1
            else:
                pool_map[canon_fp]["familiar"] = True
                pool_map[canon_fp]["base_score"] = round(float(pool_map[canon_fp]["base_score"]) + boost * 0.35, 4)
            if injected >= fav_cap:
                break

    # Enrich top uncached candidate artists (fast, bounded to max 6 API fetches) for tag affinity scoring
    pre_sorted = sorted(pool_map.values(), key=lambda x: x["base_score"], reverse=True)
    top_cand_artists = [c["artist"] for c in pre_sorted[:24]]
    cand_meta = await _ensure_artist_meta(db, top_cand_artists, fetch_deezer=False, max_fetch=6)
    meta_map.update(cand_meta)

    return _rescore_pool(list(pool_map.values()), prof, aff, meta_map, mode)


def _expand_shown_keys(shown_fps: set[str], pool: list[dict[str, Any]], prof: TasteProfile) -> set[str]:
    """Expand shown fingerprints into canonical identity keys so collab variants are not repeated."""
    keys = set(shown_fps)
    for fp in shown_fps:
        meta = prof.track_meta.get(fp)
        if meta:
            keys.update(track_identity_keys(meta[0], meta[1]))
    for item in pool:
        if item.get("fp") in shown_fps:
            keys.update(track_identity_keys(item["artist"], item["title"]))
    return keys


def _item_in_keys(item: dict[str, Any], key_set: set[str]) -> bool:
    fp = item.get("fp", "")
    if fp and fp in key_set:
        return True
    return bool(track_identity_keys(item["artist"], item["title"]) & key_set)


def _pick_diverse(
    pool: list[dict[str, Any]],
    *,
    count: int,
    shown_fps: set[str],
    prof: TasteProfile,
    max_per_artist: int = 1,
    familiar_target_ratio: float | None = None,
) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    chosen_keys = _expand_shown_keys(shown_fps, pool, prof)
    artist_counts: Counter[str] = Counter()
    fam_count = 0
    max_fam = _max_familiar_slots(count, familiar_target_ratio)

    def _is_fam(item: dict[str, Any]) -> bool:
        return bool(item.get("familiar")) or prof.is_known_track(item["artist"], item["title"], item.get("fp", ""))

    def _can_take(item: dict[str, Any], artist_cap: int, check_fam: bool) -> bool:
        fp = item["fp"]
        artist = item["artist"]
        title = item["title"]
        if _item_in_keys(item, chosen_keys):
            return False
        if prof.is_track_disliked(artist, title, fp) or prof.is_artist_blocked(artist):
            return False
        eks = extract_artist_keys(artist) or [artist_key(artist)]
        if any(artist_counts[k] >= artist_cap for k in eks if k):
            return False
        if check_fam and familiar_target_ratio is not None and _is_fam(item) and fam_count >= max_fam:
            return False
        return True

    def _mark(item: dict[str, Any]) -> None:
        nonlocal fam_count
        chosen.append(item)
        chosen_keys.add(item["fp"])
        chosen_keys.update(track_identity_keys(item["artist"], item["title"]))
        for k in extract_artist_keys(item["artist"]) or [artist_key(item["artist"])]:
            if k:
                artist_counts[k] += 1
        if _is_fam(item):
            fam_count += 1

    # Relax artist diversity before ever relaxing familiar cap, keeping familiar tracks strictly <= max_fam
    for artist_cap in (max_per_artist, max_per_artist + 1, max_per_artist + 2, count):
        if len(chosen) >= count:
            break
        for item in pool:
            if _can_take(item, artist_cap, check_fam=True):
                _mark(item)
                if len(chosen) >= count:
                    break

    # Absolute last resort only if zero tracks could be picked (pool had zero unfamiliar tracks at all)
    if not chosen and familiar_target_ratio != 0.0:
        for item in pool:
            if _can_take(item, count, check_fam=False):
                _mark(item)
                if len(chosen) >= count:
                    break

    return chosen


def _merge_candidates(pool: list[dict[str, Any]], fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_fp: dict[str, dict[str, Any]] = {}
    key_to_fp: dict[str, str] = {}
    for p in pool:
        fp = p["fp"]
        by_fp[fp] = p
        for k in track_identity_keys(p["artist"], p["title"]):
            key_to_fp.setdefault(k, fp)

    for item in fresh:
        fp = item["fp"]
        id_keys = track_identity_keys(item["artist"], item["title"])
        canon_fp = next((key_to_fp[k] for k in id_keys if k in key_to_fp), fp)
        if canon_fp not in by_fp:
            by_fp[canon_fp] = item
            for k in id_keys:
                key_to_fp.setdefault(k, canon_fp)
        else:
            existing = by_fp[canon_fp]
            existing["familiar"] = bool(existing.get("familiar") or item.get("familiar"))
            existing["base_score"] = round(
                max(float(existing.get("base_score", 0.0)), float(item.get("base_score", 0.0))) + 0.25,
                4,
            )
            for s in item.get("sources") or []:
                if s not in existing.setdefault("sources", []):
                    existing["sources"].append(s)
            for sa in item.get("seed_artists") or []:
                if sa not in existing.setdefault("seed_artists", []):
                    existing["seed_artists"].append(sa)
            for k in id_keys:
                key_to_fp.setdefault(k, canon_fp)
    return list(by_fp.values())


async def next_wave_batch(
    db: Database,
    user_id: int,
    *,
    mode: str | None = None,
    seed_artist: str = "",
    seed_title: str = "",
    batch_size: int = 10,
) -> tuple[list[dict[str, Any]], str]:
    """Return next 10 adaptive tracks for My Wave and active mode name."""
    prof = await build_taste_profile(db, user_id)
    sess = await db.get_wave_session(user_id)

    active_mode = mode or (sess["mode"] if sess else "balance")
    is_new_seed = bool(seed_artist and seed_title)
    if is_new_seed:
        active_mode = "seed"

    sess_pool = list(sess["pool"]) if sess else []
    is_legacy_pool = bool(sess_pool) and sess_pool[0].get("v") != ALGO_VERSION

    hard_reset = (
        sess is None
        or is_new_seed
        or (mode is not None and sess["mode"] != mode)
        or (time.time() - sess["updated_at"] > 8 * 3600)
    )
    reset_pool = hard_reset or is_legacy_pool

    # On algo version upgrade (not a hard reset), rebuild pool cleanly while remembering recently shown tracks
    shown_fps: list[str] = [] if hard_reset else list(sess["shown_fps"])[-80:] if is_legacy_pool else list(sess["shown_fps"])
    pool: list[dict[str, Any]] = [] if reset_pool else sess_pool
    cur_seed_a = seed_artist if is_new_seed else (sess["seed_artist"] if sess and not hard_reset else "")
    cur_seed_t = seed_title if is_new_seed else (sess["seed_title"] if sess and not hard_reset else "")

    aff, meta_map = await _build_affinity_model(db, prof)
    effective_mode = "balance" if active_mode == "seed" else active_mode

    # Session Mood Steering: if user liked tracks since last batch, inject fresh neighbors right away!
    if not reset_pool and sess is not None and prof.last_like_ts > sess["updated_at"] and active_mode != "seed":
        fresh_like_seeds = [
            (a.split(",")[0].split(" и ")[0].strip() or a, t)
            for a, t, _, ts in prof.recent_likes
            if ts > sess["updated_at"] and not prof.is_artist_blocked(a)
        ][:2]
        if fresh_like_seeds:
            mood_boost = await _gather_candidates(
                db,
                fresh_like_seeds,
                prof.top_artists(6),
                prof,
                aff,
                meta_map,
                mode=effective_mode,
                light_boost_only=True,
            )
            pool = _merge_candidates(pool, mood_boost)

    # Always rescore existing pool with latest likes/dislikes/anti-cluster & sort descending
    if pool:
        pool = _rescore_pool(pool, prof, aff, meta_map, effective_mode)

    # Refill pool when empty, running low overall, or running low on unfamiliar (new) tracks
    shown_set = set(shown_fps)
    shown_keys = _expand_shown_keys(shown_set, pool, prof)
    remaining = [p for p in pool if not _item_in_keys(p, shown_keys)]
    unfamiliar_remaining = [p for p in remaining if not p.get("familiar")]
    if len(remaining) < batch_size * 2 or (
        effective_mode != "familiar" and len(unfamiliar_remaining) < batch_size * 2
    ):
        if active_mode == "seed" and cur_seed_a and cur_seed_t:
            seeds = [(cur_seed_a, cur_seed_t)]
            artists = [cur_seed_a]
        else:
            if prof.empty:
                return [], active_mode
            seeds = _select_wave_seeds(prof, count=5)
            artists = prof.top_artists(10)
        fresh = await _gather_candidates(
            db, seeds, artists, prof, aff, meta_map, mode=effective_mode, light_boost_only=False
        )
        pool = _rescore_pool(_merge_candidates(pool, fresh), prof, aff, meta_map, effective_mode)

    # At most 1 familiar/already-liked track per 10 in balance & seed; 0 in discovery; up to 8 in familiar
    fam_ratio = {"balance": 0.1, "discovery": 0.0, "familiar": 0.8, "seed": 0.1}.get(active_mode, 0.1)
    picks = _pick_diverse(
        pool,
        count=batch_size,
        shown_fps=shown_set,
        prof=prof,
        max_per_artist=1,
        familiar_target_ratio=fam_ratio,
    )
    if not picks and shown_fps:
        # Cycle around if user listened through the entire pool (preserving familiar cap)
        shown_fps = shown_fps[-20:]
        picks = _pick_diverse(
            pool,
            count=batch_size,
            shown_fps=set(shown_fps),
            prof=prof,
            max_per_artist=1,
            familiar_target_ratio=fam_ratio,
        )

    for p in picks:
        shown_fps.append(p["fp"])

    # Record recommendation provenance so subsequent likes/dislikes train source & seed weights online
    await db.record_wave_rec_meta_bulk(
        user_id,
        [(p["fp"], p.get("sources") or [], p.get("seed_artists") or []) for p in picks],
    )
    await db.save_wave_session(user_id, active_mode, cur_seed_a, cur_seed_t, pool, shown_fps)
    return picks, active_mode


async def build_daily_mix(db: Database, user_id: int, size: int = 10) -> tuple[list[dict[str, Any]], list[str]]:
    """Build a balanced Daily Mix of 10 tracks + descriptive Last.fm tags."""
    prof = await build_taste_profile(db, user_id)
    if prof.empty:
        return [], []
    aff, meta_map = await _build_affinity_model(db, prof)
    seeds = _select_wave_seeds(prof, count=5)
    artists = prof.top_artists(10)
    pool, tags = await asyncio.gather(
        _gather_candidates(db, seeds, artists, prof, aff, meta_map, mode="balance"),
        get_profile_tags(prof, limit=3, db=db),
    )
    picks = _pick_diverse(
        pool,
        count=size,
        shown_fps=set(),
        prof=prof,
        max_per_artist=1,
        familiar_target_ratio=0.1,
    )
    await db.record_wave_rec_meta_bulk(
        user_id,
        [(p["fp"], p.get("sources") or [], p.get("seed_artists") or []) for p in picks],
    )
    return picks, tags


async def find_new_releases(db: Database, user_id: int, *, days: int = 14, only_unseen: bool = False) -> list[ReleaseInfo]:
    """Check Deezer for fresh singles/albums released in the last N days by user's top artists."""
    prof = await build_taste_profile(db, user_id)
    artists = prof.top_artists(22)
    if not artists:
        return []

    meta = await _ensure_artist_meta(db, artists, fetch_deezer=True, max_fetch=22)
    pairs: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for a in artists:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        rec = meta.get(ak)
        dz_id = (rec or {}).get("deezer_id") or ""
        if dz_id and dz_id not in seen_ids:
            seen_ids.add(dz_id)
            pairs.append((dz_id, (rec or {}).get("display_name") or a))

    rel_lists = await asyncio.gather(
        *(deezer_artist_recent_releases(aid, aname, days=days) for aid, aname in pairs),
        return_exceptions=True,
    )
    all_rels: list[ReleaseInfo] = []
    seen_keys: set[str] = set()
    for res in rel_lists:
        if isinstance(res, list):
            for rel in res:
                if rel.release_key not in seen_keys:
                    seen_keys.add(rel.release_key)
                    all_rels.append(rel)

    all_rels.sort(key=lambda r: r.release_date, reverse=True)
    if only_unseen and all_rels:
        unseen = await db.filter_unseen_releases(user_id, [r.release_key for r in all_rels])
        all_rels = [r for r in all_rels if r.release_key in unseen]
    return all_rels[:15]


# --- Spotify-Blend style compatibility & shared 10-track mix ---


def _cosine_dict(a: dict[str, float], b: dict[str, float]) -> float:
    keys = set(a) & set(b)
    if not keys:
        return 0.0
    dot = sum(a[k] * b[k] for k in keys if a[k] > 0 and b[k] > 0)
    na = math.sqrt(sum(v * v for v in a.values() if v > 0))
    nb = math.sqrt(sum(v * v for v in b.values() if v > 0))
    if na <= 0 or nb <= 0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


async def compute_blend(db: Database, user_a: int, user_b: int, size: int = 10) -> dict[str, Any] | None:
    """Compute taste compatibility % (artists + tracks + Last.fm tags) and build a 10-track Blend mix."""
    prof_a, prof_b = await asyncio.gather(
        build_taste_profile(db, user_a),
        build_taste_profile(db, user_b),
    )
    if prof_a.empty or prof_b.empty:
        return None

    tags_a, tags_b = await asyncio.gather(
        get_profile_tags(prof_a, limit=10, db=db),
        get_profile_tags(prof_b, limit=10, db=db),
    )

    pos_art_a = {k: v for k, v in prof_a.artist_scores.items() if v > 0}
    pos_art_b = {k: v for k, v in prof_b.artist_scores.items() if v > 0}
    pos_trk_a = {k: v for k, v in prof_a.track_scores.items() if v > 0}
    pos_trk_b = {k: v for k, v in prof_b.track_scores.items() if v > 0}

    artist_cos = _cosine_dict(pos_art_a, pos_art_b)
    track_cos = _cosine_dict(pos_trk_a, pos_trk_b)
    set_ta, set_tb = set(tags_a), set(tags_b)
    tag_jacc = len(set_ta & set_tb) / max(1, len(set_ta | set_tb)) if (set_ta or set_tb) else 0.0

    # Blend compatibility score with smooth non-linear calibration
    raw = 0.50 * math.sqrt(artist_cos) + 0.25 * math.sqrt(track_cos) + 0.25 * math.sqrt(tag_jacc)
    pct = max(12, min(99, round(raw * 100)))

    common_ak = sorted(
        set(pos_art_a) & set(pos_art_b),
        key=lambda k: pos_art_a[k] + pos_art_b[k],
        reverse=True,
    )
    common_artists = [prof_a.artist_display.get(k) or prof_b.artist_display.get(k) or k for k in common_ak[:6]]
    common_tags = [tg for tg in tags_a if tg in set_tb][:5]

    disliked_both = prof_a.disliked_fps | prof_b.disliked_fps
    disliked_art_both = prof_a.disliked_artists | prof_b.disliked_artists

    combined: list[dict[str, Any]] = []
    seen_fps: set[str] = set()
    art_cnt: Counter[str] = Counter()

    def _add(artist: str, title: str, ref: str = "", cover: str = "", dur: int = 0) -> bool:
        fp = fingerprint(artist, title)
        eks = extract_artist_keys(artist) or [artist_key(artist)]
        if not fp or fp in seen_fps or fp in disliked_both or any(k in disliked_art_both for k in eks):
            return False
        if any(art_cnt[k] >= 1 for k in eks if k):
            return False
        seen_fps.add(fp)
        for k in eks:
            if k:
                art_cnt[k] += 1
        combined.append({"fp": fp, "artist": artist, "title": title, "catalog_ref": ref, "cover_url": cover, "duration_s": dur, "album": ""})
        return True

    # 1. Up to 3 exact shared tracks
    shared_fps = sorted(set(pos_trk_a) & set(pos_trk_b), key=lambda f: pos_trk_a[f] + pos_trk_b[f], reverse=True)
    for fp in shared_fps:
        a, tr, ref = prof_a.track_meta[fp]
        if _add(a, tr, ref) and len(combined) >= 3:
            break

    # 2. Gather cross-recommendations from both top seeds
    seeds_a = _select_wave_seeds(prof_a, count=3)[:2]
    seeds_b = _select_wave_seeds(prof_b, count=3)[:2]
    aff_a, meta_a = await _build_affinity_model(db, prof_a)
    bridge_pool = await _gather_candidates(
        db,
        seeds_a + seeds_b,
        (common_artists[:2] or []) + prof_a.top_artists(2) + prof_b.top_artists(2),
        prof_a,
        aff_a,
        meta_a,
        mode="balance",
    )
    for item in bridge_pool:
        eks = extract_artist_keys(item["artist"]) or [artist_key(item["artist"])]
        if any(k in pos_art_a and k in pos_art_b for k in eks):
            item["score"] += 1.5
        elif any(k in pos_art_a or k in pos_art_b for k in eks):
            item["score"] += 0.4
    bridge_pool.sort(key=lambda x: x["score"], reverse=True)

    # 3. Interleave bridge recs + top personal favorites from A and B
    for item in bridge_pool:
        if len(combined) >= size - 4:
            break
        _add(item["artist"], item["title"], item.get("catalog_ref", ""), item.get("cover_url", ""), item.get("duration_s", 0))

    top_a_list = prof_a.top_tracks(12)
    top_b_list = prof_b.top_tracks(12)
    random.shuffle(top_a_list)
    random.shuffle(top_b_list)
    for idx in range(max(len(top_a_list), len(top_b_list))):
        if len(combined) >= size:
            break
        if idx < len(top_a_list):
            a, tr, ref, _ = top_a_list[idx]
            _add(a, tr, ref)
        if len(combined) < size and idx < len(top_b_list):
            a, tr, ref, _ = top_b_list[idx]
            _add(a, tr, ref)

    for item in bridge_pool:
        if len(combined) >= size:
            break
        _add(item["artist"], item["title"], item.get("catalog_ref", ""), item.get("cover_url", ""), item.get("duration_s", 0))

    return {
        "pct": pct,
        "common_artists": common_artists,
        "common_tags": common_tags,
        "tracks": combined[:size],
    }
