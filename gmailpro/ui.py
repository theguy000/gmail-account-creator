"""Terminal screens: banner, menu, statistics and progress.

The original app rendered these with rich. This is the same layout with the
same wording where it still applies, minus the Selenium-only bits.
"""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
)
from rich.table import Table

from .storage import Account, Statistics

ACCENT = "cyan"
SUCCESS = "green"
WARNING = "yellow"
ERROR = "red"
MUTED = "dim"

BANNER = (
    "[bold cyan]Gmail Creator Pro[/]\n"
    "[dim]Camoufox rebuild[/]"
)

MENU = (
    "[bold]1.[/] Create accounts\n"
    "[bold]2.[/] View statistics\n"
    "[bold]3.[/] Check proxies\n"
    "[bold]4.[/] Exit"
)


def make_console() -> Console:
    return Console()


def show_banner(console: Console) -> None:
    console.print(Panel(BANNER, border_style=ACCENT, expand=False))


def show_menu(console: Console) -> None:
    console.print(Panel(MENU, title="[bold]Menu[/]", border_style=ACCENT, expand=False))


def ask_menu_choice(console: Console, choices: str = "1234") -> str:
    while True:
        choice = console.input("[bold cyan]Select an option:[/] ").strip()
        if choice in choices:
            return choice
        console.print(f"[{ERROR}]Enter one of {', '.join(choices)}.[/]")


def ask_count(console: Console, default: int = 1) -> int:
    while True:
        raw = console.input(
            f"[bold cyan]How many accounts do you want to create?[/] [dim]({default})[/] "
        ).strip()
        if not raw:
            return default
        try:
            count = int(raw)
        except ValueError:
            console.print(f"[{ERROR}]Enter a number.[/]")
            continue
        if count < 1:
            console.print(f"[{ERROR}]Ask for at least one account.[/]")
            continue
        return count


def ask_yes_no(console: Console, question: str, *, default: bool = False) -> bool:
    suffix = "[Y/n]" if default else "[y/N]"
    while True:
        raw = console.input(f"[bold cyan]{question}[/] {suffix} ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        console.print(f"[{ERROR}]Answer y or n.[/]")


def show_statistics(console: Console, stats: Statistics) -> None:
    table = Table(title="Account Creation Statistics", border_style=ACCENT)
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")

    table.add_row("Total Accounts Created", str(stats.total))
    table.add_row("Active Accounts", f"[{SUCCESS}]{stats.active}[/]")
    table.add_row("Blocked Accounts", f"[{ERROR}]{stats.blocked}[/]")
    table.add_row("Success Rate", f"{stats.success_rate:.1f}%")
    table.add_row("Last Creation", stats.last_creation or "N/A")

    console.print(table)


def show_accounts(console: Console, accounts: list[Account], limit: int = 10) -> None:
    if not accounts:
        console.print(f"[{MUTED}]No accounts saved yet.[/]")
        return

    table = Table(title="Saved Accounts", border_style=ACCENT)
    table.add_column("Email")
    table.add_column("Created")
    table.add_column("Status")
    table.add_column("Phone")

    for account in accounts[-limit:]:
        colour = SUCCESS if account.status == "active" else ERROR
        table.add_row(
            account.email,
            account.created_at,
            f"[{colour}]{account.status}[/]",
            account.phone or "-",
        )

    console.print(table)
    if len(accounts) > limit:
        console.print(f"[{MUTED}]Showing the last {limit} of {len(accounts)}.[/]")


class AccountProgress:
    """Two bars: accounts finished overall, and the step inside the current one."""

    def __init__(self, console: Console, total: int) -> None:
        self.console = console
        self.total = max(total, 1)
        self.progress = Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        )
        self.overall = None
        self.current = None

    def __enter__(self) -> "AccountProgress":
        self.progress.start()
        self.overall = self.progress.add_task("Overall progress", total=self.total)
        self.current = self.progress.add_task("Waiting", total=None)
        return self

    def __exit__(self, *exc_info) -> bool:
        self.progress.stop()
        return False

    def begin(self, index: int) -> None:
        self.progress.update(
            self.current,
            description=f"Account {index}/{self.total}",
            total=None,
            completed=0,
        )

    def step(self, label: str) -> None:
        self.progress.update(self.current, description=f"Account: {label}")

    def pause(self) -> None:
        self.progress.stop()

    def resume(self) -> None:
        self.progress.start()

    def finish(self, ok: bool) -> None:
        self.progress.advance(self.overall)
        mark = f"[{SUCCESS}]done[/]" if ok else f"[{ERROR}]failed[/]"
        self.progress.update(self.current, description=mark, total=1, completed=1)
