"""Hitmoz provider: fast direct MP3 mirrors with upload-date extraction for pre-censorship originals."""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from bot.config import get_settings
from bot.matching import clean_artist, clean_title
from bot.net import http_hub, request_with_retry
from bot.providers.base import Candidate, TrackQuery

log = logging.getLogger(__name__)

_DATE_IN_URL_RE = re.compile(r"/get/music/(\d{4})(\d{2})(\d{2})/")
_DUR_RE = re.compile(r"(\d+):(\d{2})")


def _parse_dur(text: str | None) -> int | None:
    if not text:
        return None
    m = _DUR_RE.search(text)
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _parse_url_date(url: str) -> date | None:
    m = _DATE_IN_URL_RE.search(url or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


class HitmozProvider:
    name = "hitmoz"

    def __init__(self) -> None:
        self._active_base: str | None = None
        self._base_checked_at: float = 0.0

    async def _pick_base(self) -> str | None:
        now = time.monotonic()
        if self._active_base and (now - self._base_checked_at) < 1800:
            return self._active_base
        for dom in get_settings().hitmoz_domains:
            url = f"https://{dom}/"
            try:
                r = await http_hub.proxied.get(url, timeout=10.0)
                if r.status_code == 200 and "tracks" in r.text.lower():
                    final_base = f"{r.url.scheme}://{r.url.host}"
                    self._active_base = final_base
                    self._base_checked_at = now
                    log.info("hitmoz active mirror: %s", final_base)
                    return final_base
            except Exception as e:
                log.debug("hitmoz mirror %s unreachable: %r", dom, e)
        return None

    async def _search_once(self, base: str, q_str: str, limit: int) -> list[Candidate]:
        try:
            r = await request_with_retry(
                http_hub.proxied,
                "GET",
                f"{base}/search",
                limiter=http_hub.hitmoz_limit,
                params={"q": q_str},
                retries=1,
                timeout=12.0,
            )
            if r.status_code != 200:
                self._active_base = None
                return []
        except Exception as e:
            log.warning("hitmoz search failed: %r", e)
            self._active_base = None
            return []

        tree = LexborHTMLParser(r.text)
        out: list[Candidate] = []
        for el in tree.css("li.tracks__item"):
            if len(out) >= limit:
                break
            raw_meta = el.attributes.get("data-musmeta")
            artist = ""
            title = ""
            mp3_url = ""
            cover = ""
            # Prefer direct full-track download link (/get/music/YYYYMMDD/...) over /get/cuts/...
            a_dl = el.css_first("a.track__download-btn")
            if a_dl:
                mp3_url = (a_dl.attributes.get("href") or "").strip()
            if raw_meta:
                try:
                    meta = json.loads(raw_meta)
                    artist = (meta.get("artist") or "").strip()
                    title = (meta.get("title") or "").strip()
                    if not mp3_url:
                        mp3_url = (meta.get("url") or "").strip()
                    cover = (meta.get("img") or "").strip()
                except Exception:
                    pass
            if not artist:
                desc = el.css_first(".track__desc")
                artist = desc.text(strip=True) if desc else ""
            if not title:
                ttl = el.css_first(".track__title")
                title = ttl.text(strip=True) if ttl else ""
            if not mp3_url or not title:
                continue

            full_url = urljoin(base, mp3_url)
            dur_el = el.css_first(".track__fulltime")
            dur_s = _parse_dur(dur_el.text(strip=True) if dur_el else None)
            out.append(
                Candidate(
                    provider=self.name,
                    url=full_url,
                    artist=artist,
                    title=title,
                    duration_s=dur_s,
                    bitrate_kbps=320,
                    upload_date=_parse_url_date(full_url),
                    cover_url=urljoin(base, cover) if cover and not cover.startswith("http") else cover,
                )
            )
        return out

    async def search(self, query: TrackQuery, limit: int = 12) -> list[Candidate]:
        base = await self._pick_base()
        if not base:
            return []
        q_raw = f"{query.artist} {query.title}".strip()
        out = await self._search_once(base, q_raw, limit)
        if not out:
            q_clean = f"{clean_artist(query.artist)} {clean_title(query.title)}".strip()
            if q_clean and q_clean.lower() != q_raw.lower():
                out = await self._search_once(base, q_clean, limit)
        return out

    async def download(self, cand: Candidate, dest_path: Path) -> Path:
        max_bytes = get_settings().max_upload_mb * 1024 * 1024
        headers = {"Referer": self._active_base or "https://ru.hitmoz.org/"}
        async with http_hub.proxied.stream("GET", cand.url, headers=headers, timeout=45.0) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"hitmoz HTTP {resp.status_code}")
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype:
                raise RuntimeError("hitmoz returned HTML instead of audio")
            written = 0
            with dest_path.open("wb") as f:
                async for chunk in resp.aiter_bytes(65536):
                    written += len(chunk)
                    if written > max_bytes:
                        raise RuntimeError("file exceeds 48MB Telegram limit")
                    f.write(chunk)
        if written < 16384:
            raise RuntimeError("downloaded file is too small")
        return dest_path


hitmoz_provider = HitmozProvider()
