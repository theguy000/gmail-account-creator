#!/usr/bin/env python3
"""gac.py - launch auto_gmail_creator.exe through a ConPTY.

Why this exists
---------------
The frozen build prints prompts with Rich markup ([cyan]...[/]) through the
built-in input() instead of console.input(), so the tags render literally
instead of as colour. The exe is a PyInstaller 3.13 onefile with an
obfuscated PYZ: the markup is assembled from split string constants at
runtime, so there is no single constant to patch in the binary.

This launcher keeps the child on a real pseudo-terminal (so Rich keeps its
colour and its VT renderer), then filters the byte stream on the way out and
drops tag sequences that were never parsed. Everything else - ANSI escapes,
panels, layout - passes through untouched.

Requires: pywinpty  (pip install pywinpty)
Usage:    python gac.py [--exe PATH] [--cols N] [--rows N]
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import sys
import threading
import time

import winpty

DEFAULT_EXE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auto_gmail_creator.exe")

# Tokens Rich accepts inside a style tag. Anything else inside brackets is
# treated as ordinary text and left alone (so "[1/2/3/4/5]" survives).
STYLE_TOKENS = {
    "bold", "dim", "italic", "underline", "blink", "reverse", "strike",
    "conceal", "reset", "none", "not", "on",
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
}
COLOUR_WORDS = {"black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"}
BRACKET_RE = re.compile(r"\[([^\[\]\x1b]{1,40})\]")


def _is_style_tag(inner: str) -> bool:
    body = inner.strip()
    if body.startswith("/"):
        body = body[1:].strip()
        if not body:
            return True                      # bare "[/]"
    if not body:
        return True
    tokens = re.split(r"[\s]+", body.lower())
    for tok in tokens:
        if tok.startswith("bright_"):
            tok = tok[len("bright_"):]
            if tok not in COLOUR_WORDS:
                return False
            continue
        if tok in STYLE_TOKENS:
            continue
        if re.fullmatch(r"#?[0-9a-f]{3,8}", tok):   # hex colour
            continue
        return False
    return True


def strip_markup(text: str) -> str:
    """Remove Rich style tags that reached the stream unparsed."""
    if "[" not in text:
        return text
    return BRACKET_RE.sub(lambda m: "" if _is_style_tag(m.group(1)) else m.group(0), text)


def carry_tail(buf: str) -> tuple[str, str]:
    """Split off a trailing '[' fragment so a tag is never cut in half."""
    idx = buf.rfind("[")
    if idx == -1:
        return buf, ""
    tail = buf[idx:]
    if len(tail) > 41 or "]" in tail:
        return buf, ""
    return buf[:idx], tail


def enable_vt_out() -> None:
    """Turn on ANSI processing for our own stdout when it is a real console."""
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
    except Exception:
        pass


def console_size() -> tuple[int, int]:
    try:
        size = os.get_terminal_size()
        return size.columns, size.lines
    except OSError:
        return 120, 35


def pump_out(pty: "winpty.PTY", write, out) -> None:
    pending = ""
    try:
        while True:
            try:
                data = pty.read()
            except Exception:
                break
            if not data:
                if not pty.isalive():
                    break
                time.sleep(0.005)
                continue
            chunk = pending + data
            chunk, pending = carry_tail(chunk)
            if chunk:
                write(strip_markup(chunk))
                out.flush()
    finally:
        if pending:
            write(strip_markup(pending))
            out.flush()


def pump_in(pty: "winpty.PTY", read) -> None:
    while True:
        try:
            data = read(1)
        except Exception:
            return
        if not data:
            return
        try:
            pty.write(data.decode("utf-8", "replace"))
        except Exception:
            return


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the Gmail creator with Rich markup filtered out.")
    ap.add_argument("--exe", default=DEFAULT_EXE)
    ap.add_argument("--cols", type=int, default=0)
    ap.add_argument("--rows", type=int, default=0)
    args = ap.parse_args()

    if not os.path.isfile(args.exe):
        print(f"missing executable: {args.exe}", file=sys.stderr)
        return 2

    cols, rows = console_size()
    cols = args.cols or max(cols, 80)
    rows = args.rows or max(rows, 24)

    enable_vt_out()

    pty = winpty.PTY(cols, rows)
    if not pty.spawn(args.exe, cwd=os.path.dirname(os.path.abspath(args.exe))):
        print("failed to spawn the executable", file=sys.stderr)
        return 3
    pty.set_size(cols, rows)

    out = sys.stdout
    out.reconfigure(encoding="utf-8", errors="replace", newline="")

    threading.Thread(target=pump_in, args=(pty, sys.stdin.buffer.read), daemon=True).start()

    last = (cols, rows)
    stopped = threading.Event()

    def watch_size() -> None:
        nonlocal last
        while not stopped.is_set():
            time.sleep(0.5)
            if not pty.isalive():
                return
            cur = console_size()
            if cur != last:
                last = cur
                try:
                    pty.set_size(cur[0], cur[1])
                except Exception:
                    return

    threading.Thread(target=watch_size, daemon=True).start()

    try:
        pump_out(pty, out.write, out)
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        try:
            if pty.isalive():
                pty.cancel_io()
        except Exception:
            pass

    status = 0
    try:
        status = pty.get_exitstatus() or 0
    except Exception:
        pass
    return status


if __name__ == "__main__":
    sys.exit(main())
