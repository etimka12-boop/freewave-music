"""Async SQLite (WAL) database layer for users, invites, track cache, playlists, taste & releases."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import Any

import aiosqlite

from bot.config import get_settings

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=10000;
PRAGMA temp_store=MEMORY;
PRAGMA wal_autocheckpoint=400;
PRAGMA journal_size_limit=4194304;
PRAGMA cache_size=-16384;
PRAGMA mmap_size=67108864;

CREATE TABLE IF NOT EXISTS kv_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    first_name TEXT DEFAULT '',
    lang TEXT NOT NULL DEFAULT 'ru',
    is_admin INTEGER NOT NULL DEFAULT 0,
    is_banned INTEGER NOT NULL DEFAULT 0,
    invite_code TEXT DEFAULT '',
    daily_mix_enabled INTEGER NOT NULL DEFAULT 0,
    releases_enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS invites (
    code TEXT PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL,
    max_uses INTEGER NOT NULL DEFAULT 1,
    used_count INTEGER NOT NULL DEFAULT 0,
    expires_at INTEGER,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS track_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    catalog_ref TEXT DEFAULT '',
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album TEXT DEFAULT '',
    duration_s INTEGER DEFAULT 0,
    bitrate_kbps INTEGER DEFAULT 0,
    source TEXT NOT NULL,
    source_url TEXT NOT NULL,
    is_uncensored INTEGER NOT NULL DEFAULT 1,
    file_id TEXT DEFAULT '',
    storage_chat_id INTEGER,
    storage_msg_id INTEGER,
    cover_url TEXT DEFAULT '',
    excluded_urls_json TEXT NOT NULL DEFAULT '[]',
    hits INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_track_cache_ref ON track_cache(catalog_ref);

CREATE TABLE IF NOT EXISTS user_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    catalog_ref TEXT DEFAULT '',
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    artist_ref TEXT DEFAULT '',
    kind TEXT NOT NULL, -- like | unlike | dislike | play | import | wave_hit
    ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_user_events_user_ts ON user_events(user_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_user_events_user_fp ON user_events(user_id, fingerprint);

CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    source TEXT NOT NULL,
    source_url TEXT DEFAULT '',
    total_count INTEGER NOT NULL DEFAULT 0,
    delivered_offset INTEGER NOT NULL DEFAULT 0,
    target_channel_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_playlists_user ON playlists(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS playlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album TEXT DEFAULT '',
    duration_s INTEGER DEFAULT 0,
    catalog_ref TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' -- pending | sent | failed
);
CREATE INDEX IF NOT EXISTS idx_playlist_items_pl ON playlist_items(playlist_id, position);

CREATE TABLE IF NOT EXISTS wave_sessions (
    user_id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT 'balance', -- balance | discovery | familiar | seed
    seed_artist TEXT DEFAULT '',
    seed_title TEXT DEFAULT '',
    pool_json TEXT NOT NULL DEFAULT '[]',
    shown_fps_json TEXT NOT NULL DEFAULT '[]',
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_releases (
    user_id INTEGER NOT NULL,
    release_key TEXT NOT NULL,
    notified_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, release_key)
);

CREATE TABLE IF NOT EXISTS download_quota (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quota_user_ts ON download_quota(user_id, ts);

CREATE TABLE IF NOT EXISTS donations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    currency TEXT NOT NULL,
    amount INTEGER NOT NULL,
    payload TEXT DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_donations_created ON donations(created_at DESC);

CREATE TABLE IF NOT EXISTS delivered_messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    track_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    is_channel INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_delivered_created ON delivered_messages(created_at);

CREATE TABLE IF NOT EXISTS artist_meta_cache (
    artist_key TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    similar_json TEXT NOT NULL DEFAULT '[]',
    deezer_id TEXT DEFAULT '',
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS wave_rec_meta (
    user_id INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    seed_artists_json TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_waverec_user ON wave_rec_meta(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS app_login_codes (
    code_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS app_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    device_name TEXT NOT NULL DEFAULT 'iPhone',
    created_at INTEGER NOT NULL,
    last_used_at INTEGER NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_app_sessions_user ON app_sessions(user_id, revoked, created_at DESC);

CREATE TABLE IF NOT EXISTS shared_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL,
    recipient_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    subtitle TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    seen INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shared_items_recipient ON shared_items(recipient_id, seen, created_at DESC);
"""

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _now() -> int:
    return int(time.time())


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or get_settings().db_path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, timeout=15.0)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA busy_timeout=10000")
        await self._conn.executescript(SCHEMA)
        # Lightweight migration: add share_code to playlists for friend sharing
        cols = {r[1] for r in await (await self._conn.execute("PRAGMA table_info(playlists)")).fetchall()}
        if "share_code" not in cols:
            await self._conn.execute("ALTER TABLE playlists ADD COLUMN share_code TEXT")
        await self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_playlists_share ON playlists(share_code) WHERE share_code IS NOT NULL"
        )
        # Lightweight migration: add blend_code & supporter_until to users
        ucols = {r[1] for r in await (await self._conn.execute("PRAGMA table_info(users)")).fetchall()}
        if "blend_code" not in ucols:
            await self._conn.execute("ALTER TABLE users ADD COLUMN blend_code TEXT")
        if "supporter_until" not in ucols:
            await self._conn.execute("ALTER TABLE users ADD COLUMN supporter_until INTEGER NOT NULL DEFAULT 0")
        await self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_blend ON users(blend_code) WHERE blend_code IS NOT NULL"
        )
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS shared_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL,
                recipient_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                subtitle TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                seen INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            )
            """
        )
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_shared_items_recipient ON shared_items(recipient_id, seen, created_at DESC)"
        )
        await self._conn.commit()
        # Seed default settings from .env if missing
        s = get_settings()
        if await self.get_kv("open_mode") is None:
            await self.set_kv("open_mode", "1" if s.open_mode else "0")
        if s.storage_chat_id and await self.get_kv("storage_channel_id") is None:
            await self.set_kv("storage_channel_id", str(s.storage_chat_id))

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "Database not connected"
        return self._conn

    # --- kv settings ---

    async def get_kv(self, key: str) -> str | None:
        cur = await self.conn.execute("SELECT value FROM kv_settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return str(row["value"]) if row else None

    async def set_kv(self, key: str, value: str) -> None:
        await self.conn.execute(
            "INSERT INTO kv_settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.conn.commit()

    async def is_open_mode(self) -> bool:
        return (await self.get_kv("open_mode")) == "1"

    async def get_storage_channel_id(self) -> int | None:
        val = await self.get_kv("storage_channel_id")
        if val and val.lstrip("-").isdigit():
            return int(val)
        return get_settings().storage_chat_id

    # --- users & invites ---

    async def get_user(self, telegram_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def upsert_user(
        self,
        telegram_id: int,
        username: str = "",
        first_name: str = "",
        lang: str = "ru",
        is_admin: bool = False,
        invite_code: str = "",
    ) -> dict[str, Any]:
        now = _now()
        existing = await self.get_user(telegram_id)
        if existing:
            await self.conn.execute(
                "UPDATE users SET username=?, first_name=?, is_admin=MAX(is_admin, ?), last_seen_at=? "
                "WHERE telegram_id=?",
                (username or "", first_name or "", 1 if is_admin else 0, now, telegram_id),
            )
            await self.conn.commit()
            return (await self.get_user(telegram_id)) or existing
        await self.conn.execute(
            "INSERT INTO users(telegram_id, username, first_name, lang, is_admin, invite_code, created_at, last_seen_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (telegram_id, username or "", first_name or "", lang, 1 if is_admin else 0, invite_code, now, now),
        )
        await self.conn.commit()
        return (await self.get_user(telegram_id)) or {}

    async def touch_user(self, telegram_id: int) -> None:
        await self.conn.execute("UPDATE users SET last_seen_at=? WHERE telegram_id=?", (_now(), telegram_id))
        await self.conn.commit()

    async def set_user_lang(self, telegram_id: int, lang: str) -> None:
        await self.conn.execute("UPDATE users SET lang=? WHERE telegram_id=?", (lang, telegram_id))
        await self.conn.commit()

    async def toggle_user_flag(self, telegram_id: int, column: str) -> bool:
        assert column in ("daily_mix_enabled", "releases_enabled")
        cur = await self.conn.execute(f"SELECT {column} FROM users WHERE telegram_id=?", (telegram_id,))
        row = await cur.fetchone()
        new_val = 0 if (row and row[0]) else 1
        await self.conn.execute(f"UPDATE users SET {column}=? WHERE telegram_id=?", (new_val, telegram_id))
        await self.conn.commit()
        return bool(new_val)

    async def set_user_ban(self, telegram_id: int, banned: bool) -> None:
        await self.conn.execute("UPDATE users SET is_banned=? WHERE telegram_id=?", (1 if banned else 0, telegram_id))
        await self.conn.commit()

    async def list_users(self, limit: int = 50) -> list[dict[str, Any]]:
        cur = await self.conn.execute("SELECT * FROM users ORDER BY last_seen_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in await cur.fetchall()]

    async def subscribed_users(self, column: str) -> list[dict[str, Any]]:
        assert column in ("daily_mix_enabled", "releases_enabled")
        cur = await self.conn.execute(f"SELECT * FROM users WHERE {column}=1 AND is_banned=0")
        return [dict(r) for r in await cur.fetchall()]

    async def create_invite(
        self,
        created_by: int,
        max_uses: int = 1,
        days: int | None = 7,
        note: str = "",
    ) -> dict[str, Any]:
        now = _now()
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        expires_at = (now + days * 86400) if days and days > 0 else None
        await self.conn.execute(
            "INSERT INTO invites(code, note, created_by, max_uses, used_count, expires_at, revoked, created_at) "
            "VALUES(?, ?, ?, ?, 0, ?, 0, ?)",
            (code, note.strip()[:80], created_by, max(1, max_uses), expires_at, now),
        )
        await self.conn.commit()
        cur = await self.conn.execute("SELECT * FROM invites WHERE code=?", (code,))
        return dict(await cur.fetchone())  # type: ignore[arg-type]

    async def consume_invite(self, code: str) -> bool:
        norm = code.strip().upper().replace("-", "")
        now = _now()
        cur = await self.conn.execute(
            "UPDATE invites SET used_count = used_count + 1 "
            "WHERE code = ? AND revoked = 0 AND used_count < max_uses "
            "AND (expires_at IS NULL OR expires_at > ?)",
            (norm, now),
        )
        await self.conn.commit()
        return cur.rowcount == 1

    async def list_invites(self, limit: int = 30) -> list[dict[str, Any]]:
        cur = await self.conn.execute("SELECT * FROM invites ORDER BY created_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in await cur.fetchall()]

    async def revoke_invite(self, code: str) -> bool:
        norm = code.strip().upper().replace("-", "")
        cur = await self.conn.execute("UPDATE invites SET revoked=1 WHERE code=?", (norm,))
        await self.conn.commit()
        return cur.rowcount > 0

    # --- donations & supporter perks ---

    async def is_supporter(self, user_id: int) -> bool:
        cur = await self.conn.execute("SELECT supporter_until FROM users WHERE telegram_id = ?", (user_id,))
        row = await cur.fetchone()
        return bool(row and int(row["supporter_until"] or 0) > _now())

    async def record_donation(self, user_id: int, currency: str, amount: int, payload: str = "", grant_days: int = 30) -> None:
        now = _now()
        await self.conn.execute(
            "INSERT INTO donations(user_id, currency, amount, payload, created_at) VALUES(?, ?, ?, ?, ?)",
            (user_id, currency, amount, payload[:120], now),
        )
        if grant_days > 0:
            cur = await self.conn.execute("SELECT supporter_until FROM users WHERE telegram_id = ?", (user_id,))
            row = await cur.fetchone()
            base = max(now, int(row["supporter_until"] or 0)) if row else now
            await self.conn.execute(
                "UPDATE users SET supporter_until = ? WHERE telegram_id = ?",
                (base + grant_days * 86400, user_id),
            )
        await self.conn.commit()

    async def donations_summary(self) -> tuple[int, int]:
        cur = await self.conn.execute("SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM donations WHERE currency='XTR'")
        row = await cur.fetchone()
        return (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)

    # --- quota ---

    async def check_and_record_quota(self, user_id: int, limit: int, is_admin: bool = False) -> bool:
        if is_admin or limit <= 0:
            return True
        now = _now()
        cutoff = now - 3600
        await self.conn.execute("DELETE FROM download_quota WHERE ts < ?", (cutoff,))
        cur = await self.conn.execute(
            "SELECT COUNT(*) FROM download_quota WHERE user_id = ? AND ts >= ?",
            (user_id, cutoff),
        )
        cnt = (await cur.fetchone())[0]  # type: ignore[index]
        if cnt >= limit:
            await self.conn.commit()
            return False
        await self.conn.execute("INSERT INTO download_quota(user_id, ts) VALUES(?, ?)", (user_id, now))
        await self.conn.commit()
        return True

    # --- track cache ---

    async def get_cached_track(self, fingerprint: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM track_cache WHERE fingerprint = ?", (fingerprint,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_cached_track_by_id(self, track_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM track_cache WHERE id = ?", (track_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def save_cached_track(
        self,
        *,
        fingerprint: str,
        catalog_ref: str,
        artist: str,
        title: str,
        album: str,
        duration_s: int,
        bitrate_kbps: int,
        source: str,
        source_url: str,
        is_uncensored: bool,
        file_id: str,
        storage_chat_id: int | None,
        storage_msg_id: int | None,
        cover_url: str = "",
        excluded_urls: list[str] | None = None,
    ) -> dict[str, Any]:
        now = _now()
        excl_json = json.dumps(excluded_urls or [], ensure_ascii=False)
        await self.conn.execute(
            """
            INSERT INTO track_cache(
                fingerprint, catalog_ref, artist, title, album, duration_s, bitrate_kbps,
                source, source_url, is_uncensored, file_id, storage_chat_id, storage_msg_id,
                cover_url, excluded_urls_json, hits, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(fingerprint) DO UPDATE SET
                catalog_ref = CASE WHEN excluded.catalog_ref != '' THEN excluded.catalog_ref ELSE track_cache.catalog_ref END,
                artist = excluded.artist,
                title = excluded.title,
                album = excluded.album,
                duration_s = excluded.duration_s,
                bitrate_kbps = excluded.bitrate_kbps,
                source = excluded.source,
                source_url = excluded.source_url,
                is_uncensored = excluded.is_uncensored,
                file_id = excluded.file_id,
                storage_chat_id = excluded.storage_chat_id,
                storage_msg_id = excluded.storage_msg_id,
                cover_url = excluded.cover_url,
                excluded_urls_json = excluded.excluded_urls_json,
                updated_at = excluded.updated_at
            """,
            (
                fingerprint, catalog_ref, artist, title, album, duration_s, bitrate_kbps,
                source, source_url, 1 if is_uncensored else 0, file_id, storage_chat_id,
                storage_msg_id, cover_url, excl_json, now, now,
            ),
        )
        await self.conn.commit()
        return (await self.get_cached_track(fingerprint)) or {}

    async def bump_cache_hit(self, track_id: int) -> None:
        await self.conn.execute("UPDATE track_cache SET hits = hits + 1 WHERE id = ?", (track_id,))
        await self.conn.commit()

    # --- taste events ---

    async def add_event(
        self,
        user_id: int,
        fingerprint: str,
        artist: str,
        title: str,
        kind: str,
        *,
        catalog_ref: str = "",
        artist_ref: str = "",
    ) -> None:
        await self.conn.execute(
            "INSERT INTO user_events(user_id, fingerprint, catalog_ref, artist, title, artist_ref, kind, ts) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, fingerprint, catalog_ref, artist, title, artist_ref, kind, _now()),
        )
        await self.conn.commit()

    async def add_events_bulk(self, rows: list[tuple[int, str, str, str, str, str, str]]) -> None:
        now = _now()
        await self.conn.executemany(
            "INSERT INTO user_events(user_id, fingerprint, catalog_ref, artist, title, artist_ref, kind, ts) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            [(*r, now) for r in rows],
        )
        await self.conn.commit()

    async def get_user_events(
        self,
        user_id: int,
        limit: int = 2000,
        *,
        exclude_imports: bool = False,
    ) -> list[dict[str, Any]]:
        if exclude_imports:
            cur = await self.conn.execute(
                "SELECT * FROM user_events WHERE user_id = ? AND kind != 'import' ORDER BY ts DESC, id DESC LIMIT ?",
                (user_id, limit),
            )
        else:
            cur = await self.conn.execute(
                "SELECT * FROM user_events WHERE user_id = ? ORDER BY ts DESC, id DESC LIMIT ?",
                (user_id, limit),
            )
        return [dict(r) for r in await cur.fetchall()]

    async def get_last_vote(self, user_id: int, fingerprint: str) -> str | None:
        cur = await self.conn.execute(
            "SELECT kind FROM user_events WHERE user_id = ? AND fingerprint = ? "
            "AND kind IN ('like', 'unlike', 'dislike') ORDER BY id DESC LIMIT 1",
            (user_id, fingerprint),
        )
        row = await cur.fetchone()
        return str(row["kind"]) if row else None

    async def is_liked(self, user_id: int, fingerprint: str) -> bool:
        return (await self.get_last_vote(user_id, fingerprint)) == "like"

    # --- delivered audio messages (for native Telegram reaction tracking) ---

    async def record_delivered_message(
        self,
        *,
        chat_id: int,
        message_id: int,
        track_id: int,
        user_id: int,
        is_channel: bool = False,
    ) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO delivered_messages(chat_id, message_id, track_id, user_id, is_channel, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (chat_id, message_id, track_id, user_id, 1 if is_channel else 0, _now()),
        )
        await self.conn.commit()

    async def get_delivered_message(self, chat_id: int, message_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM delivered_messages WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def list_delivered_messages_for_track(
        self, user_id: int, track_id: int, limit: int = 3
    ) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT chat_id, message_id FROM delivered_messages "
            "WHERE user_id = ? AND track_id = ? AND is_channel = 0 "
            "ORDER BY created_at DESC LIMIT ?",
            (user_id, track_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def prune_delivered_messages(self, max_age_days: int = 180) -> int:
        cutoff = _now() - max_age_days * 86400
        cur = await self.conn.execute("DELETE FROM delivered_messages WHERE created_at < ?", (cutoff,))
        await self.conn.commit()
        return int(cur.rowcount or 0)

    # --- artist metadata cache (tags, similar artists, Deezer ID) ---

    async def get_artist_meta_bulk(self, artist_keys: list[str], max_age_days: int = 30) -> dict[str, dict[str, Any]]:
        keys = [k for k in dict.fromkeys(artist_keys) if k]
        if not keys:
            return {}
        cutoff = _now() - max_age_days * 86400
        placeholders = ",".join("?" for _ in keys)
        cur = await self.conn.execute(
            f"SELECT * FROM artist_meta_cache WHERE artist_key IN ({placeholders}) AND updated_at >= ?",
            [*keys, cutoff],
        )
        out: dict[str, dict[str, Any]] = {}
        for r in await cur.fetchall():
            d = dict(r)
            raw_tags = d.pop("tags_json", "[]")
            raw_sim = d.pop("similar_json", "[]")
            d["has_lastfm"] = bool(raw_tags is not None and raw_tags != "")
            d["tags"] = json.loads(raw_tags) if raw_tags else []
            d["similar"] = json.loads(raw_sim) if raw_sim else []
            out[d["artist_key"]] = d
        return out

    async def save_artist_meta(
        self,
        *,
        artist_key: str,
        display_name: str,
        tags: list[str],
        similar: list[str],
        deezer_id: str = "",
        has_lastfm: bool = True,
    ) -> None:
        if not artist_key:
            return
        tags_val = json.dumps(tags[:10], ensure_ascii=False) if (has_lastfm or tags) else ""
        sim_val = json.dumps(similar[:12], ensure_ascii=False) if (has_lastfm or similar) else ""
        await self.conn.execute(
            """
            INSERT INTO artist_meta_cache(artist_key, display_name, tags_json, similar_json, deezer_id, updated_at)
            VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(artist_key) DO UPDATE SET
                display_name = excluded.display_name,
                tags_json = CASE WHEN excluded.tags_json != '' THEN excluded.tags_json ELSE artist_meta_cache.tags_json END,
                similar_json = CASE WHEN excluded.similar_json != '' THEN excluded.similar_json ELSE artist_meta_cache.similar_json END,
                deezer_id = CASE WHEN excluded.deezer_id != '' THEN excluded.deezer_id ELSE artist_meta_cache.deezer_id END,
                updated_at = excluded.updated_at
            """,
            (
                artist_key,
                display_name,
                tags_val,
                sim_val,
                deezer_id or "",
                _now(),
            ),
        )
        await self.conn.commit()

    # --- recommendation attribution (sources & seeds -> online feedback learning) ---

    async def record_wave_rec_meta_bulk(
        self,
        user_id: int,
        items: list[tuple[str, list[str], list[str]]],
        *,
        commit: bool = True,
    ) -> None:
        if not items:
            return
        now = _now()
        await self.conn.executemany(
            """
            INSERT INTO wave_rec_meta(user_id, fingerprint, sources_json, seed_artists_json, created_at)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(user_id, fingerprint) DO UPDATE SET
                sources_json = excluded.sources_json,
                seed_artists_json = excluded.seed_artists_json,
                created_at = excluded.created_at
            """,
            [
                (
                    user_id,
                    fp,
                    json.dumps(sources[:6], ensure_ascii=False),
                    json.dumps(seed_artists[:6], ensure_ascii=False),
                    now,
                )
                for fp, sources, seed_artists in items
            ],
        )
        if commit:
            await self.conn.commit()

    async def get_wave_rec_meta_map(
        self, user_id: int, limit: int = 600
    ) -> dict[str, tuple[list[str], list[str], int]]:
        cur = await self.conn.execute(
            "SELECT fingerprint, sources_json, seed_artists_json, created_at FROM wave_rec_meta "
            "WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        )
        out: dict[str, tuple[list[str], list[str], int]] = {}
        for r in await cur.fetchall():
            out[str(r["fingerprint"])] = (
                json.loads(r["sources_json"] or "[]"),
                json.loads(r["seed_artists_json"] or "[]"),
                int(r["created_at"] or 0),
            )
        return out

    async def prune_wave_rec_meta(self, max_age_days: int = 180) -> int:
        cutoff = _now() - max_age_days * 86400
        cur = await self.conn.execute("DELETE FROM wave_rec_meta WHERE created_at < ?", (cutoff,))
        await self.conn.commit()
        return int(cur.rowcount or 0)

    # --- playlists ---

    async def create_playlist(
        self,
        user_id: int,
        title: str,
        source: str,
        source_url: str,
        items: list[dict[str, Any]],
    ) -> int:
        now = _now()
        cur = await self.conn.execute(
            "INSERT INTO playlists(user_id, title, source, source_url, total_count, delivered_offset, created_at) "
            "VALUES(?, ?, ?, ?, ?, 0, ?)",
            (user_id, title[:120], source, source_url[:300], len(items), now),
        )
        pl_id = cur.lastrowid
        assert pl_id is not None
        await self.conn.executemany(
            "INSERT INTO playlist_items(playlist_id, position, artist, title, album, duration_s, catalog_ref, status) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, 'pending')",
            [
                (
                    pl_id,
                    idx,
                    it["artist"],
                    it["title"],
                    it.get("album", ""),
                    int(it.get("duration_s") or 0),
                    it.get("catalog_ref", ""),
                )
                for idx, it in enumerate(items)
            ],
        )
        await self.conn.commit()
        return int(pl_id)

    async def list_playlists(self, user_id: int, limit: int = 20) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM playlists WHERE user_id = ? "
            "ORDER BY CASE WHEN source='favorites' THEN 0 ELSE 1 END, created_at DESC LIMIT ?",
            (user_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_or_create_favorites_playlist(self, user_id: int, title: str = "❤️ Любимые") -> int:
        cur = await self.conn.execute(
            "SELECT id FROM playlists WHERE user_id = ? AND source = 'favorites' LIMIT 1",
            (user_id,),
        )
        row = await cur.fetchone()
        if row:
            return int(row["id"])
        cur = await self.conn.execute(
            "INSERT INTO playlists(user_id, title, source, source_url, total_count, delivered_offset, created_at) "
            "VALUES(?, ?, 'favorites', '', 0, 0, ?)",
            (user_id, title, _now()),
        )
        await self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    async def add_track_to_playlist(
        self,
        playlist_id: int,
        *,
        artist: str,
        title: str,
        album: str = "",
        duration_s: int = 0,
        catalog_ref: str = "",
    ) -> bool:
        """Append track to playlist if not already present (by canonical fingerprint). Returns True if added."""
        from bot.matching import fingerprint

        existing = await self.get_all_playlist_items(playlist_id)
        target_fp = fingerprint(artist, title)
        if any(fingerprint(x["artist"], x["title"]) == target_fp for x in existing):
            return False
        next_pos = max((int(x["position"]) for x in existing), default=-1) + 1
        await self.conn.execute(
            "INSERT INTO playlist_items(playlist_id, position, artist, title, album, duration_s, catalog_ref, status) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, 'pending')",
            (playlist_id, next_pos, artist, title, album, int(duration_s or 0), catalog_ref),
        )
        await self.conn.execute(
            "UPDATE playlists SET total_count = ? WHERE id = ?",
            (len(existing) + 1, playlist_id),
        )
        await self.conn.commit()
        return True


    async def add_tracks_to_favorites_batch(
        self,
        user_id: int,
        tracks: list[dict[str, Any]],
        *,
        fav_title: str = "❤️ Любимые",
    ) -> tuple[int, int]:
        """Bulk-add tracks to user's ❤️ Favorites playlist & user_events in one transaction.
        Returns (added_count, total_favorites_count)."""
        from bot.matching import fingerprint

        fav_pl_id = await self.get_or_create_favorites_playlist(user_id, title=fav_title)
        existing_items = await self.get_all_playlist_items(fav_pl_id)
        existing_fps: set[str] = {
            fingerprint(str(x["artist"]), str(x["title"]))
            for x in existing_items
        }
        next_pos = max((int(x["position"]) for x in existing_items), default=-1) + 1

        # Also check current like status from user_events so we emit 'like' events where needed
        cur_ev = await self.conn.execute(
            """
            SELECT e.fingerprint
            FROM user_events e
            JOIN (
                SELECT fingerprint, MAX(id) AS max_id
                FROM user_events
                WHERE user_id = ? AND kind IN ('like', 'unlike', 'dislike')
                GROUP BY fingerprint
            ) latest ON e.id = latest.max_id
            WHERE e.kind = 'like'
            """,
            (user_id,),
        )
        liked_ev_fps: set[str] = {str(r[0]) for r in await cur_ev.fetchall() if r and r[0]}

        now = _now()
        pl_rows: list[tuple[Any, ...]] = []
        ev_rows: list[tuple[Any, ...]] = []
        seen_batch: set[str] = set()

        for tr in tracks:
            artist = str(tr.get("artist") or "").strip()[:160]
            title = str(tr.get("title") or "").strip()[:160]
            if not (artist or title):
                continue
            fp = fingerprint(artist, title)
            if not fp or fp in seen_batch:
                continue
            seen_batch.add(fp)
            album = str(tr.get("album") or "")[:160]
            duration_s = int(tr.get("duration_s") or 0)
            catalog_ref = str(tr.get("catalog_ref") or "")[:160]

            if fp not in existing_fps:
                existing_fps.add(fp)
                pl_rows.append((fav_pl_id, next_pos, artist, title, album, duration_s, catalog_ref, "pending"))
                next_pos += 1
            if fp not in liked_ev_fps:
                liked_ev_fps.add(fp)
                ev_rows.append((user_id, fp, catalog_ref, artist, title, "", "like", now))

        if pl_rows:
            await self.conn.executemany(
                "INSERT INTO playlist_items(playlist_id, position, artist, title, album, duration_s, catalog_ref, status) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                pl_rows,
            )
            await self.conn.execute(
                "UPDATE playlists SET total_count = ? WHERE id = ?",
                (len(existing_fps), fav_pl_id),
            )
        if ev_rows:
            await self.conn.executemany(
                "INSERT INTO user_events(user_id, fingerprint, catalog_ref, artist, title, artist_ref, kind, ts) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                ev_rows,
            )
        if pl_rows or ev_rows:
            await self.conn.commit()
        return len(pl_rows), len(existing_fps)

    async def remove_track_from_playlist(self, playlist_id: int, *, artist: str, title: str) -> bool:
        from bot.matching import fingerprint

        existing = await self.get_all_playlist_items(playlist_id)
        target_fp = fingerprint(artist, title)
        to_del = [int(x["id"]) for x in existing if fingerprint(x["artist"], x["title"]) == target_fp]
        if not to_del:
            return False
        placeholders = ",".join("?" for _ in to_del)
        await self.conn.execute(f"DELETE FROM playlist_items WHERE id IN ({placeholders})", to_del)
        new_total = max(0, len(existing) - len(to_del))
        await self.conn.execute(
            "UPDATE playlists SET total_count = ?, delivered_offset = MIN(delivered_offset, ?) WHERE id = ?",
            (new_total, new_total, playlist_id),
        )
        await self.conn.commit()
        return True

    async def ensure_blend_code(self, telegram_id: int) -> str | None:
        u = await self.get_user(telegram_id)
        if not u:
            return None
        if u.get("blend_code"):
            return str(u["blend_code"])
        for _ in range(5):
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
            try:
                await self.conn.execute("UPDATE users SET blend_code=? WHERE telegram_id=?", (code, telegram_id))
                await self.conn.commit()
                return code
            except Exception:
                continue
        return None

    async def get_user_by_blend_code(self, code: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM users WHERE blend_code = ?", (code.strip().upper(),))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def search_cached_tracks(self, query: str, limit: int = 15) -> list[dict[str, Any]]:
        """Search Telegram-cached tracks with valid file_id for instant Inline Mode audio sharing."""
        from bot.matching import clean_title, translit_norm

        cur = await self.conn.execute(
            "SELECT * FROM track_cache WHERE file_id != '' ORDER BY hits DESC, updated_at DESC LIMIT 400"
        )
        rows = [dict(r) for r in await cur.fetchall()]
        q = (query or "").strip()
        if not q:
            return rows[:limit]
        q_clean = clean_title(q)
        q_tr = translit_norm(q)
        toks = [x for x in q_clean.split() if x]
        tr_toks = [x for x in q_tr.split() if x]
        out: list[dict[str, Any]] = []
        for r in rows:
            hay = clean_title(f"{r['artist']} {r['title']} {r.get('album', '')}")
            hay_tr = translit_norm(f"{r['artist']} {r['title']}")
            if (toks and all(tok in hay for tok in toks)) or (tr_toks and all(tok in hay_tr for tok in tr_toks)):
                out.append(r)
                if len(out) >= limit:
                    break
        return out

    async def get_playlist(self, playlist_id: int, user_id: int | None = None) -> dict[str, Any] | None:
        if user_id is not None:
            cur = await self.conn.execute(
                "SELECT * FROM playlists WHERE id = ? AND user_id = ?", (playlist_id, user_id)
            )
        else:
            cur = await self.conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def find_playlist_by_source_url(self, user_id: int, source_url: str) -> dict[str, Any] | None:
        clean = (source_url or "").strip()[:300]
        if not clean:
            return None
        cur = await self.conn.execute(
            "SELECT * FROM playlists WHERE user_id = ? AND source_url = ? ORDER BY id DESC LIMIT 1",
            (user_id, clean),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def find_playlist_by_source_and_title(self, user_id: int, source: str, title: str) -> dict[str, Any] | None:
        s_clean = (source or "").strip()
        t_clean = (title or "").strip()[:120]
        if not (s_clean and t_clean):
            return None
        cur = await self.conn.execute(
            "SELECT * FROM playlists WHERE user_id = ? AND source = ? AND title = ? ORDER BY id DESC LIMIT 1",
            (user_id, s_clean, t_clean),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def _is_newest_first_playlist(self, playlist_id: int) -> bool:
        cur = await self.conn.execute("SELECT source FROM playlists WHERE id = ?", (playlist_id,))
        row = await cur.fetchone()
        return bool(row and str(row["source"] or "") == "favorites")

    async def get_playlist_slice(self, playlist_id: int, offset: int, limit: int) -> list[dict[str, Any]]:
        """Return next undelivered (pending) tracks in playlist order so newly added top tracks are never skipped."""
        newest_first = await self._is_newest_first_playlist(playlist_id)
        order_sql = "ORDER BY position DESC, id DESC" if newest_first else "ORDER BY position ASC, id ASC"
        cur = await self.conn.execute(
            f"SELECT * FROM playlist_items WHERE playlist_id = ? AND status = 'pending' {order_sql} LIMIT ?",
            (playlist_id, limit),
        )
        rows = [dict(r) for r in await cur.fetchall()]
        if rows:
            return rows
        cur2 = await self.conn.execute(
            f"SELECT * FROM playlist_items WHERE playlist_id = ? {order_sql} LIMIT ? OFFSET ?",
            (playlist_id, limit, max(0, int(offset))),
        )
        return [dict(r) for r in await cur2.fetchall()]

    async def update_playlist_item_status(self, item_id: int, status: str) -> None:
        await self.conn.execute("UPDATE playlist_items SET status=? WHERE id=?", (status, item_id))
        await self.conn.commit()

    async def recount_playlist_progress(self, playlist_id: int) -> tuple[int, int]:
        """Recompute (delivered_count, total_count) accurately from playlist_items statuses."""
        cur = await self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(CASE WHEN status != 'pending' THEN 1 ELSE 0 END), 0) "
            "FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        )
        row = await cur.fetchone()
        total, delivered = (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)
        await self.conn.execute(
            "UPDATE playlists SET total_count = ?, delivered_offset = ? WHERE id = ?",
            (total, delivered, playlist_id),
        )
        await self.conn.commit()
        return delivered, total

    async def advance_playlist_offset(self, playlist_id: int, new_offset: int) -> None:
        await self.recount_playlist_progress(playlist_id)

    async def reset_playlist_progress(self, playlist_id: int, user_id: int) -> bool:
        """Reset playlist delivery cursor back to track #1 (marks all items pending, offset=0)."""
        pl = await self.get_playlist(playlist_id, user_id=user_id)
        if not pl:
            return False
        await self.conn.execute(
            "UPDATE playlist_items SET status = 'pending' WHERE playlist_id = ?",
            (playlist_id,),
        )
        await self.conn.execute(
            "UPDATE playlists SET delivered_offset = 0 WHERE id = ?",
            (playlist_id,),
        )
        await self.conn.commit()
        return True

    async def set_playlist_channel(self, playlist_id: int, channel_id: int) -> None:
        await self.conn.execute("UPDATE playlists SET target_channel_id=? WHERE id=?", (channel_id, playlist_id))
        await self.conn.commit()

    async def delete_playlist(self, playlist_id: int, user_id: int) -> bool:
        pl = await self.get_playlist(playlist_id, user_id=user_id)
        if not pl or str(pl.get("source") or "") == "favorites":
            return False
        await self.conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
        cur = await self.conn.execute(
            "DELETE FROM playlists WHERE id = ? AND user_id = ? AND source != 'favorites'",
            (playlist_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def ensure_playlist_share_code(self, playlist_id: int, user_id: int) -> str | None:
        pl = await self.get_playlist(playlist_id, user_id=user_id)
        if not pl:
            return None
        if pl.get("share_code"):
            return str(pl["share_code"])
        for _ in range(5):
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(10))
            try:
                await self.conn.execute("UPDATE playlists SET share_code=? WHERE id=?", (code, playlist_id))
                await self.conn.commit()
                return code
            except Exception:
                continue
        return None

    async def get_playlist_by_share_code(self, code: str) -> dict[str, Any] | None:
        norm = code.strip().upper()
        cur = await self.conn.execute(
            """
            SELECT p.*, u.username AS owner_username, u.first_name AS owner_name
            FROM playlists p
            LEFT JOIN users u ON u.telegram_id = p.user_id
            WHERE p.share_code = ?
            """,
            (norm,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_all_playlist_items(self, playlist_id: int) -> list[dict[str, Any]]:
        newest_first = await self._is_newest_first_playlist(playlist_id)
        order_sql = "ORDER BY position DESC, id DESC" if newest_first else "ORDER BY position ASC, id ASC"
        cur = await self.conn.execute(
            f"SELECT * FROM playlist_items WHERE playlist_id = ? {order_sql}",
            (playlist_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_user_playlist_signature(self, user_id: int) -> tuple[int, int, int]:
        """Fast cache-validation signature (count, max_id, sum_id) across all tracks in user's playlists."""
        cur = await self.conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(pi.id), 0), COALESCE(SUM(pi.id), 0) "
            "FROM playlist_items pi JOIN playlists pl ON pl.id = pi.playlist_id "
            "WHERE pl.user_id = ?",
            (user_id,),
        )
        row = await cur.fetchone()
        if not row:
            return (0, 0, 0)
        return (int(row[0] or 0), int(row[1] or 0), int(row[2] or 0))

    async def get_user_playlist_tracks(self, user_id: int) -> list[tuple[str, str]]:
        """Return (artist, title) pairs for all tracks across all of the user's playlists."""
        cur = await self.conn.execute(
            "SELECT pi.artist, pi.title "
            "FROM playlist_items pi JOIN playlists pl ON pl.id = pi.playlist_id "
            "WHERE pl.user_id = ?",
            (user_id,),
        )
        return [(str(r[0]), str(r[1])) for r in await cur.fetchall()]

    async def get_user_playlist_tracks_detailed(
        self, user_id: int
    ) -> list[tuple[int, str, int, int, str, str, str]]:
        """Return (playlist_id, source, total_count, position, artist, title, catalog_ref) across all user playlists."""
        cur = await self.conn.execute(
            "SELECT pl.id, pl.source, pl.total_count, pi.position, pi.artist, pi.title, pi.catalog_ref "
            "FROM playlist_items pi JOIN playlists pl ON pl.id = pi.playlist_id "
            "WHERE pl.user_id = ? "
            "ORDER BY pl.created_at DESC, pi.position ASC",
            (user_id,),
        )
        return [
            (
                int(r[0]),
                str(r[1] or ""),
                int(r[2] or 0),
                int(r[3] or 0),
                str(r[4]),
                str(r[5]),
                str(r[6] or ""),
            )
            for r in await cur.fetchall()
        ]

    async def clone_playlist(self, src_playlist_id: int, target_user_id: int) -> tuple[int, str, list[dict[str, Any]]]:
        src = await self.get_playlist(src_playlist_id)
        if not src:
            raise ValueError("Playlist not found")
        items = await self.get_all_playlist_items(src_playlist_id)
        new_id = await self.create_playlist(
            target_user_id,
            src["title"],
            "shared",
            f"share:{src.get('share_code') or src_playlist_id}",
            items,
        )
        return new_id, str(src["title"]), items

    async def get_playlist_item(self, playlist_id: int, item_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM playlist_items WHERE playlist_id = ? AND id = ?",
            (playlist_id, item_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_playlist_items_by_ids(self, playlist_id: int, item_ids: list[int]) -> list[dict[str, Any]]:
        if not item_ids:
            return []
        newest_first = await self._is_newest_first_playlist(playlist_id)
        order_sql = "ORDER BY position DESC, id DESC" if newest_first else "ORDER BY position ASC, id ASC"
        placeholders = ",".join("?" for _ in item_ids)
        cur = await self.conn.execute(
            f"SELECT * FROM playlist_items WHERE playlist_id = ? AND id IN ({placeholders}) {order_sql}",
            [playlist_id, *item_ids],
        )
        return [dict(r) for r in await cur.fetchall()]

    async def search_playlist_items(self, playlist_id: int, query: str, limit: int = 12) -> list[dict[str, Any]]:
        from bot.matching import clean_title, translit_norm

        all_items = await self.get_all_playlist_items(playlist_id)
        q_clean = clean_title(query)
        q_tr = translit_norm(query)
        tokens = [tok for tok in q_clean.split() if tok]
        tr_tokens = [tok for tok in q_tr.split() if tok]
        if not tokens and not tr_tokens:
            return []

        hits: list[dict[str, Any]] = []
        for it in all_items:
            hay = clean_title(f"{it['artist']} {it['title']} {it.get('album', '')}")
            hay_tr = translit_norm(f"{it['artist']} {it['title']}")
            if (tokens and all(tok in hay for tok in tokens)) or (tr_tokens and all(tok in hay_tr for tok in tr_tokens)):
                hits.append(it)
                if len(hits) >= limit:
                    break
        return hits

    async def sync_playlist_items(
        self, playlist_id: int, fresh_items: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
        """Full order-preserving sync with external playlist (Yandex/VK/Spotify/YT).

        Returns (brand_new_items, moved_to_top_items, removed_count):
        - Preserves exact upstream order (0..N-1), so new/re-liked tracks appear at the top (pos 0).
        - Detects both brand-new tracks AND re-liked tracks that jumped from deep in the list to the top.
        - Preserves 'sent' status for unchanged tracks, while marking new and re-liked top tracks 'pending'.
        """
        from bot.matching import fingerprint

        existing = await self.get_all_playlist_items(playlist_id)
        old_by_fp: dict[str, dict[str, Any]] = {}
        for x in existing:
            fp = fingerprint(x["artist"], x["title"])
            if fp not in old_by_fp:
                old_by_fp[fp] = x

        fresh_fps: set[str] = set()
        dedup_fresh: list[tuple[str, dict[str, Any]]] = []
        for it in fresh_items:
            fp = fingerprint(it["artist"], it["title"])
            if not fp or fp in fresh_fps:
                continue
            fresh_fps.add(fp)
            dedup_fresh.append((fp, it))

        removed_count = sum(1 for fp in old_by_fp if fp not in fresh_fps)

        # Rebuild playlist_items atomically in exact upstream order
        await self.conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
        brand_new: list[dict[str, Any]] = []
        moved_top: list[dict[str, Any]] = []

        for new_pos, (fp, it) in enumerate(dedup_fresh):
            old = old_by_fp.get(fp)
            if old is None:
                status = "pending"
                is_new = True
                is_promoted = False
            else:
                old_pos = int(old["position"])
                # Track was un-liked & re-liked: became #1 (new_pos == 0) from any lower slot, or jumped into top-10
                is_promoted = (new_pos == 0 and old_pos >= 1) or (new_pos < 10 and (old_pos - new_pos) >= 2)
                status = "pending" if is_promoted else str(old["status"])
                is_new = False

            cur = await self.conn.execute(
                "INSERT INTO playlist_items(playlist_id, position, artist, title, album, duration_s, catalog_ref, status) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    playlist_id,
                    new_pos,
                    it["artist"],
                    it["title"],
                    it.get("album", ""),
                    int(it.get("duration_s") or 0),
                    it.get("catalog_ref", ""),
                    status,
                ),
            )
            rec = {**it, "id": int(cur.lastrowid), "position": new_pos, "status": status}  # type: ignore[arg-type]
            if is_new:
                brand_new.append(rec)
            elif is_promoted:
                moved_top.append(rec)

        await self.recount_playlist_progress(playlist_id)
        return brand_new, moved_top, removed_count

    # --- wave sessions ---

    async def get_wave_session(self, user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM wave_sessions WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["pool"] = json.loads(d.pop("pool_json", "[]"))
        d["shown_fps"] = json.loads(d.pop("shown_fps_json", "[]"))
        return d

    async def save_wave_session(
        self,
        user_id: int,
        mode: str,
        seed_artist: str,
        seed_title: str,
        pool: list[dict[str, Any]],
        shown_fps: list[str],
    ) -> None:
        recent_shown = shown_fps[-150:]
        shown_set = set(recent_shown)
        unshown_pool = [p for p in pool if p.get("fp") not in shown_set]
        shown_pool = [p for p in pool if p.get("fp") in shown_set]
        trimmed_pool = unshown_pool[:120] + shown_pool[:40]
        await self.conn.execute(
            """
            INSERT INTO wave_sessions(user_id, mode, seed_artist, seed_title, pool_json, shown_fps_json, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                mode = excluded.mode,
                seed_artist = excluded.seed_artist,
                seed_title = excluded.seed_title,
                pool_json = excluded.pool_json,
                shown_fps_json = excluded.shown_fps_json,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                mode,
                seed_artist,
                seed_title,
                json.dumps(trimmed_pool, ensure_ascii=False),
                json.dumps(recent_shown, ensure_ascii=False),
                _now(),
            ),
        )
        await self.conn.commit()

    # --- releases ---

    async def filter_unseen_releases(self, user_id: int, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        placeholders = ",".join("?" for _ in keys)
        cur = await self.conn.execute(
            f"SELECT release_key FROM seen_releases WHERE user_id = ? AND release_key IN ({placeholders})",
            [user_id, *keys],
        )
        seen = {r["release_key"] for r in await cur.fetchall()}
        return set(keys) - seen

    async def mark_releases_seen(self, user_id: int, keys: list[str]) -> None:
        now = _now()
        await self.conn.executemany(
            "INSERT OR IGNORE INTO seen_releases(user_id, release_key, notified_at) VALUES(?, ?, ?)",
            [(user_id, k, now) for k in keys],
        )
        await self.conn.commit()

    # --- stats ---

    async def stats(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for name, q in [
            ("users", "SELECT COUNT(*) FROM users"),
            ("active_24h", f"SELECT COUNT(*) FROM users WHERE last_seen_at >= {_now() - 86400}"),
            ("cached_tracks", "SELECT COUNT(*) FROM track_cache"),
            ("cache_hits", "SELECT COALESCE(SUM(hits), 0) FROM track_cache"),
            ("playlists", "SELECT COUNT(*) FROM playlists"),
            ("events", "SELECT COUNT(*) FROM user_events"),
            ("active_invites", f"SELECT COUNT(*) FROM invites WHERE revoked=0 AND used_count < max_uses AND (expires_at IS NULL OR expires_at > {_now()})"),
        ]:
            cur = await self.conn.execute(q)
            out[name] = int((await cur.fetchone())[0])  # type: ignore[index]
        return out

    # --- iOS app per-user auth codes & revocable sessions ---

    async def create_app_login_code(self, user_id: int, ttl_sec: int = 300) -> str:
        now = _now()
        await self.conn.execute(
            "DELETE FROM app_login_codes WHERE expires_at <= ? OR (user_id = ? AND used = 0)",
            (now, user_id),
        )
        for _ in range(10):
            code = f"{secrets.randbelow(900000) + 100000}"
            code_hash = _sha256_hex(code)
            cur = await self.conn.execute(
                "SELECT 1 FROM app_login_codes WHERE code_hash = ?",
                (code_hash,),
            )
            if await cur.fetchone() is None:
                await self.conn.execute(
                    """
                    INSERT INTO app_login_codes(code_hash, user_id, expires_at, used, created_at)
                    VALUES(?, ?, ?, 0, ?)
                    """,
                    (code_hash, user_id, now + ttl_sec, now),
                )
                await self.conn.commit()
                return code
        raise RuntimeError("Failed to allocate unique login code")

    async def consume_app_login_code(self, code: str) -> dict[str, Any] | None:
        clean = (code or "").strip()
        if not (clean.isdigit() and len(clean) == 6):
            return None
        now = _now()
        ch = _sha256_hex(clean)
        cur = await self.conn.execute(
            "SELECT user_id FROM app_login_codes WHERE code_hash = ? AND used = 0 AND expires_at > ?",
            (ch, now),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        uid = int(row["user_id"])
        upd = await self.conn.execute(
            "UPDATE app_login_codes SET used = 1 WHERE code_hash = ? AND used = 0 AND expires_at > ?",
            (ch, now),
        )
        if upd.rowcount != 1:
            await self.conn.rollback()
            return None
        ucur = await self.conn.execute(
            "SELECT telegram_id, username, first_name, lang, is_admin, is_banned FROM users WHERE telegram_id = ?",
            (uid,),
        )
        urow = await ucur.fetchone()
        await self.conn.commit()
        if urow is None or int(urow["is_banned"] or 0):
            return None
        return {
            "telegram_id": int(urow["telegram_id"]),
            "username": str(urow["username"] or ""),
            "first_name": str(urow["first_name"] or ""),
            "lang": str(urow["lang"] or "ru"),
            "is_admin": bool(urow["is_admin"]),
        }

    async def create_app_session(
        self,
        user_id: int,
        device_name: str = "iPhone",
        max_sessions: int = 10,
    ) -> str:
        now = _now()
        tok = "hm_s_" + secrets.token_urlsafe(32)
        th = _sha256_hex(tok)
        clean_dev = (device_name or "iPhone").strip()[:48] or "iPhone"
        await self.conn.execute(
            """
            INSERT INTO app_sessions(token_hash, user_id, device_name, created_at, last_used_at, revoked)
            VALUES(?, ?, ?, ?, ?, 0)
            """,
            (th, user_id, clean_dev, now, now),
        )
        cur = await self.conn.execute(
            """
            SELECT token_hash FROM app_sessions
            WHERE user_id = ? AND revoked = 0
            ORDER BY created_at DESC
            """,
            (user_id,),
        )
        active = [str(r["token_hash"]) for r in await cur.fetchall()]
        excess = active[max_sessions:]
        if excess:
            placeholders = ",".join("?" for _ in excess)
            await self.conn.execute(
                f"UPDATE app_sessions SET revoked = 1 WHERE token_hash IN ({placeholders})",
                excess,
            )
        await self.conn.commit()
        return tok

    async def verify_app_session(self, token: str) -> dict[str, Any] | None:
        clean = (token or "").strip()
        if not clean.startswith("hm_s_") or len(clean) < 32:
            return None
        th = _sha256_hex(clean)
        cur = await self.conn.execute(
            """
            SELECT s.last_used_at, u.telegram_id, u.username, u.first_name, u.lang, u.is_admin
            FROM app_sessions s
            JOIN users u ON u.telegram_id = s.user_id
            WHERE s.token_hash = ? AND s.revoked = 0 AND u.is_banned = 0
            """,
            (th,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        now = _now()
        if now - int(row["last_used_at"] or 0) >= 60:
            try:
                await self.conn.execute(
                    "UPDATE app_sessions SET last_used_at = ? WHERE token_hash = ?",
                    (now, th),
                )
                await self.conn.commit()
            except Exception:
                try:
                    await self.conn.rollback()
                except Exception:
                    pass
        return {
            "user_id": int(row["telegram_id"]),
            "username": str(row["username"] or ""),
            "first_name": str(row["first_name"] or ""),
            "lang": str(row["lang"] or "ru"),
            "is_admin": bool(row["is_admin"]),
        }

    async def revoke_app_session(self, token: str) -> bool:
        clean = (token or "").strip()
        if not clean.startswith("hm_s_"):
            return False
        cur = await self.conn.execute(
            "UPDATE app_sessions SET revoked = 1 WHERE token_hash = ? AND revoked = 0",
            (_sha256_hex(clean),),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def revoke_all_user_app_sessions(self, user_id: int) -> int:
        cur = await self.conn.execute(
            "UPDATE app_sessions SET revoked = 1 WHERE user_id = ? AND revoked = 0",
            (user_id,),
        )
        await self.conn.commit()
        return int(cur.rowcount or 0)

    async def count_user_app_sessions(self, user_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) FROM app_sessions WHERE user_id = ? AND revoked = 0",
            (user_id,),
        )
        row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def list_shareable_users(self, exclude_user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT telegram_id, username, first_name, last_seen_at
            FROM users
            WHERE is_banned = 0 AND telegram_id != ?
            ORDER BY last_seen_at DESC
            LIMIT ?
            """,
            (exclude_user_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def create_shared_item(
        self,
        sender_id: int,
        recipient_id: int,
        kind: str,
        title: str,
        subtitle: str,
        payload: dict[str, Any],
        note: str = "",
    ) -> int:
        cur = await self.conn.execute(
            """
            INSERT INTO shared_items(sender_id, recipient_id, kind, title, subtitle, payload_json, note, seen, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                sender_id,
                recipient_id,
                kind[:24],
                title[:140],
                subtitle[:140],
                json.dumps(payload, ensure_ascii=False),
                note[:200],
                _now(),
            ),
        )
        await self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    async def list_shared_inbox(self, recipient_id: int, limit: int = 50) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT s.*, u.username AS sender_username, u.first_name AS sender_first_name
            FROM shared_items s
            LEFT JOIN users u ON u.telegram_id = s.sender_id
            WHERE s.recipient_id = ?
            ORDER BY s.created_at DESC, s.id DESC
            LIMIT ?
            """,
            (recipient_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def count_unseen_shared(self, recipient_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) FROM shared_items WHERE recipient_id = ? AND seen = 0",
            (recipient_id,),
        )
        row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def get_shared_item(self, item_id: int, recipient_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM shared_items WHERE id = ? AND recipient_id = ?",
            (item_id, recipient_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def mark_shared_seen(self, recipient_id: int, item_id: int | None = None) -> None:
        if item_id is not None:
            await self.conn.execute(
                "UPDATE shared_items SET seen = 1 WHERE id = ? AND recipient_id = ? AND seen = 0",
                (item_id, recipient_id),
            )
        else:
            await self.conn.execute(
                "UPDATE shared_items SET seen = 1 WHERE recipient_id = ? AND seen = 0",
                (recipient_id,),
            )
        await self.conn.commit()

    async def delete_shared_item(self, item_id: int, recipient_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM shared_items WHERE id = ? AND recipient_id = ?",
            (item_id, recipient_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0
