"""Account records in data/accounts.json.

The original app appended one dict per created account to a JSON list. This
keeps the same file name and shape, with two changes: the write goes through a
temporary file and os.replace, so a crash cannot leave half a JSON document,
and reading tolerates a missing file instead of failing.

Only accounts that Google actually created, or that passed verification, reach
this file. A run that stops at the QR wall writes nothing.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .identity import PROJECT_ROOT

DEFAULT_PATH = PROJECT_ROOT / "data" / "accounts.json"

STATUS_ACTIVE = "active"
STATUS_BLOCKED = "blocked"

_WRITE_LOCK = threading.Lock()


class StorageError(RuntimeError):
    """accounts.json exists but cannot be read or written."""


@dataclass(slots=True)
class Account:
    email: str
    password: str
    created_at: str = ""
    status: str = STATUS_ACTIVE
    first_name: str = ""
    last_name: str = ""
    birthday: str = ""
    gender: str = ""
    phone: str = ""
    recovery_email: str = ""
    proxy: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @property
    def name(self) -> str:
        return " ".join(part for part in (self.first_name, self.last_name) if part)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict) -> "Account":
        known = {field.name for field in cls.__dataclass_fields__.values()}
        return cls(**{key: value for key, value in payload.items() if key in known})


def load_accounts(path: Path | None = None) -> list[Account]:
    path = Path(path or DEFAULT_PATH)
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StorageError(f"cannot read {path}: {exc}") from None
    if not isinstance(payload, list):
        raise StorageError(f"{path} does not hold a JSON list")
    return [Account.from_dict(item) for item in payload if isinstance(item, dict)]


def _write_atomic(path: Path, accounts: list[Account]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    temp_name = handle.name
    try:
        with handle:
            json.dump([account.to_dict() for account in accounts], handle, indent=2, ensure_ascii=False)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def save_account(account: Account, path: Path | None = None) -> Account:
    """Append one account and return it unchanged."""
    path = Path(path or DEFAULT_PATH)
    with _WRITE_LOCK:
        accounts = load_accounts(path)
        accounts.append(account)
        try:
            _write_atomic(path, accounts)
        except OSError as exc:
            raise StorageError(f"cannot write {path}: {exc}") from None
    return account


@dataclass(slots=True)
class Statistics:
    total: int = 0
    active: int = 0
    blocked: int = 0
    last_creation: str = ""

    @property
    def success_rate(self) -> float:
        return (self.active / self.total * 100.0) if self.total else 0.0


def statistics(accounts: list[Account]) -> Statistics:
    active = sum(1 for account in accounts if account.status == STATUS_ACTIVE)
    blocked = sum(1 for account in accounts if account.status == STATUS_BLOCKED)
    created = [account.created_at for account in accounts if account.created_at]
    return Statistics(
        total=len(accounts),
        active=active,
        blocked=blocked,
        last_creation=max(created) if created else "",
    )
