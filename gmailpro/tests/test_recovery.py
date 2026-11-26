"""The recovery email screen: skip it, fill it, or report it missing."""

from __future__ import annotations

import unittest

from gmailpro.flows.recovery import (
    RECOVERY_INPUTS,
    RecoveryFlow,
    RecoveryState,
)


class EmptyLocator:
    def count(self) -> int:
        return 0


class FakeInput:
    def __init__(self, page: "FakePage") -> None:
        self.page = page

    def count(self) -> int:
        return 1

    def nth(self, index: int) -> "FakeInput":
        return self

    def is_visible(self) -> bool:
        return True

    def fill(self, value: str) -> None:
        self.page.filled = value

    def scroll_into_view_if_needed(self) -> None:
        pass

    def click(self) -> None:
        self.page.clicks.append("email")


class FakeButton:
    def __init__(self, page: "FakePage", name: str) -> None:
        self.page = page
        self.name = name

    def count(self) -> int:
        return 1

    @property
    def first(self) -> "FakeButton":
        return self

    def is_visible(self) -> bool:
        return True

    def scroll_into_view_if_needed(self) -> None:
        pass

    def click(self) -> None:
        self.page.clicks.append(self.name)
        self.page.on_click(self.name)


class FakeRole:
    def __init__(self, items) -> None:
        self.items = list(items)

    def count(self) -> int:
        return len(self.items)

    @property
    def first(self):
        return self.items[0]


class FakeKeyboard:
    def __init__(self, page: "FakePage") -> None:
        self.page = page

    def type(self, char: str) -> None:
        self.page.typed.append(char)


class FakePage:
    def __init__(
        self,
        body: str,
        *,
        buttons=(),
        email: bool = True,
        url: str = "https://accounts.google.com/signup/recoveryemail",
    ) -> None:
        self.body = body
        self.buttons = list(buttons)
        self.email = email
        self.url = url
        self.filled = ""
        self.typed: list[str] = []
        self.clicks: list[str] = []
        self.waits = 0
        self.keyboard = FakeKeyboard(self)

    def inner_text(self, selector: str) -> str:
        return self.body

    def locator(self, selector: str):
        if selector in RECOVERY_INPUTS and self.email:
            return FakeInput(self)
        return EmptyLocator()

    def get_by_role(self, role: str, name=None, exact=False) -> FakeRole:
        if name in self.buttons:
            return FakeRole([FakeButton(self, name)])
        return FakeRole([])

    def wait_for_timeout(self, milliseconds: int) -> None:
        self.waits += 1

    def on_click(self, name: str) -> None:
        pass


class RecoveryFlowTests(unittest.TestCase):
    def test_blank_address_clicks_skip_and_confirms(self) -> None:
        page = FakePage(body="Add recovery email", buttons=("Skip",))

        def on_click(name: str) -> None:
            if name == "Skip":
                page.body = "Welcome to your new account"
                page.url = "https://myaccount.google.com/"

        page.on_click = on_click
        result = RecoveryFlow(page, timeout=1_000).run("")

        self.assertIs(result.state, RecoveryState.SKIPPED)
        self.assertTrue(result.confirmed)
        self.assertIn("Skip", page.clicks)

    def test_address_is_typed_and_saved(self) -> None:
        page = FakePage(body="Add recovery email", buttons=("Next",))

        def on_click(name: str) -> None:
            if name == "Next":
                page.body = "Welcome to your new account"
                page.url = "https://myaccount.google.com/"

        page.on_click = on_click
        result = RecoveryFlow(page, timeout=1_000).run("backup@example.com")

        self.assertIs(result.state, RecoveryState.FILLED)
        self.assertTrue(result.confirmed)
        self.assertEqual(result.address, "backup@example.com")
        self.assertEqual("".join(page.typed), "backup@example.com")

    def test_rejected_address_falls_back_to_skip(self) -> None:
        page = FakePage(body="Add recovery email", buttons=("Next", "Skip"))

        def on_click(name: str) -> None:
            if name == "Skip":
                page.body = "Welcome to your new account"
                page.url = "https://myaccount.google.com/"

        page.on_click = on_click
        result = RecoveryFlow(page, timeout=1_000).run("bad@example.com")

        self.assertIs(result.state, RecoveryState.SKIPPED)
        self.assertTrue(result.confirmed)
        self.assertIn("Skip", page.clicks)

    def test_missing_screen_is_not_confirmed(self) -> None:
        page = FakePage(body="Something else", buttons=(), email=False)
        result = RecoveryFlow(page, timeout=500).run("")

        self.assertIs(result.state, RecoveryState.MISSING)
        self.assertFalse(result.confirmed)

    def test_recovery_screen_without_skip_fails(self) -> None:
        page = FakePage(body="Add recovery email", buttons=("Next",))
        result = RecoveryFlow(page, timeout=500).run("")

        self.assertIs(result.state, RecoveryState.FAILED)
        self.assertFalse(result.confirmed)


if __name__ == "__main__":
    unittest.main()
