"""Run one account: launch Camoufox, walk signup, verify, save.

The original create_account() did all of this in one function with Selenium.
This splits it into steps that report progress, and it only writes to
data/accounts.json when Google created the account or verification passed.
A run that stops at the QR wall without a human to send the SMS leaves no
record.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from playwright.sync_api import Error as PlaywrightError

from .browser import BrowserError, LaunchOptions, create as create_browser
from .config import Config
from .flows import (
    RecoveryFlow,
    RecoveryResult,
    SignupError,
    SignupFlow,
    SignupResult,
    SignupState,
)
from .identity import IdentityError, Profile, load_names, pick_name
from .phone import (
    FiveSimClient,
    PhoneVerifier,
    VerificationOutcome,
    VerificationReport,
)
from .proxy import ProxyError, ProxyPool
from .storage import STATUS_ACTIVE, Account, StorageError, save_account


def _console_note(message: str) -> None:
    """Print the QR instructions. The app watches the browser on its own."""
    print(message)


@dataclass(slots=True)
class RunOptions:
    headless: bool = False
    use_phone: bool = False
    manual_phone: bool = False
    username_attempts: int = 5
    save_path: Path | None = None
    qr_handoff: bool | None = None
    recovery_email: str = ""


@dataclass(slots=True)
class RunResult:
    signup: SignupResult | None = None
    verification: VerificationReport | None = None
    account: Account | None = None
    saved: bool = False
    error: str = ""
    recovery: RecoveryResult | None = None

    @property
    def ok(self) -> bool:
        return self.account is not None


class AccountRunner:
    def __init__(
        self,
        config: Config,
        *,
        options: RunOptions | None = None,
        proxies: ProxyPool | None = None,
        rng: random.Random | None = None,
        on_step=None,
        prompt: Callable[[str], None] | None = None,
        ask: Callable[[str], str] | None = None,
    ) -> None:
        self.config = config
        self.options = options or RunOptions()
        self.proxies = proxies
        self.rng = rng or random.Random()
        self.on_step = on_step
        self.prompt = prompt
        self.ask = ask
        self.names = load_names(config.names_file)

        self.client = None
        if self.options.use_phone and config.fivesim_api_key:
            self.client = FiveSimClient(config.fivesim_api_key)

    # -- identity ---------------------------------------------------------

    def new_profile(self, username: str | None = None) -> Profile:
        first, last = pick_name(self.names, self.rng)
        return Profile(
            first_name=first,
            last_name=last,
            password=self.config.password,
            birthday=self.config.birthday,
            gender=self.config.gender,
            username=username,
        )

    # -- run --------------------------------------------------------------

    def run(self, *, proxy: str | None = None, profile: Profile | None = None) -> RunResult:
        proxy = proxy if proxy is not None else (self.proxies.next() if self.proxies else None)
        profile = profile or self.new_profile()

        session = None
        signup: SignupResult | None = None
        verification: VerificationReport | None = None

        try:
            self._step(f"launch:{'headless' if self.options.headless else 'window'}")
            session = create_browser().launch(
                LaunchOptions(headless=self.options.headless, proxy=proxy)
            )
            flow = SignupFlow(
                session.page,
                profile,
                username_attempts=self.options.username_attempts,
                rng=self.rng,
                on_step=self._step,
            )
            signup = flow.run()
            verification = self._verify(session.page, signup)
            try:
                recovery = self._recover(session.page, signup, verification)
            except PlaywrightError as exc:
                return RunResult(
                    signup=signup,
                    verification=verification,
                    error=f"the recovery screen could not be read: {exc}",
                )
            if recovery is not None and not recovery.confirmed:
                return RunResult(
                    signup=signup,
                    verification=verification,
                    recovery=recovery,
                )

            account = self._account(signup, verification, proxy, recovery)
            if account is None:
                return RunResult(
                    signup=signup,
                    verification=verification,
                    recovery=recovery,
                )

            save_account(account, self.options.save_path)
            self._step("saved")
            return RunResult(
                signup=signup,
                verification=verification,
                account=account,
                saved=True,
                recovery=recovery,
            )

        except (BrowserError, SignupError, IdentityError, ProxyError, StorageError) as exc:
            return RunResult(signup=signup, verification=verification, error=str(exc))
        finally:
            if session is not None:
                session.close()

    # -- steps ------------------------------------------------------------

    def _verify(self, page, signup: SignupResult) -> VerificationReport | None:
        if signup.state is SignupState.CREATED:
            return None
        if signup.state not in (SignupState.PHONE, SignupState.VERIFICATION):
            return None

        if (
            not self.options.use_phone
            and not self.options.manual_phone
            and not self._qr_handoff()
        ):
            if self.config.fivesim_api_key:
                detail = "phone verification is turned off in the menu"
            else:
                detail = (
                    "Google asked for a phone number, but no 5sim API key is "
                    "configured and the QR pause is off. Add a key to "
                    "config/5sim_config.txt, or answer yes to the QR pause"
                )
            return VerificationReport(VerificationOutcome.BLOCKED, detail)

        verifier = PhoneVerifier(
            page,
            self.client,
            country=self.config.fivesim_country,
            operator=self.config.fivesim_operator,
            qr_handoff=self._qr_handoff(),
            prompt=self.prompt or _console_note,
            manual=self.options.manual_phone,
            ask=self.ask,
            rng=self.rng,
            on_step=self._step,
        )
        return verifier.handle()

    def _qr_handoff(self) -> bool:
        if self.options.qr_handoff is not None:
            return self.options.qr_handoff
        return not self.options.headless

    def _recover(
        self,
        page,
        signup: SignupResult,
        verification: VerificationReport | None,
    ) -> RecoveryResult | None:
        if verification is None:
            return None
        if verification.outcome is not VerificationOutcome.PASSED:
            return None
        return RecoveryFlow(
            page,
            rng=self.rng,
            on_step=self._step,
        ).run(self._recovery_address(signup))

    def _recovery_address(self, signup: SignupResult) -> str:
        address = self.options.recovery_email.strip()
        if address and "{name}" in address:
            address = address.replace("{name}", signup.username)
        return address

    def _account(
        self,
        signup: SignupResult,
        verification: VerificationReport | None,
        proxy: str | None,
        recovery: RecoveryResult | None = None,
    ) -> Account | None:
        if signup.state is SignupState.CREATED:
            note = signup.detail
        elif verification is not None and verification.outcome in (
            VerificationOutcome.PASSED,
            VerificationOutcome.SKIPPED,
        ):
            note = verification.detail
        else:
            return None

        if recovery is not None and recovery.detail:
            note = f"{note}; {recovery.detail}"

        return Account(
            email=signup.email,
            password=signup.password,
            status=STATUS_ACTIVE,
            first_name=signup.first_name,
            last_name=signup.last_name,
            birthday=str(signup.birthday),
            gender=signup.gender,
            phone=verification.phone if verification else "",
            recovery_email=recovery.address if recovery else "",
            proxy=proxy or "",
            note=note,
        )

    def _step(self, name: str) -> None:
        if self.on_step:
            self.on_step(name)
