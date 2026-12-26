"""Provider data models."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass
class TrackQuery:
    artist: str
    title: str
    album: str = ""
    duration_s: int | None = None
    explicit: bool = False
    is_ru: bool = False
    cover_url: str = ""
    catalog_ref: str = ""


@dataclass
class Candidate:
    provider: str  # hitmoz | soundcloud | yt_reupload | ytdlp
    url: str  # direct mp3 URL or webpage URL for yt-dlp
    artist: str
    title: str
    duration_s: int | None = None
    bitrate_kbps: int | None = None
    upload_date: date | None = None
    cover_url: str = ""
    score: float = 0.0
    is_uncensored: bool = False
