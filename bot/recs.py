"""Taste profile, adaptive My Wave v2, Daily Mix, Blend, and New Releases recommendation engine."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from bot.catalog import (
    CatalogTrack,
    ReleaseInfo,
    deezer_album_meta,
    deezer_artist_radio,
    deezer_artist_recent_releases,
    deezer_artist_related,
    deezer_artist_top,
    deezer_search_artist_id,
    deezer_style_playlist_tracks,
    is_ai_farm_label,
    lastfm_similar_artists,
    lastfm_similar_tracks,
    lastfm_top_tags,
    ytm_radio,
    ytm_radio_with_context,
    ytm_related_tracks_and_artists,
)
from bot.db import Database
from bot.matching import (
    artist_key,
    extract_artist_keys,
    extract_artist_pairs,
    fingerprint,
    is_junk_recommendation,
    primary_artist_name,
    track_identity_keys,
)

log = logging.getLogger(__name__)

# v9 weights: play=0.0 so manual search/plays NEVER distort Wave taste (only Favorites/likes & dislikes steer taste!)
EVENT_WEIGHTS: dict[str, float] = {
    "like": 3.0,
    "unlike": -1.5,
    "play": 0.0,
    "import": 1.0,
    "wave_hit": 0.0,
    "dislike": -7.5,
}

HALF_LIFE_DAYS = 35.0
ALGO_VERSION = 9

_NOISY_SEED_TITLE_RE = re.compile(
    r"[\(\[]\s*(?:рифмы\s+и\s+панчи|prod\.?\s+by|feat\.?|ft\.?|low\s+bass)",
    re.I,
)

WAVE_VIBES: tuple[str, ...] = ("", "drive", "chill", "deep")


def split_wave_mode(raw: str | None) -> tuple[str, str]:
    """Split stored wave mode string into (base_mode, vibe)."""
    val = (raw or "balance").strip()
    if not val:
        return "balance", ""
    if val == "seed" or val.startswith("seed:"):
        return "seed", ""
    if ":" in val:
        base, vibe = val.split(":", 1)
        if base in ("balance", "discovery", "familiar"):
            return base, vibe if vibe in WAVE_VIBES else ""
    if val in ("balance", "discovery", "familiar"):
        return val, ""
    return "balance", ""


def join_wave_mode(base_mode: str, vibe: str = "") -> str:
    """Encode (base_mode, vibe) back into wave_sessions.mode text."""
    if base_mode.startswith("seed:"):
        return base_mode
    base = base_mode if base_mode in ("balance", "discovery", "familiar") else "balance"
    v = vibe if vibe in WAVE_VIBES else ""
    return f"{base}:{v}" if v else base


@dataclass(frozen=True)
class _UserLibrary:
    known_keys: frozenset[str]
    parsed_fps: frozenset[str]
    parsed_tracks: tuple[tuple[str, str, str, str, float], ...]  # (fp, artist, title, ref, weight)
    parsed_artist_raw: dict[str, float]
    parsed_artist_count: dict[str, int]
    parsed_artist_display: dict[str, str]
    # (fp, artist, title, ref, weight, primary_ak, artist_keys_fs, id_keys_fs, is_noisy_title)
    parsed_tracks_index: tuple[tuple[str, str, str, str, float, str, frozenset[str], frozenset[str], bool], ...] = ()
    fav_keys: frozenset[str] = frozenset()
    fav_tracks: tuple[tuple[str, str, str, str], ...] = ()


_EMPTY_LIBRARY = _UserLibrary(
    known_keys=frozenset(),
    parsed_fps=frozenset(),
    parsed_tracks=(),
    parsed_artist_raw={},
    parsed_artist_count={},
    parsed_artist_display={},
    parsed_tracks_index=(),
    fav_keys=frozenset(),
    fav_tracks=(),
)

# In-memory cache of canonical identity keys & parsed playlist taste across all user playlists, invalidated by DB signature
_USER_LIBRARY_CACHE: dict[tuple[str, int], tuple[tuple[int, int, int], _UserLibrary]] = {}
_USER_LIBRARY_CACHE_MAX = 128


def _valid_deezer_id(rec: dict[str, Any] | None) -> str:
    dz = str((rec or {}).get("deezer_id") or "").strip()
    return "" if dz in ("", "none") else dz


async def _load_user_library(db: Database, user_id: int) -> _UserLibrary:
    """Load canonical identity keys and full parsed-playlist taste (source != 'favorites'), cached by DB signature."""
    sig = await db.get_user_playlist_signature(user_id)
    if sig[0] == 0:
        return _EMPTY_LIBRARY
    cache_key = (str(db.path), user_id)
    cached = _USER_LIBRARY_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    rows = await db.get_user_playlist_tracks_detailed(user_id)
    known_keys: set[str] = set()
    fav_keys: set[str] = set()
    fav_tracks_by_fp: dict[str, tuple[str, str, str, str]] = {}
    # Deduplicate imported user playlists (vk, yandex, soundcloud, spotify, youtube, spreadsheets/txt); ignore deezer_release / shared playlists!
    _TASTE_SOURCES = ("vk", "yandex", "soundcloud", "spotify", "youtube", "txt", "csv", "xlsx", "xls", "ods", "table", "gsheet")
    parsed_by_fp: dict[str, list[Any]] = {}  # fp -> [artist, title, ref, best_rel_pos, set(pl_ids), set(id_keys)]
    for pl_id, source, total_count, pos, artist, title, catalog_ref in rows:
        row_id_keys = track_identity_keys(artist, title)
        if source == "favorites":
            known_keys.update(row_id_keys)
            fav_keys.update(row_id_keys)
            fp = fingerprint(artist, title)
            if fp and fp not in fav_tracks_by_fp:
                fav_tracks_by_fp[fp] = (fp, artist, title, catalog_ref)
            continue
        if source not in _TASTE_SOURCES:
            continue
        known_keys.update(row_id_keys)
        fp = fingerprint(artist, title)
        if not fp:
            continue
        rel_pos = min(1.0, max(0.0, pos / max(total_count, 1)))
        entry = parsed_by_fp.get(fp)
        if entry is None:
            parsed_by_fp[fp] = [artist, title, catalog_ref, rel_pos, {pl_id}, set(row_id_keys)]
        else:
            if rel_pos < entry[3]:
                entry[3] = rel_pos
            if catalog_ref and not entry[2]:
                entry[2] = catalog_ref
            entry[4].add(pl_id)
            entry[5].update(row_id_keys)

    parsed_tracks: list[tuple[str, str, str, str, float]] = []
    parsed_tracks_index: list[tuple[str, str, str, str, float, str, frozenset[str], frozenset[str], bool]] = []
    parsed_artist_raw: dict[str, float] = {}
    parsed_artist_count: dict[str, int] = {}
    parsed_artist_display: dict[str, str] = {}

    for fp, (artist, title, ref, best_rel_pos, pl_ids, id_keys_set) in parsed_by_fp.items():
        pos_factor = 0.50 + 1.50 * ((1.0 - best_rel_pos) ** 1.3)  # 2.0 at newest playlist top .. 0.5 at oldest bottom
        multi_bonus = 1.35 if len(pl_ids) >= 2 else 1.0
        tr_w = round(pos_factor * multi_bonus, 4)
        parsed_tracks.append((fp, artist, title, ref, tr_w))

        pairs = extract_artist_pairs(artist)
        for idx_a, (ak, disp) in enumerate(pairs):
            share = 1.0 if idx_a == 0 else 0.5
            parsed_artist_raw[ak] = parsed_artist_raw.get(ak, 0.0) + tr_w * share
            parsed_artist_count[ak] = parsed_artist_count.get(ak, 0) + 1
            if ak not in parsed_artist_display:
                parsed_artist_display[ak] = disp

        primary_ak = pairs[0][0] if pairs else artist_key(artist)
        ak_fs = frozenset(ak for ak, _ in pairs) if pairs else (frozenset({primary_ak}) if primary_ak else frozenset())
        if primary_ak and not is_junk_recommendation(artist, title):
            parsed_tracks_index.append(
                (
                    fp,
                    artist,
                    title,
                    ref,
                    tr_w,
                    primary_ak,
                    ak_fs,
                    frozenset(id_keys_set),
                    bool(_NOISY_SEED_TITLE_RE.search(title)),
                )
            )

    lib = _UserLibrary(
        known_keys=frozenset(known_keys),
        parsed_fps=frozenset(parsed_by_fp.keys()),
        parsed_tracks=tuple(parsed_tracks),
        parsed_artist_raw=parsed_artist_raw,
        parsed_artist_count=parsed_artist_count,
        parsed_artist_display=parsed_artist_display,
        parsed_tracks_index=tuple(parsed_tracks_index),
        fav_keys=frozenset(fav_keys),
        fav_tracks=tuple(fav_tracks_by_fp.values()),
    )
    if len(_USER_LIBRARY_CACHE) >= _USER_LIBRARY_CACHE_MAX and cache_key not in _USER_LIBRARY_CACHE:
        _USER_LIBRARY_CACHE.pop(next(iter(_USER_LIBRARY_CACHE)), None)
    _USER_LIBRARY_CACHE[cache_key] = (sig, lib)
    return lib


def _max_familiar_slots(count: int, ratio: float | None) -> int:
    if ratio is None:
        return count
    if ratio <= 0.0:
        return 0
    return int(count * ratio + 1e-9)

# Broad umbrella, non-style country, and Last.fm troll tags excluded from style affinity/display
_BANNED_STYLE_TAGS: frozenset[str] = frozenset(
    {
        "govno",
        "xyecoc",
        "eblan",
        "pidor",
        "huinya",
        "shlak",
        "kal",
        "russian",
        "russia",
        "ukrainian",
        "ukraine",
        "belarus",
        "kazakhstan",
        "german",
        "french",
        "british",
        "american",
        "usa",
        "uk",
        "seen live",
        "favorites",
        "favourite",
        "my favorite",
        "awesome",
        "love",
        "spotify",
        "albums i own",
        "under 2000 listeners",
        "male vocalists",
        "female vocalists",
        "singer-songwriter",
        "all",
        "music",
        "2020s",
        "2010s",
        "russian rap",
    }
)
_GENERIC_TAGS: frozenset[str] = _BANNED_STYLE_TAGS | frozenset(
    {
        "rap",
        "hip-hop",
        "hip hop",
        "pop",
        "rock",
        "electronic",
        "indie",
        "alternative",
    }
)
_TAG_SYNONYMS: dict[str, str] = {
    "cloud-rap": "cloud rap",
    "cloudrap": "cloud rap",
    "russian trap": "trap",
    "trap rap": "trap",
    "russian drill": "drill",
    "uk drill": "drill",
    "plug": "pluggnb",
    "plugg": "pluggnb",
    "rage rap": "rage",
    "memphis": "memphis rap",
    "emo-rap": "emo rap",
    "synth-pop": "synthpop",
    "post-punk": "post-punk",
    "deep-house": "deep house",
}


def clean_style_tags(tags: list[str], *, allow_umbrella: bool = False) -> list[str]:
    """Filter troll/country/garbage Last.fm tags and normalize genre synonyms."""
    blocked = _BANNED_STYLE_TAGS if allow_umbrella else _GENERIC_TAGS
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags or []:
        t = str(raw or "").strip().lower()
        t = _TAG_SYNONYMS.get(t, t)
        if not t or len(t) > 28 or t in blocked or t in seen:
            continue
        if any(bad in t for bad in ("govno", "xyec", "pidor", "eblan", "shit", "fuck")):
            continue
        seen.add(t)
        out.append(t)
    return out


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
    liked_keys: set[str] = field(default_factory=set)
    liked_artists: set[str] = field(default_factory=set)
    recent_likes: list[tuple[str, str, str, int]] = field(default_factory=list)  # newest first: (artist, title, ref, ts)
    all_likes: list[tuple[str, str, str, int]] = field(default_factory=list)  # all active favorites/likes newest first
    last_feedback_ts: int = 0
    last_like_ts: int = 0
    last_dislike_ts: int = 0
    recent_dislike_timestamps: list[int] = field(default_factory=list)
    artist_positives: Counter[str] = field(default_factory=Counter)
    artist_dislikes: Counter[str] = field(default_factory=Counter)
    artist_wave_shown: Counter[str] = field(default_factory=Counter)
    artist_wave_liked: Counter[str] = field(default_factory=Counter)
    source_weights: dict[str, float] = field(default_factory=dict)
    seed_quality: dict[str, float] = field(default_factory=dict)
    seed_pos: Counter[str] = field(default_factory=Counter)
    seed_neg: Counter[str] = field(default_factory=Counter)
    parsed_tracks: tuple[tuple[str, str, str, str, float], ...] = ()
    parsed_tracks_index: tuple[tuple[str, str, str, str, float, str, frozenset[str], frozenset[str], bool], ...] = ()
    parsed_artist_scores: dict[str, float] = field(default_factory=dict)
    parsed_artist_counts: Counter[str] = field(default_factory=Counter)
    liked_artist_counts: Counter[str] = field(default_factory=Counter)

    @property
    def empty(self) -> bool:
        return not any(v > 0 for v in self.track_scores.values())

    @property
    def has_parsed_library(self) -> bool:
        return bool(self.parsed_tracks)

    def is_known_track(self, artist: str, title: str, fp: str = "") -> bool:
        """True if track is already liked, played, imported, or saved in any of the user's playlists."""
        if fp and fp in self.known_fps:
            return True
        if not self.known_keys:
            return False
        return bool(track_identity_keys(artist, title) & self.known_keys)

    def is_liked_track(self, artist: str, title: str, fp: str = "") -> bool:
        """True if track is currently liked or stored in the user's ❤️ Favorites playlist."""
        if fp and fp in self.liked_fps:
            return True
        if not self.liked_keys:
            return False
        return bool(track_identity_keys(artist, title) & self.liked_keys)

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

    def is_poison_seed(self, ak: str) -> bool:
        """True if artist is blocked, disliked without offsetting likes, or historically yields junk Wave recs."""
        if not ak or ak in self.disliked_artists:
            return True
        if self.artist_dislikes[ak] > 0 and self.liked_artist_counts[ak] < self.artist_dislikes[ak]:
            return True
        sp = self.seed_pos[ak]
        sn = self.seed_neg[ak]
        if sn >= 2 and sp == 0:
            return True
        if sn >= 2 and (sp / (sp + sn)) < 0.35 and self.parsed_artist_counts[ak] < 5:
            return True
        if sp + sn >= 4 and (sp / (sp + sn)) < 0.25 and self.liked_artist_counts[ak] < 3:
            return True
        return False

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

    def sample_parsed_tracks(
        self,
        limit: int = 5,
        *,
        exclude_artists: set[str] | None = None,
        exclude_recent: bool = False,
        max_per_artist: int = 1,
        for_seeds: bool = False,
        deprioritize_artists: set[str] | None = None,
    ) -> list[tuple[str, str, str, float]]:
        """Weighted random sample of tracks directly from parsed playlists, favoring core artists & fresher top tracks."""
        if not self.parsed_tracks or limit <= 0:
            return []
        excl = exclude_artists or set()
        deprio = deprioritize_artists or set()
        use_core_filter = for_seeds and len(self.parsed_tracks) >= 150
        core_scored: list[tuple[float, str, str, str, str, float]] = []
        fallback_scored: list[tuple[float, str, str, str, str, float]] = []
        if self.parsed_tracks_index:
            for fp, artist, title, ref, tr_w, ak, ak_fs, id_keys, is_noisy in self.parsed_tracks_index:
                if fp in self.disliked_fps or (self.disliked_keys and (id_keys & self.disliked_keys)):
                    continue
                if self.disliked_artists and (ak_fs & self.disliked_artists):
                    continue
                if not ak or ak in excl:
                    continue
                if for_seeds and self.is_poison_seed(ak):
                    continue
                if exclude_recent:
                    if (self.recent_wave_keys and (id_keys & self.recent_wave_keys)) or (
                        self.recent_like_keys and (id_keys & self.recent_like_keys)
                    ):
                        continue
                art_sc = max(0.0, self.parsed_artist_scores.get(ak, 0.0))
                qual = self.seed_quality.get(ak, 1.0)
                if for_seeds:
                    w = max(0.05, tr_w * (0.2 + (art_sc ** 1.1)) * qual)
                    if is_noisy:
                        w *= 0.70
                    if ak in deprio:
                        w *= 0.35
                else:
                    w = max(0.05, tr_w * (0.4 + (art_sc ** 0.75)) * qual)
                r = max(1e-9, random.random())
                key = r ** (1.0 / w)
                row = (key, ak, artist, title, ref, tr_w)
                is_core = (not use_core_filter) or (
                    self.parsed_artist_counts[ak] >= 3 or self.liked_artist_counts[ak] >= 1
                )
                if is_core:
                    core_scored.append(row)
                else:
                    fallback_scored.append(row)
        else:
            for fp, artist, title, ref, tr_w in self.parsed_tracks:
                if self.is_track_disliked(artist, title, fp) or self.is_artist_blocked(artist):
                    continue
                if is_junk_recommendation(artist, title):
                    continue
                eks = extract_artist_keys(artist)
                ak = eks[0] if eks else artist_key(artist)
                if not ak or ak in excl:
                    continue
                if for_seeds and self.is_poison_seed(ak):
                    continue
                if exclude_recent:
                    id_keys = track_identity_keys(artist, title)
                    if (self.recent_wave_keys and (id_keys & self.recent_wave_keys)) or (
                        self.recent_like_keys and (id_keys & self.recent_like_keys)
                    ):
                        continue
                art_sc = max(0.0, self.parsed_artist_scores.get(ak, 0.0))
                qual = self.seed_quality.get(ak, 1.0)
                if for_seeds:
                    w = max(0.05, tr_w * (0.2 + (art_sc ** 1.1)) * qual)
                    if _NOISY_SEED_TITLE_RE.search(title):
                        w *= 0.70
                    if ak in deprio:
                        w *= 0.35
                else:
                    w = max(0.05, tr_w * (0.4 + (art_sc ** 0.75)) * qual)
                # Efraimidis-Spirakis exact weighted random key without replacement
                r = max(1e-9, random.random())
                key = r ** (1.0 / w)
                row = (key, ak, artist, title, ref, tr_w)
                is_core = (not use_core_filter) or (
                    self.parsed_artist_counts[ak] >= 3 or self.liked_artist_counts[ak] >= 1
                )
                if is_core:
                    core_scored.append(row)
                else:
                    fallback_scored.append(row)

        scored = core_scored if len(core_scored) >= limit else (core_scored + fallback_scored)
        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[tuple[str, str, str, float]] = []
        art_cnt: Counter[str] = Counter()
        for _, ak, artist, title, ref, tr_w in scored:
            if art_cnt[ak] >= max_per_artist:
                continue
            art_cnt[ak] += 1
            out.append((artist, title, ref, tr_w))
            if len(out) >= limit:
                break
        return out

    def sample_wave_artists(self, limit: int = 10) -> list[str]:
        """Select Wave anchor artists primarily from parsed playlists with healthy rotation across top-50."""
        ranked_all = sorted(
            ((ak, sc) for ak, sc in self.artist_scores.items() if sc > 0 and ak not in self.disliked_artists),
            key=lambda x: x[1],
            reverse=True,
        )
        ranked_clean = [(ak, sc) for ak, sc in ranked_all if not self.is_poison_seed(ak)]
        ranked = ranked_clean if len(ranked_clean) >= limit else ranked_all
        if not self.has_parsed_library or len(ranked) <= limit:
            return [self.artist_display[ak] for ak, _ in ranked[:limit] if ak in self.artist_display]

        core_n = min(4, limit)
        head = ranked[: min(8, len(ranked))]
        random.shuffle(head)
        chosen_aks: list[str] = []
        seen: set[str] = set()
        for ak, _ in head:
            if ak in self.artist_display and ak not in seen:
                seen.add(ak)
                chosen_aks.append(ak)
                if len(chosen_aks) >= core_n:
                    break

        # Weighted sample across top-55 artists so every Wave batch explores different layers of parsed playlists
        mid = ranked[: min(55, len(ranked))]
        weighted: list[tuple[float, str]] = []
        for ak, sc in mid:
            if ak in seen or ak not in self.artist_display:
                continue
            w = max(0.1, math.sqrt(sc) * self.seed_quality.get(ak, 1.0))
            weighted.append((max(1e-9, random.random()) ** (1.0 / w), ak))
        weighted.sort(key=lambda x: x[0], reverse=True)
        for _, ak in weighted:
            seen.add(ak)
            chosen_aks.append(ak)
            if len(chosen_aks) >= limit:
                break
        return [self.artist_display[ak] for ak in chosen_aks]

    def release_artists(self, limit: int = 38) -> list[str]:
        """Artists to track for New Releases: anchored in parsed playlists + reinforced by repeated bot likes."""
        ranked = sorted(
            ((ak, sc) for ak, sc in self.artist_scores.items() if sc > 0 and ak not in self.disliked_artists),
            key=lambda x: x[1],
            reverse=True,
        )
        if not self.has_parsed_library:
            return [self.artist_display[ak] for ak, _ in ranked[:limit] if ak in self.artist_display]

        # Reserve up to 4 slots for artists with >=2 explicit likes in bot even if rare in parsed playlists
        main_cap = max(1, limit - 4)
        chosen: list[str] = []
        seen: set[str] = set()
        for ak, _ in ranked:
            if ak not in self.artist_display or ak in seen:
                continue
            seen.add(ak)
            chosen.append(ak)
            if len(chosen) >= main_cap:
                break

        multi_liked = sorted(
            (
                (ak, cnt, self.artist_scores.get(ak, 0.0))
                for ak, cnt in self.liked_artist_counts.items()
                if cnt >= 2
                and ak not in seen
                and ak not in self.disliked_artists
                and self.artist_scores.get(ak, 0.0) > 0
                and ak in self.artist_display
            ),
            key=lambda x: (x[1], x[2]),
            reverse=True,
        )
        for ak, _, _ in multi_liked:
            seen.add(ak)
            chosen.append(ak)
            if len(chosen) >= limit:
                break

        if len(chosen) < limit:
            for ak, _ in ranked:
                if ak not in seen and ak in self.artist_display:
                    seen.add(ak)
                    chosen.append(ak)
                    if len(chosen) >= limit:
                        break

        return [self.artist_display[ak] for ak in chosen]


