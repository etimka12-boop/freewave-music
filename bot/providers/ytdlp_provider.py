"""yt-dlp based providers: SoundCloud, YouTube uncensored reuploads, and YouTube / YT Music."""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from datetime import date
from pathlib import Path
from typing import Any

import yt_dlp

from bot.config import get_settings
from bot.net import http_hub
from bot.providers.base import Candidate, TrackQuery

log = logging.getLogger(__name__)


def _parse_yyyymmdd(raw: str | None) -> date | None:
    if not raw or len(raw) != 8 or not raw.isdigit():
        return None
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError:
        return None


def _base_ydl_opts() -> dict[str, Any]:
    s = get_settings()
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 8,
        "retries": 1,
    }
    if s.proxy_url:
        opts["proxy"] = s.proxy_url
    ffmpeg_path = Path(s.ffmpeg_bin)
    if ffmpeg_path.is_file():
        opts["ffmpeg_location"] = str(ffmpeg_path.parent)
    else:
        resolved = shutil.which(s.ffmpeg_bin)
        if resolved:
            opts["ffmpeg_location"] = str(Path(resolved).parent)
    if shutil.which("deno"):
        opts["js_runtimes"] = {"deno": {}}
    return opts


class YtdlpPool:
    def __init__(self) -> None:
        self._yt_cooldown_until: float = 0.0

    def _yt_blocked(self) -> bool:
        return time.monotonic() < self._yt_cooldown_until

    def _trip_yt_cooldown(self, msg: str) -> None:
        low = msg.lower()
        if any(k in low for k in ("confirm you're not a bot", "sign in to confirm", "http error 429", "too many requests")):
            self._yt_cooldown_until = time.monotonic() + 600
            log.warning("YouTube rate/bot refusal — cooling down for 600s: %s", msg[:140])

    def _search_sync(self, search_expr: str, provider_name: str, limit: int) -> list[Candidate]:
        opts = {
            **_base_ydl_opts(),
            "extract_flat": "in_playlist",
            "skip_download": True,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(search_expr, download=False)
        except Exception as e:
            if provider_name in ("ytdlp", "yt_reupload"):
                self._trip_yt_cooldown(str(e))
            log.debug("%s search %r failed: %r", provider_name, search_expr, e)
            return []

        entries = (info or {}).get("entries") or []
        out: list[Candidate] = []
        for entry in entries[:limit]:
            if not isinstance(entry, dict):
                continue
            url = entry.get("url") or entry.get("webpage_url") or ""
            if provider_name in ("ytdlp", "yt_reupload") and url and not url.startswith("http"):
                url = f"https://www.youtube.com/watch?v={url}"
            title = (entry.get("title") or "").strip()
            if not url or not title:
                continue
            artist = (entry.get("artist") or entry.get("creator") or entry.get("uploader") or "").strip()
            if artist.endswith(" - Topic"):
                artist = artist[:-8].strip()
            dur = entry.get("duration")
            up = _parse_yyyymmdd(entry.get("upload_date"))
            out.append(
                Candidate(
                    provider=provider_name,
                    url=url,
                    artist=artist,
                    title=title,
                    duration_s=int(dur) if dur else None,
                    bitrate_kbps=160 if provider_name == "soundcloud" else 192,
                    upload_date=up,
                )
            )
        return out

    async def search_soundcloud(self, query: TrackQuery, limit: int = 5) -> list[Candidate]:
        expr = f"scsearch{limit}:{query.artist} {query.title}"
        async with http_hub.ytdlp_sem:
            cands = await asyncio.to_thread(self._search_sync, expr, "soundcloud", limit)
        cutoff = get_settings().soundcloud_before
        return [c for c in cands if c.upload_date is None or c.upload_date < cutoff]

    async def search_yt_reupload(self, query: TrackQuery, limit: int = 5) -> list[Candidate]:
        if self._yt_blocked():
            return []
        expr = f"ytsearch{limit}:{query.artist} {query.title} без цензуры"
        async with http_hub.ytdlp_sem:
            return await asyncio.to_thread(self._search_sync, expr, "yt_reupload", limit)

    async def search_youtube(self, query: TrackQuery, limit: int = 5) -> list[Candidate]:
        if self._yt_blocked():
            return []
        expr = f"ytsearch{limit}:{query.artist} - {query.title} audio"
        async with http_hub.ytdlp_sem:
            return await asyncio.to_thread(self._search_sync, expr, "ytdlp", limit)

    def _download_sync(self, cand: Candidate, stem_path: Path) -> Path:
        outtmpl = str(stem_path) + ".%(ext)s"
        if cand.provider in ("ytdlp", "yt_reupload"):
            # Prefer high-bitrate native AAC if available, else YouTube's cleanest free stream (Opus itag 251 @ 48kHz)
            fmt = "bestaudio[acodec^=mp4a][abr>=192]/bestaudio[acodec=opus]/bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best"
        else:
            fmt = "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best"
        opts = {
            **_base_ydl_opts(),
            "format": fmt,
            "outtmpl": outtmpl,
            "max_filesize": get_settings().max_upload_mb * 1024 * 1024,
        }
        opts["concurrent_fragment_downloads"] = 4
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([cand.url])
        except Exception as e:
            if cand.provider in ("ytdlp", "yt_reupload"):
                self._trip_yt_cooldown(str(e))
            raise

        matches = sorted(stem_path.parent.glob(stem_path.name + ".*"))
        audio_matches = [p for p in matches if p.suffix.lower() not in (".part", ".ytdl", ".json", ".webp", ".jpg")]
        if not audio_matches:
            raise RuntimeError("yt-dlp did not produce an audio file")
        return audio_matches[0]

    async def download(self, cand: Candidate, stem_path: Path) -> Path:
        async with http_hub.ytdlp_sem:
            return await asyncio.to_thread(self._download_sync, cand, stem_path)


ytdlp_pool = YtdlpPool()
