"""Configuration loaded from .env."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str
    admin_ids: str = ""
    lastfm_api_key: str = ""
    proxy_url: str = ""

    data_dir: Path = Path("./data")
    ffmpeg_bin: str = "ffmpeg"
    timezone: str = "UTC"
    log_level: str = "INFO"

    storage_channel_id: str = ""
    open_mode: bool = False
    user_hourly_new_limit: int = 40

    # Audio & matching defaults
    max_upload_mb: int = 48  # Telegram Bot API limit is 50 MB
    original_before: date = Field(default=date(2026, 3, 1))
    soundcloud_before: date = Field(default=date(2026, 5, 1))
    hitmoz_domains: list[str] = Field(
        default_factory=lambda: [
            "ru.hitmoz.org",
            "ru.hitmox.net",
            "rus.hitmotop.com",
            "ru.hitmos.site",
        ]
    )

    @property
    def admin_id_set(self) -> set[int]:
        out: set[int] = set()
        for part in self.admin_ids.split(","):
            part = part.strip()
            if part.lstrip("-").isdigit():
                out.add(int(part))
        return out

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "music_bot.sqlite3"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def assets_dir(self) -> Path:
        return self.data_dir / "assets"

    @property
    def storage_chat_id(self) -> int | None:
        raw = self.storage_channel_id.strip()
        if raw and raw.lstrip("-").isdigit():
            return int(raw)
        return None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
