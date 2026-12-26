"""In-memory FreeWave Connect hub (remote device discovery & control per user)."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

DEVICE_TTL_SEC = 90.0
MAX_QUEUE_TRACKS = 80
MAX_PENDING_CMDS = 24
ALLOWED_ACTIONS = frozenset({
    "transfer",
    "play_track",
    "start_wave",
    "play",
    "pause",
    "toggle",
    "next",
    "prev",
    "seek",
    "volume",
})


def _sanitize_track(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    artist = str(raw.get("artist") or "").strip()
    fp = str(raw.get("fingerprint") or "").strip()
    if not title and not artist and not fp:
        return None
    try:
        tid = int(raw.get("id") if raw.get("id") is not None else (raw.get("track_id") or 0))
    except (TypeError, ValueError):
        tid = 0
    try:
        dur = int(float(raw.get("duration_s") or 0))
    except (TypeError, ValueError):
        dur = 0
    try:
        br = int(raw.get("bitrate_kbps") or 320)
    except (TypeError, ValueError):
        br = 320
    return {
        "id": tid,
        "fingerprint": fp or f"{artist.lower()}|{title.lower()}",
        "artist": artist,
        "title": title,
        "album": str(raw.get("album") or ""),
        "duration_s": max(0, dur),
        "bitrate_kbps": max(0, br),
        "source": str(raw.get("source") or "remote"),
        "is_uncensored": bool(raw.get("is_uncensored", True)),
        "catalog_ref": str(raw.get("catalog_ref") or ""),
        "cover_url": str(raw.get("cover_url") or ""),
        "cover_proxy_path": str(raw.get("cover_proxy_path") or ""),
        "stream_path": str(raw.get("stream_path") or ""),
        "liked": bool(raw.get("liked", False)),
    }


def _sanitize_queue(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:MAX_QUEUE_TRACKS]:
        tr = _sanitize_track(item)
        if tr is not None:
            out.append(tr)
    return out


def _sanitize_state(raw: Any, now_wall: float) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {
            "track": None,
            "queue": [],
            "queue_index": 0,
            "is_playing": False,
            "is_buffering": False,
            "position": 0.0,
            "duration": 0.0,
            "volume": 0.85,
            "active_wave_mode": None,
            "updated_at": now_wall,
        }
    queue = _sanitize_queue(raw.get("queue"))
    try:
        q_idx = int(raw.get("queue_index", 0) or 0)
    except (TypeError, ValueError):
        q_idx = 0
    if queue:
        q_idx = max(0, min(q_idx, len(queue) - 1))
    else:
        q_idx = 0

    try:
        pos = max(0.0, float(raw.get("position", 0.0) or 0.0))
    except (TypeError, ValueError):
        pos = 0.0
    try:
        dur = max(0.0, float(raw.get("duration", 0.0) or 0.0))
    except (TypeError, ValueError):
        dur = 0.0
    try:
        vol = max(0.0, min(1.0, float(raw.get("volume", 0.85) if raw.get("volume") is not None else 0.85)))
    except (TypeError, ValueError):
        vol = 0.85

    wave_mode = raw.get("active_wave_mode")
    if wave_mode is not None:
        wave_mode = str(wave_mode).strip()[:48] or None

    return {
        "track": _sanitize_track(raw.get("track")),
        "queue": queue,
        "queue_index": q_idx,
        "is_playing": bool(raw.get("is_playing", False)),
        "is_buffering": bool(raw.get("is_buffering", False)),
        "position": round(pos, 3),
        "duration": round(dur, 3),
        "volume": round(vol, 3),
        "active_wave_mode": wave_mode,
        "updated_at": now_wall,
    }


def _sanitize_payload(action: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    if action in ("transfer", "play_track"):
        if "track" in raw:
            tr = _sanitize_track(raw.get("track"))
            if tr is not None:
                out["track"] = tr
        if "queue" in raw:
            out["queue"] = _sanitize_queue(raw.get("queue"))
        if "queue_index" in raw:
            try:
                out["queue_index"] = max(0, int(raw["queue_index"]))
            except (TypeError, ValueError):
                out["queue_index"] = 0
        if "position" in raw:
            try:
                out["position"] = max(0.0, float(raw["position"]))
            except (TypeError, ValueError):
                out["position"] = 0.0
        if "is_playing" in raw:
            out["is_playing"] = bool(raw["is_playing"])
        if "wave_mode" in raw:
            wm = raw.get("wave_mode")
            out["wave_mode"] = str(wm).strip()[:48] if wm else None
    elif action == "start_wave":
        out["mode"] = str(raw.get("mode") or "balance").strip()[:48]
        out["seed_artist"] = str(raw.get("seed_artist") or "").strip()[:120]
        out["seed_title"] = str(raw.get("seed_title") or "").strip()[:160]
    elif action == "seek":
        try:
            out["position"] = max(0.0, float(raw.get("position", 0.0)))
        except (TypeError, ValueError):
            out["position"] = 0.0
    elif action == "volume":
        try:
            out["volume"] = max(0.0, min(1.0, float(raw.get("volume", 0.85))))
        except (TypeError, ValueError):
            out["volume"] = 0.85
    return out


@dataclass
class DeviceRecord:
    device_id: str
    name: str
    platform: str
    can_receive: bool
    last_seen: float
    state: dict[str, Any]
    cmd_queue: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_PENDING_CMDS))
    cmd_event: asyncio.Event = field(default_factory=asyncio.Event)

    def to_public(self, now_mono: float) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "platform": self.platform,
            "can_receive": self.can_receive,
            "online": (now_mono - self.last_seen) < DEVICE_TTL_SEC,
            "state": self.state,
        }


class _UserHub:
    def __init__(self) -> None:
        self.devices: dict[str, DeviceRecord] = {}
        self.version: int = 1
        self._waiters: list[asyncio.Event] = []

    def bump(self) -> int:
        self.version += 1
        for ev in list(self._waiters):
            ev.set()
        return self.version

    def prune(self, now_mono: float) -> bool:
        stale = [did for did, rec in self.devices.items() if (now_mono - rec.last_seen) >= DEVICE_TTL_SEC]
        for did in stale:
            del self.devices[did]
        if stale:
            self.bump()
            return True
        return False


class ConnectHub:
    """Thread/loop-local asyncio registry of online FreeWave devices per user_id."""

    def __init__(self) -> None:
        self._users: dict[int, _UserHub] = {}

    def _hub(self, user_id: int) -> _UserHub:
        h = self._users.get(user_id)
        if h is None:
            h = _UserHub()
            self._users[user_id] = h
        return h

    def register(
        self,
        user_id: int,
        *,
        device_id: str,
        name: str,
        platform: str,
        can_receive: bool = True,
        state: Any = None,
    ) -> tuple[int, list[dict[str, Any]]]:
        now_m = time.monotonic()
        now_w = time.time()
        did = str(device_id).strip()[:96]
        dname = str(name).strip()[:64] or "Windows PC"
        plat = str(platform).strip().lower()[:24] or "windows"

        hub = self._hub(user_id)
        hub.prune(now_m)

        rec = hub.devices.get(did)
        sanitized_state = _sanitize_state(state, now_w) if state is not None else (
            rec.state if rec is not None else _sanitize_state(None, now_w)
        )

        if rec is None:
            rec = DeviceRecord(
                device_id=did,
                name=dname,
                platform=plat,
                can_receive=bool(can_receive),
                last_seen=now_m,
                state=sanitized_state,
            )
            hub.devices[did] = rec
            hub.bump()
        else:
            rec.name = dname
            rec.platform = plat
            rec.can_receive = bool(can_receive)
            rec.last_seen = now_m
            if state is not None:
                rec.state = sanitized_state
                hub.bump()

        cmds = list(rec.cmd_queue)
        rec.cmd_queue.clear()
        rec.cmd_event.clear()
        return hub.version, cmds

    def is_registered(self, user_id: int, device_id: str) -> bool:
        hub = self._hub(user_id)
        did = str(device_id).strip()[:96]
        rec = hub.devices.get(did)
        return rec is not None and (time.monotonic() - rec.last_seen) < DEVICE_TTL_SEC

    def unregister(self, user_id: int, device_id: str) -> bool:
        hub = self._hub(user_id)
        did = str(device_id).strip()[:96]
        rec = hub.devices.pop(did, None)
        if rec is not None:
            rec.cmd_event.set()
            hub.bump()
            return True
        return False

    async def poll_commands(
        self,
        user_id: int,
        device_id: str,
        *,
        timeout: float = 20.0,
    ) -> list[dict[str, Any]]:
        now_m = time.monotonic()
        did = str(device_id).strip()[:96]
        hub = self._hub(user_id)
        rec = hub.devices.get(did)
        if rec is None:
            # Never return in <1ms when unregistered, preventing tight client poll loops
            await asyncio.sleep(min(1.5, max(0.2, float(timeout))))
            return []
        rec.last_seen = now_m

        if rec.cmd_queue:
            cmds = list(rec.cmd_queue)
            rec.cmd_queue.clear()
            rec.cmd_event.clear()
            return cmds

        wait_s = max(0.5, min(float(timeout), 25.0))
        rec.cmd_event.clear()
        try:
            await asyncio.wait_for(rec.cmd_event.wait(), timeout=wait_s)
        except asyncio.TimeoutError:
            pass
        finally:
            if did in hub.devices:
                hub.devices[did].last_seen = time.monotonic()

        rec2 = hub.devices.get(did)
        if rec2 is None:
            return []
        cmds = list(rec2.cmd_queue)
        rec2.cmd_queue.clear()
        rec2.cmd_event.clear()
        return cmds

    def send_command(
        self,
        user_id: int,
        *,
        target_device_id: str,
        action: str,
        payload: Any = None,
        from_device: str = "",
    ) -> dict[str, Any] | None:
        now_m = time.monotonic()
        now_w = time.time()
        act = str(action).strip().lower()
        if act not in ALLOWED_ACTIONS:
            raise ValueError(f"unsupported_action:{act}")

        hub = self._hub(user_id)
        hub.prune(now_m)
        rec = hub.devices.get(str(target_device_id).strip()[:96])
        if rec is None or not rec.can_receive or (now_m - rec.last_seen) >= DEVICE_TTL_SEC:
            return None

        cmd = {
            "id": uuid.uuid4().hex[:12],
            "action": act,
            "payload": _sanitize_payload(act, payload),
            "from_device": str(from_device or "").strip()[:64],
            "ts": now_w,
        }
        rec.cmd_queue.append(cmd)
        rec.cmd_event.set()
        return cmd

    def list_devices(self, user_id: int) -> tuple[int, list[dict[str, Any]]]:
        now_m = time.monotonic()
        hub = self._hub(user_id)
        hub.prune(now_m)
        out = [
            rec.to_public(now_m)
            for rec in hub.devices.values()
            if rec.can_receive and (now_m - rec.last_seen) < DEVICE_TTL_SEC
        ]
        out.sort(key=lambda d: d["name"].lower())
        return hub.version, out

    async def wait_devices(
        self,
        user_id: int,
        *,
        wait_version: int | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, list[dict[str, Any]]]:
        hub = self._hub(user_id)
        ver, devs = self.list_devices(user_id)
        if wait_version is None or ver > wait_version:
            return ver, devs

        ev = asyncio.Event()
        hub._waiters.append(ev)
        try:
            wait_s = max(0.5, min(float(timeout), 20.0))
            try:
                await asyncio.wait_for(ev.wait(), timeout=wait_s)
            except asyncio.TimeoutError:
                pass
        finally:
            try:
                hub._waiters.remove(ev)
            except ValueError:
                pass
        return self.list_devices(user_id)
