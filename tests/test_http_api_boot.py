"""Tests for clean HTTP API startup and public discovery routes."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from bot.config import Settings, get_settings
from bot.db import Database
from bot.http_api import create_http_app, start_http_api


class TestHttpApiBoot(unittest.IsolatedAsyncioTestCase):
    async def test_http_api_starts_cleanly_and_serves_public_info(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "BOT_TOKEN": "123456:test_ci_token",
                "ADMIN_IDS": "1",
                "DATA_DIR": tmp,
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("DOCK_API_ENABLED", None)
                os.environ.pop("APP_API_ENABLED", None)
                get_settings.cache_clear()
                try:
                    settings = get_settings()
                    self.assertTrue(settings.app_api_enabled)

                    db = Database(Path(tmp) / "test.sqlite3")
                    await db.connect()
                    bot = SimpleNamespace(
                        get_me=AsyncMock(return_value=SimpleNamespace(username="demo_freewave_bot"))
                    )
                    app = create_http_app(bot, db)
                    async with TestClient(TestServer(app)) as client:
                        resp = await client.get("/health")
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(await resp.json(), {"ok": True, "app": "FreeWave"})

                        info = await client.get("/api/app/public_info")
                        self.assertEqual(info.status, 200)
                        self.assertEqual(
                            await info.json(),
                            {
                                "ok": True,
                                "app_name": "FreeWave",
                                "bot_username": "demo_freewave_bot",
                                "auth_mode": "telegram_code",
                            },
                        )

                        legacy = await client.get("/api/status")
                        self.assertEqual(legacy.status, 404)
                    await db.close()
                finally:
                    get_settings.cache_clear()

    async def test_legacy_dock_api_enabled_alias_respected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "BOT_TOKEN": "123456:test_ci_token",
                "ADMIN_IDS": "1",
                "DATA_DIR": tmp,
                "DOCK_API_ENABLED": "false",
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("APP_API_ENABLED", None)
                get_settings.cache_clear()
                try:
                    s = Settings()
                    self.assertFalse(s.app_api_enabled)
                    runner = await start_http_api(SimpleNamespace(), SimpleNamespace())
                    self.assertIsNone(runner)
                finally:
                    get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
