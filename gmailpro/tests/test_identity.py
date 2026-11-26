"""Identity helpers: birthdays, names, usernames, genders."""

from __future__ import annotations

import random
import tempfile
import unittest
from datetime import date
from pathlib import Path

from gmailpro.identity import (
    Birthday,
    IdentityError,
    ascii_slug,
    load_names,
    make_username,
    normalise_gender,
)


class BirthdayTests(unittest.TestCase):
    def test_parse_and_format(self) -> None:
        birthday = Birthday.parse("2 4 1950")
        self.assertEqual((birthday.month, birthday.day, birthday.year), (2, 4, 1950))
        self.assertEqual(birthday.month_name, "February")
        self.assertEqual(str(birthday), "2 4 1950")

    def test_validate_accepts_adult_date(self) -> None:
        Birthday(2, 4, 1950).validate(today=date(2026, 11, 14))

    def test_validate_rejects_bad_month(self) -> None:
        with self.assertRaises(IdentityError):
            Birthday(13, 1, 1990).validate()

    def test_validate_rejects_impossible_day(self) -> None:
        with self.assertRaises(IdentityError):
            Birthday(2, 30, 1990).validate()

    def test_validate_rejects_underage_year(self) -> None:
        with self.assertRaises(IdentityError):
            Birthday(1, 1, 2020).validate(today=date(2026, 11, 14))

    def test_parse_rejects_wrong_shape(self) -> None:
        for text in ("2 4", "2 4 1950 1", "a b c"):
            with self.subTest(text=text), self.assertRaises(IdentityError):
                Birthday.parse(text)


class NameTests(unittest.TestCase):
    def test_load_names_skips_blank_and_comment_lines(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "names.txt"
            path.write_text("# comment\n\nAhmed Hassan\nSara\n", encoding="utf-8")
            self.assertEqual(load_names(path), [("Ahmed", "Hassan"), ("Sara", "Sara")])

    def test_load_names_rejects_missing_file(self) -> None:
        with self.assertRaises(IdentityError):
            load_names(Path("does-not-exist.txt"))

    def test_load_names_rejects_empty_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "names.txt"
            path.write_text("# only a comment\n", encoding="utf-8")
            with self.assertRaises(IdentityError):
                load_names(path)


class UsernameTests(unittest.TestCase):
    def test_username_uses_letters_and_digits(self) -> None:
        username = make_username("Ahmed", "Hassan", random.Random(1))
        self.assertEqual(len(username), len("ahmedhassan") + 6)
        self.assertTrue(username.startswith("ahmedhassan"))
        self.assertTrue(all(ch.isascii() and (ch.islower() or ch.isdigit()) for ch in username))

    def test_username_stays_inside_gmail_limit(self) -> None:
        long_first = "a" * 40
        username = make_username(long_first, "b" * 40, random.Random(2))
        self.assertLessEqual(len(username), 30)

    def test_ascii_slug_drops_punctuation(self) -> None:
        self.assertEqual(ascii_slug("Ahm-ed. Hassan"), "ahmedhassan")


class GenderTests(unittest.TestCase):
    def test_codes_and_labels(self) -> None:
        self.assertEqual(normalise_gender("1"), "male")
        self.assertEqual(normalise_gender("2"), "female")
        self.assertEqual(normalise_gender("3"), "other")
        self.assertEqual(normalise_gender("Male"), "male")
        self.assertEqual(normalise_gender("female"), "female")
        self.assertEqual(normalise_gender("rather not say"), "other")


if __name__ == "__main__":
    unittest.main()
