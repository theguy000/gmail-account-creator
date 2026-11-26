"""Entry point: one interactive menu, no command line flags.

    python -m gmailpro

The menu asks how many accounts to create, whether to show the browser,
and whether to buy a phone number from 5sim. With 5sim off, phone
verification runs through Google's QR check and the exact text is shown for
you to send from a real phone. Proxies come from config/proxies.txt and the
file is read again every time the menu opens.
"""

from __future__ import annotations

import random
import sys

from rich.markup import escape

from .config import ConfigError, load
from .identity import IdentityError
from .proxy import ProxyPool, check_proxy
from .runner import AccountRunner, RunOptions, RunResult
from .storage import StorageError, load_accounts, statistics
from .ui import (
    ACCENT,
    ERROR,
    MUTED,
    SUCCESS,
    WARNING,
    AccountProgress,
    ask_count,
    ask_menu_choice,
    ask_yes_no,
    make_console,
    show_accounts,
    show_banner,
    show_menu,
    show_statistics,
)


def ask_run_options(config, console) -> RunOptions:
    headless = not ask_yes_no(console, "Show the browser window?", default=True)

    use_phone = False
    if config.fivesim_api_key:
        use_phone = ask_yes_no(
            console,
            "Buy a number from 5sim for phone verification?",
            default=False,
        )
    else:
        console.print(
            f"[{MUTED}]No 5sim API key. Put one in config/5sim_config.txt to buy "
            f"numbers, or leave it empty to use the QR handoff.[/]"
        )

    qr_handoff = ask_yes_no(
        console,
        "Pause at Google's QR check so you can send the text?",
        default=True,
    )
    if not qr_handoff and not use_phone:
        console.print(
            f"[{MUTED}]Without the pause or 5sim, the run will stop at Google's QR wall.[/]"
        )

    console.print(
        f"[{MUTED}]Recovery email is optional. Leave it blank to click Skip on "
        f"Google's recovery screen. Use {{name}} for a unique alias per account.[/]"
    )
    try:
        recovery_email = console.input(
            f"[{ACCENT}]Recovery email for the new account: [/]"
        ).strip()
    except EOFError:
        recovery_email = ""

    return RunOptions(
        headless=headless,
        use_phone=use_phone,
        qr_handoff=qr_handoff,
        recovery_email=recovery_email,
    )


def print_result(result: RunResult, console) -> None:
    if result.error and result.signup is None:
        console.print(f"[{ERROR}]Failed to create account:[/] {escape(result.error)}")
        return

    if result.account is not None:
        console.print(f"[{SUCCESS}]Account created:[/] {escape(result.account.email)}")
        return

    if result.signup is not None:
        detail = result.signup.detail or result.signup.state.value
        if result.recovery is not None and not result.recovery.confirmed:
            detail = f"recovery: {result.recovery.detail}"
        elif result.verification is not None:
            detail = f"{result.verification.outcome.value}: {result.verification.detail}"
        console.print(
            f"[{WARNING}]Not saved:[/] {escape(result.signup.email)} ({escape(detail)})"
        )
        return

    console.print(f"[{ERROR}]Failed:[/] {escape(result.error or 'unknown error')}")


def pause_for_human(console, progress: AccountProgress, message: str) -> None:
    progress.pause()
    try:
        console.print(f"[{WARNING}]{escape(message)}[/]")
        console.input(f"[{ACCENT}]Press Enter when the text is sent...[/]")
    finally:
        progress.resume()


def ask_for_human(console, progress: AccountProgress, message: str) -> str:
    progress.pause()
    try:
        return console.input(f"[{ACCENT}]{escape(message)}[/]")
    except EOFError:
        return ""
    finally:
        progress.resume()


def run_batch(config, pool: ProxyPool, count: int, options: RunOptions, rng, console) -> None:
    runner = AccountRunner(config, options=options, proxies=pool, rng=rng)
    results: list[RunResult] = []

    with AccountProgress(console, count) as progress:
        runner.on_step = lambda label: progress.step(label)
        runner.prompt = lambda message: pause_for_human(console, progress, message)
        runner.ask = lambda message: ask_for_human(console, progress, message)
        for index in range(1, count + 1):
            progress.begin(index)
            result = runner.run()
            results.append(result)
            progress.finish(result.ok)

    for result in results:
        print_result(result, console)

    saved = sum(1 for result in results if result.saved)
    console.print(
        f"[{ACCENT}]Finished.[/] {saved} of {count} account(s) saved to "
        f"{escape('data/accounts.json')}."
    )


def show_proxies(config, pool: ProxyPool, console) -> None:
    if not pool:
        console.print(
            f"[{MUTED}]No proxies configured. Add one per line to "
            f"{escape(str(config.proxies_file))}; the menu reloads the file each time.[/]"
        )
        return

    console.print(f"[{ACCENT}]Testing {len(pool)} proxy/proxies...[/]")
    for item in pool:
        report = check_proxy(item)
        colour = SUCCESS if report.ok else ERROR
        console.print(f"[{colour}]{escape(report.describe())}[/]")


def show_dashboard(console) -> None:
    try:
        accounts = load_accounts()
    except StorageError as exc:
        console.print(f"[{ERROR}]{escape(str(exc))}[/]")
        return
    show_statistics(console, statistics(accounts))
    show_accounts(console, accounts)


def menu_loop(config, rng, console) -> int:
    while True:
        show_banner(console)
        show_menu(console)
        choice = ask_menu_choice(console)
        pool = ProxyPool.build([], config.proxies_file)

        try:
            if choice == "1":
                count = ask_count(console)
                options = ask_run_options(config, console)
                run_batch(config, pool, count, options, rng, console)
            elif choice == "2":
                show_dashboard(console)
            elif choice == "3":
                show_proxies(config, pool, console)
            else:
                console.print(f"[{ACCENT}]Goodbye.[/]")
                return 0
        except KeyboardInterrupt:
            console.print(f"\n[{WARNING}]Run interrupted. Back to the menu.[/]")

        console.input(f"[{MUTED}]Press Enter to continue...[/]")


def main() -> int:
    console = make_console()

    if len(sys.argv) > 1:
        console.print(f"[{MUTED}]This app is menu-driven. Arguments are ignored.[/]")

    try:
        config = load()
    except ConfigError as exc:
        console.print(f"[{ERROR}]config:[/] {escape(str(exc))}")
        return 1

    try:
        return menu_loop(config, random.Random(), console)
    except KeyboardInterrupt:
        console.print(f"\n[{WARNING}]Process interrupted by user.[/]")
        return 130
    except IdentityError as exc:
        console.print(f"[{ERROR}]identity:[/] {escape(str(exc))}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
