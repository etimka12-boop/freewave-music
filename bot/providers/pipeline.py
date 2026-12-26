"""End-to-end track resolution, uncensored download, ffprobe post-check, transcoding, and tagging."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from PIL import Image

from bot.catalog import deezer_enrich, ytm_search_songs
from bot.config import get_settings
from bot.guard import server_guard
from bot.matching import fingerprint, has_cyrillic, score_candidate
from bot.net import http_hub
from bot.providers.base import Candidate, TrackQuery
from bot.providers.hitmoz import hitmoz_provider
from bot.providers.muzofond import muzofond_provider
from bot.providers.ytdlp_provider import ytdlp_pool

log = logging.getLogger(__name__)

_SILENCE_DUR_RE = re.compile(r"silence_duration:\s*([0-9.]+)")


@dataclass
class PreparedAudio:
    file_path: Path
    thumb_path: Path | None
    fingerprint: str
    catalog_ref: str
    artist: str
    title: str
    album: str
    duration_s: int
    bitrate_kbps: int
    source: str
    source_url: str
    is_uncensored: bool
    cover_url: str
    warnings: list[str]

    def cleanup(self) -> None:
        self.file_path.unlink(missing_ok=True)
        if self.thumb_path is not None:
            self.thumb_path.unlink(missing_ok=True)


async def _run_ffmpeg(*args: str, timeout: float = 60.0) -> tuple[int, str, str]:
    prefix: list[str] = []
    if shutil.which("nice"):
        prefix.extend(["nice", "-n", "15"])
    if shutil.which("ionice"):
        prefix.extend(["ionice", "-c", "2", "-n", "6"])
    cmd = [*prefix, get_settings().ffmpeg_bin, *args]
    async with server_guard.ffmpeg_sem:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("ffmpeg timeout") from None
    return proc.returncode or 0, out_b.decode("utf-8", "ignore"), err_b.decode("utf-8", "ignore")


async def _probe_audio(path: Path) -> tuple[int, int, str]:
    """Return (duration_s, bitrate_kbps, codec) via ffprobe (sibling of ffmpeg)."""
    ffprobe = str(Path(get_settings().ffmpeg_bin).with_name("ffprobe"))
    if not Path(ffprobe).is_file():
        ffprobe = "ffprobe"
    proc = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v", "error",
        "-show_entries", "format=duration,bit_rate:stream=codec_name",
        "-select_streams", "a:0",
        "-of", "json",
        str(path),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
    data = json.loads(out_b.decode("utf-8", "ignore") or "{}")
    fmt = data.get("format") or {}
    streams = data.get("streams") or [{}]
    dur = round(float(fmt.get("duration") or 0))
    br = round(int(fmt.get("bit_rate") or 0) / 1000)
    codec = str(streams[0].get("codec_name") or "").lower()
    return dur, br, codec


async def _detect_mid_silence(path: Path, total_dur_s: int) -> bool:
    """Detect suspicious mid-track silence cutouts (>= 0.8s, often left by censored edits)."""
    if total_dur_s < 45:
        return False
    # Inspect middle of track (skip first 8s and last 12s)
    rc, _, err = await _run_ffmpeg(
        "-hide_banner", "-nostats",
        "-ss", "8", "-t", str(max(10, total_dur_s - 20)),
        "-i", str(path),
        "-af", "silencedetect=n=-45dB:d=0.8",
        "-f", "null", "-",
        timeout=25.0,
    )
    if rc != 0:
        return False
    hits = [float(x) for x in _SILENCE_DUR_RE.findall(err)]
    return len(hits) >= 2


_RAM_TMP_DIR = Path("/tmp/hm_transcode")


def _fast_probe_sync(path: Path) -> tuple[int, int, str] | None:
    """In-process MP3/M4A header probe (~2-5ms) avoiding ffprobe subprocess fork."""
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            info = MP3(path).info
            dur = round(float(getattr(info, "length", 0.0) or 0.0))
            br = round(int(getattr(info, "bitrate", 0) or 0) / 1000)
            if dur > 0:
                return dur, br, "mp3"
        elif ext == ".m4a":
            info = MP4(path).info
            dur = round(float(getattr(info, "length", 0.0) or 0.0))
            br = round(int(getattr(info, "bitrate", 0) or 0) / 1000)
            if dur > 0:
                return dur, br, "aac"
    except Exception:
        return None
    return None


async def _fast_probe_audio(path: Path) -> tuple[int, int, str]:
    fast = await asyncio.to_thread(_fast_probe_sync, path)
    if fast is not None:
        return fast
    return await _probe_audio(path)


async def _ensure_ios_friendly_format(src: Path, dest_dir: Path, token: str) -> tuple[Path, int, int, str]:
    """Ensure MP3 or M4A (AAC) container — native hardware playback on iOS/Windows/Android.
    Returns (final_path, dur_s, honest_source_bitrate_kbps, codec) without redundant double ffprobe."""
    ext = src.suffix.lower()
    max_mb = get_settings().max_upload_mb
    size_mb = src.stat().st_size / (1024 * 1024)
    try:
        dur_s, src_br, src_codec = await _fast_probe_audio(src)
    except Exception:
        dur_s, src_br, src_codec = 0, 0, ""

    if ext in (".mp3", ".m4a") and size_mb <= max_mb and dur_s > 0:
        return src, dur_s, src_br, src_codec

    if dur_s > 0:
        budget_kbps = int(((max_mb - 1.5) * 8000) / max(60.0, float(dur_s)))
    else:
        budget_kbps = 320 if size_mb <= max_mb else 192

    _RAM_TMP_DIR.mkdir(parents=True, exist_ok=True)

    # For Opus/WebM/Ogg sources (e.g. YouTube itag 251 @ 48kHz), transcode to high-bitrate AAC-LC in M4A
    # using RAM tmpfs + 2 threads to eliminate slow USB disk I/O while preserving 48kHz clarity.
    if src_codec in ("opus", "vorbis", "aac") or ext in (".webm", ".opus", ".ogg", ".m4a"):
        target_br = "256k" if budget_kbps >= 256 else ("192k" if budget_kbps >= 192 else "128k")
        ram_out = _RAM_TMP_DIR / f"{token}_aac.m4a"
        out = dest_dir / f"{token}_aac.m4a" if (dest_dir / f"{token}.m4a") == src else dest_dir / f"{token}.m4a"
        try:
            rc, _, err = await _run_ffmpeg(
                "-y", "-hide_banner", "-loglevel", "error",
                "-threads", "2",
                "-i", str(src),
                "-vn", "-c:a", "aac", "-b:a", target_br, "-ac", "2", "-movflags", "+faststart",
                str(ram_out),
                timeout=90.0,
            )
            src.unlink(missing_ok=True)
            if rc != 0 or not ram_out.is_file():
                raise RuntimeError(f"ffmpeg aac transcode failed: {err[:160]}")
            await asyncio.to_thread(shutil.move, str(ram_out), str(out))
        finally:
            ram_out.unlink(missing_ok=True)
        out_dur, _, _ = await _fast_probe_audio(out)
        honest_br = src_br if (64 <= src_br <= 320) else 160
        return out, (out_dur or dur_s), honest_br, "aac"

    target_br = (
        "320k" if budget_kbps >= 320
        else "256k" if budget_kbps >= 256
        else "192k" if budget_kbps >= 192
        else "128k"
    )
    ram_out = _RAM_TMP_DIR / f"{token}_mp3.mp3"
    out = dest_dir / f"{token}_mp3.mp3" if (dest_dir / f"{token}.mp3") == src else dest_dir / f"{token}.mp3"
    try:
        rc, _, err = await _run_ffmpeg(
            "-y", "-hide_banner", "-loglevel", "error",
            "-threads", "2",
            "-i", str(src),
            "-vn", "-c:a", "libmp3lame", "-b:a", target_br, "-ac", "2",
            str(ram_out),
            timeout=90.0,
        )
        src.unlink(missing_ok=True)
        if rc != 0 or not ram_out.is_file():
            raise RuntimeError(f"ffmpeg transcode failed: {err[:160]}")
        await asyncio.to_thread(shutil.move, str(ram_out), str(out))
    finally:
        ram_out.unlink(missing_ok=True)
    out_dur, out_br, _ = await _fast_probe_audio(out)
    honest_br = min(src_br, int(target_br[:-1])) if src_br > 0 else (out_br or int(target_br[:-1]))
    return out, (out_dur or dur_s), honest_br, "mp3"


async def _fetch_cover_bytes(cover_url: str) -> tuple[bytes | None, bytes | None]:
    """Download cover, return (600x600 JPEG for tags, 320x320 <=180KB JPEG for Telegram thumb)."""
    if not cover_url:
        return None, None
    try:
        from bot.cards import get_cached_cover_bytes

        raw = get_cached_cover_bytes(cover_url)
        if raw is None:
            if http_hub.is_direct_cover_url(cover_url):
                r = await http_hub.get_direct_first(cover_url, retries=0, timeout=4.0)
            else:
                r = await http_hub.proxied.get(cover_url, timeout=4.0)
            if r.status_code != 200 or len(r.content) < 512:
                return None, None
            raw = r.content

        def _process() -> tuple[bytes, bytes]:
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            big = im.copy()
            big.thumbnail((600, 600))
            b1 = io.BytesIO()
            big.save(b1, "JPEG", quality=88)

            th = im.copy()
            th.thumbnail((320, 320))
            b2 = io.BytesIO()
            th.save(b2, "JPEG", quality=82)
            return b1.getvalue(), b2.getvalue()

        return await asyncio.to_thread(_process)
    except Exception:
        return None, None


def _write_tags(path: Path, artist: str, title: str, album: str, cover_jpeg: bytes | None) -> None:
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            audio = MP3(path)
            if audio.tags is None:
                audio.add_tags()
            assert isinstance(audio.tags, ID3)
            audio.tags.delall("TIT2")
            audio.tags.delall("TPE1")
            audio.tags.delall("TALB")
            audio.tags.add(TIT2(encoding=3, text=title))
            audio.tags.add(TPE1(encoding=3, text=artist))
            if album:
                audio.tags.add(TALB(encoding=3, text=album))
            if cover_jpeg:
                audio.tags.delall("APIC")
                audio.tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_jpeg))
            audio.save()
        elif ext == ".m4a":
            audio = MP4(path)
            audio["\xa9nam"] = [title]
            audio["\xa9ART"] = [artist]
            if album:
                audio["\xa9alb"] = [album]
            if cover_jpeg:
                audio["covr"] = [MP4Cover(cover_jpeg, imageformat=MP4Cover.FORMAT_JPEG)]
            audio.save()
    except Exception as e:
        log.debug("tag write skipped for %s: %r", path.name, e)


async def fetch_uncensored_track(
    artist: str,
    title: str,
    *,
    album: str = "",
    duration_s: int | None = None,
    cover_url: str = "",
    catalog_ref: str = "",
    excluded_urls: set[str] | None = None,
    embed_tags: bool = True,
) -> PreparedAudio:
    """Search providers in uncensored priority order, download, verify, tag, and return temp file."""
    s = get_settings()
    s.tmp_dir.mkdir(parents=True, exist_ok=True)
    excl = excluded_urls or set()

    # 1. Run Hitmoz search & Deezer enrichment IN PARALLEL (saves 1-3s per track; Deezer capped at 3.5s)
    is_ru = has_cyrillic(artist) or has_cyrillic(title)
    q = TrackQuery(
        artist=artist.strip(),
        title=title.strip(),
        album=album.strip(),
        duration_s=duration_s,
        explicit=False,
        is_ru=is_ru,
        cover_url=cover_url,
        catalog_ref=catalog_ref,
    )

    async def _safe_dz():
        if duration_s and (not embed_tags or (cover_url and catalog_ref)):
            return None
        try:
            return await asyncio.wait_for(deezer_enrich(q.artist, q.title), timeout=1.6)
        except Exception:
            return None

    async def _safe_hitmoz() -> list[Candidate]:
        try:
            return await asyncio.wait_for(hitmoz_provider.search(q, limit=10), timeout=3.2)
        except Exception:
            return []

    async def _safe_muzofond() -> list[Candidate]:
        try:
            return await asyncio.wait_for(muzofond_provider.search(q, limit=10), timeout=3.2)
        except Exception:
            return []

    dz, hm_raw, mf_raw = await asyncio.gather(_safe_dz(), _safe_hitmoz(), _safe_muzofond())
    if dz is not None:
        if not q.duration_s and dz.duration_s:
            q.duration_s = dz.duration_s
        if not q.album and dz.album:
            q.album = dz.album
        if not q.cover_url and dz.cover_url:
            q.cover_url = dz.cover_url
        if not q.catalog_ref:
            q.catalog_ref = dz.ref
        q.explicit = dz.explicit

    def _score_batch(raw_cands: list[Candidate]) -> list[Candidate]:
        out: list[Candidate] = []
        for c in raw_cands:
            if c.url in excl:
                continue
            sc, unc = score_candidate(
                q_artist=q.artist,
                q_title=q.title,
                q_duration_s=q.duration_s,
                q_explicit=q.explicit,
                q_is_ru=q.is_ru,
                c_artist=c.artist,
                c_title=c.title,
                c_duration_s=c.duration_s,
                c_upload_date=c.upload_date,
                c_bitrate_kbps=c.bitrate_kbps,
                c_provider=c.provider,
                original_before=s.original_before,
            )
            if sc >= 0.72:
                c.score = sc
                c.is_uncensored = unc
                out.append(c)
        return out

    def _sort_candidates_hq(cands: list[Candidate]) -> list[Candidate]:
        """Prioritize uncensored accuracy + verified >=280k MP3 while avoiding degraded mirrors."""
        top_unc = max((c.score for c in cands if c.is_uncensored), default=0.0)
        hm_bad = hitmoz_provider.is_degraded()
        mf_bad = muzofond_provider.is_degraded()

        def _key(c: Candidate) -> tuple[bool, int, int, int, float]:
            near_top = c.is_uncensored and c.score >= 0.80 and (top_unc - c.score) <= 0.09
            br = int(c.bitrate_kbps or 0)
            if near_top and c.provider in ("muzofond", "hitmoz") and br >= 280:
                hq_tier = 3
            elif near_top and c.provider in ("muzofond", "hitmoz") and br >= 240:
                hq_tier = 2
            elif near_top and br >= 192:
                hq_tier = 1
            else:
                hq_tier = 0
            healthy = 0 if ((c.provider == "hitmoz" and hm_bad) or (c.provider == "muzofond" and mf_bad)) else 1
            # Treat all >=300k as equivalent true-320k so 321k vs 320k doesn't override health/score
            br_bucket = 320 if (near_top and br >= 300) else (br if near_top else 0)
            return (c.is_uncensored, hq_tier, healthy, br_bucket, c.score)

        return sorted(cands, key=_key, reverse=True)

    # 2. Score Hitmoz + Muzofond (+ direct ytm:<videoId> if known from Wave/Related) first
    provider_plan = ["muzofond", "hitmoz", "soundcloud", "yt_reupload", "ytdlp"] if is_ru else ["muzofond", "hitmoz", "ytdlp", "soundcloud"]
    direct_ytm_cand: Candidate | None = None
    if q.catalog_ref.startswith("ytm:") and not ytdlp_pool._yt_blocked():  # noqa: SLF001
        vid = q.catalog_ref.split(":", 1)[1].strip()
        yt_url = f"https://www.youtube.com/watch?v={vid}"
        if vid and yt_url not in excl:
            direct_ytm_cand = Candidate(
                provider="ytdlp",
                url=yt_url,
                artist=q.artist,
                title=q.title,
                duration_s=q.duration_s,
                bitrate_kbps=160,
            )

    pre_batch = list(hm_raw) + list(mf_raw)
    if direct_ytm_cand is not None:
        pre_batch.append(direct_ytm_cand)
    if q.catalog_ref.startswith("sc:"):
        sc_url = q.catalog_ref.split(":", 1)[1].strip()
        if sc_url and sc_url not in excl:
            pre_batch.append(
                Candidate(
                    provider="soundcloud",
                    url=sc_url,
                    artist=q.artist,
                    title=q.title,
                    duration_s=q.duration_s,
                    bitrate_kbps=128,
                )
            )
    scored: list[Candidate] = _score_batch(pre_batch)

    # Probe REAL MP3 bitrates via fast parallel direct HEAD (hard-capped at 1.8s) on up to 2 best per mirror
    mp3_ranked = [c for c in sorted(scored, key=lambda x: (x.is_uncensored, x.score), reverse=True) if c.provider in ("hitmoz", "muzofond") and c.score >= 0.78]
    mp3_top: list[Candidate] = []
    per_prov: dict[str, int] = {}
    for c in mp3_ranked:
        if per_prov.get(c.provider, 0) < 2:
            mp3_top.append(c)
            per_prov[c.provider] = per_prov.get(c.provider, 0) + 1
        if len(mp3_top) >= 4:
            break
    if mp3_top:
        async def _probe_one(cand: Candidate) -> None:
            try:
                est = await (muzofond_provider.probe_real_bitrate(cand) if cand.provider == "muzofond" else hitmoz_provider.probe_real_bitrate(cand))
                if est:
                    cand.bitrate_kbps = est
            except Exception:
                pass
        probe_tasks = [asyncio.create_task(_probe_one(c)) for c in mp3_top]
        _, pending = await asyncio.wait(probe_tasks, timeout=1.8)
        for p in pending:
            p.cancel()

    scored = _sort_candidates_hq(scored)

    hq_mp3_fast = any(
        c.provider in ("hitmoz", "muzofond")
        and c.is_uncensored
        and c.score >= 0.82
        and (c.bitrate_kbps or 0) >= 280
        for c in scored
    )
    any_mp3_fast = any(
        c.provider in ("hitmoz", "muzofond")
        and c.is_uncensored
        and c.score >= 0.84
        for c in scored
    )
    direct_ytm_fast = (not is_ru) and bool(direct_ytm_cand) and any(c.url == direct_ytm_cand.url for c in scored)
    fast_hit = hq_mp3_fast or (any_mp3_fast and not is_ru) or (any_mp3_fast and is_ru) or direct_ytm_fast

    if not fast_hit:
        # Query fast YTM inner-API (~0.4s, skipped if direct_ytm_cand already known) + SoundCloud (+ YT reupload for RU) IN PARALLEL
        async def _ytm_fast() -> list[Candidate]:
            if direct_ytm_cand is not None or ytdlp_pool._yt_blocked():  # noqa: SLF001
                return []
            rows = await ytm_search_songs(f"{q.artist} {q.title}", limit=4)
            return [
                Candidate(
                    provider="ytdlp",
                    url=f"https://www.youtube.com/watch?v={r['video_id']}",
                    artist=r.get("artist") or "",
                    title=r.get("title") or "",
                    duration_s=r.get("duration_s"),
                    bitrate_kbps=160,
                )
                for r in rows
            ]

        async def _sc_safe() -> list[Candidate]:
            try:
                return await asyncio.wait_for(ytdlp_pool.search_soundcloud(q, limit=4), timeout=3.5)
            except Exception:
                return []

        ytm_c, sc_c = await asyncio.gather(_ytm_fast(), _sc_safe())
        scored.extend(_score_batch(ytm_c))
        scored.extend(_score_batch(sc_c))

        # Only run slower yt-dlp reupload/youtube searches if fast YTM + SoundCloud didn't produce a strong match
        has_good_fallback = any(c.score >= 0.80 for c in scored)
        if is_ru and not has_good_fallback:
            try:
                reup_c = await asyncio.wait_for(ytdlp_pool.search_yt_reupload(q, limit=3), timeout=4.0)
                scored.extend(_score_batch(reup_c))
            except Exception:
                pass

        if not scored:
            try:
                yt_fallback = await asyncio.wait_for(ytdlp_pool.search_youtube(q, limit=4), timeout=5.0)
                scored.extend(_score_batch(yt_fallback))
            except Exception:
                pass

    if not scored:
        raise RuntimeError("подходящий трек не найден ни на одном источнике")

    scored = _sort_candidates_hq(scored)

    # Keep the highest-scored / true-320k candidate #1, then diversify across providers
    diverse: list[Candidate] = []
    seen_urls: set[str] = set()
    if scored:
        diverse.append(scored[0])
        seen_urls.add(scored[0].url)
    by_prov: dict[str, list[Candidate]] = {}
    for c in scored:
        by_prov.setdefault(c.provider, []).append(c)
    for round_idx in range(2):
        for pname in provider_plan:
            bucket = by_prov.get(pname) or []
            if round_idx < len(bucket) and bucket[round_idx].url not in seen_urls:
                diverse.append(bucket[round_idx])
                seen_urls.add(bucket[round_idx].url)
    for c in scored:
        if c.url not in seen_urls:
            diverse.append(c)
            seen_urls.add(c.url)

    # 3. Try downloading diversified top candidates until one passes verification
    last_err = "не удалось скачать файл"
    sc_drm_hit = False
    hm_timeout_hit = False
    yt_403_hits = 0
    dl_deadline = time.monotonic() + 22.0
    async with server_guard.download_slot(), http_hub.download_sem:
        for cand in diverse[:4]:
            rem = dl_deadline - time.monotonic()
            if rem < 3.0:
                break
            if cand.provider == "soundcloud" and sc_drm_hit:
                continue
            if cand.provider == "hitmoz" and hm_timeout_hit:
                continue
            if cand.provider in ("ytdlp", "yt_reupload") and yt_403_hits >= 2:
                continue
            tok = uuid.uuid4().hex[:12]
            raw_path: Path | None = None
            final_path: Path | None = None
            thumb_path: Path | None = None
            try:
                if cand.provider == "hitmoz":
                    raw_path = await asyncio.wait_for(
                        hitmoz_provider.download(cand, s.tmp_dir / f"{tok}.mp3"),
                        timeout=min(9.5, rem),
                    )
                elif cand.provider == "muzofond":
                    raw_path = await asyncio.wait_for(
                        muzofond_provider.download(cand, s.tmp_dir / f"{tok}.mp3"),
                        timeout=min(10.5, rem),
                    )
                else:
                    raw_path = await asyncio.wait_for(
                        ytdlp_pool.download(cand, s.tmp_dir / tok),
                        timeout=min(16.0, rem),
                    )

                final_path, dur_s, honest_src_br, _codec = await _ensure_ios_friendly_format(raw_path, s.tmp_dir, tok)
                br_kbps = honest_src_br or (cand.bitrate_kbps or 192)
                if dur_s < 35:
                    raise RuntimeError(f"слишком короткий файл ({dur_s}s)")
                if q.duration_s and abs(dur_s - q.duration_s) > 20:
                    raise RuntimeError(f"несовпадение длительности ({dur_s}s vs {q.duration_s}s)")

                warnings: list[str] = []
                # Run expensive ffmpeg silence cutout scan only on potentially edited RU YouTube uploads
                if q.is_ru and cand.provider == "ytdlp" and not cand.is_uncensored:
                    if await _detect_mid_silence(final_path, dur_s):
                        warnings.append("silence_cutout")
                        if len(diverse) > 1 and cand is diverse[0]:
                            raise RuntimeError("обнаружены вырезки тишины (вероятно цензура)")

                use_cover = q.cover_url or cand.cover_url
                if embed_tags:
                    tag_jpeg, thumb_jpeg = await _fetch_cover_bytes(use_cover)
                    await asyncio.to_thread(_write_tags, final_path, q.artist, q.title, q.album, tag_jpeg)
                    if thumb_jpeg:
                        thumb_path = s.tmp_dir / f"{tok}.jpg"
                        thumb_path.write_bytes(thumb_jpeg)

                return PreparedAudio(
                    file_path=final_path,
                    thumb_path=thumb_path,
                    fingerprint=fingerprint(q.artist, q.title),
                    catalog_ref=q.catalog_ref,
                    artist=q.artist,
                    title=q.title,
                    album=q.album,
                    duration_s=dur_s,
                    bitrate_kbps=br_kbps or (cand.bitrate_kbps or 192),
                    source=cand.provider,
                    source_url=cand.url,
                    is_uncensored=cand.is_uncensored and ("silence_cutout" not in warnings),
                    cover_url=use_cover,
                    warnings=warnings,
                )
            except Exception as e:
                last_err = str(e) or type(e).__name__
                if cand.provider == "soundcloud" and "drm protected" in last_err.lower():
                    sc_drm_hit = True
                if cand.provider == "hitmoz" and (isinstance(e, TimeoutError) or "timeout" in last_err.lower()):
                    hm_timeout_hit = True
                if cand.provider in ("ytdlp", "yt_reupload") and "403" in last_err:
                    yt_403_hits += 1
                log.warning("candidate failed (%s %s): %r", cand.provider, cand.url[:70], e)
                for p in (raw_path, final_path, thumb_path):
                    if p is not None:
                        p.unlink(missing_ok=True)
                continue

    raise RuntimeError(last_err)
