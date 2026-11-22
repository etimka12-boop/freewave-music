"""Track title normalization, fingerprinting, uncensored detection, and candidate scoring."""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache

from rapidfuzz import fuzz
from unidecode import unidecode

_CYRILLIC_RE = re.compile(r"[а-яА-ЯёЁ]")
_FEAT_RE = re.compile(r"\s*[\(\[]?\s*(?:feat\.?|ft\.?|featuring|при уч\.?|совм\.? с)\s+[^\)\]]+[\)\]]?", re.I)
_COLLAB_TITLE_SUFFIX_RE = re.compile(
    r"\s*[\(\[]\s*(?:with|prod\.?(?:\s+by)?|w/)\s+[^\)\]]+[\)\]]",
    re.I,
)
_JUNK_BRACKETS_RE = re.compile(
    r"\s*[\(\[]\s*(?:official\s*)?(?:music\s*|lyric\s*|lyrics\s*|audio\s*|video\s*|hd\s*|hq\s*|4k\s*|"
    r"explicit\s*|remaster(?:ed)?(?:\s*\d{4})?\s*|radio\s*edit\s*|original\s*mix\s*|"
    r"видео|клип|аудио|премьера[^\)\]]*|официальный[^\)\]]*)\s*[\)\]]",
    re.I,
)
_UNCENSORED_HINT_RE = re.compile(
    r"(?:без\s*цензур|uncensored|no\s*censor|оригинал\s*без|original\s*explicit|слив\s*без\s*цензур|полная\s*версия)",
    re.I,
)
_CENSORED_HINT_RE = re.compile(r"(?:\bclean\b|censored|цензур(?:а|н)|radio\s*edit|\bedited\b)", re.I)
_NON_ALNUM_RE = re.compile(r"[^\w\s]+", re.U)
_SPACES_RE = re.compile(r"\s+")

REJECT_WORDS = (
    "караоке",
    "минус",
    "минусовка",
    "instrumental",
    "инструментал",
    "кавер",
    "cover",
    "remix",
    "ремикс",
    "slowed",
    "speed up",
    "sped up",
    "nightcore",
    "8d",
    "reverb",
    "mashup",
    "мэшап",
    "bass boosted",
    "tiktok",
    "live",
    "концерт",
    "acoustic",
    "акустика",
)

# Words allowed only if the user explicitly requested them
VERSION_WORDS = (
    "remix",
    "ремикс",
    "acoustic",
    "акустика",
    "live",
    "концерт",
    "slowed",
    "speed up",
    "sped up",
    "nightcore",
    "instrumental",
    "инструментал",
    "cover",
    "кавер",
    "минус",
    "караоке",
    "8d",
)


def has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text or ""))


def clean_title(text: str) -> str:
    s = (text or "").strip().replace("ё", "е").replace("Ё", "Е")
    s = _JUNK_BRACKETS_RE.sub("", s)
    s = _FEAT_RE.sub("", s)
    s = _NON_ALNUM_RE.sub(" ", s.lower())
    return _SPACES_RE.sub(" ", s).strip()


_ARTIST_MULTI_SPLIT_RE = re.compile(
    r"\s*(?:,|;|/|&|×|feat\.?|ft\.?|featuring|при\s+уч\.?|совм\.?\s+с)\s*|\s+x\s+",
    re.I,
)
_RU_COLLAB_BANDS = frozenset({"король и шут", "маша и медведи", "чайф и"})
_JUNK_REC_RE = re.compile(
    r"(?:\bhd\s*1080\b|\bhd\s*720\b|\b1080p\b|\b720p\b|\b4k\b|"
    r"\bofficial\s+(?:music\s+)?video\b|\bmusic\s+video\b|\btype\s+beat\b|\bfree\s+beat\b|"
    r"\bcompilation\b|\bmegamix\b|\bсборник\b|\bмегамикс\b|\bподкаст\b|\bpodcast\b|"
    r"\bинтервью\b|\binterview\b|\bsnippet\b|\bсниппет\b|\bтизер\b|\bteaser\b|"
    r"\btrailer\b|\bтрейлер\b|\bmafia\s+rap\s+music\b|\btrap\s+nation\b|\bbass\s+nation\b|"
    r"\bfull\s+album\b|\bвесь\s+альбом\b|\b1\s*hour\b|\b1\s*час\b)",
    re.I,
)


