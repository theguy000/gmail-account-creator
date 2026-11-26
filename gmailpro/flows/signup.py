"""Signup flow for the current Google account wizard.

The original app drove one legacy page with JavaScript assignments. Google now
splits signup into routed steps, so this module walks them in order:

    /lifecycle/steps/signup/name
    /lifecycle/steps/signup/birthdaygender
    /lifecycle/steps/signup/username
    /lifecycle/steps/signup/password
    /lifecycle/steps/signup/crossflowverification/...   (the wall)

Selectors were read off the live page in November 2026. The month and gender
controls are Material comboboxes, not <select> elements.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from enum import Enum

from playwright.sync_api import Locator, Page
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ..identity import GENDER_LABELS, Birthday, Profile, make_username
from .human import choose_option, click, pause, type_text

SIGNUP_URL = (
    "https://accounts.google.com/signup/v2/webcreateaccount"
    "?flowName=GlifWebSignIn&flowEntry=SignUp"
)

FIRST_NAME = 'input[name="firstName"]'
LAST_NAME = 'input[name="lastName"]'
DAY = 'input[name="day"]'
YEAR = 'input[name="year"]'
USERNAME = 'input[name="Username"]'
PASSWORD = 'input[name="Passwd"]'
CONFIRM = 'input[name="PasswdAgain"]'
PHONE = 'input[name="phoneNumber"]'

ERROR_NODES = '[role="alert"], [aria-live="assertive"], [aria-live="polite"]'


class SignupState(str, Enum):
    CREATED = "created"
    VERIFICATION = "verification"
    PHONE = "phone"
    UNKNOWN = "unknown"


class SignupError(RuntimeError):
    """A step did not appear, or the page rejected what was typed."""


@dataclass(slots=True)
class SignupResult:
    state: SignupState
    username: str
    email: str
    password: str
    first_name: str
    last_name: str
    birthday: Birthday
    gender: str
    url: str
    detail: str = ""


class SignupFlow:
    def __init__(
        self,
        page: Page,
        profile: Profile,
        *,
        timeout: int = 30_000,
        username_attempts: int = 5,
        rng: random.Random | None = None,
        on_step=None,
    ) -> None:
        self.page = page
        self.profile = profile
        self.timeout = timeout
        self.username_attempts = username_attempts
        self.rng = rng or random.Random()
        self.on_step = on_step
        self._last_error = ""

    # -- public -----------------------------------------------------------

    def run(self) -> SignupResult:
        self._open()
        self._fill_name()
        self._fill_birthday()
        username = self._fill_username()
        self._fill_password()
        return self._finish(username)

    # -- steps ------------------------------------------------------------

    def _step(self, name: str) -> None:
        if self.on_step:
            self.on_step(name)

    def _open(self) -> None:
        self._step("open")
        last: Exception | None = None
        for _ in range(3):
            try:
                self.page.goto(SIGNUP_URL, wait_until="domcontentloaded")
                self.page.locator(FIRST_NAME).wait_for(state="visible", timeout=self.timeout)
                pause(self.page, self.rng, (600, 1200))
                return
            except (PlaywrightTimeoutError, PlaywrightError) as exc:
                last = exc
                self.page.wait_for_timeout(1500)
        raise SignupError(
            f"signup form never loaded (last url {self.page.url}): {last}"
        )

    def _fill_name(self) -> None:
        self._step("name")
        type_text(self.page, self.page.locator(FIRST_NAME), self.profile.first_name, self.rng)
        type_text(self.page, self.page.locator(LAST_NAME), self.profile.last_name, self.rng)
        self._next()
        self._wait_for(DAY, "birthday step")

    def _fill_birthday(self) -> None:
        self._step("birthday")
        birthday = self.profile.birthday
        choose_option(self.page, "Month", birthday.month_name, self.rng)
        choose_option(self.page, "Gender", GENDER_LABELS[self.profile.gender], self.rng)
        type_text(self.page, self.page.locator(DAY), str(birthday.day), self.rng, (90, 180))
        type_text(self.page, self.page.locator(YEAR), str(birthday.year), self.rng, (90, 180))
        self._next()
        self._wait_for_url("/signup/username", "username step")

    def _fill_username(self) -> str:
        self._step("username")
        for attempt in range(1, self.username_attempts + 1):
            if attempt == 1 and self.profile.username:
                candidate = self.profile.username
            else:
                candidate = make_username(
                    self.profile.first_name, self.profile.last_name, self.rng
                )

            field = self._ensure_username_field()
            field.fill("")
            type_text(self.page, field, candidate, self.rng)
            self._next()

            if self._poll(PASSWORD, seconds=20):
                return candidate

            if "/username" not in self.page.url:
                # Flow moved somewhere else, usually a verification wall.
                return candidate

            self._last_error = self._visible_error()
            pause(self.page, self.rng, (800, 1600))

        raise SignupError(
            f"{self.username_attempts} usernames rejected. Last page said: "
            f"{self._last_error or 'nothing'}"
        )

    def _fill_password(self) -> None:
        self._step("password")
        if self.page.locator(PASSWORD).count() == 0:
            return
        type_text(self.page, self.page.locator(PASSWORD), self.profile.password, self.rng)
        if self.page.locator(CONFIRM).count():
            type_text(self.page, self.page.locator(CONFIRM), self.profile.password, self.rng)
        self._next()

    def _finish(self, username: str) -> SignupResult:
        self._step("finish")
        deadline = time.monotonic() + 30
        while "/password" in self.page.url and time.monotonic() < deadline:
            self.page.wait_for_timeout(500)

        url = self.page.url
        body = self.page.inner_text("body")[:3000].lower()

        if "crossflowverification" in url or "scan the qr code" in body:
            state, detail = SignupState.VERIFICATION, "device check: QR code shown"
        elif self.page.locator(PHONE).count() or "verify your phone number" in body:
            state, detail = SignupState.PHONE, "phone number requested"
        elif "myaccount.google.com" in url or "welcome to your new account" in body:
            state, detail = SignupState.CREATED, "account created"
        else:
            state, detail = SignupState.UNKNOWN, self._visible_error()

        self._step(f"done:{state.value}")
        return SignupResult(
            state=state,
            username=username,
            email=f"{username}@gmail.com",
            password=self.profile.password,
            first_name=self.profile.first_name,
            last_name=self.profile.last_name,
            birthday=self.profile.birthday,
            gender=self.profile.gender,
            url=url,
            detail=detail,
        )

    # -- helpers ----------------------------------------------------------

    def _next(self) -> None:
        click(self.page, self.page.get_by_role("button", name="Next", exact=True).first, self.rng)

    def _ensure_username_field(self) -> Locator:
        """Return the visible Username input, picking "Create your own" first.

        Google shows two layouts. One has the text field straight away. The
        other offers generated addresses as radios plus a "Create your own
        Gmail address" option, and the text field only appears after that
        option is picked. The radios render a moment after the URL changes, so
        this polls instead of checking once.
        """
        visible = f"{USERNAME}:visible"
        custom = 'input[name="usernameRadio"][value="custom"]'
        deadline = time.monotonic() + self.timeout / 1000
        clicks = 0

        while time.monotonic() < deadline:
            if self.page.locator(visible).count():
                return self.page.locator(visible).first

            if clicks < 3:
                target = None
                option = self.page.get_by_text("Create your own Gmail address", exact=False)
                if option.count():
                    target = option.first
                elif self.page.locator(custom).count():
                    target = self.page.locator(custom).first
                if target is not None:
                    try:
                        click(self.page, target, self.rng)
                        clicks += 1
                    except PlaywrightError:
                        pass

            self.page.wait_for_timeout(250)

        raise SignupError(
            f"no username field and no 'Create your own' option "
            f"(url {self.page.url}). Page said: {self._visible_error() or 'nothing'}"
        )

    def _wait_for(self, selector: str, what: str) -> None:
        try:
            self.page.locator(selector).first.wait_for(state="visible", timeout=self.timeout)
        except PlaywrightTimeoutError:
            raise SignupError(
                f"{what} did not appear (url {self.page.url}). "
                f"Page said: {self._visible_error() or 'nothing'}"
            ) from None

    def _wait_for_url(self, fragment: str, what: str) -> None:
        deadline = time.monotonic() + self.timeout / 1000
        while time.monotonic() < deadline:
            if fragment in self.page.url:
                return
            self.page.wait_for_timeout(250)
        raise SignupError(
            f"{what} did not open (url {self.page.url}). "
            f"Page said: {self._visible_error() or 'nothing'}"
        )

    def _poll(self, selector: str, seconds: int) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.page.locator(selector).count():
                return True
            self.page.wait_for_timeout(250)
        return False

    def _visible_error(self) -> str:
        try:
            texts = self.page.locator(ERROR_NODES).all_inner_texts()
        except PlaywrightError:
            return ""
        seen = []
        for text in texts:
            text = " ".join(text.split())
            if text and text not in seen and len(text) < 200:
                seen.append(text)
        return " | ".join(seen[:4])
