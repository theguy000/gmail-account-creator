"""Read the repo's config/ files the same way the original app did.

config/config.py is a Python file with plain constants, so it is executed into
a namespace rather than parsed. password.txt and 5sim_config.txt are the
fallbacks when the matching constant is empty.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .identity import Birthday, IdentityError, PROJECT_ROOT, normalise_gender

DEFAULTS = {
    "YOUR_BIRTHDAY": "1 1 1990",
    "YOUR_GENDER": "1",
    "YOUR_PASSWORD": "",
    "FIVESIM_API_KEY": "",
    "FIVESIM_COUNTRY": "usa",
    "FIVESIM_OPERATOR": "any",
    "NAMES_FILE": "data/names.txt",
    "USER_AGENTS_FILE": "config/user_agents.txt",
    "PROXIES_FILE": "config/proxies.txt",
}


class ConfigError(RuntimeError):
    """config/ is missing or holds values the flow cannot use."""


@dataclass(slots=True)
class Config:
    root: Path
    birthday: Birthday
    gender: str
    password: str
    fivesim_api_key: str
    fivesim_country: str
    fivesim_operator: str
    names_file: Path
    user_agents_file: Path
    proxies_file: Path


def _read_optional(path: Path) -> str:
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return ""


def _namespace(config_file: Path) -> dict:
    namespace: dict = {}
    if not config_file.is_file():
        return namespace
    code = compile(config_file.read_text(encoding="utf-8"), str(config_file), "exec")
    exec(code, namespace)  # noqa: S102 - the file is the app's own config format
    return namespace


def load(root: Path | None = None) -> Config:
    root = Path(root or PROJECT_ROOT).resolve()
    values = dict(DEFAULTS)
    values.update(
        {k: v for k, v in _namespace(root / "config" / "config.py").items()
         if k.isupper()}
    )

    password = str(values["YOUR_PASSWORD"]).strip()
    if not password:
        password = _read_optional(root / "config" / "password.txt")
    if not password:
        raise ConfigError(
            "no password configured. Set YOUR_PASSWORD in config/config.py "
            "or put one line in config/password.txt"
        )

    api_key = str(values["FIVESIM_API_KEY"]).strip()
    if not api_key:
        api_key = _read_optional(root / "config" / "5sim_config.txt")
    if api_key == "YOUR_5SIM_API_KEY_HERE":
        api_key = ""

    try:
        birthday = Birthday.parse(values["YOUR_BIRTHDAY"])
        birthday.validate()
    except IdentityError as exc:
        raise ConfigError(f"config/config.py YOUR_BIRTHDAY: {exc}") from None

    names_file = Path(values["NAMES_FILE"])
    if not names_file.is_absolute():
        names_file = root / names_file

    agents_file = Path(values["USER_AGENTS_FILE"])
    if not agents_file.is_absolute():
        agents_file = root / agents_file

    proxies_file = Path(values["PROXIES_FILE"])
    if not proxies_file.is_absolute():
        proxies_file = root / proxies_file

    return Config(
        root=root,
        birthday=birthday,
        gender=normalise_gender(values["YOUR_GENDER"]),
        password=password,
        fivesim_api_key=api_key,
        fivesim_country=str(values["FIVESIM_COUNTRY"]),
        fivesim_operator=str(values["FIVESIM_OPERATOR"]),
        names_file=names_file,
        user_agents_file=agents_file,
        proxies_file=proxies_file,
    )
