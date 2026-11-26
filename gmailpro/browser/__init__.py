"""Browser layer for the Gmail creator rebuild.

One browser: Camoufox. It ships a real Firefox build with fingerprint spoofing
baked into the binary, so nothing here patches navigator.webdriver or injects
stealth scripts. The flow code only sees a Session.
"""

from __future__ import annotations

from .base import BrowserError, LaunchOptions, proxy_config
from .camoufox import CamoufoxBrowser, Session

BROWSER = CamoufoxBrowser


def create() -> CamoufoxBrowser:
    """Return the browser handle. Nothing starts until .launch()."""
    return CamoufoxBrowser()


def installed() -> str | None:
    """Executable path when Camoufox is present, otherwise None."""
    try:
        return str(CamoufoxBrowser().binary())
    except BrowserError:
        return None


def version() -> str:
    return CamoufoxBrowser().version()


__all__ = [
    "BROWSER",
    "BrowserError",
    "CamoufoxBrowser",
    "LaunchOptions",
    "Session",
    "create",
    "installed",
    "proxy_config",
    "version",
]
