"""Verification screen detection without a real browser."""

from __future__ import annotations

import base64
import unittest
from io import BytesIO
from unittest.mock import patch

from gmailpro.phone.qr import QrPayload
from gmailpro.phone.verify import (
    CODE_INPUTS,
    PHONE_INPUTS,
    PhoneVerifier,
    VerificationOutcome,
    VerificationReport,
)

try:
    import zxingcpp
    from PIL import Image
except ImportError:
    zxingcpp = None
    Image = None

SIGNUP_URL = "https://accounts.google.com/lifecycle/steps/signup/password"
WALL_URL = "https://accounts.google.com/lifecycle/steps/signup/crossflowverification/initial"
DEVICE_URL = "https://accounts.google.com/devicephoneverification/consent?token=abc"


class FakeLocator:
    def __init__(self, visible: bool) -> None:
        self.visible = visible

    def count(self) -> int:
        return 1 if self.visible else 0

    def nth(self, index: int) -> "FakeLocator":
        return self

    def is_visible(self) -> bool:
        return self.visible


class FakeButton:
    def __init__(self, text: str) -> None:
        self.text = text
        self.clicked = False
        self.locator = FakeLocator(True)

    def is_visible(self) -> bool:
        return True

    def inner_text(self) -> str:
        return self.text

    def scroll_into_view_if_needed(self) -> None:
        pass

    def click(self) -> None:
        self.clicked = True

    def count(self) -> int:
        return 1

    @property
    def first(self) -> "FakeButton":
        return self


class FakeRole:
    def __init__(self, items=None) -> None:
        self.items = items or []

    def all(self):
        return self.items

    def count(self) -> int:
        return len(self.items)

    def nth(self, index: int):
        return self.items[index]

    @property
    def first(self):
        return self.items[0] if self.items else None


class FakePage:
    def __init__(self, body: str = "", url: str = SIGNUP_URL, visible=(), buttons=None) -> None:
        self.body = body
        self.url = url
        self.visible = set(visible)
        self.buttons = buttons or []
        self.waits = 0
        self.scripts: list[str] = []

    def evaluate(self, script: str):
        self.scripts.append(script)
        return None

    def inner_text(self, selector: str) -> str:
        return self.body

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(selector in self.visible)

    def wait_for_timeout(self, milliseconds: int) -> None:
        self.waits += 1

    def bring_to_front(self) -> None:
        pass

    def get_by_role(self, role: str, name=None, exact=False) -> FakeRole:
        return FakeRole(self.buttons if role == "button" else [])


class WallTests(unittest.TestCase):
    def test_qr_wall_is_blocked(self) -> None:
        page = FakePage(
            body="verify some info before creating an account\nscan the qr code with your phone",
            url=WALL_URL,
        )
        verifier = PhoneVerifier(page, None)
        with patch.object(verifier, "_read_qr_with_retry", return_value=QrPayload()):
            report = verifier.handle()
        self.assertIs(report.outcome, VerificationOutcome.BLOCKED)
        self.assertIn("QR", report.detail)

    def test_created_account_needs_no_verification(self) -> None:
        page = FakePage(
            body="welcome to your new account",
            url="https://myaccount.google.com/",
        )
        report = PhoneVerifier(page, None).handle()
        self.assertIs(report.outcome, VerificationOutcome.NONE)

    def test_phone_field_without_client_fails_clearly(self) -> None:
        page = FakePage(body="verify your phone number", visible={PHONE_INPUTS[0]})
        report = PhoneVerifier(page, None).handle()
        self.assertIs(report.outcome, VerificationOutcome.FAILED)
        self.assertIn("no 5sim API key", report.detail)

    def test_skip_button_is_clicked(self) -> None:
        skip = FakeButton("Skip")
        page = FakePage(body="some optional step", buttons=[skip])
        report = PhoneVerifier(page, None).handle()
        self.assertIs(report.outcome, VerificationOutcome.SKIPPED)
        self.assertTrue(skip.clicked)


class QrReadTests(unittest.TestCase):
    def test_empty_decode_is_retried(self) -> None:
        page = FakePage(body="scan the qr code", url=WALL_URL)
        verifier = PhoneVerifier(page, None)
        with patch.object(
            verifier,
            "_read_qr",
            side_effect=[QrPayload(), QrPayload(url=DEVICE_URL)],
        ):
            payload = verifier._read_qr_with_retry(seconds=5)
        self.assertEqual(payload.url, DEVICE_URL)

    def test_instructions_show_number_and_text(self) -> None:
        page = FakePage(body="scan the qr code", url=WALL_URL)
        verifier = PhoneVerifier(page, None)
        text = verifier._qr_instructions(QrPayload("", "+8801712345678", "hello there"))
        self.assertIn("+8801712345678", text)
        self.assertIn("hello there", text)


