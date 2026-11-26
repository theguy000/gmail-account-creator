"""accounts.json round-trip and statistics."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gmailpro.storage import (
    STATUS_ACTIVE,
    STATUS_BLOCKED,
    Account,
    StorageError,
    load_accounts,
    save_account,
    statistics,
)


def sample(email: str = "one@gmail.com", status: str = STATUS_ACTIVE) -> Account:
    return Account(
        email=email,
        password="secret",
        created_at="2026-11-14 10:00:00",
        status=status,
        first_name="Ahmed",
        last_name="Hassan",
        birthday="2 4 1950",
        gender="male",
        phone="+15550001111",
    )


class StorageTests(unittest.TestCase):
    def test_missing_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(load_accounts(Path(temp) / "accounts.json"), [])

    def test_save_and_load_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data" / "accounts.json"
            save_account(sample(), path)
            save_account(sample("two@gmail.com"), path)

            accounts = load_accounts(path)
            self.assertEqual([account.email for account in accounts],
                             ["one@gmail.com", "two@gmail.com"])
            self.assertEqual(accounts[0].to_dict()["phone"], "+15550001111")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[0]["gender"], "male")

    def test_statistics(self) -> None:
        accounts = [
            sample("a@gmail.com"),
            sample("b@gmail.com", STATUS_BLOCKED),
            sample("c@gmail.com"),
        ]
        stats = statistics(accounts)
        self.assertEqual(stats.total, 3)
        self.assertEqual(stats.active, 2)
        self.assertEqual(stats.blocked, 1)
        self.assertAlmostEqual(stats.success_rate, 66.666, places=2)
        self.assertEqual(stats.last_creation, "2026-11-14 10:00:00")

    def test_empty_statistics(self) -> None:
        stats = statistics([])
        self.assertEqual(stats.total, 0)
        self.assertEqual(stats.success_rate, 0.0)
        self.assertEqual(stats.last_creation, "")

    def test_broken_json_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "accounts.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(StorageError):
                load_accounts(path)

    def test_non_list_json_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "accounts.json"
            path.write_text('{"email": "one@gmail.com"}', encoding="utf-8")
            with self.assertRaises(StorageError):
                load_accounts(path)


if __name__ == "__main__":
    unittest.main()
