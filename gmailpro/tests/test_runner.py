"""Runner decisions: when an account is saved and when it is not."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gmailpro.config import Config
from gmailpro.flows import (
    RecoveryResult,
    RecoveryState,
    SignupResult,
    SignupState,
)
from gmailpro.identity import Birthday
from gmailpro.phone import VerificationOutcome, VerificationReport
from gmailpro.runner import AccountRunner, RunOptions
from gmailpro.storage import load_accounts


def make_config(root: Path) -> Config:
    names = root / "names.txt"
    names.write_text("Ahmed Hassan\n", encoding="utf-8")
    return Config(
        root=root,
        birthday=Birthday(2, 4, 1950),
        gender="male",
        password="secret",
        fivesim_api_key="",
        fivesim_country="usa",
        fivesim_operator="any",
        names_file=names,
        user_agents_file=root / "agents.txt",
        proxies_file=root / "proxies.txt",
    )


def signup(state: SignupState = SignupState.CREATED) -> SignupResult:
    return SignupResult(
        state=state,
        username="ahmedhassanabc123",
        email="ahmedhassanabc123@gmail.com",
        password="secret",
        first_name="Ahmed",
        last_name="Hassan",
        birthday=Birthday(2, 4, 1950),
        gender="male",
        url="https://accounts.google.com/",
        detail="test",
    )


class AccountDecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.runner = AccountRunner(make_config(self.root), options=RunOptions(use_phone=False))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_created_account_is_saved(self) -> None:
        account = self.runner._account(signup(), None, None)
        self.assertIsNotNone(account)
        self.assertEqual(account.email, "ahmedhassanabc123@gmail.com")

    def test_blocked_verification_is_not_saved(self) -> None:
        report = VerificationReport(VerificationOutcome.BLOCKED, "qr wall")
        self.assertIsNone(self.runner._account(signup(SignupState.VERIFICATION), report, None))

    def test_passed_verification_is_saved_with_phone(self) -> None:
        report = VerificationReport(VerificationOutcome.PASSED, "phone verified", phone="+1555")
        account = self.runner._account(signup(SignupState.PHONE), report, "host:8080")
        self.assertIsNotNone(account)
        self.assertEqual(account.phone, "+1555")
        self.assertEqual(account.proxy, "host:8080")

    def test_skipped_verification_is_saved(self) -> None:
        report = VerificationReport(VerificationOutcome.SKIPPED, "clicked skip")
        self.assertIsNotNone(self.runner._account(signup(SignupState.VERIFICATION), report, None))

    def test_failed_verification_is_not_saved(self) -> None:
        report = VerificationReport(VerificationOutcome.FAILED, "no code")
        self.assertIsNone(self.runner._account(signup(SignupState.PHONE), report, None))

    def test_missing_verification_is_not_saved(self) -> None:
        self.assertIsNone(self.runner._account(signup(SignupState.PHONE), None, None))

    def test_blocked_message_names_the_missing_key(self) -> None:
        runner = AccountRunner(
            make_config(self.root),
            options=RunOptions(use_phone=False, qr_handoff=False),
        )
        report = runner._verify(object(), signup(SignupState.PHONE))
        self.assertIsNotNone(report)
        self.assertIn("no 5sim API key", report.detail)
        self.assertIn("config/5sim_config.txt", report.detail)

    def test_blocked_message_says_menu_off_when_key_exists(self) -> None:
        config = replace(make_config(self.root), fivesim_api_key="key")
        runner = AccountRunner(
            config,
            options=RunOptions(use_phone=False, qr_handoff=False),
        )
        report = runner._verify(object(), signup(SignupState.PHONE))
        self.assertIsNotNone(report)
        self.assertEqual(report.detail, "phone verification is turned off in the menu")

    def test_manual_phone_reaches_the_verifier(self) -> None:
        runner = AccountRunner(
            make_config(self.root),
            options=RunOptions(use_phone=False, manual_phone=True),
        )
        expected = VerificationReport(VerificationOutcome.FAILED, "verifier ran")
        with patch("gmailpro.runner.PhoneVerifier") as verifier:
            verifier.return_value.handle.return_value = expected
            report = runner._verify(object(), signup(SignupState.PHONE))

        self.assertIs(report, expected)
        self.assertTrue(verifier.call_args.kwargs["manual"])

    def test_qr_handoff_runs_without_5sim_or_manual(self) -> None:
        runner = AccountRunner(
            make_config(self.root),
            options=RunOptions(
                use_phone=False,
                manual_phone=False,
                qr_handoff=True,
            ),
        )
        expected = VerificationReport(VerificationOutcome.PASSED, "qr")
        with patch("gmailpro.runner.PhoneVerifier") as verifier:
            verifier.return_value.handle.return_value = expected
            report = runner._verify(object(), signup(SignupState.VERIFICATION))

        self.assertIs(report, expected)
        self.assertIsNone(verifier.call_args.args[1])
        self.assertTrue(verifier.call_args.kwargs["qr_handoff"])


class SavePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "accounts.json"
        self.runner = AccountRunner(
            make_config(self.root),
            options=RunOptions(use_phone=False, save_path=self.path),
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_created_run_writes_the_file(self) -> None:
        class FakeSession:
            page = object()

            def close(self) -> None:
                pass

        class FakeBrowser:
            def launch(self, options):
                return FakeSession()

        class FakeFlow:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def run(self):
                return signup()

        with patch("gmailpro.runner.create_browser", return_value=FakeBrowser()), \
                patch("gmailpro.runner.SignupFlow", FakeFlow):
            result = self.runner.run()

        self.assertTrue(result.saved)
        self.assertEqual(len(load_accounts(self.path)), 1)

    def test_blocked_run_writes_nothing(self) -> None:
        class FakeSession:
            page = object()

            def close(self) -> None:
                pass

        class FakeBrowser:
            def launch(self, options):
                return FakeSession()

        class FakeFlow:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def run(self):
                return signup(SignupState.VERIFICATION)

        blocked = VerificationReport(VerificationOutcome.BLOCKED, "qr wall")
        with patch("gmailpro.runner.create_browser", return_value=FakeBrowser()), \
                patch("gmailpro.runner.SignupFlow", FakeFlow), \
                patch.object(self.runner, "_verify", return_value=blocked):
            result = self.runner.run()

        self.assertFalse(result.saved)
        self.assertFalse(self.path.exists())

    def test_unconfirmed_recovery_writes_nothing(self) -> None:
        class FakeSession:
            page = object()

            def close(self) -> None:
                pass

        class FakeBrowser:
            def launch(self, options):
                return FakeSession()

        class FakeFlow:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def run(self):
                return signup(SignupState.VERIFICATION)

        passed = VerificationReport(VerificationOutcome.PASSED, "phone verified")
        recovery = RecoveryResult(RecoveryState.MISSING, detail="no recovery screen")
        with patch("gmailpro.runner.create_browser", return_value=FakeBrowser()), \
                patch("gmailpro.runner.SignupFlow", FakeFlow), \
                patch.object(self.runner, "_verify", return_value=passed), \
                patch("gmailpro.runner.RecoveryFlow") as flow:
            flow.return_value.run.return_value = recovery
            result = self.runner.run()

        self.assertFalse(result.saved)
        self.assertFalse(self.path.exists())
        self.assertIs(result.recovery, recovery)

    def test_confirmed_recovery_saves_the_address(self) -> None:
        class FakeSession:
            page = object()

            def close(self) -> None:
                pass

        class FakeBrowser:
            def launch(self, options):
                return FakeSession()

        class FakeFlow:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def run(self):
                return signup(SignupState.VERIFICATION)

        passed = VerificationReport(VerificationOutcome.PASSED, "phone verified")
        recovery = RecoveryResult(
            RecoveryState.FILLED,
            address="backup@example.com",
            detail="recovery email saved",
            confirmed=True,
        )
        with patch("gmailpro.runner.create_browser", return_value=FakeBrowser()), \
                patch("gmailpro.runner.SignupFlow", FakeFlow), \
                patch.object(self.runner, "_verify", return_value=passed), \
                patch("gmailpro.runner.RecoveryFlow") as flow:
            flow.return_value.run.return_value = recovery
            result = self.runner.run()

        self.assertTrue(result.saved)
        accounts = load_accounts(self.path)
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].recovery_email, "backup@example.com")


if __name__ == "__main__":
    unittest.main()
