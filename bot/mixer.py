"""Streaming ffmpeg DJ crossfade mix builder for My Wave batches (MemoryMax-safe)."""

from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
from mutagen.mp3 import MP3

from bot.cards import fetch_covers_bulk, render_dj_mix_thumb
from bot.config import get_settings
from bot.providers.pipeline import PreparedAudio, fetch_uncensored_track

log = logging.getLogger(__name__)


@dataclass
class PreparedMix:
    file_path: Path
    thumb_path: Path | None
    duration_s: int
    chapters: list[tuple[str, str, str]]  # (mm:ss, artist, title)

    def cleanup(self) -> None:
        self.file_path.unlink(missing_ok=True)
        if self.thumb_path is not None:
            self.thumb_path.unlink(missing_ok=True)


async def build_crossfade_mix(
    tracks: list[dict[str, Any]],
    *,
    title: str = "My Wave DJ Mix",
    crossfade_s: float = 4.0,
    max_tracks: int = 5,
) -> PreparedMix | None:
    """Download up to 5 tracks and stitch them with smooth ffmpeg acrossfade transitions."""
    s = get_settings()
    s.tmp_dir.mkdir(parents=True, exist_ok=True)
    subset = tracks[:max_tracks]
    if len(subset) < 2:
        return None

    sem = asyncio.Semaphore(2)

    async def _fetch(p: dict[str, Any]) -> PreparedAudio | None:
        async with sem:
            try:
                return await fetch_uncensored_track(
                    p["artist"],
                    p["title"],
                    album=p.get("album", ""),
                    duration_s=p.get("duration_s") or None,
                    cover_url=p.get("cover_url", ""),
                    catalog_ref=p.get("catalog_ref", ""),
                )
            except Exception as e:
                log.warning("mixer track download skipped (%s - %s): %r", p.get("artist"), p.get("title"), e)
                return None

    results = await asyncio.gather(*(_fetch(p) for p in subset))
    preps = [p for p in results if p is not None and p.file_path.exists()]
    if len(preps) < 2:
        for p in preps:
            p.cleanup()
        return None

    min_dur = min(max(12, int(p.duration_s or 60)) for p in preps)
    cf = round(min(crossfade_s, max(1.5, min_dur * 0.25)), 2)

    mix_id = uuid.uuid4().hex[:10]
    out_mp3 = s.tmp_dir / f"dj_mix_{mix_id}.mp3"
    thumb_path: Path | None = s.tmp_dir / f"dj_mix_{mix_id}.jpg"

    try:
        # Build ffmpeg acrossfade filter chain after normalizing sample rate & channel layout
        filters: list[str] = []
        for idx in range(len(preps)):
            filters.append(f"[{idx}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]")

        prev_label = "a0"
        for idx in range(1, len(preps)):
            out_label = "aout" if idx == len(preps) - 1 else f"m{idx}"
            filters.append(f"[{prev_label}][a{idx}]acrossfade=d={cf}:c1=tri:c2=tri[{out_label}]")
            prev_label = out_label

        est_dur_s = sum(float(p.duration_s or 180) for p in preps) - cf * max(0, len(preps) - 1)
        budget_kbps = int(((s.max_upload_mb - 1.5) * 8000) / max(60.0, est_dur_s))
        mix_bitrate = "320k" if budget_kbps >= 320 else ("256k" if budget_kbps >= 256 else "192k")

        cmd: list[str] = []
        if shutil.which("nice"):
            cmd.extend(["nice", "-n", "15"])
        ffmpeg_bin = getattr(s, "ffmpeg_bin", "") or shutil.which("ffmpeg") or "ffmpeg"
        cmd.append(ffmpeg_bin)
        cmd.extend(["-y", "-hide_banner", "-loglevel", "error"])
        for p in preps:
            cmd.extend(["-i", str(p.file_path)])
        cmd.extend([
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[aout]",
            "-c:a",
            "libmp3lame",
            "-b:a",
            mix_bitrate,
            "-ac",
            "2",
            "-ar",
            "44100",
            str(out_mp3),
        ])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=150.0)
        if proc.returncode != 0 or not out_mp3.exists():
            log.error("ffmpeg mix failed (rc=%s): %s", proc.returncode, stderr.decode(errors="ignore")[:300])
            out_mp3.unlink(missing_ok=True)
            if thumb_path:
                thumb_path.unlink(missing_ok=True)
            return None

        # Compute stitched duration & timeline chapters
        chapters: list[tuple[str, str, str]] = []
        offset = 0.0
        for idx, p in enumerate(preps):
            sec_i = max(0, int(round(offset)))
            chapters.append((f"{sec_i // 60:02d}:{sec_i % 60:02d}", p.artist, p.title))
            dur = float(p.duration_s or 180)
            if idx < len(preps) - 1:
                offset += max(5.0, dur - cf)
            else:
                offset += dur

        total_dur = max(10, int(round(offset)))
        try:
            mp3_info = MP3(str(out_mp3))
            if mp3_info.info and mp3_info.info.length:
                total_dur = int(round(mp3_info.info.length))
        except Exception:
            pass

        # Cover mosaic + ID3 tagging
        cover_urls = [p.cover_url for p in preps if p.cover_url] or [t.get("cover_url", "") for t in subset if t.get("cover_url")]
        cover_imgs = await fetch_covers_bulk(cover_urls, limit=4)
        cover_jpeg = render_dj_mix_thumb(cover_imgs)
        thumb_path.write_bytes(cover_jpeg)

        try:
            audio = ID3(str(out_mp3))
        except Exception:
            audio = ID3()
        audio.add(TIT2(encoding=3, text=title))
        audio.add(TPE1(encoding=3, text="FreeWave DJ"))
        audio.add(TALB(encoding=3, text="My Wave Continuous Mix"))
        audio.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_jpeg))
        audio.save(str(out_mp3), v2_version=3)

        return PreparedMix(
            file_path=out_mp3,
            thumb_path=thumb_path,
            duration_s=total_dur,
            chapters=chapters,
        )
    finally:
        for p in preps:
            p.cleanup()
