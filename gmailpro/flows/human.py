"""Small human-shaped interactions on top of Playwright.

Playwright's fill() sets a value in one shot, which is fine for tests and bad
for a form that watches keystrokes. These helpers click first, type character
by character with a random pause, and wait a little before submitting.
"""

from __future__ import annotations

import random

from playwright.sync_api import Locator, Page

DEFAULT_PAUSE = (250, 700)
DEFAULT_KEY_DELAY = (45, 120)


def pause(page: Page, rng: random.Random, span: tuple[int, int] = DEFAULT_PAUSE) -> None:
    page.wait_for_timeout(rng.randint(*span))


def click(page: Page, locator: Locator, rng: random.Random) -> None:
    locator.scroll_into_view_if_needed()
    pause(page, rng, (120, 350))
    locator.click()
    pause(page, rng)


def type_text(
    page: Page,
    locator: Locator,
    text: str,
    rng: random.Random,
    delay: tuple[int, int] = DEFAULT_KEY_DELAY,
) -> None:
    click(page, locator, rng)
    for char in text:
        page.keyboard.type(char)
        page.wait_for_timeout(rng.randint(*delay))
    pause(page, rng, (150, 420))


def choose_option(
    page: Page,
    label: str,
    option: str,
    rng: random.Random,
) -> None:
    """Open a Material dropdown and pick an option by its visible text."""
    box = page.locator('[role="combobox"]').filter(has_text=label).first
    click(page, box, rng)
    page.get_by_role("option", name=option, exact=True).first.click()
    pause(page, rng)
