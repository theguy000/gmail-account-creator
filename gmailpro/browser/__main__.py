"""Command line for the browser layer.

    python -m gmailpro.browser list
    python -m gmailpro.browser test
    python -m gmailpro.browser fingerprint --headless
"""

from __future__ import annotations

import argparse
import json
import sys

from . import BrowserError, LaunchOptions, create, installed, version

# Signals that Google reads first when it decides whether a session is real.
PROBE = """
() => ({
  userAgent: navigator.userAgent,
  platform: navigator.platform,
  webdriver: navigator.webdriver,
  languages: navigator.languages,
  hardwareConcurrency: navigator.hardwareConcurrency,
  plugins: navigator.plugins.length,
  screen: [screen.width, screen.height, screen.colorDepth],
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  webglVendor: (() => {
    const gl = document.createElement('canvas').getContext('webgl');
    if (!gl) return null;
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    return ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR);
  })(),
  webglRenderer: (() => {
    const gl = document.createElement('canvas').getContext('webgl');
    if (!gl) return null;
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    return ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
  })(),
})
"""


def cmd_list(_: argparse.Namespace) -> int:
    where = installed()
    print(f"{'camoufox':<9} {'Camoufox':<10} {where or 'not installed'}")
    if where:
        print(f"{'':<20} version {version()}")
    return 0 if where else 1


def _launch(args: argparse.Namespace):
    return create().launch(
        LaunchOptions(
            headless=args.headless,
            proxy=args.proxy,
            profile_dir=args.profile,
            locale=args.locale,
            os=args.os,
            humanize=not args.no_humanize,
            disable_coop=args.disable_coop,
            debug=args.debug,
        )
    )


def cmd_test(args: argparse.Namespace) -> int:
    try:
        with _launch(args) as session:
            session.page.goto(args.url, wait_until="domcontentloaded")
            print(f"OK  title={session.page.title()!r}  url={session.page.url}")
    except BrowserError as exc:
        print(f"FAIL  {exc}")
        return 1
    return 0


def cmd_fingerprint(args: argparse.Namespace) -> int:
    try:
        with _launch(args) as session:
            session.page.goto(args.url, wait_until="domcontentloaded")
            print(json.dumps(session.page.evaluate(PROBE), indent=2))
    except BrowserError as exc:
        print(f"FAIL  {exc}")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m gmailpro.browser")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="show whether Camoufox is installed")

    def add_launch_flags(target: argparse.ArgumentParser) -> None:
        target.add_argument("--headless", action="store_true")
        target.add_argument("--url", default="https://www.google.com")
        target.add_argument("--proxy", help="host:port or http://user:pass@host:port")
        target.add_argument("--profile", help="directory for a persistent profile")
        target.add_argument("--locale", nargs="+", default=["en-US", "en"])
        target.add_argument("--os", default="windows", choices=["windows", "macos", "linux"])
        target.add_argument("--no-humanize", action="store_true")
        target.add_argument("--disable-coop", action="store_true",
                            help="allow clicking Turnstile inside cross-origin iframes")
        target.add_argument("--debug", action="store_true")

    test = sub.add_parser("test", help="start Camoufox and print the page title")
    add_launch_flags(test)

    fp = sub.add_parser("fingerprint", help="print the fingerprint Google would see")
    add_launch_flags(fp)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list":
        return cmd_list(args)
    if args.command == "fingerprint":
        return cmd_fingerprint(args)
    return cmd_test(args)


if __name__ == "__main__":
    sys.exit(main())
