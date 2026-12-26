"""Configuration loaded from .env."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from typing import Annotated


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
    db_file: str = ""
    ffmpeg_bin: str = "ffmpeg"
    timezone: str = "UTC"
    log_level: str = "INFO"

    storage_channel_id: str = ""
    open_mode: bool = False
    user_hourly_new_limit: int = 40

    # Native App HTTP API (iOS / Windows / Android clients & Connect handoff)
    app_api_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("APP_API_ENABLED", "DOCK_API_ENABLED"),
    )
    app_api_host: str = Field(
        default="0.0.0.0",
        validation_alias=AliasChoices("APP_API_HOST", "DOCK_API_HOST"),
    )
    app_api_port: int = Field(
        default=8098,
        validation_alias=AliasChoices("APP_API_PORT", "DOCK_API_PORT"),
    )
    app_audio_cache_gb: float = 8.0

    # Audio & matching defaults
    max_upload_mb: int = 48  # Telegram Bot API limit is 50 MB
    original_before: date = Field(default=date(2026, 3, 1))
    soundcloud_before: date = Field(default=date(2026, 5, 1))
    # Optional user-configured audio mirror domains (kept empty in public release)
    hitmoz_domains: Annotated[list[str], NoDecode] = Field(default_factory=list)
    muzofond_base_url: str = ""

    @field_validator("hitmoz_domains", mode="before")
    @classmethod
    def _parse_hitmoz_domains(cls, v: object) -> list[str]:
        if v is None or v == "":
            return []
        if isinstance(v, str):
            s = v.strip()
            if s.startswith("["):
                import json

                try:
                    parsed = json.loads(s)
                    if isinstance(parsed, list):
                        return [str(x).strip() for x in parsed if str(x).strip()]
                except Exception:
                    pass
            return [part.strip() for part in s.split(",") if part.strip()]
        if isinstance(v, (list, tuple, set)):
            return [str(x).strip() for x in v if str(x).strip()]
        return []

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
        if self.db_file.strip():
            return Path(self.db_file.strip())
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
