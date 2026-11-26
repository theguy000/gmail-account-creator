"""Camoufox launcher: the only browser this rebuild uses.

Camoufox is a patched Firefox built for fingerprint spoofing. Every launch
generates a coherent fingerprint (screen, WebGL, fonts, timezone, canvas noise)
and applies it before any page script runs, which is the part Selenium cannot
do without bolting on extra scripts.

Playwright shape note: `NewBrowser()` returns a Browser, or with
`persistent_context=True` a BrowserContext. Session hides that difference so
callers always get `.page`, `.context` and `.close()`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from .base import BrowserError, LaunchOptions, proxy_config

BINARY_NAMES = {
    "win32": "camoufox.exe",
    "darwin": "camoufox",
    "linux": "camoufox-bin",
}


def binary_name() -> str:
    return BINARY_NAMES.get(sys.platform, "camoufox")


def path_binaries() -> list[Path]:
    """Find browser installs on PATH.

    The pip console script is also called camoufox.exe, so an entry only counts
    when its directory looks like a browser build (version.json from a fetch
    install, or camoufox.cfg from a hand-unpacked one).
    """
    name = binary_name()
    found: list[Path] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry:
            continue
        candidate = Path(entry) / name
        if not candidate.is_file():
            continue
        markers = ("version.json", "camoufox.cfg", "application.ini")
        if any((candidate.parent / marker).is_file() for marker in markers):
            found.append(candidate)
    return found


def _imports():
    """Import Camoufox lazily so `list` still works when it is missing."""
    try:
        from camoufox.pkgman import installed_verstr, launch_path
        from camoufox.sync_api import NewBrowser
        from camoufox.utils import launch_options
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on the machine
        raise BrowserError(
            "camoufox or playwright is not installed. Run:\n"
            "  pip install camoufox[geoip] playwright==1.56.0"
        ) from exc
    return installed_verstr, launch_path, NewBrowser, launch_options, sync_playwright


class Session:
    """A running Camoufox browser with one context and one page."""

    def __init__(
        self,
        playwright: Any,
        browser: Any,
        context: Any,
        persistent: bool,
        timeout: int,
    ) -> None:
        self._playwright = playwright
        self._browser = browser
        self._persistent = persistent
        self._timeout = timeout * 1000
        self._closed = False

        self.context = context
        self.context.set_default_timeout(self._timeout)
        self.context.set_default_navigation_timeout(self._timeout)
        self.page = context.pages[0] if context.pages else context.new_page()

    def new_page(self):
        return self.context.new_page()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._persistent:
                self.context.close()
            elif self._browser is not None:
                self._browser.close()
        finally:
            self._playwright.stop()

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False


class CamoufoxBrowser:
    """Locate the Camoufox build, then start it with a generated fingerprint."""

    name = "camoufox"
    label = "Camoufox"

    def binary(self, override: Path | None = None) -> Path:
        name = binary_name()

        if override:
            path = Path(override).expanduser()
            if path.is_dir():
                path = path / name
            if not path.is_file():
                raise BrowserError(f"Camoufox executable not found at {path}")
            return path

        checked: list[Path] = []

        env = os.environ.get("CAMOUFOX_PATH")
        if env:
            checked.append(Path(os.path.expandvars(env)).expanduser())

        try:
            _, launch_path, _, _, _ = _imports()
            checked.append(Path(launch_path()))
        except BrowserError:
            pass

        checked.extend(path_binaries())

        for candidate in checked:
            if candidate.is_dir():
                candidate = candidate / name
            if candidate.is_file():
                return candidate

        tried = "\n  ".join(str(p) for p in checked) or "(nothing)"
        raise BrowserError(
            "Camoufox browser not found. Tried:\n  "
            f"{tried}\n"
            "Install it with `python -m camoufox fetch`, or point CAMOUFOX_PATH "
            "at the install directory."
        )

    def version(self) -> str:
        try:
            installed_verstr, _, _, _, _ = _imports()
            return installed_verstr()
        except (BrowserError, FileNotFoundError, OSError):
            return "unknown"

    def launch(self, options: LaunchOptions | None = None) -> Session:
        opt = options or LaunchOptions()
        _, _, NewBrowser, launch_options, sync_playwright = _imports()

        binary = self.binary(opt.executable_path)
        proxy = proxy_config(opt.proxy)
        geoip = opt.geoip if opt.geoip is not None else (True if proxy else None)

        try:
            opts = launch_options(
                headless=opt.headless,
                os=opt.os,
                locale=opt.locale,
                humanize=opt.humanize,
                geoip=geoip,
                proxy=proxy,
                window=opt.window,
                fingerprint=opt.fingerprint,
                firefox_user_prefs=dict(opt.firefox_user_prefs),
                executable_path=binary,
                disable_coop=opt.disable_coop,
                block_images=opt.block_images,
                block_webgl=opt.block_webgl,
                enable_cache=opt.enable_cache,
                main_world_eval=opt.main_world_eval,
                args=list(opt.args),
                debug=opt.debug,
            )
        except Exception as exc:  # pragma: no cover - config validation
            raise BrowserError(f"Camoufox rejected the launch options: {exc}") from exc

        persistent = opt.profile_dir is not None
        if persistent:
            profile = Path(opt.profile_dir).expanduser().resolve()
            profile.mkdir(parents=True, exist_ok=True)
            opts["user_data_dir"] = str(profile)

        playwright = sync_playwright().start()
        try:
            browser = NewBrowser(playwright, from_options=opts, persistent_context=persistent)
        except Exception as exc:
            playwright.stop()
            raise BrowserError(f"Camoufox failed to start: {exc}") from exc

        try:
            if persistent:
                context = browser
                handle = None
            else:
                context = browser.new_context()
                handle = browser
            return Session(playwright, handle, context, persistent, opt.page_load_timeout)
        except Exception:
            playwright.stop()
            raise