@dataclass
class _AffinityModel:
    pos_neighbors: dict[str, float] = field(default_factory=dict)
    pos_neighbor_support: Counter[str] = field(default_factory=Counter)
    neg_neighbors: dict[str, float] = field(default_factory=dict)
    tag_affinity: dict[str, float] = field(default_factory=dict)


def _compute_feedback_multipliers(
    events: list[dict[str, Any]],
    rec_meta: dict[str, tuple[list[str], list[str], int]],
) -> tuple[dict[str, float], dict[str, float], Counter[str], Counter[str]]:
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
        # Legacy deezer_radio hits often came from unrelated artists; do not blame the seed artist for them
        if sources and set(sources) == {"deezer_radio"}:
            continue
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
        seed_qual[sa] = max(0.20, min(1.45, rate / 0.5))

    return src_mult, seed_qual, seed_pos, seed_neg


async def build_taste_profile(db: Database, user_id: int) -> TasteProfile:
    events, rec_meta, lib = await asyncio.gather(
        db.get_user_events(user_id, limit=2500, exclude_imports=True),
        db.get_wave_rec_meta_map(user_id, limit=1500),
        _load_user_library(db, user_id),
    )
    now = time.time()
    prof = TasteProfile(user_id=user_id)
    prof.known_keys.update(lib.known_keys)
    prof.known_fps.update(lib.parsed_fps)
    prof.liked_keys.update(lib.fav_keys)
    prof.parsed_tracks = lib.parsed_tracks
    prof.parsed_tracks_index = lib.parsed_tracks_index
    prof.imports_count = len(lib.parsed_tracks)

    # 1. Foundational taste from 100% of user's parsed playlists (no 500-cap sampling, no time decay)
    for fp, artist, title, ref, tr_w in lib.parsed_tracks:
        prof.track_meta[fp] = (artist, title, ref)
        prof.track_scores[fp] = tr_w
    for ak, sc in lib.parsed_artist_raw.items():
        prof.artist_scores[ak] = sc
        prof.parsed_artist_scores[ak] = sc
        cnt = lib.parsed_artist_count.get(ak, 1)
        prof.artist_positives[ak] += cnt
        prof.parsed_artist_counts[ak] = cnt
        if ak in lib.parsed_artist_display:
            prof.artist_display[ak] = lib.parsed_artist_display[ak]

    liked_state: dict[str, bool] = {}
    liked_ts: dict[str, int] = {}
    disliked_artist_order: list[tuple[int, str, str]] = []  # (ts, ak, display)

    # 2. Overlay in-bot events chronologically (likes reinforce taste; dislikes prune bad clusters)
    for ev in reversed(events):
        fp = ev["fingerprint"]
        artist = ev["artist"]
        title = ev["title"]
        kind = ev["kind"]
        ts = int(ev["ts"] or 0)
        pairs = extract_artist_pairs(artist)
        eks = [k for k, _ in pairs]
        primary_ak = eks[0] if eks else artist_key(artist)
        age_days = max(0.0, (now - ts) / 86400.0)
        decay = 0.5 ** (age_days / HALF_LIFE_DAYS)
        id_keys = track_identity_keys(artist, title)

        prof.track_meta[fp] = (artist, title, ev.get("catalog_ref") or "")
        for ak, disp in pairs:
            if ak and ak not in prof.artist_display:
                prof.artist_display[ak] = disp
        if primary_ak and primary_ak not in prof.artist_display:
            prof.artist_display[primary_ak] = primary_artist_name(artist)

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
            prof.last_dislike_ts = max(prof.last_dislike_ts, ts)
            prof.recent_dislike_timestamps.append(ts)
            if primary_ak:
                prof.artist_dislikes[primary_ak] += 1
                disliked_artist_order.append((ts, primary_ak, prof.artist_display.get(primary_ak, primary_artist_name(artist))))
            for co_ak in eks[1:]:
                prof.artist_dislikes[co_ak] += 1
        elif kind == "import":
            if fp not in lib.parsed_fps:
                prof.imports_count += 1
                prof.known_fps.add(fp)
                prof.known_keys.update(id_keys)
                for ak in eks:
                    prof.artist_positives[ak] += 1
            else:
                continue
        elif kind == "play":
            if (fp in rec_meta) and (fp not in lib.parsed_fps):
                # Wave auto-play triggers play_event at 0.0s: treat strictly as Wave impression, never positive taste!
                kind = "wave_hit"
                prof.wave_shown_fps.add(fp)
                if (now - ts) < 48 * 3600:
                    prof.recent_wave_keys.update(id_keys)
                if primary_ak:
                    prof.artist_wave_shown[primary_ak] += 1
            else:
                # Searching and listening to single tracks/artists must NEVER alter Wave taste!
                continue
        elif kind == "wave_hit":
            prof.wave_shown_fps.add(fp)
            if (now - ts) < 48 * 3600:
                prof.recent_wave_keys.update(id_keys)
            if primary_ak:
                prof.artist_wave_shown[primary_ak] += 1

        w = EVENT_WEIGHTS.get(kind, 0.0) * decay
        if kind == "like":
            # Permanent Favorites weight (no half-life decay) + mild 72h freshness nudge
            w = 3.0 + 1.5 * decay
            age_h = max(0.0, (now - ts) / 3600.0)
            if age_h < 72.0:
                w += 1.5 * math.exp(-age_h / 36.0)

        if w != 0.0:
            prof.track_scores[fp] = prof.track_scores.get(fp, 0.0) + w
            if kind == "like":
                art_delta = 3.5 + 1.5 * decay
                for idx_a, ak in enumerate(eks):
                    share = 1.0 if idx_a == 0 else 0.5
                    prof.artist_scores[ak] = prof.artist_scores.get(ak, 0.0) + art_delta * share
            elif kind == "dislike":
                for idx_a, ak in enumerate(eks):
                    share = 0.70 if idx_a == 0 else 0.40
                    prof.artist_scores[ak] = prof.artist_scores.get(ak, 0.0) + w * share
                    if ak in prof.parsed_artist_scores:
                        prof.parsed_artist_scores[ak] = prof.parsed_artist_scores[ak] - 4.0 * decay * share
            else:
                for idx_a, ak in enumerate(eks):
                    share = 1.0 if idx_a == 0 else 0.5
                    prof.artist_scores[ak] = prof.artist_scores.get(ak, 0.0) + w * share

    # Finalize active likes & all_likes (including older ❤️ Favorites outside the 2500-event window)
    active_likes = [fp for fp, is_on in liked_state.items() if is_on and fp not in prof.disliked_fps]
    active_set = set(active_likes)
    for fp, a, t, ref in lib.fav_tracks:
        if fp in active_set or fp in liked_state or fp in prof.disliked_fps:
            continue
        active_set.add(fp)
        active_likes.append(fp)
        liked_ts.setdefault(fp, 0)
        prof.track_meta.setdefault(fp, (a, t, ref))
        prof.known_fps.add(fp)
        prof.known_keys.update(track_identity_keys(a, t))
        prof.track_scores[fp] = prof.track_scores.get(fp, 0.0) + 3.0
        pairs = extract_artist_pairs(a)
        for idx_a, (ak, disp) in enumerate(pairs):
            if ak and ak not in prof.artist_display:
                prof.artist_display[ak] = disp
            share = 1.0 if idx_a == 0 else 0.5
            prof.artist_scores[ak] = prof.artist_scores.get(ak, 0.0) + 3.5 * share
            prof.artist_positives[ak] += 1

    prof.liked_fps = set(active_likes)
    prof.likes_count = len(active_likes)
    for fp in active_likes:
        a, t, _ = prof.track_meta[fp]
        prof.liked_keys.update(track_identity_keys(a, t))
        for ak in extract_artist_keys(a):
            prof.liked_artists.add(ak)
            prof.liked_artist_counts[ak] += 1

    recent_like_rows: list[tuple[str, str, str, int]] = []
    for fp in sorted(active_likes, key=lambda f: liked_ts.get(f, 0), reverse=True):
        a, t, ref = prof.track_meta[fp]
        recent_like_rows.append((a, t, ref, liked_ts.get(fp, 0)))
    prof.all_likes = recent_like_rows
    prof.recent_likes = recent_like_rows[:30]

    # Soft track score saturation only for extreme repeats (preserve exact artist_scores ordering from parsed library)
    for fp, sc in list(prof.track_scores.items()):
        if sc > 4.0:
            prof.track_scores[fp] = 4.0 + 2.0 * math.log1p((sc - 4.0) / 2.0)

    # Smart artist ban:
    # - Non-library, non-liked artist: 1 dislike bans immediately!
    # - Non-core artist (<5 parsed tracks): 2 dislikes ban EVEN if liked!
    # - Core library artist (>=5 parsed tracks): 3 dislikes ban.
    for ak, cnt in prof.artist_dislikes.items():
        if cnt >= 1 and prof.parsed_artist_counts[ak] == 0 and ak not in prof.liked_artists:
            prof.disliked_artists.add(ak)
        elif cnt >= 2 and prof.parsed_artist_counts[ak] < 5:
            prof.disliked_artists.add(ak)
        elif cnt >= 3:
            prof.disliked_artists.add(ak)

    # Disliked minor artists must not count as active liked anchors
    prof.liked_artists.difference_update(prof.disliked_artists)

    # Unique disliked artist names (newest first) for Anti-Taste neighbor/tag clustering
    seen_da: set[str] = set()
    for _, ak, disp in sorted(disliked_artist_order, key=lambda x: x[0], reverse=True):
        if ak not in seen_da and (ak not in prof.liked_artists or ak in prof.disliked_artists):
            seen_da.add(ak)
            prof.disliked_artist_names.append(disp)
            if len(prof.disliked_artist_names) >= 14:
                break

    prof.source_weights, prof.seed_quality, prof.seed_pos, prof.seed_neg = _compute_feedback_multipliers(
        events, rec_meta
    )
    return prof