class QrAlternativeTests(unittest.TestCase):
    def test_try_another_way_is_clicked(self) -> None:
        button = FakeButton("Try another way")
        page = FakePage(
            body="scan the qr code",
            visible={PHONE_INPUTS[0]},
            buttons=[button],
        )
        verifier = PhoneVerifier(page, None)
        self.assertTrue(verifier._try_phone_alternative())
        self.assertTrue(button.clicked)

    def test_phone_field_after_another_way_runs_the_phone_flow(self) -> None:
        page = FakePage(body="scan the qr code", visible={PHONE_INPUTS[0]})
        verifier = PhoneVerifier(page, None, manual=True)
        expected = VerificationReport(VerificationOutcome.FAILED, "phone flow ran")
        with patch.object(verifier, "_try_phone_alternative", return_value=True), \
                patch.object(verifier, "_phone_flow", return_value=expected):
            report = verifier._qr_flow()
        self.assertIs(report, expected)

    def test_other_options_without_a_phone_field_are_reported(self) -> None:
        page = FakePage(body="scan the qr code")
        verifier = PhoneVerifier(page, None, manual=True)
        with patch.object(verifier, "_try_phone_alternative", return_value=True), \
                patch.object(verifier, "_visible_options", return_value="Get a code"):
            report = verifier._qr_flow()
        self.assertIs(report.outcome, VerificationOutcome.BLOCKED)
        self.assertIn("Get a code", report.detail)

    def test_qr_only_run_does_not_open_another_way(self) -> None:
        page = FakePage(body="scan the qr code with your phone", url=WALL_URL)
        verifier = PhoneVerifier(page, None)
        with patch.object(verifier, "_try_phone_alternative") as alternative, \
                patch.object(verifier, "_read_qr_with_retry", return_value=QrPayload()):
            report = verifier._qr_flow()
        alternative.assert_not_called()
        self.assertIs(report.outcome, VerificationOutcome.BLOCKED)
        self.assertIn("QR", report.detail)


class FakeInput:
    def __init__(self) -> None:
        self.value = ""
        self.clicked = 0

    def count(self) -> int:
        return 1

    def nth(self, index: int) -> "FakeInput":
        return self

    def is_visible(self) -> bool:
        return True

    def fill(self, value: str) -> None:
        self.value = value

    def scroll_into_view_if_needed(self) -> None:
        pass

    def click(self) -> None:
        self.clicked += 1


class FakeKeyboard:
    def __init__(self) -> None:
        self.typed: list[str] = []

    def type(self, char: str) -> None:
        self.typed.append(char)


class ManualPage(FakePage):
    def __init__(self) -> None:
        super().__init__(body="verify your phone number", buttons=[FakeButton("Next")])
        self.phone = FakeInput()
        self.code = FakeInput()
        self.keyboard = FakeKeyboard()
        self.inputs = {PHONE_INPUTS[0]: self.phone, CODE_INPUTS[0]: self.code}

    def locator(self, selector: str):
        item = self.inputs.get(selector)
        if item is not None:
            return item
        return FakeLocator(False)


class PhoneRejectionTests(unittest.TestCase):
    def test_rejected_number_stops_the_wait(self) -> None:
        page = FakePage(body="this phone number cannot be used for verification")
        verifier = PhoneVerifier(page, None)
        self.assertIsNone(verifier._wait_for_code_field(seconds=1))
        self.assertIn("cannot be used", verifier.note)


class ManualPhoneTests(unittest.TestCase):
    def test_number_and_code_from_the_terminal_pass(self) -> None:
        page = ManualPage()
        answers = iter(["+1 555 000 1111", "123456"])
        prompts: list[str] = []

        def ask(message: str) -> str:
            prompts.append(message)
            answer = next(answers)
            if len(prompts) == 2:
                page.body = "welcome to your new account"
                page.url = "https://myaccount.google.com/"
            return answer

        report = PhoneVerifier(page, None, manual=True, ask=ask).handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        self.assertEqual(report.phone, "+15550001111")
        self.assertIn("manually", report.detail)
        self.assertEqual(len(prompts), 2)
        self.assertEqual("".join(page.keyboard.typed), "+15550001111123456")

    def test_manual_mode_without_a_prompt_fails(self) -> None:
        report = PhoneVerifier(ManualPage(), None, manual=True).handle()
        self.assertIs(report.outcome, VerificationOutcome.FAILED)
        self.assertIn("no prompt", report.detail)

    def test_empty_number_is_rejected(self) -> None:
        report = PhoneVerifier(
            ManualPage(), None, manual=True, ask=lambda message: " "
        ).handle()
        self.assertIs(report.outcome, VerificationOutcome.FAILED)
        self.assertIn("no phone number", report.detail)


