"""Finish Google's recovery email step after phone verification.

Google does not finish creating the account until this screen is answered.
Leaving it open leaves the username reserved and no account to sign in to.
The flow either types the address the menu supplied or presses Google's own
Skip button, then waits for the account page before reporting success.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from enum import Enum

from playwright.sync_api import Locator, Page
from playwright.sync_api import Error as PlaywrightError

from .human import click, type_text

RECOVERY_INPUTS = (
    'input[type="email"]',
    'input[name="recoveryEmail"]',
    'input[autocomplete="email"]',
)

RECOVERY_MARKERS = ("recovery email", "recovery address")

SKIP_TEXTS = ("Skip", "Not now", "Do it later")

NEXT_TEXTS = ("Next", "Save", "Done")

AGREE_TEXTS = ("I agree", "Agree", "Accept all", "Accept")

DONE_MARKERS = ("welcome to your new account", "myaccount.google.com")


class RecoveryState(str, Enum):
    DONE = "done"
    FILLED = "filled"
    SKIPPED = "skipped"
    MISSING = "missing"
    FAILED = "failed"


@dataclass(slots=True)
class RecoveryResult:
    state: RecoveryState
    address: str = ""
    detail: str = ""
    confirmed: bool = False


class RecoveryFlow:
    def __init__(
        self,
        page: Page,
        *,
        timeout: int = 30_000,
        rng: random.Random | None = None,
        on_step=None,
    ) -> None:
        self.page = page
        self.timeout = timeout
        self.rng = rng or random.Random()
        self.on_step = on_step

    def run(self, address: str = "") -> RecoveryResult:
        address = address.strip()
        self._step("recovery:looking-for-the-screen")

        screen = self._wait_for_screen(self.timeout / 1000)
        if screen == "done":
            return RecoveryResult(
                RecoveryState.DONE,
                detail="the account page opened without a recovery prompt",
                confirmed=True,
            )
        if screen != "recovery":
            return RecoveryResult(
                RecoveryState.MISSING,
                detail="Google did not show the recovery email screen",
            )

        if address:
            return self._fill(address)
        return self._skip("")

    # -- actions ----------------------------------------------------------

    def _fill(self, address: str) -> RecoveryResult:
        field = self._first_visible(RECOVERY_INPUTS)
        if field is None:
            return RecoveryResult(
                RecoveryState.FAILED,
                address=address,
                detail="the recovery email field did not appear",
            )

        self._step("recovery:typing-the-address")
        field.fill("")
        type_text(self.page, field, address, self.rng)

        next_button = self._button(NEXT_TEXTS)
        if next_button is None:
            return RecoveryResult(
                RecoveryState.FAILED,
                address=address,
                detail="the recovery screen has no Next button",
            )

        click(self.page, next_button, self.rng)
        self._step("recovery:submitted")
        if self._wait_for_done(self.timeout / 1000):
            return RecoveryResult(
                RecoveryState.FILLED,
                address=address,
                detail="recovery email saved",
                confirmed=True,
            )

        # Google rejects addresses it will not accept. Skip rather than leave
        # the account half-created.
        skip = self._button(SKIP_TEXTS)
        if skip is None:
            return RecoveryResult(
                RecoveryState.FAILED,
                address=address,
                detail="Google did not accept the recovery email and the screen has no Skip",
            )

        self._step("recovery:falling-back-to-skip")
        click(self.page, skip, self.rng)
        if self._wait_for_done(self.timeout / 1000):
            return RecoveryResult(
                RecoveryState.SKIPPED,
                detail="Google rejected the address, so the screen was skipped",
                confirmed=True,
            )
        return RecoveryResult(
            RecoveryState.FAILED,
            address=address,
            detail="Google did not confirm the account after the recovery screen",
        )

    def _skip(self, note: str) -> RecoveryResult:
        skip = self._button(SKIP_TEXTS)
        if skip is None:
            return RecoveryResult(
                RecoveryState.FAILED,
                detail="the recovery screen has no Skip button",
            )
        self._step("recovery:skipping")
        click(self.page, skip, self.rng)
        if self._wait_for_done(self.timeout / 1000):
            return RecoveryResult(
                RecoveryState.SKIPPED,
                detail=note or "recovery email skipped",
                confirmed=True,
            )
        return RecoveryResult(
            RecoveryState.FAILED,
            detail="skipped the recovery screen, but Google did not confirm the account",
        )

    # -- screen reading ---------------------------------------------------

    def _step(self, name: str) -> None:
        if self.on_step:
            self.on_step(name)

    def _wait_for_screen(self, seconds: float) -> str:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self._done():
                return "done"
            if self._recovery_visible():
                return "recovery"
            self.page.wait_for_timeout(500)
        return "unknown"

    def _wait_for_done(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self._done():
                return True
            if self._agree_button() is not None:
                self._accept_terms()
            self.page.wait_for_timeout(500)
        return False

    def _done(self) -> bool:
        try:
            url = self.page.url
            body = self.page.inner_text("body").lower()
        except PlaywrightError:
            return False
        return "myaccount.google.com" in url or any(m in body for m in DONE_MARKERS)

    def _recovery_visible(self) -> bool:
        try:
            body = self.page.inner_text("body").lower()
        except PlaywrightError:
            return False
        if any(marker in body for marker in RECOVERY_MARKERS):
            return True
        if self._first_visible(RECOVERY_INPUTS) is not None:
            return True
        return self._button(SKIP_TEXTS) is not None

    def _first_visible(self, selectors) -> Locator | None:
        for selector in selectors:
            try:
                locator = self.page.locator(selector)
                count = locator.count()
            except PlaywrightError:
                continue
            for index in range(count):
                item = locator.nth(index)
                try:
                    if item.is_visible():
                        return item
                except PlaywrightError:
                    continue
        return None

    def _button(self, names) -> Locator | None:
        for name in names:
            try:
                button = self.page.get_by_role("button", name=name, exact=True)
                if button.count() and button.first.is_visible():
                    return button.first
            except PlaywrightError:
                continue
        return None

    def _agree_button(self) -> Locator | None:
        return self._button(AGREE_TEXTS)

    def _accept_terms(self) -> None:
        button = self._agree_button()
        if button is not None:
            click(self.page, button, self.rng)