# --- Cached artist metadata (tags, similar artists, Deezer ID) ---


async def _ensure_artist_meta(
    db: Database | None,
    artist_names: list[str],
    *,
    fetch_deezer: bool = False,
    fetch_lastfm: bool = False,
    max_fetch: int = 10,
    sample_titles_by_key: dict[str, list[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch artist tags / similar artists (Deezer /related primary, Last.fm fallback) with 30-day SQLite cache."""
    key_to_name: dict[str, str] = {}
    for raw in artist_names:
        if not raw:
            continue
        first = primary_artist_name(raw)
        ak = (extract_artist_keys(first) or [artist_key(first)])[0]
        if ak and ak not in key_to_name:
            key_to_name[ak] = first

    if not key_to_name:
        return {}

    cached: dict[str, dict[str, Any]] = {}
    if db is not None:
        cached = await db.get_artist_meta_bulk(list(key_to_name.keys()), max_age_days=30)

    missing: list[tuple[str, str, bool, bool, bool]] = []
    for ak, name in key_to_name.items():
        rec = cached.get(ak)
        need_lfm = fetch_lastfm and (rec is None or not rec.get("has_lastfm", True))
        need_dz = fetch_deezer and (rec is None or not rec.get("deezer_id"))
        need_rel = fetch_deezer and (rec is None or not (rec.get("similar") or []))
        if need_lfm or need_dz or need_rel:
            missing.append((ak, name, need_lfm, need_dz, need_rel))

    if missing and max_fetch > 0:
        sem = asyncio.Semaphore(8)

        async def _fetch_one(
            ak: str, name: str, need_lfm: bool, need_dz: bool, need_rel: bool
        ) -> tuple[str, dict[str, Any]]:
            async with sem:
                existing = cached.get(ak) or {}
                dz_id = str(existing.get("deezer_id") or "")
                lfm_tags: list[str] = []
                lfm_sims: list[str] = []
                has_lfm = bool(existing.get("has_lastfm", False))

                coros: list[Any] = []
                tags_map: list[str] = []
                if need_lfm:
                    coros.append(lastfm_top_tags(name, limit=6))
                    tags_map.append("lfm_tags")
                    if not (existing.get("similar") or []):
                        coros.append(lastfm_similar_artists(name, limit=8))
                        tags_map.append("lfm_sims")
                if need_dz:
                    coros.append(deezer_search_artist_id(name, sample_titles=(sample_titles_by_key or {}).get(ak)))
                    tags_map.append("dz_search")

                if coros:
                    res = await asyncio.gather(*coros, return_exceptions=True)
                    for kind, val in zip(tags_map, res, strict=False):
                        if kind == "lfm_tags" and isinstance(val, list) and val:
                            lfm_tags = val
                            has_lfm = True
                        elif kind == "lfm_sims" and isinstance(val, list) and val:
                            lfm_sims = val
                        elif kind == "dz_search" and isinstance(val, tuple) and val:
                            dz_id = val[0]
                    if need_dz and not dz_id:
                        dz_id = "none"

                tags = clean_style_tags(lfm_tags or list(existing.get("tags") or []), allow_umbrella=True)
                sims = list(existing.get("similar") or []) or lfm_sims
                if need_rel and not sims and dz_id not in ("", "none"):
                    rel_rows = await deezer_artist_related(dz_id, limit=12)
                    if rel_rows:
                        sims = [nm for _, nm, _ in rel_rows]

                rec = {
                    "artist_key": ak,
                    "display_name": existing.get("display_name") or name,
                    "tags": tags,
                    "similar": sims,
                    "deezer_id": dz_id,
                    "has_lastfm": has_lfm,
                }
                if db is not None:
                    try:
                        await db.save_artist_meta(
                            artist_key=ak,
                            display_name=rec["display_name"],
                            tags=rec["tags"],
                            similar=rec["similar"],
                            deezer_id=rec["deezer_id"],
                            has_lastfm=has_lfm,
                        )
                    except Exception as e:
                        log.debug("save_artist_meta(%s) failed: %r", ak, e)
                return ak, rec

        fetched = await asyncio.gather(
            *(_fetch_one(ak, n, nl, nd, nr) for ak, n, nl, nd, nr in missing[:max_fetch]),
            return_exceptions=True,
        )
        for item in fetched:
            if isinstance(item, tuple):
                cached[item[0]] = item[1]

    for rec in cached.values():
        if rec.get("tags"):
            rec["tags"] = clean_style_tags(rec["tags"], allow_umbrella=True)
    return cached


def _collect_profile_tag_weights(
    prof: TasteProfile,
    meta: dict[str, dict[str, Any]],
    artists: list[str],
    *,
    weighted_by_score: bool,
    allow_umbrella: bool = False,
) -> Counter[str]:
    """Aggregate style tag weights with single-artist outlier pruning when >=2 tags have multi-artist consensus."""
    weights: Counter[str] = Counter()
    artist_cnt: Counter[str] = Counter()
    for rank, a in enumerate(artists):
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        rec = meta.get(ak)
        if not rec:
            continue
        tags = clean_style_tags(rec.get("tags") or [], allow_umbrella=allow_umbrella)[:5]
        if not tags:
            continue
        if weighted_by_score:
            w = max(0.5, math.sqrt(max(0.1, prof.artist_scores.get(ak, 1.0))))
        else:
            w = max(0.35, 1.6 - 0.08 * rank)
        for idx, tg in enumerate(tags):
            weights[tg] += w * max(0.3, 1.0 - 0.15 * idx)
        for tg in set(tags):
            artist_cnt[tg] += 1

    consensus = {tg for tg, cnt in artist_cnt.items() if cnt >= 2}
    if len(consensus) >= 2:
        for tg in list(weights):
            if tg not in consensus:
                del weights[tg]
    return weights


async def get_profile_tags(prof: TasteProfile, limit: int = 8, *, db: Database | None = None) -> list[str]:
    """Return top clean musical style/genre tags for user's taste profile."""
    artists = prof.top_artists(50)
    if not artists:
        return []
    meta = await _ensure_artist_meta(db, artists, fetch_deezer=False, fetch_lastfm=False, max_fetch=0)
    if not meta:
        meta = await _ensure_artist_meta(db, artists[:8], fetch_deezer=False, max_fetch=6)
    weights = _collect_profile_tag_weights(prof, meta, artists, weighted_by_score=False, allow_umbrella=False)
    if not weights:
        weights = _collect_profile_tag_weights(prof, meta, artists, weighted_by_score=False, allow_umbrella=True)
    return [tg for tg, _ in weights.most_common(limit)]


async def get_profile_style_breakdown(
    prof: TasteProfile,
    limit: int = 5,
    *,
    db: Database | None = None,
) -> list[tuple[str, int]]:
    """Return user's dominant musical styles as normalized integer percentages totaling 100."""
    artists = prof.top_artists(50)
    if not artists:
        return []
    meta = await _ensure_artist_meta(db, artists, fetch_deezer=False, fetch_lastfm=False, max_fetch=0)
    weights = _collect_profile_tag_weights(prof, meta, artists, weighted_by_score=True, allow_umbrella=False)
    if not weights:
        weights = _collect_profile_tag_weights(prof, meta, artists, weighted_by_score=True, allow_umbrella=True)
    top = weights.most_common(limit)
    total = sum(v for _, v in top)
    if total <= 0:
        return []
    out = [(tg, max(1, round(v * 100.0 / total))) for tg, v in top]
    diff = 100 - sum(p for _, p in out)
    if out and diff != 0:
        t0, p0 = out[0]
        out[0] = (t0, max(1, p0 + diff))
    return out


_IGNORED_ARTIST_NAMES: frozenset[str] = frozenset(
    {"", "unknown", "неизвестный исполнитель", "various artists", "va"}
)
_BG_META_TASKS: set[asyncio.Task[Any]] = set()
_NEG_META_CHECKED_AT: dict[str, float] = {}


async def _build_affinity_model(
    db: Database,
    prof: TasteProfile,
    *,
    allow_network: bool = False,
) -> tuple[_AffinityModel, dict[str, dict[str, Any]]]:
    """Build positive/negative neighbor graph & specific-tag affinity from cached artist metadata."""
    # Positive anchors: when user has parsed playlists, anchor ~67% in parsed library + ~33% in recent bot likes
    pos_names: list[str] = []
    seen_pos: set[str] = set()
    if prof.has_parsed_library:
        # Prioritize top ❤️ Favorites artists first (~12 slots), then fill remaining up to 24 from imported favorites
        fav_anchor_rows = sorted(
            (
                (ak, cnt)
                for ak, cnt in prof.liked_artist_counts.items()
                if cnt >= 2
                and ak not in prof.disliked_artists
                and prof.artist_dislikes[ak] == 0
                and prof.seed_neg[ak] == 0
                and ak in prof.artist_display
            ),
            key=lambda x: (x[1], prof.artist_scores.get(x[0], 0.0)),
            reverse=True,
        )
        for ak, _ in fav_anchor_rows[:12]:
            if ak not in seen_pos:
                seen_pos.add(ak)
                pos_names.append(prof.artist_display[ak])
        for a in prof.top_artists(24):
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if ak and ak not in seen_pos and ak not in prof.disliked_artists:
                seen_pos.add(ak)
                pos_names.append(a)
            if len(pos_names) >= 24:
                break
        for a, _, _, _ in prof.recent_likes[:12]:
            first = primary_artist_name(a)
            ak = (extract_artist_keys(first) or [artist_key(first)])[0]
            if not ak or ak in seen_pos or ak in prof.disliked_artists:
                continue
            if (
                ((prof.parsed_artist_counts[ak] >= 3) or (prof.liked_artist_counts[ak] >= 2))
                and prof.artist_dislikes[ak] == 0
                and prof.seed_neg[ak] == 0
            ):
                seen_pos.add(ak)
                pos_names.append(first)
            if len(pos_names) >= 24:
                break
    else:
        for a, _, _, _ in prof.recent_likes[:12]:
            first = primary_artist_name(a)
            ak = (extract_artist_keys(first) or [artist_key(first)])[0]
            if ak and ak not in seen_pos and ak not in prof.disliked_artists:
                seen_pos.add(ak)
                pos_names.append(first)
        for a in prof.top_artists(16):
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if ak and ak not in seen_pos:
                seen_pos.add(ak)
                pos_names.append(a)
            if len(pos_names) >= 24:
                break

    neg_names = [
        nm for nm in prof.disliked_artist_names[:20] if nm.strip().lower() not in _IGNORED_ARTIST_NAMES
    ]
    pos_meta, neg_meta = await asyncio.gather(
        _ensure_artist_meta(db, pos_names, fetch_deezer=False, fetch_lastfm=False, max_fetch=0),
        _ensure_artist_meta(db, neg_names, fetch_deezer=False, fetch_lastfm=False, max_fetch=0),
    )
    now_m = time.monotonic()
    missing_neg: list[str] = []
    for nm in neg_names[:4]:
        ak = (extract_artist_keys(nm) or [artist_key(nm)])[0]
        rec = neg_meta.get(ak)
        if rec and rec.get("similar"):
            continue
        if rec and rec.get("deezer_id") == "none":
            continue
        checked_at = _NEG_META_CHECKED_AT.get(ak)
        if checked_at is not None and (now_m - checked_at) < 86400.0:
            continue
        missing_neg.append(nm)

    if missing_neg:
        batch_neg = missing_neg[:3]
        for nm in batch_neg:
            ak = (extract_artist_keys(nm) or [artist_key(nm)])[0]
            if ak:
                _NEG_META_CHECKED_AT[ak] = now_m
        if allow_network:
            try:
                fetched_neg = await asyncio.wait_for(
                    _ensure_artist_meta(db, batch_neg, fetch_deezer=True, fetch_lastfm=False, max_fetch=3),
                    timeout=3.5,
                )
                neg_meta.update(fetched_neg)
            except Exception as e:
                log.debug("neg artist meta enrich skipped: %r", e)
        else:
            async def _bg_neg_meta() -> None:
                try:
                    await asyncio.wait_for(
                        _ensure_artist_meta(db, batch_neg, fetch_deezer=True, fetch_lastfm=False, max_fetch=3),
                        timeout=6.0,
                    )
                except Exception:
                    pass

            task = asyncio.create_task(_bg_neg_meta(), name="recs_bg_neg_meta")
            _BG_META_TASKS.add(task)
            task.add_done_callback(_BG_META_TASKS.discard)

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
        seen_anchor_neighbors: set[str] = set()
        for s_idx, sim in enumerate(rec.get("similar") or []):
            sak = (extract_artist_keys(sim) or [artist_key(sim)])[0]
            if sak and sak not in prof.disliked_artists:
                aff.pos_neighbors[sak] = aff.pos_neighbors.get(sak, 0.0) + w * max(0.4, 1.0 - s_idx * 0.08)
                if sak not in seen_anchor_neighbors:
                    seen_anchor_neighbors.add(sak)
                    aff.pos_neighbor_support[sak] += 1
        for tg in clean_style_tags(rec.get("tags") or []):
            pos_tag_w[tg] += w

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
        for tg in clean_style_tags(rec.get("tags") or []):
            neg_tag_w[tg] += w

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
    pos_sup = max((aff.pos_neighbor_support.get(k, 0) for k in eks), default=0)
    strong_pos = (len(aff.pos_neighbor_support) < 20) or (pos_sup >= 2) or (pos_n >= 1.5)
    neg_n = max((aff.neg_neighbors.get(k, 0.0) for k in eks), default=0.0)

    if pos_n > 0 and neg_n == 0:
        delta += min(0.45, 0.22 * pos_n) if strong_pos else min(0.12, 0.08 * pos_n)
    elif neg_n > 0 and not is_liked_art:
        if pos_n == 0 and not is_known_pos:
            # Strong anti-pop / anti-toxic-cluster suppression for disliked artist neighbors
            delta -= min(2.4, 1.45 * neg_n)
        else:
            # Borderline artist connected to both liked & disliked clusters: balanced offset
            delta += min(0.28, 0.18 * pos_n) - min(0.45, 0.28 * neg_n)

    # Penalize known artists whose score went negative after a dislike
    min_art_sc = min((prof.artist_scores.get(k, 0.0) for k in eks), default=0.0)
    if min_art_sc < -1.0 and not is_liked_art:
        delta -= 0.60

    # Net dislike penalty even for core artists not yet hard-banned
    max_dis = max((prof.artist_dislikes[k] for k in eks), default=0)
    max_bot_likes = max((prof.liked_artist_counts[k] for k in eks), default=0)
    net_dis = max_dis - max_bot_likes
    if max_dis > 0 and net_dis > 0:
        if max_dis >= 2 and max_bot_likes == 0:
            delta -= 1.45
        elif max_dis >= 2:
            delta -= 1.05
        else:
            delta -= 0.55

    # Specific sub-genre tag alignment (if artist metadata is cached)
    primary_ak = eks[0]
    rec = meta_map.get(primary_ak)
    if rec and rec.get("tags") and aff.tag_affinity:
        cleaned_tags = clean_style_tags(rec["tags"])
        matched = [aff.tag_affinity[tg] for tg in cleaned_tags if tg in aff.tag_affinity]
        if matched:
            avg_tag = sum(matched) / len(matched)
            delta += avg_tag * 0.45

    delta += prof.exposure_penalty(artist)
    return delta


def _rescore_pool(
    pool: list[dict[str, Any]],
    prof: TasteProfile,
    aff: _AffinityModel,
    meta_map: dict[str, dict[str, Any]],
    mode: str,
    *,
    vibe: str = "",
) -> list[dict[str, Any]]:
    """Idempotently recompute style-first scores and enforce artist diversity cap across pool."""
    cleaned: list[dict[str, Any]] = []
    for item in pool:
        fp = item["fp"]
        artist = item["artist"]
        title = item["title"]
        if prof.is_track_disliked(artist, title, fp) or prof.is_artist_blocked(artist):
            continue
        if mode in ("balance", "discovery", "seed") and prof.is_liked_track(artist, title, fp):
            continue
        if is_junk_recommendation(artist, title, int(item.get("duration_s") or 0)):
            continue

        is_known = prof.is_known_track(artist, title, fp)
        item["familiar"] = is_known
        eks = extract_artist_keys(artist) or ([artist_key(artist)] if artist_key(artist) else [])
        is_familiar_artist = any(prof.artist_positives[k] > 0 or k in prof.liked_artists for k in eks)
        pos_n = max((aff.pos_neighbors.get(k, 0.0) for k in eks), default=0.0)
        pos_sup = max((aff.pos_neighbor_support.get(k, 0) for k in eks), default=0)
        is_verified_neighbor = (pos_n > 0) and ((len(aff.pos_neighbor_support) < 20) or (pos_sup >= 2) or (pos_n >= 1.5))
        seed_artists = list(dict.fromkeys(sa for sa in (item.get("seed_artists") or []) if sa))
        if seed_artists and all(prof.is_poison_seed(sa) for sa in seed_artists) and not is_familiar_artist and not is_verified_neighbor:
            continue

        base = float(item.get("base_score", item.get("score", 0.5)))

        # Apply online Bayesian source and live seed quality multipliers dynamically
        srcs = item.get("sources") or []
        non_fav = [s for s in srcs if s != "favorites"]
        if non_fav:
            src_mult = sum(prof.source_weights.get(s, 1.0) for s in non_fav) / len(non_fav)
        else:
            src_mult = 1.0
        if seed_artists:
            avg_seed_qual = sum(prof.seed_quality.get(sa, 1.0) for sa in seed_artists) / len(seed_artists)
            seed_adj = max(0.35, min(1.25, avg_seed_qual))
        else:
            seed_adj = 1.0

        # Mode steering: keep discovery truly style-first without looping library artists
        mode_mult = 1.0
        if mode == "discovery" and is_known:
            mode_mult = 0.12
        elif mode in ("balance", "seed") and is_known:
            mode_mult = 0.55
        elif mode == "familiar" and not is_known:
            mode_mult = 0.35

        # Tiered novelty: reward style-verified fresh artists without boosting unverified mood-chip drift
        is_verified_fresh = is_verified_neighbor or (len(seed_artists) >= 2) or (len(set(non_fav)) >= 2)
        only_mood_chip = bool(non_fav) and set(non_fav) == {"ytm_mood_radio"}
        novelty_delta = 0.0
        if not is_familiar_artist:
            if only_mood_chip and not is_verified_fresh:
                novelty_delta = 0.0
            elif mode == "discovery" or vibe == "deep":
                novelty_delta = 0.75 if is_verified_fresh else 0.20
            elif mode in ("balance", "seed"):
                novelty_delta = 0.38 if is_verified_fresh else 0.10
        elif mode == "discovery":
            novelty_delta = -0.25

        # Multi-source and multi-seed consensus bonus
        consensus = 0.20 * max(0, len(set(srcs)) - 1) + 0.35 * max(0, len(seed_artists) - 1)
        aff_delta = _score_candidate_affinity(artist, meta_map, aff, prof)
        jitter = float(item.get("jitter", 0.0))

        # Soft cooldown penalty for tracks already served in Wave during the last 48h
        cooldown_penalty = 0.0
        if prof.recent_wave_keys and (track_identity_keys(artist, title) & prof.recent_wave_keys):
            cooldown_penalty = -0.90

        item["score"] = round(
            base * src_mult * seed_adj * mode_mult + consensus + aff_delta + novelty_delta + jitter + cooldown_penalty,
            4,
        )
        if is_known:
            item["why"] = "familiar"
        elif vibe:
            item["why"] = f"vibe:{vibe}"
        elif not is_familiar_artist:
            item["why"] = "fresh_style"
        else:
            item["why"] = "style_match"
        cleaned.append(item)

    cleaned.sort(key=lambda x: x["score"], reverse=True)

    # Enforce pool-wide artist diversity so top library artists never monopolize the pool
    per_artist_pool_cap = 5 if mode == "familiar" else 3
    pool_art_cnt: Counter[str] = Counter()
    capped: list[dict[str, Any]] = []
    for item in cleaned:
        eks = extract_artist_keys(item["artist"]) or ([artist_key(item["artist"])] if artist_key(item["artist"]) else [])
        if any(pool_art_cnt[k] >= per_artist_pool_cap for k in eks if k):
            continue
        for k in eks:
            if k:
                pool_art_cnt[k] += 1
        capped.append(item)
    return capped


def _select_wave_seeds(prof: TasteProfile, *, count: int = 6, vibe: str = "") -> list[tuple[str, str]]:
    """Select diverse non-poison seeds: place core library anchors + 1-2 recent likes inside seeds[:3]."""
    seeds: list[tuple[str, str]] = []
    used_artists: set[str] = set()

    def _safe_like_anchor(artist_name: str, title_name: str) -> bool:
        if prof.is_artist_blocked(artist_name) or is_junk_recommendation(artist_name, title_name):
            return False
        ak = (extract_artist_keys(artist_name) or [artist_key(artist_name)])[0]
        if not ak or prof.artist_dislikes[ak] > 0 or prof.artist_scores.get(ak, 0.0) <= 0 or prof.is_poison_seed(ak):
            return False
        return True

    like_source = prof.all_likes if prof.all_likes else prof.recent_likes
    like_pool = [
        (a, t, ts)
        for a, t, _, ts in like_source
        if _safe_like_anchor(a, t)
    ]

    if prof.has_parsed_library:
        now = time.time()
        trusted_likes = [
            (a, t, ts)
            for a, t, ts in like_pool
            if (
                (
                    ((ak := (extract_artist_keys(a) or [artist_key(a)])[0]) in prof.parsed_artist_counts and prof.parsed_artist_counts[ak] >= 3)
                    or prof.liked_artist_counts[ak] >= 2
                )
                and prof.seed_quality.get(ak, 1.0) >= 0.85
            )
        ]

        distinct_like_artists = len({(extract_artist_keys(a) or [artist_key(a)])[0] for a, _, _ in trusted_likes})
        like_seeds: list[tuple[str, str]] = []
        if trusted_likes and count >= 3:
            if len(trusted_likes) >= 15 and distinct_like_artists >= 5 and count >= 4:
                like_target = min(4, count - 2)
            else:
                like_target = 1

            # Reserve at most 1 slot for a fresh (<72h) favorite like, and fill rest across ALL Favorites weighted by artist love
            fresh_head = [x for x in trusted_likes[:10] if (now - x[2]) < 72 * 3600]
            if fresh_head:
                random.shuffle(fresh_head)
                for a, t, _ in fresh_head:
                    ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                    if ak and ak not in used_artists:
                        used_artists.add(ak)
                        like_seeds.append((primary_artist_name(a), t))
                        break

            if len(like_seeds) < like_target:
                weighted_favs: list[tuple[float, str, str, str]] = []
                for a, t, _ in trusted_likes:
                    ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                    if not ak or ak in used_artists:
                        continue
                    w = max(0.5, (prof.liked_artist_counts[ak] ** 0.85) * prof.seed_quality.get(ak, 1.0))
                    r = max(1e-9, random.random())
                    weighted_favs.append((r ** (1.0 / w), ak, a, t))
                weighted_favs.sort(key=lambda x: x[0], reverse=True)
                for _, ak, a, t in weighted_favs:
                    if ak in used_artists:
                        continue
                    used_artists.add(ak)
                    like_seeds.append((primary_artist_name(a), t))
                    if len(like_seeds) >= like_target:
                        break

        top5_aks: set[str] | None = None
        if vibe == "deep":
            top5_aks = {
                ak
                for ak, _ in sorted(
                    ((k, sc) for k, sc in prof.parsed_artist_scores.items() if sc > 0 and k not in prof.disliked_artists),
                    key=lambda x: x[1],
                    reverse=True,
                )[:5]
            }

        core_target = max(1, count - len(like_seeds))
        core_seeds: list[tuple[str, str]] = []
        for a, t, _, _ in prof.sample_parsed_tracks(
            core_target,
            exclude_artists=used_artists,
            exclude_recent=True,
            for_seeds=True,
            deprioritize_artists=top5_aks,
        ):
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if not ak or ak in used_artists:
                continue
            used_artists.add(ak)
            core_seeds.append((primary_artist_name(a), t))
            if len(core_seeds) >= core_target:
                break

        # Interleave so seeds[:3] puts Favorites in primary radio slots when >=2 are picked
        if len(like_seeds) >= 2:
            seeds.append(like_seeds.pop(0))
            if core_seeds:
                seeds.append(core_seeds.pop(0))
            seeds.append(like_seeds.pop(0))
        else:
            if core_seeds:
                seeds.append(core_seeds.pop(0))
            if like_seeds:
                seeds.append(like_seeds.pop(0))
            if core_seeds:
                seeds.append(core_seeds.pop(0))
        while core_seeds or like_seeds:
            if like_seeds:
                seeds.append(like_seeds.pop(0))
            if core_seeds:
                seeds.append(core_seeds.pop(0))
        seeds = seeds[:count]
    else:
        # No parsed playlists -> use explicit likes first
        if like_pool:
            now = time.time()
            head = like_pool[:1] if (now - like_pool[0][2]) < 72 * 3600 else []
            rest = list(like_pool[len(head) : 14])
            random.shuffle(rest)
            for a, t, _ in head + rest:
                ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                if not ak or ak in used_artists:
                    continue
                used_artists.add(ak)
                seeds.append((primary_artist_name(a), t))
                if len(seeds) >= min(3, count):
                    break

    # Fill any remaining slots with quality-weighted non-poison top tracks
    if len(seeds) < count:
        candidates = prof.top_tracks(24)
        weighted: list[tuple[float, str, str, str]] = []
        for a, t, _, sc in candidates:
            ak = (extract_artist_keys(a) or [artist_key(a)])[0]
            if not ak or ak in used_artists or prof.is_poison_seed(ak) or is_junk_recommendation(a, t):
                continue
            qual = prof.seed_quality.get(ak, 1.0)
            weighted.append((max(0.1, sc * qual) * random.uniform(0.65, 1.35), ak, a, t))
        weighted.sort(key=lambda x: x[0], reverse=True)
        for _, ak, a, t in weighted:
            if ak in used_artists:
                continue
            used_artists.add(ak)
            seeds.append((primary_artist_name(a), t))
            if len(seeds) >= count:
                break

    return seeds


_RAP_SUBGENRES: frozenset[str] = frozenset(
    {"trap", "cloud rap", "drill", "boom bap", "pluggnb", "memphis rap", "dirty south", "rage", "emo rap"}
)


def _build_style_queries(
    aff: _AffinityModel,
    meta_map: dict[str, dict[str, Any]],
    vibe: str,
) -> list[str]:
    """Generate 2 curated hip-hop/style-safe playlist search queries grounded in user styles and Vibe."""
    if vibe == "drive":
        return ["trap hip hop hype", "russian trap rap"]
    if vibe == "chill":
        return ["cloud rap chill", "melodic hip hop night"]
    if vibe == "deep":
        return ["underground hip hop rap", "pluggnb rap"]

    top_tags = [tg for tg, val in sorted(aff.tag_affinity.items(), key=lambda x: x[1], reverse=True) if val > 0][:3]
    if not top_tags:
        agg: Counter[str] = Counter()
        for rec in meta_map.values():
            for tg in clean_style_tags(rec.get("tags") or []):
                agg[tg] += 1
        top_tags = [tg for tg, _ in agg.most_common(3)]
    has_rap_ctx = any(tg in _RAP_SUBGENRES or "rap" in tg or "hip" in tg for tg in top_tags)
    if len(top_tags) >= 2:
        if has_rap_ctx:
            return [f"{top_tags[0]} hip hop", f"{top_tags[0]} {top_tags[1]} rap"]
        return [f"{top_tags[0]} {top_tags[1]}", f"{top_tags[0]} mix"]
    if top_tags:
        suffix = "hip hop" if has_rap_ctx else "mix"
        return [f"{top_tags[0]} {suffix}", f"{top_tags[0]} rap" if has_rap_ctx else f"{top_tags[0]} vibe"]
    return ["cloud rap hip hop", "pluggnb rap"]


def _ytm_radio_coherence(
    ytracks: list[CatalogTrack],
    seed_ak: str,
    core_taste_aks: set[str],
) -> tuple[int, float]:
    """Return (overlap_hits, overlap_ratio) among non-seed tracks in a YTM radio queue."""
    non_seed = [
        tr
        for tr in ytracks
        if seed_ak not in (extract_artist_keys(tr.artist) or [artist_key(tr.artist)])
    ]
    if not non_seed:
        return 0, 1.0
    hits = sum(
        1
        for tr in non_seed
        if any(k in core_taste_aks for k in (extract_artist_keys(tr.artist) or [artist_key(tr.artist)]))
    )
    return hits, hits / len(non_seed)


async def _gather_candidates(
    db: Database,
    seeds: list[tuple[str, str]],
    top_artists: list[str],
    prof: TasteProfile,
    aff: _AffinityModel,
    meta_map: dict[str, dict[str, Any]],
    *,
    mode: str = "balance",
    vibe: str = "",
    light_boost_only: bool = False,
    fast_budget: float | None = None,
) -> list[dict[str, Any]]:
    """Style-first gathering: pure RDAMVM YTM Radio + optional clean ATV Vibe chip + primary Deezer tops."""
    deadline = (time.monotonic() + fast_budget) if fast_budget else None

    def _rem(cap: float) -> float:
        if deadline is None:
            return cap
        return max(0.0, min(cap, deadline - time.monotonic()))

    async def _bounded(coro: Any, timeout: float | None, default: Any = None) -> Any:
        if timeout is None:
            return await coro
        try:
            return await asyncio.wait_for(coro, timeout=timeout)
        except Exception:
            return default

    # Never use RDATiXv ('discover') — it drifts off-genre and serves UGC reuploads
    primary_specs: list[tuple[str, str, str, bool, str, float, str]] = []  # (a, t, mood, atv_only, src, weight, sak)
    use_vibe_chip = (not light_boost_only) and (vibe in ("chill", "drive", "deep")) and len(seeds) >= 3
    primary_count = 2 if light_boost_only else 3
    for idx, (artist, title) in enumerate(seeds[:primary_count]):
        sak = (extract_artist_keys(artist) or [artist_key(artist)])[0]
        if use_vibe_chip and idx == 2:
            mood_w = 0.80 if vibe == "chill" else 0.95
            primary_specs.append((artist, title, vibe, True, "ytm_mood_radio", mood_w, sak))
        else:
            primary_specs.append((artist, title, "", False, "ytm_radio", 1.32, sak))

    p1_ytm_timeout = max(2.0, _rem(3.8)) if deadline is not None else None
    ytm_tasks = [
        _bounded(
            ytm_radio_with_context(artist, title, limit=20 if atv_only else 22, mood=m_chip, atv_only=atv_only),
            p1_ytm_timeout,
            default={},
        )
        for artist, title, m_chip, atv_only, _, _, _ in primary_specs
    ]

    # 2. Container for unpacked Wave 1/2 sources (foreign style playlists removed to prevent non-style bleed)
    source_meta: list[tuple[str, float, str]] = []  # (src_name, base_weight, seed_artist_key)

    # Prepare priority library artists for Deezer IDs / similar artists / familiar-deep-cuts
    prio_artists: list[str] = []
    seen_pa: set[str] = set()
    if not light_boost_only:
        if prof.has_parsed_library and mode != "seed":
            parsed_cand: list[tuple[str, str]] = []
            for a in top_artists[:10]:
                first = primary_artist_name(a)
                ak = (extract_artist_keys(first) or [artist_key(first)])[0]
                if ak and ak not in seen_pa and ak not in prof.disliked_artists:
                    seen_pa.add(ak)
                    parsed_cand.append((ak, first))
            like_cand: list[tuple[str, str]] = []
            fav_top_rows = [
                (ak, prof.artist_display[ak])
                for ak, cnt in sorted(
                    prof.liked_artist_counts.items(),
                    key=lambda x: (x[1], prof.artist_scores.get(x[0], 0.0)),
                    reverse=True,
                )[:15]
                if cnt >= 2
                and ak not in seen_pa
                and ak not in prof.disliked_artists
                and prof.artist_dislikes[ak] == 0
                and prof.seed_neg[ak] == 0
                and ak in prof.artist_display
            ]
            random.shuffle(fav_top_rows)
            for ak, disp in fav_top_rows:
                if ak not in seen_pa:
                    seen_pa.add(ak)
                    like_cand.append((ak, disp))
                    if len(like_cand) >= 5:
                        break
            p_idx = 0
            l_idx = 0
            while p_idx < len(parsed_cand) or l_idx < len(like_cand):
                if l_idx < len(like_cand):
                    prio_artists.append(like_cand[l_idx][1])
                    l_idx += 1
                if p_idx < len(parsed_cand):
                    prio_artists.append(parsed_cand[p_idx][1])
                    p_idx += 1
        else:
            _fallback_src = [(x, "", "", 0) for x in top_artists[:6]] if mode == "seed" else (prof.recent_likes[:6] + [(x, "", "", 0) for x in top_artists[:6]])
            for a, _, _, _ in _fallback_src:
                first = primary_artist_name(a)
                ak = (extract_artist_keys(first) or [artist_key(first)])[0]
                if ak and ak not in seen_pa and ak not in prof.disliked_artists:
                    seen_pa.add(ak)
                    prio_artists.append(first)

    # Fire YTM radios + priority artist meta resolution concurrently (bounded to 2 fetches)
    p1_meta_timeout = max(1.5, _rem(2.5)) if deadline is not None else None
    prio_coro = (
        _bounded(
            _ensure_artist_meta(db, prio_artists[:6], fetch_deezer=True, fetch_lastfm=False, max_fetch=2),
            p1_meta_timeout,
            default={},
        )
        if (not light_boost_only and prio_artists)
        else asyncio.sleep(0, result={})
    )
    ytm_results, prio_meta = await asyncio.gather(
        asyncio.gather(*ytm_tasks, return_exceptions=True),
        prio_coro,
    )
    ytm_results_list = list(ytm_results)
    init_fetched: list[Any] = []
    if isinstance(prio_meta, dict):
        meta_map.update(prio_meta)

    # Taste-coherence check filters sparse-graph YTM pop fallback (e.g. unknown SoundCloud seeds jumping to pop)
    neighbor_core = (
        {ak for ak, sup in aff.pos_neighbor_support.items() if sup >= 2}
        if len(aff.pos_neighbor_support) >= 15
        else set(aff.pos_neighbors.keys())
    )
    core_taste_aks: set[str] = (
        {ak for ak, cnt in prof.parsed_artist_counts.items() if cnt >= 2 and ak not in prof.disliked_artists}
        | {ak for ak, cnt in prof.liked_artist_counts.items() if cnt >= 2 and ak not in prof.disliked_artists}
        | neighbor_core
    )
    check_coherence = len(core_taste_aks) >= 25 and mode != "seed"

    def _eval_ytm(spec: tuple[str, str, str, bool, str, float, str], yres: Any) -> tuple[bool, float, bool, bool]:
        if not isinstance(yres, dict):
            return False, 0.0, False, False
        ytracks = yres.get("tracks") or []
        if not ytracks:
            return False, 0.0, False, False
        _, _, _, _, src_n, src_w, sak = spec
        if check_coherence and len(ytracks) >= 6:
            hits, ratio = _ytm_radio_coherence(ytracks, sak, core_taste_aks)
            if hits == 0:
                return False, 0.0, False, False
            if ratio < 0.25:
                return True, src_w * 0.50, False, False
        is_good = src_n == "ytm_radio" and len(ytracks) >= 3
        return True, src_w, True, is_good

    accepted_ytm: list[tuple[str, float, str, dict[str, Any], bool]] = []
    good_rdamvm = 0
    for spec, yres in zip(primary_specs, ytm_results_list, strict=False):
        ok, eff_w, allow_rel, is_good = _eval_ytm(spec, yres)
        if ok:
            accepted_ytm.append((spec[4], eff_w, spec[6], yres, allow_rel))
        if is_good:
            good_rdamvm += 1

    # Seed-lookup / coherence fallback: if <2 primary RDAMVM radios produced coherent tracks, fire clean seeds[3:5]
    if not light_boost_only and good_rdamvm < 2 and len(seeds) > 3 and (deadline is None or _rem(2.2) >= 1.2):
        fb_specs = [
            (a, t, "", False, "ytm_radio", 1.25, (extract_artist_keys(a) or [artist_key(a)])[0])
            for a, t in seeds[3:5]
        ]
        fb_timeout = _rem(2.2) if deadline is not None else None
        fb_results = await asyncio.gather(
            *(
                _bounded(ytm_radio_with_context(a, t, limit=20, mood="", atv_only=False), fb_timeout, default={})
                for a, t, _, _, _, _, _ in fb_specs
            ),
            return_exceptions=True,
        )
        for spec, yres in zip(fb_specs, fb_results, strict=False):
            ok, eff_w, allow_rel, _ = _eval_ytm(spec, yres)
            if ok:
                accepted_ytm.append((spec[4], eff_w, spec[6], yres, allow_rel))

    # Unpack coherent YTM radio tracks & collect Watch-Next "Related" browseIds
    related_bids: list[tuple[str, str]] = []
    seen_bids: set[str] = set()
    for src_n, src_w, sak, yres, allow_rel in accepted_ytm:
        ytracks = yres.get("tracks") or []
        if ytracks:
            source_meta.append((src_n, src_w, sak))
            init_fetched.append(ytracks)
        bid = str(yres.get("related_browse_id") or "")
        if allow_rel and bid and bid not in seen_bids and len(related_bids) < 2:
            seen_bids.add(bid)
            related_bids.append((bid, sak))

    # 3. Wave 2 collapsed into ONE parallel batch: YTM Related tab + Deep Cuts + DB-cached Similar Artists
    run_wave2 = (deadline is None) or (_rem(2.0) >= 0.7)
    w2_timeout = _rem(2.0) if deadline is not None else None
    rel_tasks = (
        [_bounded(ytm_related_tracks_and_artists(bid, track_limit=20, artist_limit=8), w2_timeout, default=([], [])) for bid, _ in related_bids]
        if run_wave2
        else []
    )
    deep_tasks: list[Any] = []
    deep_meta: list[tuple[str, float, str]] = []
    sim_tasks: list[Any] = []
    sim_meta_list: list[tuple[str, float, str]] = []
    uncached_sim_candidates: list[tuple[str, str]] = []
    seen_sim = set(seen_pa) | set(prof.disliked_artists)

    if not light_boost_only and run_wave2:
        if mode in ("balance", "familiar") and prio_artists:
            max_deep_artists = 5 if mode == "familiar" else 3
            per_deep_limit = 8 if mode == "familiar" else 4
            deep_cnt = 0
            for a in prio_artists[:6]:
                ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                dz_id = _valid_deezer_id(meta_map.get(ak))
                if dz_id:
                    deep_tasks.append(_bounded(deezer_artist_top(dz_id, limit=per_deep_limit, primary_only=True), w2_timeout, default=[]))
                    deep_meta.append(("liked_artist_top", 0.96 if mode == "balance" else 1.15, ak))
                    deep_cnt += 1
                    if deep_cnt >= max_deep_artists:
                        break

        if mode in ("balance", "discovery"):
            cached_sim_candidates: list[tuple[str, str]] = []
            for a in prio_artists[:5]:
                if len(cached_sim_candidates) >= 10:
                    break
                ak = (extract_artist_keys(a) or [artist_key(a)])[0]
                for sim_name in (meta_map.get(ak) or {}).get("similar", [])[:6]:
                    sak = (extract_artist_keys(sim_name) or [artist_key(sim_name)])[0]
                    if not sak or sak in seen_sim or prof.artist_positives[sak] > 2:
                        continue
                    if aff.neg_neighbors.get(sak, 0.0) > 0 and aff.pos_neighbors.get(sak, 0.0) == 0:
                        continue
                    seen_sim.add(sak)
                    cached_sim_candidates.append((sim_name, ak))
                    if len(cached_sim_candidates) >= 10:
                        break

            if cached_sim_candidates:
                local_sim_meta = await _ensure_artist_meta(
                    db, [n for n, _ in cached_sim_candidates], fetch_deezer=False, fetch_lastfm=False, max_fetch=0
                )
                meta_map.update(local_sim_meta)
                for sim_name, seed_ak in cached_sim_candidates:
                    sak = (extract_artist_keys(sim_name) or [artist_key(sim_name)])[0]
                    dz_id = _valid_deezer_id(meta_map.get(sak))
                    if dz_id:
                        sim_tasks.append(_bounded(deezer_artist_top(dz_id, limit=4, primary_only=True), w2_timeout, default=[]))
                        sim_meta_list.append(("similar_artist_top", 1.12, seed_ak))
                    else:
                        uncached_sim_candidates.append((sim_name, seed_ak))

    rel_coro = asyncio.gather(*rel_tasks, return_exceptions=True) if rel_tasks else asyncio.sleep(0, result=[])
    deep_coro = asyncio.gather(*deep_tasks, return_exceptions=True) if deep_tasks else asyncio.sleep(0, result=[])
    sim_coro = asyncio.gather(*sim_tasks, return_exceptions=True) if sim_tasks else asyncio.sleep(0, result=[])

    rel_results, deep_fetched, sim_fetched = await asyncio.gather(rel_coro, deep_coro, sim_coro)

    ytm_related_artists: list[tuple[str, str]] = []
    for (_, sak), rres in zip(related_bids, rel_results, strict=False):
        if isinstance(rres, tuple) and len(rres) == 2:
            r_tracks, r_artists = rres
            if r_tracks:
                rel_w = 1.28
                if check_coherence and len(r_tracks) >= 6:
                    hits, ratio = _ytm_radio_coherence(r_tracks, sak, core_taste_aks)
                    if hits == 0:
                        r_tracks = []
                    elif ratio < 0.25:
                        rel_w = 0.64
                if r_tracks:
                    source_meta.append(("ytm_related", rel_w, sak))
                    init_fetched.append(r_tracks)
            for ra in r_artists:
                ytm_related_artists.append((ra, sak))

    source_meta.extend(deep_meta)
    source_meta.extend(sim_meta_list)
    wave2_fetched: list[Any] = list(deep_fetched) + list(sim_fetched)

    # Extra live Deezer lookup ONLY when pool collected so far is small & budget permits
    total_so_far = sum(len(x) for x in init_fetched if isinstance(x, list)) + sum(
        len(x) for x in wave2_fetched if isinstance(x, list)
    )
    extra_thresh = 25 if deadline is not None else 35
    if (
        total_so_far < extra_thresh
        and not light_boost_only
        and mode in ("balance", "discovery")
        and (deadline is None or _rem(1.5) >= 1.0)
    ):
        extra_candidates: list[tuple[str, str]] = []
        for sim_name, sak_seed in ytm_related_artists:
            sak = (extract_artist_keys(sim_name) or [artist_key(sim_name)])[0]
            if not sak or sak in seen_sim or prof.artist_positives[sak] > 1:
                continue
            if aff.neg_neighbors.get(sak, 0.0) > 0 and aff.pos_neighbors.get(sak, 0.0) == 0:
                continue
            seen_sim.add(sak)
            extra_candidates.append((sim_name, sak_seed))
            if len(extra_candidates) >= 8:
                break
        extra_candidates.extend(uncached_sim_candidates[: max(0, 8 - len(extra_candidates))])
        if extra_candidates:
            p3_meta_to = _rem(1.5) if deadline is not None else None
            extra_meta = await _bounded(
                _ensure_artist_meta(db, [n for n, _ in extra_candidates], fetch_deezer=True, fetch_lastfm=False, max_fetch=6),
                p3_meta_to,
                default={},
            )
            if isinstance(extra_meta, dict):
                meta_map.update(extra_meta)
            extra_tasks: list[Any] = []
            extra_task_meta: list[tuple[str, float, str]] = []
            p3_top_to = _rem(1.2) if deadline is not None else None
            if p3_top_to is None or p3_top_to >= 0.6:
                for sim_name, seed_ak in extra_candidates:
                    sak = (extract_artist_keys(sim_name) or [artist_key(sim_name)])[0]
                    dz_id = _valid_deezer_id(meta_map.get(sak))
                    if dz_id:
                        extra_tasks.append(_bounded(deezer_artist_top(dz_id, limit=4, primary_only=True), p3_top_to, default=[]))
                        extra_task_meta.append(("similar_artist_top", 1.12, seed_ak))
            if extra_tasks:
                extra_fetched = await asyncio.gather(*extra_tasks, return_exceptions=True)
                source_meta.extend(extra_task_meta)
                wave2_fetched.extend(extra_fetched)

    fetched = list(init_fetched) + list(wave2_fetched)

    # Aggregate & deduplicate candidates by canonical identity keys (merges collab variants too)
    pool_map: dict[str, dict[str, Any]] = {}
    key_to_fp: dict[str, str] = {}
    for (src_name, weight, seed_ak), res in zip(source_meta, fetched, strict=False):
        if not isinstance(res, list):
            continue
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
            if src_name == "liked_artist_top" and is_known:
                continue

            rank_bonus = max(0.32, 1.0 - idx * 0.04)
            score_add = weight * rank_bonus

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

    # Inject familiar favorites: generous in "familiar" mode, sparse & non-liked in "balance"
    if not light_boost_only and mode in ("balance", "familiar"):
        fav_cap = 24 if mode == "familiar" else 4
        if prof.has_parsed_library:
            if mode == "familiar":
                parsed_n = int(fav_cap * 0.75)
                fav_candidates = prof.sample_parsed_tracks(
                    parsed_n + 6, exclude_recent=False, max_per_artist=1
                ) + prof.top_tracks(max(6, fav_cap - parsed_n + 4))
            else:
                fav_candidates = prof.sample_parsed_tracks(fav_cap + 6, exclude_recent=True, max_per_artist=1)
        else:
            fav_candidates = prof.top_tracks(24 if mode == "familiar" else 20)
        if mode == "balance":
            random.shuffle(fav_candidates)
        injected = 0
        for a, t, ref, sc in fav_candidates:
            fp = fingerprint(a, t)
            if prof.is_track_disliked(a, t, fp) or prof.is_artist_blocked(a) or is_junk_recommendation(a, t):
                continue
            if mode != "familiar" and prof.is_liked_track(a, t, fp):
                continue
            id_keys = track_identity_keys(a, t)
            if mode == "balance" and (
                (prof.recent_like_keys and (id_keys & prof.recent_like_keys))
                or (prof.recent_wave_keys and (id_keys & prof.recent_wave_keys))
            ):
                continue
            boost = sc * (0.45 if mode == "familiar" else 0.14)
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

    # Local SQLite metadata enrichment for top candidate artists (0ms network)
    pre_sorted = sorted(pool_map.values(), key=lambda x: x["base_score"], reverse=True)
    top_cand_artists = [c["artist"] for c in pre_sorted[:60]]
    cand_meta = await _ensure_artist_meta(db, top_cand_artists, fetch_deezer=False, fetch_lastfm=False, max_fetch=0)
    meta_map.update(cand_meta)

    return _rescore_pool(list(pool_map.values()), prof, aff, meta_map, mode, vibe=vibe)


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
    exclude_liked: bool = False,
    max_per_seed: int | None = None,
) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    chosen_keys = _expand_shown_keys(shown_fps, pool, prof)
    artist_counts: Counter[str] = Counter()
    seed_counts: Counter[str] = Counter()
    fam_count = 0
    max_fam = _max_familiar_slots(count, familiar_target_ratio)

    def _is_fam(item: dict[str, Any]) -> bool:
        return bool(item.get("familiar")) or prof.is_known_track(item["artist"], item["title"], item.get("fp", ""))

    def _can_take(item: dict[str, Any], artist_cap: int, seed_cap: int, check_fam: bool) -> bool:
        fp = item["fp"]
        artist = item["artist"]
        title = item["title"]
        if _item_in_keys(item, chosen_keys):
            return False
        if prof.is_track_disliked(artist, title, fp) or prof.is_artist_blocked(artist):
            return False
        if exclude_liked and prof.is_liked_track(artist, title, fp):
            return False
        eks = extract_artist_keys(artist) or [artist_key(artist)]
        if any(artist_counts[k] >= artist_cap for k in eks if k):
            return False
        s_keys = [sa for sa in (item.get("seed_artists") or []) if sa]
        if len(s_keys) == 1 and seed_counts[s_keys[0]] >= seed_cap:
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
        s_keys = [sa for sa in (item.get("seed_artists") or []) if sa]
        if len(s_keys) == 1:
            seed_counts[s_keys[0]] += 1
        if _is_fam(item):
            fam_count += 1

    eff_seed_cap = max_per_seed if (max_per_seed is not None and max_per_seed > 0) else count
    cap_schedule: list[tuple[int, int]] = [(max_per_artist, eff_seed_cap)]
    if eff_seed_cap < count:
        for sc_step in range(eff_seed_cap + 1, count):
            cap_schedule.append((max_per_artist, sc_step))
        cap_schedule.append((max_per_artist, count))
    for acap in (max_per_artist + 1, max_per_artist + 2, count):
        cap_schedule.append((acap, count))

    # Relax seed/artist diversity before ever relaxing familiar cap, keeping familiar tracks strictly <= max_fam
    for artist_cap, seed_cap in cap_schedule:
        if len(chosen) >= count:
            break
        for item in pool:
            if _can_take(item, artist_cap, seed_cap, check_fam=True):
                _mark(item)
                if len(chosen) >= count:
                    break

    # Absolute last resort only if zero tracks could be picked (never force already-liked when exclude_liked=True)
    if not chosen and familiar_target_ratio != 0.0:
        for item in pool:
            if _can_take(item, count, count, check_fam=False):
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
            if item.get("cover_url") and not existing.get("cover_url"):
                existing["cover_url"] = item["cover_url"]
            if item.get("duration_s") and not existing.get("duration_s"):
                existing["duration_s"] = item["duration_s"]
            for k in id_keys:
                key_to_fp.setdefault(k, canon_fp)
    return list(by_fp.values())


_WAVE_PREFILL_TASKS: dict[int, asyncio.Task[Any]] = {}


async def _prefill_wave_pool(
    db: Database,
    user_id: int,
    active_mode: str,
    effective_mode: str,
    vibe: str,
    cur_seed_a: str,
    cur_seed_t: str,
    prof: TasteProfile,
    aff: _AffinityModel,
    meta_map: dict[str, dict[str, Any]],
) -> None:
    """Top up (or initialize) Wave session pool in background so the next batch tap returns instantaneously."""
    try:
        seeds = _select_wave_seeds(prof, count=6, vibe=vibe)
        artists = prof.sample_wave_artists(10)
        if not seeds:
            return
        fresh = await _gather_candidates(
            db, seeds, artists, prof, aff, meta_map, mode=effective_mode, vibe=vibe, light_boost_only=False
        )
        cur_sess = await db.get_wave_session(user_id)
        if cur_sess is not None:
            if cur_sess["mode"] != active_mode and (time.time() - cur_sess["updated_at"] <= 8 * 3600):
                return
            base_pool = list(cur_sess["pool"]) if cur_sess["mode"] == active_mode else []
            shown_fps = list(cur_sess["shown_fps"]) if cur_sess["mode"] == active_mode else []
        else:
            base_pool = []
            shown_fps = []
        merged = _rescore_pool(
            _merge_candidates(base_pool, fresh),
            prof,
            aff,
            meta_map,
            effective_mode,
            vibe=vibe,
        )
        await db.save_wave_session(user_id, active_mode, cur_seed_a, cur_seed_t, merged, shown_fps)
    except Exception as e:
        log.debug("background wave prefill skipped (%s): %r", user_id, e)
    finally:
        _WAVE_PREFILL_TASKS.pop(user_id, None)


async def warm_wave_pool_bg(db: Database, user_id: int) -> None:
    """Pre-warm Wave session pool in background when home opens so Wave starts in <1s."""
    existing = _WAVE_PREFILL_TASKS.get(user_id)
    if existing is not None and not existing.done():
        return
    try:
        sess = await db.get_wave_session(user_id)
        prof = await build_taste_profile(db, user_id)
        if prof.empty:
            return

        active_mode = "balance"
        seed_a = ""
        seed_t = ""
        need_warm = True
        if sess is not None and (time.time() - sess["updated_at"] <= 7 * 3600):
            base_m, vibe_m = split_wave_mode(sess["mode"])
            if base_m == "seed":
                return
            active_mode = join_wave_mode(base_m, vibe_m)
            seed_a = sess.get("seed_artist") or ""
            seed_t = sess.get("seed_title") or ""
            pool = list(sess["pool"])
            if pool and pool[0].get("v") == ALGO_VERSION:
                shown_keys = _expand_shown_keys(set(sess["shown_fps"]), pool, prof)
                rem = [p for p in pool if not _item_in_keys(p, shown_keys)]
                unfam = [p for p in rem if not p.get("familiar")]
                if len(unfam) >= 25 or (base_m == "familiar" and len(rem) >= 25):
                    need_warm = False
        if not need_warm:
            return

        base_m, vibe_m = split_wave_mode(active_mode)
        aff, meta_map = await _build_affinity_model(db, prof, allow_network=True)
        task = asyncio.create_task(
            _prefill_wave_pool(db, user_id, active_mode, base_m, vibe_m, seed_a, seed_t, prof, aff, meta_map)
        )
        _WAVE_PREFILL_TASKS[user_id] = task
    except Exception as e:
        log.debug("warm_wave_pool_bg skipped (%s): %r", user_id, e)


async def next_wave_batch(
    db: Database,
    user_id: int,
    *,
    mode: str | None = None,
    seed_artist: str = "",
    seed_title: str = "",
    batch_size: int = 10,
) -> tuple[list[dict[str, Any]], str]:
    """Return next 10 adaptive style-first tracks for My Wave and active mode string."""
    prof = await build_taste_profile(db, user_id)
    sess = await db.get_wave_session(user_id)

    active_mode = mode or (sess["mode"] if sess else "balance")
    is_new_seed = bool(seed_artist)
    if is_new_seed:
        active_mode = "seed"

    base_mode, vibe = split_wave_mode(active_mode)
    if base_mode == "seed":
        active_mode = "seed"
    else:
        active_mode = join_wave_mode(base_mode, vibe)

    sess_pool = list(sess["pool"]) if sess else []
    is_legacy_pool = bool(sess_pool) and sess_pool[0].get("v") != ALGO_VERSION

    hard_reset = (
        sess is None
        or is_new_seed
        or (mode is not None and sess["mode"] != active_mode)
        or (time.time() - sess["updated_at"] > 8 * 3600)
    )
    reset_pool = hard_reset or is_legacy_pool

    # On algo version upgrade (not a hard reset), rebuild pool cleanly while remembering recently shown tracks
    shown_fps: list[str] = [] if hard_reset else list(sess["shown_fps"])[-80:] if is_legacy_pool else list(sess["shown_fps"])
    pool: list[dict[str, Any]] = [] if reset_pool else sess_pool
    cur_seed_a = seed_artist if is_new_seed else (sess["seed_artist"] if sess and not hard_reset else "")
    cur_seed_t = seed_title if is_new_seed else (sess["seed_title"] if sess and not hard_reset else "")

    if is_new_seed and cur_seed_a and cur_seed_t:
        _seed_fp = fingerprint(cur_seed_a, cur_seed_t)
        if _seed_fp and _seed_fp not in shown_fps:
            shown_fps.append(_seed_fp)

    aff, meta_map = await _build_affinity_model(db, prof, allow_network=False)
    effective_mode = "seed" if base_mode == "seed" else base_mode

    # Always rescore existing pool with latest likes/dislikes/anti-cluster & sort descending
    disliked_rebuild = False
    session_dislikes = sum(1 for ts in prof.recent_dislike_timestamps if sess and ts > sess["updated_at"])
    if not reset_pool and session_dislikes >= 2 and base_mode != "seed":
        # Two+ dislikes since last batch mean the active pool wandered off-taste — rebuild cleanly keeping shown_fps
        pool = []
        disliked_rebuild = True

    if pool:
        pool = _rescore_pool(pool, prof, aff, meta_map, effective_mode, vibe=vibe)

    shown_set = set(shown_fps)
    shown_keys = _expand_shown_keys(shown_set, pool, prof)
    remaining = [p for p in pool if not _item_in_keys(p, shown_keys)]
    unfamiliar_remaining = [p for p in remaining if not p.get("familiar")]
    min_unfam = 0 if effective_mode == "familiar" else max(4, batch_size - 2)
    has_enough_now = (len(remaining) >= batch_size) and (len(unfamiliar_remaining) >= min_unfam)

    # Session Mood Steering: run only as background prefill when active pool is already healthy (never hijack main gather)
    need_bg_prefill = (
        not reset_pool
        and not disliked_rebuild
        and sess is not None
        and prof.last_like_ts > sess["updated_at"]
        and base_mode != "seed"
        and has_enough_now
    )

    # Gather synchronously only when current pool cannot immediately serve a valid batch
    if not has_enough_now:
        if base_mode == "seed" and cur_seed_a:
            if cur_seed_t:
                seeds = [(cur_seed_a, cur_seed_t)]
            else:
                # Artist-only seed wave: pull up to 2 top tracks from Deezer so YTM radio has concrete track seeds
                seeds = []
                try:
                    _dz = await asyncio.wait_for(deezer_search_artist_id(cur_seed_a), timeout=2.5)
                    _aid = _dz[0] if isinstance(_dz, tuple) and _dz else ""
                    if _aid:
                        _top = await asyncio.wait_for(deezer_artist_top(_aid, limit=5), timeout=2.5)
                        for _tr in _top[:2]:
                            _t_title = str(getattr(_tr, "title", "") or "").strip()
                            _t_art = str(getattr(_tr, "artist", "") or cur_seed_a).strip()
                            if _t_title:
                                seeds.append((_t_art, _t_title))
                except Exception:
                    pass
                if not seeds:
                    seeds = [(cur_seed_a, cur_seed_a)]
            artists = [cur_seed_a]
        else:
            if prof.empty:
                return [], active_mode
            seeds = _select_wave_seeds(prof, count=6, vibe=vibe)
            artists = prof.sample_wave_artists(10)
        try:
            fresh = await asyncio.wait_for(
                _gather_candidates(
                    db, seeds, artists, prof, aff, meta_map, mode=effective_mode, vibe=vibe, light_boost_only=False, fast_budget=5.5
                ),
                timeout=6.5,
            )
        except Exception:
            fresh = []
        pool = _rescore_pool(_merge_candidates(pool, fresh), prof, aff, meta_map, effective_mode, vibe=vibe)

        # Zero-empty fallback: pad with local non-liked taste tracks if external APIs temporarily yielded too few
        shown_keys_pad = _expand_shown_keys(shown_set, pool, prof)
        rem_now = [p for p in pool if not _item_in_keys(p, shown_keys_pad)]
        if len(rem_now) < batch_size and not (base_mode == "seed" and len(rem_now) >= 3):
            existing_fps = {p["fp"] for p in pool}
            local_pad: list[tuple[str, str, str, float]] = []
            if prof.has_parsed_library:
                local_pad.extend(prof.sample_parsed_tracks(batch_size * 2, exclude_recent=False, max_per_artist=1))
            if (not prof.has_parsed_library) or base_mode == "familiar":
                local_pad.extend(prof.top_tracks(batch_size * 2))
            for a, t, ref, sc in local_pad:
                fp = fingerprint(a, t)
                if (
                    not fp
                    or fp in existing_fps
                    or prof.is_track_disliked(a, t, fp)
                    or prof.is_artist_blocked(a)
                    or (base_mode != "familiar" and prof.is_liked_track(a, t, fp))
                    or is_junk_recommendation(a, t)
                ):
                    continue
                existing_fps.add(fp)
                pool.append(
                    {
                        "v": ALGO_VERSION,
                        "fp": fp,
                        "artist": a,
                        "title": t,
                        "album": "",
                        "duration_s": 0,
                        "cover_url": "",
                        "catalog_ref": ref,
                        "familiar": True,
                        "base_score": round(max(0.2, sc * 0.25), 4),
                        "jitter": round(random.uniform(0.0, 0.14), 4),
                        "score": round(max(0.2, sc * 0.25), 4),
                        "sources": ["favorites"],
                        "seed_artists": [],
                    }
                )
            pool = _rescore_pool(pool, prof, aff, meta_map, effective_mode, vibe=vibe)

    # At most 1 familiar non-liked track per 10 in balance & seed; 0 in discovery; up to 8 in familiar
    fam_ratio = {"balance": 0.1, "discovery": 0.0, "familiar": 0.8, "seed": 0.1}.get(base_mode, 0.1)
    excl_liked = base_mode != "familiar"
    seed_cap = 4 if base_mode in ("balance", "discovery") else None
    picks = _pick_diverse(
        pool,
        count=batch_size,
        shown_fps=shown_set,
        prof=prof,
        max_per_artist=1,
        familiar_target_ratio=fam_ratio,
        exclude_liked=excl_liked,
        max_per_seed=seed_cap,
    )
    if not picks and shown_fps:
        shown_fps = shown_fps[-20:]
        picks = _pick_diverse(
            pool,
            count=batch_size,
            shown_fps=set(shown_fps),
            prof=prof,
            max_per_artist=1,
            familiar_target_ratio=fam_ratio,
            exclude_liked=excl_liked,
            max_per_seed=seed_cap,
        )
    if len(picks) < batch_size:
        extra_picks = _pick_diverse(
            pool,
            count=batch_size - len(picks),
            shown_fps=set(shown_fps) | {p["fp"] for p in picks},
            prof=prof,
            max_per_artist=2,
            familiar_target_ratio=fam_ratio,
            exclude_liked=excl_liked,
        )
        picks.extend(extra_picks)
    if not picks:
        picks = _pick_diverse(
            pool,
            count=batch_size,
            shown_fps=set(shown_fps),
            prof=prof,
            max_per_artist=2,
            familiar_target_ratio=None,
            exclude_liked=excl_liked,
        )

    for p in picks:
        shown_fps.append(p["fp"])

    await db.record_wave_rec_meta_bulk(
        user_id,
        [(p["fp"], p.get("sources") or [], p.get("seed_artists") or []) for p in picks],
        commit=False,
    )
    await db.save_wave_session(user_id, active_mode, cur_seed_a, cur_seed_t, pool, shown_fps)

    # Proactive background pool pre-refill to keep unshown pool deep (60-120 tracks) for instant taps
    shown_keys_after = _expand_shown_keys(set(shown_fps), pool, prof)
    rem_after = [p for p in pool if not _item_in_keys(p, shown_keys_after)]
    unfam_after = [p for p in rem_after if not p.get("familiar")]
    if (
        base_mode != "seed"
        and (
            need_bg_prefill
            or len(rem_after) < batch_size * 3
            or (effective_mode != "familiar" and len(unfam_after) < batch_size * 2)
        )
        and (user_id not in _WAVE_PREFILL_TASKS or _WAVE_PREFILL_TASKS[user_id].done())
    ):
        _WAVE_PREFILL_TASKS[user_id] = asyncio.create_task(
            _prefill_wave_pool(
                db, user_id, active_mode, effective_mode, vibe, cur_seed_a, cur_seed_t, prof, aff, meta_map
            )
        )

    return picks, active_mode


async def replenish_wave_picks(db: Database, user_id: int, count: int) -> list[dict[str, Any]]:
    """Draw instant backup picks from the current Wave session pool when delivery hits 403/DRM errors."""
    if count <= 0:
        return []
    sess = await db.get_wave_session(user_id)
    if not sess or not sess.get("pool"):
        return []
    prof = await build_taste_profile(db, user_id)
    base_mode, _ = split_wave_mode(sess["mode"])
    fam_ratio = {"balance": 0.1, "discovery": 0.0, "familiar": 0.8, "seed": 0.1}.get(base_mode, 0.1)
    shown_fps = list(sess["shown_fps"])
    picks = _pick_diverse(
        list(sess["pool"]),
        count=count,
        shown_fps=set(shown_fps),
        prof=prof,
        max_per_artist=1,
        familiar_target_ratio=fam_ratio,
        exclude_liked=(base_mode != "familiar"),
    )
    if not picks:
        return []
    for p in picks:
        shown_fps.append(p["fp"])
    await db.record_wave_rec_meta_bulk(
        user_id,
        [(p["fp"], p.get("sources") or [], p.get("seed_artists") or []) for p in picks],
    )
    await db.save_wave_session(
        user_id,
        sess["mode"],
        sess.get("seed_artist") or "",
        sess.get("seed_title") or "",
        list(sess["pool"]),
        shown_fps,
    )
    return picks


async def build_daily_mix(db: Database, user_id: int, size: int = 10) -> tuple[list[dict[str, Any]], list[str]]:
    """Build a balanced Daily Mix of 10 tracks + clean musical style tags."""
    prof = await build_taste_profile(db, user_id)
    if prof.empty:
        return [], []
    aff, meta_map = await _build_affinity_model(db, prof)
    seeds = _select_wave_seeds(prof, count=6)
    artists = prof.sample_wave_artists(10)
    pool, tags = await asyncio.gather(
        _gather_candidates(db, seeds, artists, prof, aff, meta_map, mode="balance"),
        get_profile_tags(prof, limit=4, db=db),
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


def _infer_user_deezer_genres(tags: list[str]) -> set[int]:
    """Map clean user style tags to allowed Deezer genre_id integers (empty = no filtering)."""
    allowed: set[int] = set()
    for raw in tags or []:
        t = str(raw or "").lower().strip()
        if any(k in t for k in ("rap", "hip-hop", "hip hop", "trap", "cloud", "drill", "pluggnb", "boom bap", "phonk", "memphis", "dirty south", "rage", "grime")):
            allowed.update({116, 165, 85})  # Rap/Hip Hop, R&B, Alternative
        elif any(k in t for k in ("rock", "metal", "punk", "indie", "grunge")):
            allowed.update({152, 85, 464})
        elif any(k in t for k in ("electro", "house", "techno", "edm", "dance", "trance")):
            allowed.update({106, 113})
        elif t in ("pop", "synthpop", "russian pop", "electropop"):
            allowed.add(132)
        elif any(k in t for k in ("jazz", "soul", "rnb", "r&b")):
            allowed.update({129, 165})
    return allowed


async def find_new_releases(
    db: Database,
    user_id: int,
    *,
    days: int = 14,
    only_unseen: bool = False,
    limit: int = 24,
) -> list[ReleaseInfo]:
    """Check Deezer for fresh singles/albums by top 30 library + 12 style-neighbor artists with genre & AI-spam verification."""
    prof = await build_taste_profile(db, user_id)
    lib_artists = prof.release_artists(30)
    if not lib_artists:
        return []

    raw_muted = await db.get_kv(f"muted_rel_artists:{user_id}")
    muted_aks: set[str] = set()
    if raw_muted:
        try:
            muted_aks = {artist_key(str(x)) for x in json.loads(raw_muted) if x}
        except Exception:
            muted_aks = set()

    lib_artists = [
        a for a in lib_artists if (extract_artist_keys(a) or [artist_key(a)])[0] not in muted_aks
    ]
    if not lib_artists:
        return []

    sample_titles_by_key: dict[str, list[str]] = defaultdict(list)
    for _, art_name, tr_title, _, _ in prof.parsed_tracks:
        for ak in extract_artist_keys(art_name) or ([artist_key(art_name)] if artist_key(art_name) else []):
            if ak and len(sample_titles_by_key[ak]) < 2 and tr_title not in sample_titles_by_key[ak]:
                sample_titles_by_key[ak].append(tr_title)

    meta = await _ensure_artist_meta(
        db,
        lib_artists,
        fetch_deezer=True,
        fetch_lastfm=False,
        max_fetch=30,
        sample_titles_by_key=sample_titles_by_key,
    )
    lib_aks = {(extract_artist_keys(a) or [artist_key(a)])[0] for a in lib_artists}

    # Collect top 12 style-neighbor artists (not muted, not in user's top-30 release artists, not disliked)
    neighbor_names: list[str] = []
    seen_nbr_aks = set(lib_aks) | set(prof.disliked_artists) | muted_aks
    for a in lib_artists[:10]:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        for sim in (meta.get(ak) or {}).get("similar", [])[:5]:
            sak = (extract_artist_keys(sim) or [artist_key(sim)])[0]
            if not sak or sak in seen_nbr_aks:
                continue
            seen_nbr_aks.add(sak)
            neighbor_names.append(sim)
            if len(neighbor_names) >= 12:
                break
        if len(neighbor_names) >= 12:
            break

    if neighbor_names:
        nbr_meta = await _ensure_artist_meta(
            db, neighbor_names, fetch_deezer=True, fetch_lastfm=False, max_fetch=12
        )
        meta.update(nbr_meta)

    pairs: list[tuple[str, str, str]] = []  # (dz_id, display_name, reason)
    score_by_dz: dict[str, float] = {}
    seen_ids: set[str] = set()
    for a in lib_artists:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        rec = meta.get(ak)
        dz_id = _valid_deezer_id(rec)
        if dz_id and dz_id not in seen_ids:
            seen_ids.add(dz_id)
            pairs.append((dz_id, (rec or {}).get("display_name") or a, "artist"))
            score_by_dz[dz_id] = prof.artist_scores.get(ak, 0.0)
    for a in neighbor_names:
        ak = (extract_artist_keys(a) or [artist_key(a)])[0]
        rec = meta.get(ak)
        dz_id = _valid_deezer_id(rec)
        if dz_id and dz_id not in seen_ids:
            seen_ids.add(dz_id)
            pairs.append((dz_id, (rec or {}).get("display_name") or a, "style"))
            score_by_dz[dz_id] = 0.0

    rel_lists, user_tags = await asyncio.gather(
        asyncio.gather(*(deezer_artist_recent_releases(aid, aname, days=days) for aid, aname, _ in pairs), return_exceptions=True),
        get_profile_tags(prof, limit=8, db=db),
    )
    allowed_genres = _infer_user_deezer_genres(user_tags)
    reason_by_dz = {aid: rsn for aid, _, rsn in pairs}
    raw_rels: list[ReleaseInfo] = []
    seen_keys: set[str] = set()
    for res in rel_lists:
        if isinstance(res, list):
            for rel in res:
                if rel.release_key not in seen_keys and artist_key(rel.artist) not in muted_aks:
                    seen_keys.add(rel.release_key)
                    rel.match_reason = reason_by_dz.get(rel.artist_id, "artist")
                    raw_rels.append(rel)

    raw_rels.sort(
        key=lambda r: (
            r.release_date,
            1 if r.match_reason == "artist" else 0,
            score_by_dz.get(r.artist_id, 0.0),
        ),
        reverse=True,
    )

    # Verify top 28 candidates against Deezer /album/{id} genre_id & AI-spam label heuristics
    candidates = raw_rels[:28]
    alb_metas = await asyncio.gather(*(deezer_album_meta(r.album_id) for r in candidates), return_exceptions=True)
    all_rels: list[ReleaseInfo] = []
    for rel, am in zip(candidates, alb_metas, strict=False):
        if isinstance(am, dict):
            if am.get("nb_tracks"):
                rel.track_count = int(am["nb_tracks"])
            if am.get("cover_url"):
                rel.cover_url = str(am["cover_url"])
            gid = int(am.get("genre_id") or 0)
            lbl = str(am.get("label") or "")
            fans = int(am.get("fans") or 0)
            if is_ai_farm_label(lbl) and fans < 5 and (
                (allowed_genres and gid not in allowed_genres) or rel.record_type == "album"
            ):
                continue
            if allowed_genres and gid > 0 and gid not in allowed_genres:
                continue
        all_rels.append(rel)

    if only_unseen and all_rels:
        unseen = await db.filter_unseen_releases(user_id, [r.release_key for r in all_rels])
        all_rels = [r for r in all_rels if r.release_key in unseen]
    return all_rels[:limit]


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

    pos_art_a = {k: math.log1p(v) for k, v in prof_a.artist_scores.items() if v > 0}
    pos_art_b = {k: math.log1p(v) for k, v in prof_b.artist_scores.items() if v > 0}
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