class FakeQrImage:
    def __init__(self, src: str) -> None:
        self.src = src

    def is_visible(self) -> bool:
        return True

    def evaluate(self, script: str) -> str:
        return "img"

    def get_attribute(self, name: str) -> str:
        return self.src if name == "src" else ""


class FakeImageLocator:
    def __init__(self, items) -> None:
        self.items = items

    def count(self) -> int:
        return len(self.items)

    def nth(self, index: int) -> FakeQrImage:
        return self.items[index]


class FakeQrPage:
    def __init__(self, body: str, url: str, src: str) -> None:
        self.body = body
        self.url = url
        self.image = FakeQrImage(src)
        self.scripts: list[str] = []
        self.restart = False
        self.open_helper = False
        self.reloads = 0

    def evaluate(self, script: str):
        self.scripts.append(script)
        if "localStorage.getItem('gmailpro:control')" in script:
            value = ""
            if self.restart:
                value = "restart"
            elif self.open_helper:
                value = "open"
            self.restart = False
            self.open_helper = False
            return value
        if "localStorage.removeItem('gmailpro:control')" in script:
            self.restart = False
            self.open_helper = False
        return None

    def reload(self, wait_until=None, timeout=None) -> None:
        self.reloads += 1

    def inner_text(self, selector: str) -> str:
        return self.body

    def locator(self, selector: str) -> FakeImageLocator:
        if selector.startswith('img[src^="data:image"]'):
            return FakeImageLocator([self.image])
        return FakeImageLocator([])

    def get_by_role(self, role: str, name=None, exact=False) -> FakeRole:
        return FakeRole([])

    def wait_for_timeout(self, milliseconds: int) -> None:
        pass

    def bring_to_front(self) -> None:
        pass


def qr_data_uri(text: str) -> str:
    barcode = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    image = zxingcpp.write_barcode_to_image(barcode, scale=4)
    bitmap = Image.frombytes("L", image.shape, bytes(image))
    buffer = BytesIO()
    bitmap.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


