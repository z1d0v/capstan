"""HTTP helper with a required User-Agent and a MusicBrainz-safe rate limit."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urljoin, urlencode

from . import USER_AGENT

DEFAULT_TIMEOUT = 30
DEFAULT_INTERVAL = 1.0  # MusicBrainz requires at most 1 request per second.
MAX_IMAGE_BYTES = 20 * 1024 * 1024


class HTTPError(RuntimeError):
    def __init__(self, url: str, status: int, body: bytes = b""):
        super().__init__(f"HTTP {status} for {url}")
        self.url = url
        self.status = status
        self.body = body


class Client:
    """Tiny urllib client. `fetch` may be replaced in tests.

    `fetch(url, headers) -> (status, headers, body)`. Redirects are followed
    and every request, including redirects, carries the User-Agent.
    """

    def __init__(
        self,
        user_agent: str = USER_AGENT,
        min_interval: float = DEFAULT_INTERVAL,
        timeout: float = DEFAULT_TIMEOUT,
        fetch: Callable[..., tuple[int, dict[str, str], bytes]] | None = None,
        sleeper: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        retries: int = 0,
    ) -> None:
        if not (user_agent or "").strip():
            raise ValueError("a descriptive User-Agent is required")
        self.user_agent = user_agent.strip()
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = timeout
        self._fetch = fetch or self._urllib_fetch
        self._sleep = sleeper or time.sleep
        self._clock = clock or time.monotonic
        self._last: float | None = None
        self.calls: list[str] = []
        # Retries on 503/429 (MusicBrainz answers 503 when it is busy or rate limiting).
        self.retries = max(0, int(retries))

    def headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Accept": "application/json, image/*, */*",
        }

    def _wait(self) -> None:
        if self.min_interval <= 0 or self._last is None:
            return
        now = self._clock()
        delay = self.min_interval - (now - self._last)
        if delay > 0:
            self._sleep(delay)

    def request(self, url: str, *, accept: str | None = None) -> tuple[int, dict[str, str], bytes]:
        self._wait()
        headers = self.headers()
        if accept:
            headers["Accept"] = accept
        attempt = 0
        while True:
            self.calls.append(url)
            try:
                status, hdrs, body = self._fetch(url, headers, self.timeout)
            finally:
                self._last = self._clock()
            if status not in (429, 503) or attempt >= self.retries:
                return status, hdrs, body
            attempt += 1
            self._sleep(max(self.min_interval, 1.0) * 2 ** attempt)

    def get_bytes(self, url: str, *, accept: str | None = None, allowed: set[int] | None = None) -> bytes:
        status, _, body = self.request(url, accept=accept)
        ok = allowed or {200}
        if status not in ok:
            raise HTTPError(url, status, body)
        if len(body) > MAX_IMAGE_BYTES:
            raise HTTPError(url, status, b"payload too large")
        return body

    def get_json(self, url: str) -> Any:
        body = self.get_bytes(url, accept="application/json")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPError(url, 200, body) from exc

    def get_json_or_none(self, url: str) -> Any | None:
        status, _, body = self.request(url, accept="application/json")
        if status in {404, 400}:
            return None
        if status != 200:
            raise HTTPError(url, status, body)
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _urllib_fetch(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(MAX_IMAGE_BYTES + 1)
                raw_headers = {k.lower(): v for k, v in resp.headers.items()}
                return int(resp.status), raw_headers, data
        except urllib.error.HTTPError as exc:
            body = b""
            try:
                body = exc.read(MAX_IMAGE_BYTES)
            except Exception:
                pass
            return int(exc.code), {"content-type": exc.headers.get("content-type", "")}, body


def mb_url(base: str, path: str, params: dict[str, str] | None = None) -> str:
    url = base.rstrip("/") + "/" + path.lstrip("/")
    if params:
        url += "?" + urlencode(params)
    return url


def join_url(base: str, *parts: str) -> str:
    url = base.rstrip("/") + "/"
    for part in parts:
        url = urljoin(url, part.lstrip("/") + ("/" if part.endswith("/") else ""))
    return url