def clean_artist(text: str) -> str:
    s = (text or "").strip().replace("ё", "е").replace("Ё", "Е")
    s = _ARTIST_MULTI_SPLIT_RE.split(s, maxsplit=1)[0]
    s = _NON_ALNUM_RE.sub(" ", s.lower())
    return _SPACES_RE.sub(" ", s).strip()


@lru_cache(maxsize=8192)
def translit_norm(text: str) -> str:
    return _SPACES_RE.sub(" ", _NON_ALNUM_RE.sub(" ", unidecode(text or "").lower())).strip()


def fingerprint(artist: str, title: str) -> str:
    """Canonical track key invariant to punctuation, feat., case, and Cyrillic/Latin translit."""
    a = translit_norm(clean_artist(artist))
    t = translit_norm(clean_title(title))
    return f"{a}::{t}"


@lru_cache(maxsize=16384)
def track_identity_keys(artist: str, title: str) -> frozenset[str]:
    """All canonical (artist_key::title_key) aliases for a track across collaborations and suffix variants."""
    raw_t = clean_title(title)
    t_norm = translit_norm(raw_t)
    t_base = t_norm
    if title and ("(" in title or "[" in title):
        sub_t = _COLLAB_TITLE_SUFFIX_RE.sub("", title)
        if sub_t != title:
            stripped_t = clean_title(sub_t)
            if stripped_t and stripped_t != raw_t:
                t_base = translit_norm(stripped_t)
    a_fp = translit_norm(clean_artist(artist))

    keys: set[str] = set()
    if a_fp or t_norm:
        keys.add(f"{a_fp}::{t_norm}")
    if t_norm:
        for ak in extract_artist_keys(artist):
            if ak:
                keys.add(f"{ak}::{t_norm}")
                if t_base != t_norm:
                    keys.add(f"{ak}::{t_base}")
    if t_base != t_norm and a_fp:
        keys.add(f"{a_fp}::{t_base}")
    return frozenset(keys)


def artist_key(artist: str) -> str:
    return translit_norm(clean_artist(artist))


def extract_artist_keys(artist: str) -> list[str]:
    """Return all canonical artist keys in a collaboration (primary first), handling ', ', '&', 'feat.', ' x ', and ' и '."""
    raw = (artist or "").strip().replace("ё", "е").replace("Ё", "Е")
    if not raw:
        return []
    parts = _ARTIST_MULTI_SPLIT_RE.split(raw)
    expanded: list[str] = []
    for part in parts:
        p = part.strip()
        if not p:
            continue
        if " и " in p.lower() and p.lower() not in _RU_COLLAB_BANDS:
            sub = [x.strip() for x in re.split(r"\s+и\s+", p, flags=re.I) if x.strip()]
            if len(sub) >= 2:
                expanded.extend(sub)
                continue
        expanded.append(p)
    out: list[str] = []
    seen: set[str] = set()
    for p in expanded:
        k = translit_norm(_SPACES_RE.sub(" ", _NON_ALNUM_RE.sub(" ", p.lower())).strip())
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def is_junk_recommendation(artist: str, title: str, duration_s: int = 0) -> bool:
    """Reject obvious non-track junk (clips, compilations, type beats, remixes, slowed/live, skits) in recs."""
    combined = f"{artist or ''} {title or ''}"
    if is_rejected_variant(combined, ""):
        return True
    if _JUNK_REC_RE.search(combined):
        return True
    if duration_s and (duration_s < 55 or duration_s > 660):
        return True
    return False


