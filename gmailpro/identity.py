"""Account identity: names, usernames, birthdays, passwords.

The original app read names from data/names.txt, a birthday string in
"month day year" form, and a gender code 1/2/3. This module keeps those
formats and turns them into something the signup flow can use.
"""

from __future__ import annotations

import random
import string
from dataclasses import dataclass
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# Values the signup page shows today. "Other" maps to "Rather not say"
# because picking "Custom" opens a second pronoun dropdown.
GENDER_LABELS = {
    "male": "Male",
    "female": "Female",
    "other": "Rather not say",
}

GENDER_CODES = {"1": "male", "2": "female", "3": "other"}


class IdentityError(ValueError):
    """The name list, birthday or gender value cannot be used."""


@dataclass(frozen=True, slots=True)
class Birthday:
    month: int
    day: int
    year: int

    @classmethod
    def parse(cls, text: str) -> "Birthday":
        parts = str(text).split()
        if len(parts) != 3:
            raise IdentityError(f"birthday must be 'month day year', got {text!r}")
        try:
            month, day, year = (int(p) for p in parts)
        except ValueError:
            raise IdentityError(f"birthday is not numeric: {text!r}") from None
        return cls(month, day, year)

    def validate(self, today: date | None = None) -> None:
        today = today or date.today()
        if not 1 <= self.month <= 12:
            raise IdentityError(f"month out of range: {self.month}")
        if not 1 <= self.day <= 31:
            raise IdentityError(f"day out of range: {self.day}")
        if not 1900 <= self.year <= today.year - 13:
            raise IdentityError(
                f"year must be between 1900 and {today.year - 13}, got {self.year}"
            )
        try:
            date(self.year, self.month, self.day)
        except ValueError as exc:
            raise IdentityError(str(exc)) from None

    @property
    def month_name(self) -> str:
        return MONTHS[self.month - 1]

    def __str__(self) -> str:
        return f"{self.month} {self.day} {self.year}"


@dataclass(slots=True)
class Profile:
    """One account's identity, ready for the signup flow."""

    first_name: str
    last_name: str
    password: str
    birthday: Birthday
    gender: str = "male"
    username: str | None = None


def load_names(path: Path) -> list[tuple[str, str]]:
    """Read 'First Last' lines. Blank lines and # comments are skipped."""
    if not path.is_file():
        raise IdentityError(f"names file not found: {path}")

    names: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 1:
            names.append((parts[0], parts[0]))
        else:
            names.append((parts[0], parts[-1]))

    if not names:
        raise IdentityError(f"names file is empty: {path}")
    return names


def pick_name(names: list[tuple[str, str]], rng: random.Random) -> tuple[str, str]:
    return rng.choice(names)


def ascii_slug(text: str) -> str:
    """Keep the characters Gmail accepts: a-z and 0-9."""
    return "".join(ch for ch in text.lower() if ch in string.ascii_lowercase + string.digits)


def make_username(
    first: str,
    last: str,
    rng: random.Random,
    suffix: int = 6,
) -> str:
    """Build a plausible address local part.

    Gmail wants 6 to 30 characters. The base is the name. The tail mixes
    letters and digits, because plain name+4 digits collides with addresses
    that automation has already registered.
    """
    base = ascii_slug(f"{first}{last}") or "user"
    base = base[: 30 - suffix]
    tail = "".join(rng.choice(string.ascii_lowercase + string.digits) for _ in range(suffix))
    return f"{base}{tail}"


def normalise_gender(value: str) -> str:
    """Accept '1', 'Male', 'male', 'M' and return male/female/other."""
    text = str(value).strip().lower()
    if text in GENDER_CODES:
        return GENDER_CODES[text]
    if text in GENDER_LABELS:
        return text
    if text.startswith("m"):
        return "male"
    if text.startswith("f"):
        return "female"
    return "other"