@unittest.skipUnless(zxingcpp is not None and Image is not None, "zxing-cpp is not installed")
class QrHandoffTests(unittest.TestCase):
    def make_page(self) -> FakeQrPage:
        return FakeQrPage(
            body="verify some info before creating an account\nscan the qr code with your phone",
            url=WALL_URL,
            src=qr_data_uri(DEVICE_URL),
        )

    def test_decoded_url_is_reported_when_handoff_is_off(self) -> None:
        report = PhoneVerifier(self.make_page(), None).handle()
        self.assertIs(report.outcome, VerificationOutcome.BLOCKED)
        self.assertIn(DEVICE_URL, report.detail)

    def test_handoff_waits_for_the_sms_and_passes(self) -> None:
        page = self.make_page()
        prompts: list[str] = []

        def prompt(message: str) -> None:
            prompts.append(message)
            page.body = "welcome to your new account"
            page.url = "https://myaccount.google.com/"

        target = QrPayload(DEVICE_URL, "+16505550100", "CODE123")
        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=5,
            prompt=prompt,
        )
        with patch.object(PhoneVerifier, "_sms_target", return_value=target):
            report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        self.assertEqual(report.phone, "+16505550100")
        self.assertEqual(len(prompts), 1)
        self.assertIn("+16505550100", prompts[0])
        self.assertIn("CODE123", prompts[0])
        self.assertTrue(page.scripts)
        self.assertTrue(any("+16505550100" in script for script in page.scripts))

    def test_stale_refusal_does_not_overrule_an_accepted_text(self) -> None:
        page = self.make_page()
        page.body = (
            "verify some info before creating an account\n"
            "something went wrong and we couldn't verify your info"
        )
        helper = FakePage(body="return to your other device to continue")
        helper.is_closed = lambda: False
        helper.close = lambda: None
        target = QrPayload(DEVICE_URL, "+16505550100", "CODE123")
        prompts: list[str] = []

        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=3,
            prompt=prompts.append,
        )
        verifier._helper = helper
        with patch.object(PhoneVerifier, "_sms_target", return_value=target):
            with patch.object(PhoneVerifier, "_nudge_signup", return_value=True):
                report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        self.assertEqual(report.phone, "+16505550100")
        self.assertFalse(any("refused the text" in line for line in prompts))

    def test_recovery_email_screen_counts_as_leaving_the_wall(self) -> None:
        page = self.make_page()
        page.body = "add recovery email\nthis helps you get back into your account"
        verifier = PhoneVerifier(page, None)
        self.assertTrue(verifier._page_advanced())

    def test_recovery_screen_passes_without_a_nudge(self) -> None:
        page = self.make_page()
        page.body = "add recovery email"
        target = QrPayload(DEVICE_URL, "+16505550100", "CODE123")
        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=3,
            prompt=lambda message: None,
        )
        with patch.object(PhoneVerifier, "_sms_target", return_value=target):
            with patch.object(PhoneVerifier, "_nudge_signup") as nudge:
                report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        nudge.assert_not_called()

    def test_new_qr_button_reloads_and_shows_a_new_sms(self) -> None:
        page = self.make_page()
        prompts: list[str] = []
        target = QrPayload(DEVICE_URL, "+16505550100", "CODE123")
        fresh = QrPayload(DEVICE_URL, "+16505550111", "CODE456")

        def prompt(message: str) -> None:
            prompts.append(message)
            if "SMS CHECK" not in message:
                return
            if page.reloads == 0:
                page.restart = True
            else:
                page.body = "welcome to your new account"
                page.url = "https://myaccount.google.com/"

        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=3,
            prompt=prompt,
        )
        with patch.object(PhoneVerifier, "_sms_target", side_effect=[target, fresh]):
            report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        self.assertEqual(report.phone, "+16505550111")
        self.assertEqual(page.reloads, 1)
        self.assertEqual(len(prompts), 3)
        self.assertIn("+16505550111", prompts[2])
        self.assertTrue(any("Copy number" in script for script in page.scripts))
        self.assertTrue(any("New QR" in script for script in page.scripts))

    def test_refused_text_gets_a_fresh_number(self) -> None:
        page = self.make_page()
        helper = FakePage(body="Something went wrong and we couldn't verify your info")
        helper.is_closed = lambda: False
        helper.close = lambda: None
        fresh = QrPayload(DEVICE_URL, "+16505550111", "CODE456")
        prompts: list[str] = []

        def prompt(message: str) -> None:
            prompts.append(message)
            if "Attempt 2" in message:
                page.body = "welcome to your new account"
                page.url = "https://myaccount.google.com/"

        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=3,
            prompt=prompt,
        )
        verifier._helper = helper
        with patch.object(PhoneVerifier, "_sms_target", return_value=fresh):
            report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        self.assertEqual(report.phone, "+16505550111")
        self.assertTrue(any("refused the text" in line for line in prompts))
        self.assertTrue(any("+16505550111" in line for line in prompts))

    def test_open_sms_page_button_brings_the_helper_back(self) -> None:
        page = self.make_page()
        helper = FakePage(body="tap send sms")
        target = QrPayload(DEVICE_URL, "+16505550100", "CODE123")
        fronts: list[str] = []

        def bring_to_front() -> None:
            fronts.append("helper")
            page.body = "welcome to your new account"
            page.url = "https://myaccount.google.com/"

        helper.bring_to_front = bring_to_front
        helper.is_closed = lambda: False
        helper.close = lambda: None

        def prompt(message: str) -> None:
            page.open_helper = True

        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=3,
            prompt=prompt,
        )
        verifier._helper = helper
        with patch.object(PhoneVerifier, "_sms_target", return_value=target):
            report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.PASSED)
        self.assertEqual(fronts, ["helper"])
        self.assertTrue(any("Open SMS page" in script for script in helper.scripts))

    def test_restart_without_a_new_qr_is_blocked(self) -> None:
        page = self.make_page()
        prompts: list[str] = []
        target = QrPayload(DEVICE_URL, "+16505550100", "CODE123")

        def prompt(message: str) -> None:
            prompts.append(message)
            page.restart = True

        verifier = PhoneVerifier(
            page,
            None,
            qr_handoff=True,
            qr_timeout=3,
            prompt=prompt,
        )
        with patch.object(PhoneVerifier, "_sms_target", return_value=target):
            with patch.object(PhoneVerifier, "_read_qr_with_retry", return_value=QrPayload()):
                report = verifier.handle()

        self.assertIs(report.outcome, VerificationOutcome.BLOCKED)
        self.assertIn("QR", report.detail)


class SmsAcceptedTests(unittest.TestCase):
    def test_accepted_marker_is_read_from_the_helper_tab(self) -> None:
        page = FakePage(body="scan the qr code", url=WALL_URL)
        verifier = PhoneVerifier(page, None)
        verifier._helper = FakePage(body="return to your other device to continue")
        self.assertTrue(verifier._helper_accepted())

    def test_helper_without_the_marker_is_not_accepted(self) -> None:
        page = FakePage(body="scan the qr code", url=WALL_URL)
        verifier = PhoneVerifier(page, None)
        verifier._helper = FakePage(body="tap send sms")
        self.assertFalse(verifier._helper_accepted())


if __name__ == "__main__":
    unittest.main()
