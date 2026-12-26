"""Hitmoz provider: fast direct MP3 mirrors with upload-date extraction for pre-censorship originals."""

from __future__ import annotations

import asyncio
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
        self._base_lock = asyncio.Lock()
        self._dl_fails: int = 0
        self._degraded_until: float = 0.0

    def is_degraded(self) -> bool:
        return time.monotonic() < self._degraded_until

    async def _pick_base(self) -> str | None:
        now = time.monotonic()
        if self._active_base and (now - self._base_checked_at) < 1800:
            return self._active_base
        async with self._base_lock:
            now = time.monotonic()
            if self._active_base and (now - self._base_checked_at) < 1800:
                return self._active_base
            domains = get_settings().hitmoz_domains
            if not domains:
                return None
            for dom in domains:
                url = f"https://{dom}/"
                try:
                    r = await http_hub.direct.get(url, timeout=2.5)
                    if r.status_code == 200 and "tracks" in r.text.lower():
                        final_base = f"{r.url.scheme}://{r.url.host}"
                        self._active_base = final_base
                        self._base_checked_at = time.monotonic()
                        log.info("hitmoz active mirror: %s", final_base)
                        return final_base
                except Exception as e:
                    log.debug("hitmoz mirror %s unreachable: %r", dom, e)
            return None

    async def _search_once(self, base: str, q_str: str, limit: int) -> list[Candidate]:
        r = None
        last_exc: Exception | None = None
        try:
            resp = await request_with_retry(
                http_hub.direct,
                "GET",
                f"{base}/search",
                limiter=http_hub.hitmoz_limit,
                params={"q": q_str},
                retries=0,
                timeout=3.2,
            )
            if resp.status_code == 200:
                r = resp
        except Exception as e:
            last_exc = e
        if r is None:
            log.warning("hitmoz search failed: %r", last_exc)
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

    async def probe_real_bitrate(self, cand: Candidate) -> int | None:
        """Fast direct HEAD (~80-200ms) to check true MP3 bitrate before downloading."""
        if not cand.duration_s or cand.duration_s < 25:
            return None
        headers = {"Referer": f"{self._active_base.rstrip('/')}/"} if self._active_base else {}
        try:
            r = await http_hub.direct.head(cand.url, headers=headers, timeout=1.5, follow_redirects=True)
            if r.status_code == 200:
                clen = int(r.headers.get("content-length") or 0)
                if clen > 32768:
                    est = int((clen * 8) / (cand.duration_s * 1000))
                    if 64 <= est <= 400:
                        return est
        except Exception:
            pass
        return None

    async def download(self, cand: Candidate, dest_path: Path) -> Path:
        import httpx

        max_bytes = get_settings().max_upload_mb * 1024 * 1024
        headers = {"Referer": f"{self._active_base.rstrip('/')}/"} if self._active_base else {}
        # Direct CDN is ~3.3 MB/s; proxied CDN consistently hits ConnectTimeout, so never burn 8-12s on proxy fallback
        dl_timeout = httpx.Timeout(8.5, connect=2.5, read=4.0)
        try:
            async with http_hub.direct.stream("GET", cand.url, headers=headers, timeout=dl_timeout, follow_redirects=True) as resp:
                if resp.status_code != 200:
                    raise RuntimeError(f"hitmoz HTTP {resp.status_code}")
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    raise RuntimeError("hitmoz returned HTML instead of audio")
                written = 0
                buf = bytearray()
                f = await asyncio.to_thread(dest_path.open, "wb")
                try:
                    async for chunk in resp.aiter_bytes(65536):
                        written += len(chunk)
                        if written > max_bytes:
                            raise RuntimeError("file exceeds 48MB Telegram limit")
                        buf.extend(chunk)
                        if len(buf) >= 524288:
                            data = bytes(buf)
                            buf.clear()
                            await asyncio.to_thread(f.write, data)
                    if buf:
                        await asyncio.to_thread(f.write, bytes(buf))
                finally:
                    await asyncio.to_thread(f.close)
            if written < 16384:
                raise RuntimeError("downloaded file is too small")
            self._dl_fails = 0
            self._degraded_until = 0.0
            return dest_path
        except Exception as e:
            dest_path.unlink(missing_ok=True)
            self._dl_fails += 1
            if self._dl_fails >= 2:
                self._degraded_until = time.monotonic() + 90.0
            raise e


hitmoz_provider = HitmozProvider()
