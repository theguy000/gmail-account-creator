"""Proxy pool: one proxy per browser launch.

config/proxies.txt holds one proxy per line in any shape the browser layer
accepts ("host:port", "http://host:port", "http://user:pass@host:port").
Blank lines and lines starting with # are skipped.

The pool hands out entries round robin, so a batch of accounts spreads over
the list instead of reusing one address.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import quote

import requests

from .browser import BrowserError, proxy_config

CHECK_URL = "https://api.ipify.org"
CHECK_PARAMS = {"format": "json"}


class ProxyError(RuntimeError):
    """A proxy string cannot be parsed or the list is unusable."""


@dataclass(frozen=True, slots=True)
class ProxyCheck:
    proxy: str | None
    ok: bool
    ip: str = ""
    latency: float = 0.0
    error: str = ""

    def describe(self) -> str:
        name = self.proxy or "direct connection"
        if not self.ok:
            return f"{name}: {self.error}"
        return f"{name}: {self.ip} in {self.latency:.2f}s"


def read_proxies(path: Path) -> list[str]:
    """Read one proxy per line. A missing file is an empty list."""
    if not path.is_file():
        return []
    proxies: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        proxies.append(line)
    return proxies


def requests_proxy(value: str) -> str:
    """Rebuild a proxy URL that requests can use, credentials included."""
    try:
        config = proxy_config(value)
    except BrowserError as exc:
        raise ProxyError(str(exc)) from None

    server = config["server"]
    username = config.get("username")
    if not username:
        return server

    scheme, _, rest = server.partition("://")
    user = quote(username, safe="")
    password = quote(config.get("password", ""), safe="")
    return f"{scheme}://{user}:{password}@{rest}"


def check_proxy(proxy: str | None, *, timeout: float = 15.0) -> ProxyCheck:
    """Fetch the public IP through the proxy and report what came back."""
    proxies = None
    if proxy:
        try:
            url = requests_proxy(proxy)
        except ProxyError as exc:
            return ProxyCheck(proxy, False, error=str(exc))
        proxies = {"http": url, "https": url}

    started = time.monotonic()
    try:
        response = requests.get(
            CHECK_URL,
            params=CHECK_PARAMS,
            proxies=proxies,
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
        ip = str(payload.get("ip") or "").strip()
        if not ip:
            raise ValueError(f"no ip in response: {payload!r}")
    except (requests.RequestException, ValueError) as exc:
        return ProxyCheck(proxy, False, error=str(exc))

    return ProxyCheck(proxy, True, ip=ip, latency=time.monotonic() - started)


class ProxyPool:
    """Round-robin source of proxy strings for browser launches."""

    def __init__(self, proxies: Iterable[str] = ()) -> None:
        self._proxies = [p.strip() for p in proxies if p and p.strip()]
        self._index = 0
        self._lock = threading.Lock()

    @classmethod
    def from_file(cls, path: Path) -> "ProxyPool":
        return cls(read_proxies(path))

    @classmethod
    def build(cls, values: Iterable[str] = (), path: Path | None = None) -> "ProxyPool":
        """Explicit proxies first, then the file, duplicates removed."""
        combined: list[str] = []
        for value in values:
            combined.append(value)
        if path is not None:
            combined.extend(read_proxies(path))

        seen: set[str] = set()
        unique: list[str] = []
        for value in combined:
            key = value.strip()
            if key and key not in seen:
                seen.add(key)
                unique.append(key)
        return cls(unique)

    def __len__(self) -> int:
        return len(self._proxies)

    def __bool__(self) -> bool:
        return bool(self._proxies)

    def __iter__(self) -> Iterator[str]:
        return iter(list(self._proxies))

    def next(self) -> str | None:
        """Return the next proxy, or None when the pool is empty."""
        if not self._proxies:
            return None
        with self._lock:
            value = self._proxies[self._index]
            self._index = (self._index + 1) % len(self._proxies)
            return value

    def check_all(self, *, timeout: float = 15.0) -> list[ProxyCheck]:
        return [check_proxy(value, timeout=timeout) for value in self._proxies]