def is_rejected_variant(candidate_text: str, query_text: str) -> bool:
    cand_low = (candidate_text or "").lower()
    q_low = (query_text or "").lower()
    for word in REJECT_WORDS:
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", cand_low):
            if word in VERSION_WORDS and word in q_low:
                continue
            return True
    return False


def has_uncensored_hint(text: str) -> bool:
    return bool(_UNCENSORED_HINT_RE.search(text or ""))


def has_censored_hint(text: str) -> bool:
    return bool(_CENSORED_HINT_RE.search(text or "")) and not has_uncensored_hint(text)


def similarity_ratio(a: str, b: str) -> float:
    na, nb = clean_title(a), clean_title(b)
    if not na or not nb:
        return 0.0
    r1 = fuzz.token_set_ratio(na, nb) / 100.0
    ta, tb = translit_norm(na), translit_norm(nb)
    r2 = fuzz.token_set_ratio(ta, tb) / 100.0 if ta and tb else 0.0
    return max(r1, r2)


def score_candidate(
    *,
    q_artist: str,
    q_title: str,
    q_duration_s: int | None,
    q_explicit: bool,
    q_is_ru: bool,
    c_artist: str,
    c_title: str,
    c_duration_s: int | None,
    c_upload_date: date | None,
    c_bitrate_kbps: int | None,
    c_provider: str,
    original_before: date,
) -> tuple[float, bool]:
    """Return (score in 0..1.3, is_likely_uncensored). Returns (0.0, False) if rejected."""
    combined_cand = f"{c_artist} {c_title}"
    combined_query = f"{q_artist} {q_title}"

    if is_rejected_variant(combined_cand, combined_query):
        return 0.0, False
    if has_censored_hint(combined_cand) and not has_censored_hint(combined_query):
        return 0.0, False

    # Compare both structured (artist+title) and combined (useful for YT where artist is in title)
    if c_artist:
        a_sim = similarity_ratio(q_artist, c_artist)
        t_sim = similarity_ratio(q_title, c_title)
        full_sim = similarity_ratio(combined_query, combined_cand)
        if a_sim < 0.65 and full_sim < 0.78:
            return 0.0, False
        if t_sim < 0.65 and full_sim < 0.78:
            return 0.0, False
        base = max(0.45 * a_sim + 0.55 * t_sim, full_sim * 0.96)
    else:
        full_sim = similarity_ratio(combined_query, c_title)
        if full_sim < 0.74:
            return 0.0, False
        base = full_sim * 0.94

    # Duration sanity check (hard reject wild mismatches like 30s snippets or 10m loops)
    if c_duration_s is not None and c_duration_s > 0:
        if c_duration_s < 40 or c_duration_s > 1500:
            return 0.0, False
        if q_duration_s and q_duration_s > 0:
            diff = abs(c_duration_s - q_duration_s)
            if diff <= 3:
                base += 0.08
            elif diff <= 8:
                base += 0.02
            elif diff <= 18:
                base -= 0.12
            else:
                return 0.0, False

    # Uncensored preference logic (crucial for RU/CIS tracks after March 2026 edits)
    uncensored = False
    if has_uncensored_hint(combined_cand):
        uncensored = True
        base += 0.16 if q_is_ru else 0.05
    elif c_upload_date is not None and c_upload_date < original_before:
        uncensored = True
        base += 0.12 if q_is_ru else 0.04
    elif not q_is_ru:
        uncensored = True
    elif c_provider in ("hitmoz", "soundcloud", "yt_reupload") and (c_upload_date is None or c_upload_date < original_before):
        uncensored = True
        base += 0.05

    # If RU explicit track comes from official ytdlp uploaded after cutoff, penalize strongly
    if q_is_ru and c_provider == "ytdlp" and c_upload_date and c_upload_date >= original_before:
        base -= 0.18 if q_explicit else 0.08
        uncensored = False

    # Slight quality bonus
    if c_bitrate_kbps and c_bitrate_kbps >= 256:
        base += 0.04
    elif c_bitrate_kbps and c_bitrate_kbps >= 192:
        base += 0.02

    return round(max(0.0, base), 4), uncensored
