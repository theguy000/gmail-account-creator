"""Run one signup against the live Google page.

    python -m gmailpro.flows
    python -m gmailpro.flows --headless --seed 7
    python -m gmailpro.flows --keep-open

Exit codes: 0 created, 2 verification wall, 1 failed.
"""

from __future__ import annotations

import argparse
import json
import random
import sys

from ..browser import BrowserError, LaunchOptions, create
from ..config import ConfigError, load
from ..identity import IdentityError, Profile, load_names, pick_name
from .signup import SignupError, SignupFlow, SignupResult, SignupState


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m gmailpro.flows")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--profile", help="persistent Camoufox profile directory")
    parser.add_argument("--proxy", help="host:port or http://user:pass@host:port")
    parser.add_argument("--username", help="fixed Gmail local part, otherwise generated")
    parser.add_argument("--password", help="override the configured password")
    parser.add_argument("--first", help="override the first name")
    parser.add_argument("--last", help="override the last name")
    parser.add_argument("--seed", type=int, help="repeatable name and username choice")
    parser.add_argument("--attempts", type=int, default=5, help="username tries")
    parser.add_argument("--keep-open", action="store_true",
                        help="leave the browser open until Enter is pressed")
    return parser


def describe(result: SignupResult) -> dict:
    return {
        "state": result.state.value,
        "email": result.email,
        "username": result.username,
        "password": result.password,
        "name": f"{result.first_name} {result.last_name}",
        "birthday": str(result.birthday),
        "gender": result.gender,
        "url": result.url,
        "detail": result.detail,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        config = load()
        names = load_names(config.names_file)
    except (ConfigError, IdentityError) as exc:
        print(f"config: {exc}")
        return 1

    rng = random.Random(args.seed)
    first, last = pick_name(names, rng)
    profile = Profile(
        first_name=args.first or first,
        last_name=args.last or last,
        password=args.password or config.password,
        birthday=config.birthday,
        gender=config.gender,
        username=args.username,
    )

    print(f"identity: {profile.first_name} {profile.last_name}, "
          f"born {profile.birthday}, {profile.gender}")
    print(f"password length: {len(profile.password)}")

    session = None
    try:
        session = create().launch(
            LaunchOptions(
                headless=args.headless,
                profile_dir=args.profile,
                proxy=args.proxy,
            )
        )
    except BrowserError as exc:
        print(f"failed: {exc}")
        return 1

    flow = SignupFlow(
        session.page,
        profile,
        username_attempts=args.attempts,
        rng=rng,
        on_step=lambda step: print(f"  [{step}]", flush=True),
    )

    try:
        result = flow.run()
    except SignupError as exc:
        session.close()
        print(f"failed: {exc}")
        return 1

    print(json.dumps(describe(result), indent=2))

    if args.keep_open:
        try:
            input("browser left open, press Enter to close...")
        finally:
            session.close()
    else:
        session.close()

    return 0 if result.state is SignupState.CREATED else 2


if __name__ == "__main__":
    sys.exit(main())
