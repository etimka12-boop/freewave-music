"""HTTP plumbing: shared proxy/direct clients, polite rate limiters, and priority semaphore."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import random
import time
import urllib.parse
from collections import deque

import httpx

from bot.config import get_settings

log = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/141.0.0.0 Mobile Safari/537.36"
)
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}

_is_batch: contextvars.ContextVar[bool] = contextvars.ContextVar("mb_is_batch", default=False)


def set_batch_mode(val: bool) -> contextvars.Token[bool]:
    return _is_batch.set(val)


def in_batch() -> bool:
    return _is_batch.get()


class PrioritySemaphore:
    """Interactive requests (search, single track, wave) always preempt background playlist imports."""

    def __init__(self, value: int, reserve: int = 1) -> None:
        self.value = max(1, value)
        self.reserve = min(reserve, self.value - 1)
        self._held = 0
        self._urgent = 0
        self._cond = asyncio.Condition()

    async def __aenter__(self) -> None:
        async with self._cond:
            if in_batch():
                await self._cond.wait_for(
                    lambda: (not self._urgent) and self._held < (self.value - self.reserve)
                )
            else:
                self._urgent += 1
                try:
                    await self._cond.wait_for(lambda: self._held < self.value)
                finally:
                    self._urgent -= 1
            self._held += 1

    async def __aexit__(self, *exc: object) -> None:
        async with self._cond:
            self._held -= 1
            self._cond.notify_all()


class RateLimiter:
    """Minimum interval between requests."""

    def __init__(self, rate_per_sec: float) -> None:
        self.interval = 1.0 / rate_per_sec if rate_per_sec > 0 else 0.0
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def wait(self) -> None:
        if not self.interval:
            return
        async with self._lock:
            now = time.monotonic()
            if self._next > now:
                await asyncio.sleep(self._next - now)
                now = time.monotonic()
            self._next = now + self.interval


class WindowLimiter:
    """Sliding window limiter (e.g. Deezer: 40 req / 5 s)."""

    def __init__(self, requests: int, per_seconds: float) -> None:
        self.requests = requests
        self.per = per_seconds
        self._times: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                while self._times and now - self._times[0] >= self.per:
                    self._times.popleft()
                if len(self._times) < self.requests:
                    self._times.append(now)
                    return
                await asyncio.sleep(self.per - (now - self._times[0]) + 0.02)


_DIRECT_COVER_SUFFIXES = (
    "dzcdn.net",
    "deezer.com",
    "hitmotop.com",
    "hitmcdn.com",
    "userapi.com",
    "vkuseraudio.net",
    "yandex.net",
    "mzstatic.com",
)


def is_direct_cover_url(url: str) -> bool:
    """Return True if cover CDN works fast over direct WAN without RU geo-blocking."""
    try:
        host = (urllib.parse.urlparse(url).hostname or "").strip().lower().rstrip(".")
    except Exception:
        return False
    return bool(host) and any(host == suf or host.endswith("." + suf) for suf in _DIRECT_COVER_SUFFIXES)


class HttpHub:
    """Lifecycle-managed httpx clients: direct and optionally proxied via PROXY_URL."""

    def __init__(self) -> None:
        self._direct: httpx.AsyncClient | None = None
        self._proxied: httpx.AsyncClient | None = None
        self._direct_fail_until: dict[str, float] = {}
        self.deezer_limit = WindowLimiter(40, 5.0)
        self.lastfm_limit = RateLimiter(4.0)
        self.hitmoz_limit = RateLimiter(4.0)
        self.download_sem = PrioritySemaphore(value=6, reserve=3)
        self.ytdlp_sem = PrioritySemaphore(value=4, reserve=2)

    def start(self) -> None:
        s = get_settings()
        base_headers = {"User-Agent": DEFAULT_UA, "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.7"}
        self._direct = httpx.AsyncClient(
            headers=base_headers,
            limits=httpx.Limits(max_connections=48, max_keepalive_connections=24, keepalive_expiry=30.0),
            timeout=httpx.Timeout(18.0, connect=4.5, read=12.0),
            follow_redirects=True,
            http2=True,
            trust_env=False,
        )
        self._proxied = httpx.AsyncClient(
            headers=base_headers,
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=30.0),
            timeout=httpx.Timeout(22.0, connect=6.0, read=14.0),
            follow_redirects=True,
            http2=True,
            proxy=s.proxy_url or None,
            trust_env=False,
        )

    def _host_key(self, url: str) -> str:
        try:
            return (urllib.parse.urlparse(url).hostname or "").strip().lower()
        except Exception:
            return ""

    def _direct_cooled_down(self, host: str) -> bool:
        if not host:
            return False
        exp = self._direct_fail_until.get(host, 0.0)
        if exp > time.monotonic():
            return True
        if exp:
            self._direct_fail_until.pop(host, None)
        return False

    def _mark_direct_failed(self, host: str, ttl: float = 120.0) -> None:
        if not host:
            return
        if len(self._direct_fail_until) > 128:
            self._direct_fail_until.clear()
        self._direct_fail_until[host] = time.monotonic() + ttl

    @staticmethod
    def is_direct_cover_url(url: str) -> bool:
        return is_direct_cover_url(url)

    async def get_direct_first(
        self,
        url: str,
        *,
        limiter: RateLimiter | WindowLimiter | None = None,
        retries: int = 1,
        timeout: float = 6.0,
        follow_redirects: bool = True,
        **kwargs,
    ) -> httpx.Response:
        """Try direct WAN first (120s cooldown per blocked host), falling back to proxy on failure/403/451."""
        host = self._host_key(url)
        if not self._direct_cooled_down(host):
            try:
                r = await request_with_retry(
                    self.direct,
                    "GET",
                    url,
                    limiter=limiter,
                    retries=retries,
                    base_delay=0.6,
                    timeout=timeout,
                    follow_redirects=follow_redirects,
                    **kwargs,
                )
                if r.status_code not in (403, 451):
                    return r
                self._mark_direct_failed(host)
                log.debug("direct GET %s returned %d, falling back to proxy", host, r.status_code)
            except (httpx.TransportError, httpx.TimeoutException) as e:
                self._mark_direct_failed(host)
                log.debug("direct GET %s failed (%r), falling back to proxy", host, e)

        return await request_with_retry(
            self.proxied,
            "GET",
            url,
            limiter=limiter,
            retries=retries,
            base_delay=0.8,
            timeout=timeout,
            follow_redirects=follow_redirects,
            **kwargs,
        )

    async def close(self) -> None:
        for c in (self._direct, self._proxied):
            if c is not None:
                await c.aclose()
        self._direct = None
        self._proxied = None

    @property
    def direct(self) -> httpx.AsyncClient:
        if self._direct is None:
            self.start()
        assert self._direct is not None
        return self._direct

    @property
    def proxied(self) -> httpx.AsyncClient:
        if self._proxied is None:
            self.start()
        assert self._proxied is not None
        return self._proxied


http_hub = HttpHub()


async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    limiter: RateLimiter | WindowLimiter | None = None,
    retries: int = 3,
    base_delay: float = 1.0,
    **kwargs,
) -> httpx.Response:
    last_exc: Exception | None = None
    resp: httpx.Response | None = None
    for attempt in range(retries + 1):
        if limiter:
            await limiter.wait()
        try:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code not in RETRY_STATUSES:
                return resp
            retry_after = resp.headers.get("retry-after")
            delay = float(retry_after) if retry_after and retry_after.isdigit() else base_delay * (2**attempt)
            log.warning("HTTP %s %s -> %s, retry in %.1fs", method, url[:80], resp.status_code, delay)
        except (httpx.TransportError, httpx.TimeoutException) as e:
            last_exc = e
            delay = base_delay * (2**attempt)
            log.warning("HTTP %s %s error: %r, retry in %.1fs", method, url[:80], e, delay)
        if attempt < retries:
            await asyncio.sleep(delay + random.uniform(0, 0.4))
    if resp is not None:
        return resp
    assert last_exc is not None
    raise last_exc
