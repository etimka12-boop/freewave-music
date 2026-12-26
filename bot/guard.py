"""Server hardware protection: CPU thermal throttling, RAM guard, global download queue & batch caps."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

log = logging.getLogger(__name__)

TEMP_SOFT_C = 72.0  # start gentle pacing between downloads
TEMP_HARD_C = 80.0  # pause new uncached downloads until CPU cools
MIN_FREE_RAM_MB = 180  # keep headroom for OS & background services
MAX_QUEUE = 18  # max concurrent+waiting uncached download tasks globally
MAX_ACTIVE_BATCHES = 3  # max simultaneous playlist batches across all users


def read_cpu_temp() -> float | None:
    """Return max SoC temperature in °C from /sys/class/thermal."""
    tdir = Path("/sys/class/thermal")
    if not tdir.is_dir():
        return None
    temps: list[float] = []
    for z in tdir.glob("thermal_zone*"):
        try:
            raw = int((z / "temp").read_text().strip())
            if raw > 1000:
                temps.append(round(raw / 1000.0, 1))
            elif raw > 0:
                temps.append(float(raw))
        except Exception:
            continue
    return max(temps) if temps else None


def read_mem_available_mb() -> int | None:
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return kb // 1024
    except Exception:
        return None
    return None


class ServerOverloadedError(PermissionError):
    """Raised when server thermal/RAM/queue protection temporarily defers an uncached download."""


class ServerGuard:
    def __init__(self) -> None:
        self._queued = 0
        self._active_batches: set[int] = set()
        self._ffmpeg_sem = asyncio.Semaphore(1)  # at most 1 ffmpeg transcode at a time on 2-core CPU

    @property
    def ffmpeg_sem(self) -> asyncio.Semaphore:
        return self._ffmpeg_sem

    def is_user_batch_active(self, user_id: int) -> bool:
        return user_id in self._active_batches

    def try_enter_batch(self, user_id: int, lang: str = "ru") -> None:
        if user_id in self._active_batches:
            msg = (
                "⏳ У тебя уже идёт загрузка пачки треков. Дождись завершения или нажми ⏹ Остановить."
                if lang == "ru"
                else "⏳ You already have a playlist batch running. Wait for it or tap ⏹ Stop."
            )
            raise ServerOverloadedError(msg)
        if len(self._active_batches) >= MAX_ACTIVE_BATCHES:
            msg = (
                "⏳ Сервер сейчас загружает плейлисты других пользователей — попробуй через 30 секунд. "
                "Одиночный поиск и треки из кэша работают мгновенно!"
                if lang == "ru"
                else "⏳ Server is busy with other playlist batches — try again in 30 seconds. "
                "Single search & cached tracks remain instant!"
            )
            raise ServerOverloadedError(msg)
        self._active_batches.add(user_id)

    def leave_batch(self, user_id: int) -> None:
        self._active_batches.discard(user_id)

    @asynccontextmanager
    async def download_slot(self, lang: str = "ru") -> AsyncIterator[None]:
        temp = read_cpu_temp()
        mem_mb = read_mem_available_mb()

        if temp is not None and temp >= TEMP_HARD_C:
            log.warning("Thermal guard triggered: CPU %.1f°C >= %.1f°C", temp, TEMP_HARD_C)
            # Brief cool-down wait before rejecting
            await asyncio.sleep(5.0)
            temp2 = read_cpu_temp()
            if temp2 is not None and temp2 >= TEMP_HARD_C:
                msg = (
                    "🌡 Сервер взял паузу на 1 минуту, чтобы остыть. "
                    "Уже кэшированные треки по-прежнему отдаются мгновенно!"
                    if lang == "ru"
                    else "🌡 Server is cooling down for a minute. Cached tracks remain instant!"
                )
                raise ServerOverloadedError(msg)

        if mem_mb is not None and mem_mb < MIN_FREE_RAM_MB:
            log.warning("RAM guard triggered: MemAvailable=%dMB < %dMB", mem_mb, MIN_FREE_RAM_MB)
            msg = (
                "⏳ Сервер сейчас под высокой нагрузкой — попробуй через 20–30 секунд."
                if lang == "ru"
                else "⏳ Server is under high load — please retry in 20–30 seconds."
            )
            raise ServerOverloadedError(msg)

        if self._queued >= MAX_QUEUE:
            msg = (
                f"⏳ Очередь новых загрузок заполнена ({self._queued}/{MAX_QUEUE}). "
                "Попробуй через 20 секунд (кэшированные треки отдаются сразу)."
                if lang == "ru"
                else f"⏳ Download queue is full ({self._queued}/{MAX_QUEUE}). Try again in 20s."
            )
            raise ServerOverloadedError(msg)

        self._queued += 1
        try:
            # Gentle thermal pacing when CPU gets warm (72..80°C)
            if temp is not None and temp >= TEMP_SOFT_C:
                await asyncio.sleep(2.0)
            yield
        finally:
            self._queued = max(0, self._queued - 1)

    def status_line(self) -> str:
        temp = read_cpu_temp()
        mem = read_mem_available_mb()
        t_s = f"{temp:.1f}°C" if temp is not None else "n/a"
        m_s = f"{mem} MB" if mem is not None else "n/a"
        return f"CPU {t_s} • своб. RAM {m_s} • очередь {self._queued}/{MAX_QUEUE} • пачек {len(self._active_batches)}/{MAX_ACTIVE_BATCHES}"


server_guard = ServerGuard()
