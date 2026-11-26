"""Shared contract for the browser layer.

The rebuild drives Camoufox through Playwright. LaunchOptions holds every knob
the rest of the app may set; Session (see camoufox.py) is the handle the flow
code receives. Nothing outside this package launches a browser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


class BrowserError(RuntimeError):
    """Camoufox is missing, or the browser could not start."""


@dataclass(slots=True)
class LaunchOptions:
    """Everything a caller may vary without touching Camoufox internals."""

    headless: bool = False
    os: str | list[str] = "windows"
    locale: list[str] | None = field(default_factory=lambda: ["en-US", "en"])
    proxy: str | dict[str, str] | None = None
    geoip: bool | None = None
    humanize: bool | float = True
    profile_dir: Path | None = None
    window: tuple[int, int] | None = (1280, 900)
    page_load_timeout: int = 60
    disable_coop: bool = False
    block_images: bool = False
    block_webgl: bool = False
    enable_cache: bool = False
    main_world_eval: bool = False
    fingerprint: Any = None
    firefox_user_prefs: dict[str, Any] = field(default_factory=dict)
    executable_path: Path | None = None
    args: list[str] = field(default_factory=list)
    debug: bool = False


def proxy_config(value: str | dict[str, str] | None) -> dict[str, str] | None:
    """Turn a proxy URL or an already-built dict into Playwright's proxy shape.

    Playwright wants {"server": "http://host:port", "username": ..., "password": ...}.
    Accepts "host:port", "http://host:port" and "http://user:pass@host:port".
    """
    if value is None:
        return None
    if isinstance(value, dict):
        server = value.get("server")
        if not server:
            raise BrowserError("proxy dict needs a 'server' key")
        return dict(value)

    raw = value.strip()
    if "://" not in raw:
        raw = f"http://{raw}"

    parsed = urlparse(raw)
    if not parsed.hostname:
        raise BrowserError(f"cannot read a host from proxy {value!r}")

    server = f"{parsed.scheme}://{parsed.hostname}"
    if parsed.port:
        server += f":{parsed.port}"

    config = {"server": server}
    if parsed.username:
        config["username"] = unquote(parsed.username)
    if parsed.password:
        config["password"] = unquote(parsed.password)
    return config
