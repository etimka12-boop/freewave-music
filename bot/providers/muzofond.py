"""Muzofond provider: fast direct 320kbps MP3 mirror covering both RU and US catalogs."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import urllib.parse
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from bot.config import get_settings
from bot.matching import clean_artist, clean_title
from bot.net import http_hub
from bot.providers.base import Candidate, TrackQuery

log = logging.getLogger(__name__)

def _base_url() -> str:
    return (get_settings().muzofond_base_url or "").strip().rstrip("/")


_HDRS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}
_SPACE_RE = re.compile(r"\s+")


class MuzofondProvider:
    name = "muzofond"

    def __init__(self) -> None:
        self._dl_fails: int = 0
        self._degraded_until: float = 0.0

    def is_degraded(self) -> bool:
        return time.monotonic() < self._degraded_until

    async def _search_once(self, q_str: str, limit: int) -> list[Candidate]:
        base = _base_url()
        q_clean = _SPACE_RE.sub(" ", q_str).strip()
        if not base or not q_clean:
            return []
        url = f"{base}/search/{urllib.parse.quote(q_clean)}"
        r = None
        try:
            resp = await http_hub.direct.get(url, headers=_HDRS, timeout=3.2, follow_redirects=True)
            if resp.status_code == 200 and 'class="item' in resp.text:
                r = resp
        except Exception as e:
            log.debug("muzofond direct search %r err: %r", q_clean, e)
        if r is None:
            return []

        tree = LexborHTMLParser(r.text)
        out: list[Candidate] = []
        seen_urls: set[str] = set()
        for el in tree.css("li.item"):
            if len(out) >= limit:
                break
            play = el.css_first("li.play")
            mp3_url = (play.attributes.get("data-url") or "").strip() if play else ""
            if not mp3_url or not mp3_url.startswith("http") or mp3_url in seen_urls:
                continue
            art_el = el.css_first(".artist")
            ttl_el = el.css_first(".track")
            artist = art_el.text(strip=True) if art_el else ""
            title = ttl_el.text(strip=True) if ttl_el else ""
            if not title:
                continue
            dur_raw = (el.attributes.get("data-duration") or "").strip()
            dur_s = int(dur_raw) if dur_raw.isdigit() and int(dur_raw) > 0 else None
            seen_urls.add(mp3_url)
            out.append(
                Candidate(
                    provider=self.name,
                    url=mp3_url,
                    artist=artist,
                    title=title,
                    duration_s=dur_s,
                    bitrate_kbps=None,  # Probed accurately via HEAD before download
                )
            )
        return out

    async def search(self, query: TrackQuery, limit: int = 10) -> list[Candidate]:
        q_raw = f"{query.artist} {query.title}".strip()
        out = await self._search_once(q_raw, limit)
        # Try clean artist/title and primary artist if multi-artist query missed (e.g. "Bfb Da Packman, Key Glock")
        ca = clean_artist(query.artist)
        ct = clean_title(query.title)
        q_clean = f"{ca} {ct}".strip()
        if len(out) < 2 and q_clean and q_clean.lower() != q_raw.lower():
            extra = await self._search_once(q_clean, limit)
            seen = {c.url for c in out}
            for c in extra:
                if c.url not in seen:
                    out.append(c)
                    seen.add(c.url)
        # If title has trailing 'g' slang mismatch (e.g. Cheesing vs Cheesin) or feat list, also try primary artist + clean title
        if not out and "," in query.artist:
            first_art = query.artist.split(",", 1)[0].strip()
            if first_art:
                out = await self._search_once(f"{first_art} {ct or query.title}".strip(), limit)
        if not out and "," in query.artist:
            # Try artist names alone (e.g. "Bfb Da Packman Key Glock")
            arts_only = query.artist.replace(",", " ").strip()
            if arts_only:
                out = await self._search_once(arts_only, limit)
        return out[:limit]

    async def probe_real_bitrate(self, cand: Candidate) -> int | None:
        """Fast direct HEAD (~80-200ms) to determine true MP3 bitrate before downloading."""
        if not cand.duration_s or cand.duration_s < 25:
            return None
        base = _base_url()
        headers = {"Referer": f"{base}/", **_HDRS} if base else dict(_HDRS)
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
        base = _base_url()
        headers = {"Referer": f"{base}/", **_HDRS} if base else dict(_HDRS)
        dl_timeout = httpx.Timeout(10.0, connect=2.5, read=5.0)
        try:
            async with http_hub.direct.stream("GET", cand.url, headers=headers, timeout=dl_timeout, follow_redirects=True) as resp:
                if resp.status_code != 200:
                    raise RuntimeError(f"muzofond HTTP {resp.status_code}")
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    raise RuntimeError("muzofond returned HTML instead of audio")
                written = 0
                buf = bytearray()
                f = await asyncio.to_thread(dest_path.open, "wb")
                try:
                    async for chunk in resp.aiter_bytes(65536):
                        written += len(chunk)
                        if written > max_bytes:
                            raise RuntimeError("file exceeds upload limit")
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


muzofond_provider = MuzofondProvider()
