"""Handle whatever verification screen appears after the password step.

Three screens exist in the wild:

    phone number field   -> buy a number from 5sim, enter it, read the SMS
    code field           -> only useful if a number was already submitted
    QR device check      -> decode the code, open Google's page, let a human
                            send the outbound SMS, then wait for the account

Google's QR flow asks for a message sent from a real phone. No service that
only receives SMS can pass it, so the handoff is interactive by design. The
tool prints the number and the message, waits for the user, then watches the
signup page until it moves on.
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable
from urllib.parse import unquote

from playwright.sync_api import Locator, Page
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ..flows.human import click, pause, type_text
from .fivesim import FiveSimClient, FiveSimError, Order
from .qr import (
    QrPayload,
    barcode_png_data_uri,
    bytes_from_data_uri,
    decode_image,
    parse_sms,
    sms_uri,
    url_from_src,
    verify_url_from_text,
)

PHONE_INPUTS = (
    'input[name="phoneNumber"]',
    "#phoneNumberId",
    'input[type="tel"][aria-label*="phone" i]',
)

CODE_INPUTS = (
    'input[name="code"]',
    "#code",
    'input[name="smsUserPin"]',
    'input[aria-label*="code" i]',
)

QR_IMAGES = (
    'img[alt*="QR" i]',
    "[data-qr-code] img",
    "[data-qr-code]",
    'img[src^="data:image"]',
    "canvas",
    'svg[role="img"]',
)

QR_MARKERS = ("scan the qr code", "crossflowverification")
ERROR_MARKERS = ("couldn't create", "couldn't sign")
REJECTED_MARKERS = ("couldn't verify your info",)
RECOVERY_MARKERS = ("recovery email", "recovery address")
PHONE_REJECTED = (
    "couldn't verify this phone number",
    "this phone number cannot be used",
    "this phone number has been used too many times",
    "enter a valid phone number",
    "invalid phone number",
)
DONE_MARKERS = ("welcome to your new account", "myaccount.google.com")
SKIP_TEXTS = ("skip", "not now", "maybe later", "do this later")
QR_SEND_TEXTS = ("Send SMS", "Send text message", "Text me", "Send", "Continue", "Next")
QR_ALT_TEXTS = ("Try another way", "Other ways to verify", "Use another way", "More options")
PHONE_ALT_TEXTS = ("Use your phone number", "Phone number", "Text a verification code")

SMS_CAPTURE_JS = """
() => {
  if (window.__gmailproSms) return;
  window.__gmailproSms = "";
  const keep = value => {
    if (typeof value === "string" && value.startsWith("sms:")) {
      window.__gmailproSms = value;
    }
  };
  document.addEventListener("click", event => {
    const node = event.target;
    if (!node || !node.closest) return;
    const anchor = node.closest('a[href^="sms:"]');
    if (anchor) keep(anchor.href);
    const holder = node.closest("[data-href^='sms:'], [data-url^='sms:'], [onclick*='sms:']");
    if (holder) {
      keep(holder.getAttribute("data-href")
        || holder.getAttribute("data-url")
        || holder.getAttribute("onclick"));
    }
  }, true);
  const open = window.open;
  window.open = function (url, ...rest) {
    keep(url);
    return open.call(this, url, ...rest);
  };
  try {
    const assign = window.location.assign.bind(window.location);
    window.location.assign = function (url) { keep(url); return assign(url); };
    const replace = window.location.replace.bind(window.location);
    window.location.replace = function (url) { keep(url); return replace(url); };
  } catch (error) {}
  try {
    const descriptor = Object.getOwnPropertyDescriptor(Location.prototype, "href");
    if (descriptor && descriptor.set) {
      Object.defineProperty(Location.prototype, "href", {
        configurable: true,
        get: descriptor.get,
        set: function (url) { keep(url); return descriptor.set.call(this, url); }
      });
    }
  } catch (error) {}
}
"""

SMS_INIT_SCRIPT = f"({SMS_CAPTURE_JS})()"

BANNER_JS = """
() => {
  const old = document.getElementById("gmailpro-sms");
  if (old) old.remove();

  const box = document.createElement("div");
  box.id = "gmailpro-sms";
  box.style.cssText = [
    "position:fixed", "left:0", "right:0", "top:0", "z-index:2147483647",
    "background:#0b57d0", "color:#fff", "font:14px/1.4 system-ui,sans-serif",
    "padding:10px 14px", "box-shadow:0 2px 8px rgba(0,0,0,.45)",
    "display:flex", "gap:14px", "align-items:flex-start"
  ].join(";");

  const qr = __QR__;
  if (qr) {
    const img = document.createElement("img");
    img.src = qr;
    img.alt = "SMS QR code";
    img.style.cssText = "width:140px;height:140px;image-rendering:pixelated;background:#fff;padding:6px;border-radius:8px;flex:none";
    box.appendChild(img);
  }

  const panel = document.createElement("div");
  panel.style.cssText = "min-width:0;flex:1";

  const title = document.createElement("div");
  title.textContent = __TITLE__;
  title.style.cssText = "font-weight:600;font-size:15px;margin-bottom:2px";
  panel.appendChild(title);

  const line = (label, value) => {
    const row = document.createElement("div");
    row.style.cssText = "margin-top:2px";
    const tag = document.createElement("span");
    tag.textContent = label;
    tag.style.cssText = "opacity:.72;margin-right:6px";
    const val = document.createElement("span");
    val.textContent = value;
    val.style.cssText = "font-family:ui-monospace,SFMono-Regular,monospace;font-size:15px;user-select:text";
    row.appendChild(tag);
    row.appendChild(val);
    panel.appendChild(row);
  };
  if (__NUMBER__) line("To", __NUMBER__);
  if (__MESSAGE__) line("Text", __MESSAGE__);

  const note = __NOTE__;
  if (note) {
    const extra = document.createElement("div");
    extra.textContent = note;
    extra.style.cssText = "margin-top:6px;background:rgba(255,255,255,.18);padding:6px 8px;border-radius:6px";
    panel.appendChild(extra);
  }

  const write = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (error) {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.cssText = "position:fixed;top:0;left:0;opacity:0";
      document.body.appendChild(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (ignored) { ok = false; }
      area.remove();
      return ok;
    }
  };

  const row = document.createElement("div");
  row.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:10px";

  const button = (label, action) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    b.style.cssText = [
      "font:600 13px system-ui,sans-serif", "color:#0b57d0", "background:#fff",
      "border:0", "border-radius:999px", "padding:8px 14px", "cursor:pointer"
    ].join(";");
    b.addEventListener("click", action);
    row.appendChild(b);
    return b;
  };

  const copy = (label, text) => {
    const b = button(label, async () => {
      const ok = await write(text);
      b.textContent = ok ? "Copied" : "Copy failed";
      b.disabled = true;
      setTimeout(() => { b.textContent = label; b.disabled = false; }, 1600);
    });
  };

  const control = (value) => {
    window.__gmailproControl = value;
    try { localStorage.setItem("gmailpro:control", value); } catch (error) {}
  };

  if (__NUMBER__) copy("Copy number", __NUMBER__);
  if (__MESSAGE__) copy("Copy text", __MESSAGE__);
  if (__NUMBER__ && __MESSAGE__) copy("Copy both", __NUMBER__ + "\\n" + __MESSAGE__);

  if (__CAN_OPEN__) {
    button("Open SMS page", () => {
      control("open");
      window.__gmailproOpenHelper = true;
    });
  }
  button("New QR", (event) => {
    control("restart");
    event.target.textContent = "Restarting...";
    event.target.disabled = true;
  });
  button("Hide", () => box.remove());

  panel.appendChild(row);
  box.appendChild(panel);
  document.documentElement.appendChild(box);
}
"""

BANNER_TOKENS = re.compile(r"__(?:TITLE|NUMBER|MESSAGE|NOTE|QR|CAN_OPEN)__")

QR_ACCEPTED_MARKERS = (
    "return to your other device",
    "check your other device",
    "device has been verified",
    "your device was verified",
)

QR_RETRY_TEXTS = ("Try again",)

NUDGE_TEXTS = ("Continue", "Next", "I've sent it", "Done")

CONTROL_PROBE = (
    "() => { let v = '';"
    " try { v = localStorage.getItem('gmailpro:control') || ''; } catch (e) {}"
    " if (!v) v = window.__gmailproControl || '';"
    " if (v) { try { localStorage.removeItem('gmailpro:control'); } catch (e) {}"
    " window.__gmailproControl = ''; }"
    " return v; }"
)

CLEAR_CONTROL = (
    "() => { try { localStorage.removeItem('gmailpro:control'); } catch (e) {}"
    " window.__gmailproControl = ''; }"
)

STUCK_NOTE = (
    "Google accepted the text, but this tab did not move on. "
    "Click New QR to get a fresh number, or keep waiting."
)

QR_MAX_ATTEMPTS = 6

QR_MAX_REJECTIONS = 2

QR_PASSED = "passed"
QR_RESTART = "restart"
QR_REJECTED = "rejected"
QR_STUCK = "stuck"



class VerificationOutcome(str, Enum):
    NONE = "none"
    SKIPPED = "skipped"
    PASSED = "passed"
    BLOCKED = "blocked"
    FAILED = "failed"


class VerificationError(RuntimeError):
    """The verification screen could not be driven."""


@dataclass(slots=True)
class VerificationReport:
    outcome: VerificationOutcome
    detail: str = ""
    phone: str = ""
    order_id: int | None = None

    @property
    def usable(self) -> bool:
        return self.outcome in (VerificationOutcome.PASSED, VerificationOutcome.SKIPPED)


class PhoneVerifier:
    def __init__(
        self,
        page: Page,
        client: FiveSimClient | None,
        *,
        country: str = "usa",
        operator: str = "any",
        code_timeout: int = 300,
        qr_handoff: bool = False,
        qr_timeout: int = 300,
        manual: bool = False,
        ask: Callable[[str], str] | None = None,
        prompt: Callable[[str], None] | None = None,
        rng: random.Random | None = None,
        on_step=None,
    ) -> None:
        self.page = page
        self.client = client
        self.country = country
        self.operator = operator
        self.code_timeout = code_timeout
        self.qr_handoff = qr_handoff
        self.qr_timeout = qr_timeout
        self.manual = manual
        self.ask = ask
        self.prompt = prompt
        self.rng = rng or random.Random()
        self.on_step = on_step
        self.note = ""
        self.order: Order | None = None
        self._helper: Page | None = None
        self._target: QrPayload | None = None

    # -- public -----------------------------------------------------------

    def handle(self) -> VerificationReport:
        state = self._wait_for_state()
        if state == "qr":
            return self._qr_flow()
        if state == "done":
            return VerificationReport(VerificationOutcome.NONE, "no verification required")
        if state == "skip":
            button = self._skip_button()
            if button is not None:
                click(self.page, button, self.rng)
                pause(self.page, self.rng, (800, 1500))
                return VerificationReport(VerificationOutcome.SKIPPED, "clicked the skip button")
        if state == "phone":
            return self._phone_flow()
        if state == "code":
            return VerificationReport(
                VerificationOutcome.FAILED,
                "code field without a phone number, nothing to poll",
            )
        return VerificationReport(
            VerificationOutcome.FAILED,
            f"unrecognised verification screen at {self.page.url}",
        )

    # -- phone flow -------------------------------------------------------

    def _phone_flow(self) -> VerificationReport:
        field = self._first_visible(PHONE_INPUTS)
        if field is None:
            return VerificationReport(VerificationOutcome.FAILED, "phone field vanished")

        if self.client is not None:
            try:
                self.order = self.client.buy(self.country, self.operator)
            except FiveSimError as exc:
                return VerificationReport(VerificationOutcome.FAILED, f"5sim buy failed: {exc}")
            number = self.order.international or self.order.phone
        elif self.manual:
            ask = self.ask
            if ask is None:
                return VerificationReport(
                    VerificationOutcome.FAILED,
                    "manual phone entry is on but no prompt is wired up",
                )
            number = ask(
                "Phone number with country code, for example +8801712345678: "
            ).strip()
            number = "".join(ch for ch in number if ch.isdigit() or ch == "+")
            if not number or number == "+":
                return VerificationReport(
                    VerificationOutcome.FAILED,
                    "no phone number entered",
                )
        else:
            return VerificationReport(
                VerificationOutcome.FAILED,
                "phone step shown but no 5sim API key is configured and manual entry is off",
            )

        self._step(f"phone:{number}")

        try:
            field.fill("")
            type_text(self.page, field, number, self.rng)
            self._submit()

            code_field = self._wait_for_code_field(seconds=90)
            if code_field is None:
                raise VerificationError(
                    self.note or "Google never asked for the SMS code"
                )

            self._step("waiting-sms")
            if self.client is not None:
                code = self.client.wait_for_code(self.order.id, timeout=self.code_timeout)
            else:
                ask = self.ask
                if ask is None:
                    raise VerificationError("manual phone entry is on but no prompt is wired up")
                code = ask("SMS code from your phone: ").strip()
                if not code:
                    raise VerificationError("no SMS code entered")
            self._step(f"code:{code}")

            code_field.fill("")
            type_text(self.page, code_field, code, self.rng)
            self._submit()

            if self._wait_for_success(seconds=45):
                self._close_order(finish=True)
                detail = "phone verified with a manually entered code"
                if self.client is not None:
                    detail = "phone verified"
                return VerificationReport(
                    VerificationOutcome.PASSED,
                    detail,
                    phone=self.order.phone if self.order else number,
                    order_id=self.order.id if self.order else None,
                )
            raise VerificationError("code submitted but the account did not open")

        except (FiveSimError, VerificationError, PlaywrightError) as exc:
            self.note = str(exc)
            self._close_order(finish=False)
            return VerificationReport(
                VerificationOutcome.FAILED,
                str(exc),
                phone=self.order.phone if self.order else number,
                order_id=self.order.id if self.order else None,
            )

    def _close_order(self, *, finish: bool) -> None:
        if self.order is None or self.client is None:
            return
        try:
            if finish:
                self.client.finish(self.order.id)
            else:
                self.client.cancel(self.order.id)
        except FiveSimError:
            pass

    # -- QR flow ----------------------------------------------------------

    def _qr_flow(self) -> VerificationReport:
        self._clear_control()
        # Only look for an alternate number entry when there is a way to
        # answer it. Otherwise Google can move to a phone form this run
        # cannot fill, and the QR code is never reached.
        if self.client is not None or self.manual:
            self._step("qr:looking-for-a-phone-option")
            if self._try_phone_alternative():
                if self._first_visible(PHONE_INPUTS) is not None:
                    return self._phone_flow()
                options = self._visible_options()
                detail = "Google's other verification options have no phone number field"
                if options:
                    detail = f"{detail}: {options}"
                return VerificationReport(VerificationOutcome.BLOCKED, detail)

        payload = self._read_qr_with_retry()

        if not self.qr_handoff:
            detail = "Google wants a QR scan from a physical phone"
            if payload.url:
                detail = f"{detail}; verification URL: {payload.url}"
            return VerificationReport(VerificationOutcome.BLOCKED, detail)

        if self.prompt is None:
            return VerificationReport(
                VerificationOutcome.BLOCKED,
                "QR handoff is enabled but no terminal prompt is wired up",
            )

        target = self._qr_target(payload)
        rejections = 0

        for attempt in range(1, QR_MAX_ATTEMPTS + 1):
            self._target = target
            self._step("qr:waiting-for-human")
            self._show_banner(target)
            self.prompt(self._qr_instructions(target, attempt))
            self._focus_signup()

            outcome = self._wait_for_qr_pass(self.qr_timeout)
            if outcome == QR_PASSED:
                self._close_helper()
                return VerificationReport(
                    VerificationOutcome.PASSED,
                    "device verification passed after the outbound SMS",
                    phone=target.number,
                )
            if outcome == QR_REJECTED:
                rejections += 1
                self.prompt(self._rejected_notice(attempt))
                if rejections > QR_MAX_REJECTIONS:
                    self._close_helper()
                    return VerificationReport(
                        VerificationOutcome.BLOCKED,
                        "Google refused the text on every attempt. The text body "
                        "must arrive unchanged, from a phone, within a minute or two",
                        phone=target.number,
                    )
            elif outcome != QR_RESTART:
                self._close_helper()
                return VerificationReport(
                    VerificationOutcome.BLOCKED,
                    self.note or "the QR step never cleared",
                    phone=target.number,
                )
            else:
                self.prompt(self._restart_notice(attempt))

            fresh = self._restart_qr()
            if fresh is not None:
                target = fresh
                continue
            self._close_helper()
            if self._page_advanced():
                return VerificationReport(
                    VerificationOutcome.PASSED,
                    "the QR step cleared while the code was being replaced",
                    phone=target.number,
                )
            return VerificationReport(
                VerificationOutcome.BLOCKED,
                self.note or "a new QR code did not appear",
                phone=target.number,
            )

        self._close_helper()
        return VerificationReport(
            VerificationOutcome.BLOCKED,
            f"the QR code was restarted {QR_MAX_ATTEMPTS} times without passing",
            phone=target.number,
        )

    def _qr_target(self, payload: QrPayload) -> QrPayload:
        if payload.url and not payload.has_sms:
            self._step("qr:reading-sms-link")
            return self._sms_target(payload) or payload
        return payload

    def _try_phone_alternative(self) -> bool:
        """Click 'Try another way' and then a phone option, if Google offers them."""
        if not self._click_label(QR_ALT_TEXTS):
            return False
        self.page.wait_for_timeout(2000)
        if self._first_visible(PHONE_INPUTS) is not None:
            return True
        for name in PHONE_ALT_TEXTS:
            if self._click_label((name,)):
                self.page.wait_for_timeout(2000)
                break
        return True

    def _click_label(self, names: tuple[str, ...]) -> bool:
        for name in names:
            for role in ("button", "link"):
                locator = self.page.get_by_role(role, name=name, exact=False)
                try:
                    count = locator.count()
                except PlaywrightError:
                    continue
                for index in range(count):
                    item = locator.nth(index)
                    try:
                        if not item.is_visible():
                            continue
                        click(self.page, item, self.rng)
                        return True
                    except PlaywrightError:
                        continue
        return False

    def _visible_options(self) -> str:
        labels: list[str] = []
        for role in ("button", "link"):
            try:
                items = self.page.get_by_role(role).all()
            except PlaywrightError:
                continue
            for item in items:
                try:
                    if not item.is_visible():
                        continue
                    text = item.inner_text().strip()
                except PlaywrightError:
                    continue
                if text and text not in labels:
                    labels.append(text)
        return ", ".join(labels[:12])

    def _qr_instructions(self, target: QrPayload, attempt: int = 1) -> str:
        bar = "=" * 48
        lines = [bar, " SMS CHECK", bar]
        if attempt > 1:
            lines.append(f"Attempt {attempt}. This is a new text, so send it again.")
            lines.append("")
        if target.has_sms:
            lines.append("Google chose the QR check, which has no phone number field.")
            lines.append("Send this exact text from your phone's SMS app:")
            lines.append("")
            lines.append(f"  To:   {target.number}")
            lines.append(f"  Text: {target.message or 'the message shown in the helper tab'}")
            lines.append("")
            lines.append("This number and text change on every run. Use the pair above.")
            lines.append("The text must arrive unchanged: same period, same brackets,")
            lines.append("no added spaces. Send it within a minute or two.")
        elif target.url:
            lines.append("The page behind the QR is open in a second tab, but it gave no SMS number.")
            lines.append("Open this URL on your phone, tap Send SMS, and send the message:")
            lines.append(target.url)
        else:
            lines.append("The QR image could not be read, so there is no SMS number to show.")
            lines.append(
                "Scan the QR code in the browser with your phone camera, "
                "tap Send SMS, and send the message."
            )
        lines.append("")
        lines.append("In the blue bar at the top of the browser you can copy the")
        lines.append("number and the text, click Open SMS page to bring Google's")
        lines.append("phone page back, or click New QR for a fresh code.")
        lines.append("Google accepts the text only after Send SMS is pressed on")
        lines.append("that phone page, so check it if the text is ignored.")
        lines.append("This terminal does not wait for Enter. Leave the browser open")
        lines.append("while Google checks the message.")
        lines.append(bar)
        return "\n".join(lines)

    def _rejected_notice(self, attempt: int) -> str:
        bar = "=" * 48
        return "\n".join(
            [
                bar,
                " Google refused the text",
                f" It said: {self.note or 'the verification failed'}",
                "",
                " Common causes:",
                "  - the body changed: missing period, brackets, or an extra space",
                "  - the text arrived more than a minute or two after the number",
                "  - it was sent from a web SMS gateway, not a phone",
                "",
                f" Getting a fresh number and text now (refusal {attempt}).",
                bar,
            ]
        )

    def _restart_notice(self, attempt: int) -> str:
        bar = "=" * 48
        return "\n".join(
            [
                bar,
                f" Restarting the QR check (attempt {attempt + 1} of {QR_MAX_ATTEMPTS})",
                " The old text is dead. Use the new pair in the blue bar.",
                bar,
            ]
        )


    def _read_qr_with_retry(self, seconds: int = 25) -> QrPayload:
        """Decode the QR, giving the page time to finish painting it."""
        deadline = time.monotonic() + seconds
        payload = QrPayload()
        while time.monotonic() < deadline:
            payload = self._read_qr()
            if payload.url or payload.has_sms:
                return payload
            try:
                self.page.wait_for_timeout(1000)
            except PlaywrightError:
                break
        return payload

    def _read_qr(self) -> QrPayload:
        url = self._url_from_page()
        if url:
            return QrPayload(url=url)

        for selector in QR_IMAGES:
            locator = self.page.locator(selector)
            try:
                count = locator.count()
            except PlaywrightError:
                continue
            for index in range(count):
                element = locator.nth(index)
                try:
                    if not element.is_visible():
                        continue
                except PlaywrightError:
                    continue
                payload = self._read_qr_element(element)
                if payload.url:
                    return payload

        try:
            shot = self.page.screenshot()
        except PlaywrightError:
            shot = b""
        if shot:
            text = decode_image(shot)
            url = url_from_src(text)
            if not url and text.startswith("http"):
                url = text
            if url:
                return QrPayload(url=url)
        return QrPayload()

    def _url_from_page(self) -> str:
        for selector in (
            'a[href*="devicephoneverification"]',
            'a[href*="DevicePhoneVerification"]',
            '[data-url*="devicephoneverification"]',
            '[data-href*="devicephoneverification"]',
        ):
            locator = self.page.locator(selector)
            try:
                count = locator.count()
            except PlaywrightError:
                continue
            for index in range(count):
                item = locator.nth(index)
                for attr in ("href", "data-url", "data-href"):
                    try:
                        value = item.get_attribute(attr) or ""
                    except PlaywrightError:
                        continue
                    url = url_from_src(value)
                    if url:
                        return url

        try:
            html = self.page.content()
        except (PlaywrightError, AttributeError):
            return ""
        return verify_url_from_text(html)

    def _read_qr_element(self, element: Locator) -> QrPayload:
        try:
            tag = element.evaluate("node => node.tagName.toLowerCase()")
        except PlaywrightError:
            tag = ""

        src = ""
        if tag == "img":
            try:
                src = element.get_attribute("src") or ""
            except PlaywrightError:
                src = ""
            url = url_from_src(src)
            if url:
                return QrPayload(url=url)

        data = bytes_from_data_uri(src)
        if not data and src.startswith("http"):
            data = self._download(src)
        if not data:
            try:
                data = element.screenshot()
            except PlaywrightError:
                data = b""

        text = decode_image(data)
        url = url_from_src(text)
        if not url and text.startswith("http"):
            url = text
        return QrPayload(url=url)

    def _download(self, url: str) -> bytes:
        try:
            response = self.page.request.get(url, timeout=30000)
            if not response.ok:
                return b""
            return response.body()
        except PlaywrightError:
            return b""

    def _sms_target(self, payload: QrPayload) -> QrPayload | None:
        try:
            helper = self.page.context.new_page()
        except PlaywrightError:
            return None

        self._helper = helper
        return self._scrape_sms(helper, payload)

    def _scrape_sms(self, helper: Page, payload: QrPayload) -> QrPayload | None:
        pressed: set[str] = set()
        console_lines: list[str] = []
        try:
            helper.on("console", lambda message: console_lines.append(message.text))
        except PlaywrightError:
            pass
        try:
            helper.add_init_script(SMS_INIT_SCRIPT)
        except PlaywrightError:
            pass
        try:
            helper.goto(payload.url, wait_until="domcontentloaded", timeout=60000)
        except PlaywrightError:
            return None
        helper.wait_for_timeout(2000)
        try:
            helper.evaluate(SMS_CAPTURE_JS)
        except PlaywrightError:
            pass

        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            href = self._captured_sms(helper)
            if href:
                number, message = parse_sms(href)
                if number:
                    return QrPayload(payload.url, number, message)
            if console_lines:
                number, message = parse_sms(" ".join(console_lines))
                if number:
                    return QrPayload(payload.url, number, message)
            if not self._press_first(helper, QR_SEND_TEXTS, pressed):
                helper.wait_for_timeout(1000)

        try:
            body = helper.inner_text("body")
        except PlaywrightError:
            body = ""
        number, message = parse_sms(body)
        if number:
            return QrPayload(payload.url, number, message)
        return None

    def _close_helper(self) -> None:
        helper, self._helper = self._helper, None
        if helper is None:
            return
        try:
            helper.close()
        except PlaywrightError:
            pass

    def _focus_signup(self) -> None:
        """Bring the tab Google will advance back to the front."""
        try:
            self.page.bring_to_front()
        except PlaywrightError:
            pass

    def _show_banner(self, target: QrPayload | None, note: str = "") -> None:
        """Put the SMS details and the copy/restart buttons above Google's page."""
        qr = ""
        number = target.number if target else ""
        message = target.message if target else ""
        if target and target.has_sms:
            title = "Send this text from your phone"
            qr = barcode_png_data_uri(sms_uri(number, message))
        elif target and target.url:
            title = "SMS number not captured"
            note = note or "Open the QR code on this page with your phone camera."
        else:
            title = "QR image not read"
            note = note or "Scan the QR code on this page with your phone camera."

        can_open = bool(target and target.url)
        values = {
            "__TITLE__": title,
            "__NUMBER__": number,
            "__MESSAGE__": message,
            "__NOTE__": note,
            "__QR__": qr,
        }

        def fill(match: re.Match[str]) -> str:
            token = match.group(0)
            if token == "__CAN_OPEN__":
                return "true" if can_open else "false"
            return json.dumps(values[token])

        script = BANNER_TOKENS.sub(fill, BANNER_JS)
        for page in (self.page, self._helper):
            if page is None:
                continue
            try:
                page.evaluate(script)
            except PlaywrightError:
                continue


    def _press_first(self, page: Page, names: tuple[str, ...], pressed: set[str]) -> bool:
        for name in names:
            if name in pressed:
                continue
            for role in ("button", "link"):
                locator = page.get_by_role(role, name=name, exact=False)
                try:
                    count = locator.count()
                except PlaywrightError:
                    continue
                for index in range(count):
                    item = locator.nth(index)
                    try:
                        if not item.is_visible():
                            continue
                        click(page, item, self.rng)
                    except PlaywrightError:
                        continue
                    pressed.add(name)
                    page.wait_for_timeout(800)
                    return True
        return False

    def _captured_sms(self, page: Page) -> str:
        try:
            value = page.evaluate("() => window.__gmailproSms || ''")
        except PlaywrightError:
            value = ""
        if value:
            return value

        try:
            current = page.url
        except PlaywrightError:
            current = ""
        if current.startswith("sms:"):
            return unquote(current)

        for selector in (
            'a[href^="sms:"]',
            '[data-href^="sms:"]',
            '[data-url^="sms:"]',
            '[onclick*="sms:"]',
        ):
            locator = page.locator(selector)
            try:
                count = locator.count()
            except PlaywrightError:
                continue
            for index in range(count):
                item = locator.nth(index)
                for attr in ("href", "data-href", "data-url", "onclick"):
                    try:
                        value = item.get_attribute(attr) or ""
                    except PlaywrightError:
                        continue
                    if value:
                        return unquote(value)
        return ""

    def _wait_for_qr_pass(self, seconds: int) -> str:
        deadline = time.monotonic() + seconds
        sms_accepted = False
        nudged = False
        while time.monotonic() < deadline:
            control = self._control()
            if control == "restart":
                return QR_RESTART
            if control == "open":
                self._reopen_helper()

            url = self.page.url
            body = self._body()
            if not sms_accepted:
                sms_accepted = self._helper_accepted()
                if sms_accepted:
                    self._step("qr:sms-accepted")

            # A refusal only counts while the phone page has not accepted the
            # text. Google can leave a stale error notice on the signup tab
            # after a successful send.
            if not sms_accepted:
                failure = self._helper_failure()
                if failure:
                    self.note = failure
                    return QR_REJECTED
                if any(m in body for m in REJECTED_MARKERS):
                    self.note = "Google said it could not verify the text"
                    return QR_REJECTED
            if "/error/" in url:
                self.note = "Google returned an error page after the QR step"
                return QR_STUCK
            if any(m in body for m in ERROR_MARKERS):
                self.note = "Google showed an error after the QR step"
                return QR_STUCK
            if "myaccount.google.com" in url or any(m in body for m in DONE_MARKERS):
                return QR_PASSED
            if "terms of service" in body or "privacy policy" in body:
                self._accept_terms()
            if self._page_advanced(url, body):
                return QR_PASSED

            if sms_accepted and not nudged:
                nudged = True
                if self._nudge_signup():
                    return QR_PASSED
                self._show_banner(self._target, note=STUCK_NOTE)

            self.page.wait_for_timeout(1000)
        return QR_STUCK

    def _page_advanced(self, url: str | None = None, body: str | None = None) -> bool:
        """True when the signup tab has left the QR wall."""
        url = self.page.url if url is None else url
        body = self._body() if body is None else body
        if "myaccount.google.com" in url or any(m in body for m in DONE_MARKERS):
            return True
        if any(m in body for m in RECOVERY_MARKERS):
            return True
        try:
            if self.page.locator('input[type="email"]:visible').count():
                return True
        except PlaywrightError:
            pass
        if any(m in body for m in QR_MARKERS) or "crossflowverification" in url:
            return False
        # "Loading" and other empty shells are not progress.
        return len(body.strip()) > 40

    def _control(self) -> str:
        """Read a request from the blue bar, whichever tab the user clicked."""
        try:
            value = self.page.evaluate(CONTROL_PROBE)
        except PlaywrightError:
            return ""
        return value if isinstance(value, str) else ""

    def _clear_control(self) -> None:
        try:
            self.page.evaluate(CLEAR_CONTROL)
        except PlaywrightError:
            pass

    def _reopen_helper(self) -> None:
        """Show Google's phone page so its Send SMS button can be pressed."""
        target = self._target
        if target is None or not target.url:
            self.note = "there is no phone page to open in this run"
            return

        helper = self._helper
        if helper is not None:
            try:
                if not helper.is_closed():
                    helper.bring_to_front()
                    self._show_banner(target)
                    return
            except PlaywrightError:
                pass

        self._step("qr:opening-sms-page")
        fresh = self._sms_target(target)
        if fresh is not None:
            self._target = fresh
            self._show_banner(fresh)
        else:
            self.note = "Google's phone page did not open"
            self._show_banner(target, note="Google's phone page did not open. Try New QR.")

    def _helper_accepted(self) -> bool:
        """True when Google's phone page says the SMS was received."""
        helper = self._helper
        if helper is None:
            return False
        try:
            body = helper.inner_text("body").lower()
        except PlaywrightError:
            return False
        return any(marker in body for marker in QR_ACCEPTED_MARKERS)

    def _nudge_signup(self) -> bool:
        """Give the signup tab a moment, then press its own continue control."""
        for _ in range(15):
            try:
                self.page.wait_for_timeout(1000)
            except PlaywrightError:
                return False
            if self._page_advanced():
                return True
        if self._press_first(self.page, NUDGE_TEXTS, set()):
            try:
                self.page.wait_for_timeout(2000)
            except PlaywrightError:
                return False
            if self._page_advanced():
                return True

        # Last resort: reload so the tab re-reads the server state. The phone
        # side already said the text arrived, so the old QR is spent anyway.
        try:
            self.page.reload(wait_until="domcontentloaded", timeout=60000)
        except PlaywrightError:
            return False
        for _ in range(20):
            try:
                self.page.wait_for_timeout(1000)
            except PlaywrightError:
                return False
            if self._page_advanced():
                return True
        return False

    def _restart_qr(self) -> QrPayload | None:
        """Ask Google for a fresh QR code, keeping the signup session alive."""
        self._close_helper()
        self.note = ""
        self._step("qr:restarting")

        payload = QrPayload()
        if self._press_first(self.page, QR_RETRY_TEXTS, set()):
            payload = self._read_qr_with_retry(seconds=20)

        if not payload.url and not payload.has_sms:
            try:
                self.page.reload(wait_until="domcontentloaded", timeout=60000)
            except PlaywrightError:
                self.note = "the signup tab could not be reloaded"
                return None
            self._clear_control()
            try:
                self.page.wait_for_timeout(2000)
            except PlaywrightError:
                pass
            if self._press_first(self.page, QR_RETRY_TEXTS, set()):
                try:
                    self.page.wait_for_timeout(2000)
                except PlaywrightError:
                    pass
            payload = self._read_qr_with_retry(seconds=20)

        if payload.url or payload.has_sms:
            return self._qr_target(payload)
        if not self._page_advanced():
            self.note = "the signup tab came back without a QR code"
        return None

    def _helper_failure(self) -> str:
        helper = self._helper
        if helper is None:
            return ""
        try:
            url = helper.url or ""
            body = helper.inner_text("body").lower()
        except PlaywrightError:
            return ""
        if "/devicephoneverification/error" in url:
            return "Google refused the SMS: the phone page returned an error"
        if "couldn't verify your info" in body:
            return "Google refused the SMS: the phone page could not verify the info"
        return ""

    def _accept_terms(self) -> None:
        for name in ("I agree", "Agree", "Accept all", "Accept"):
            button = self.page.get_by_role("button", name=name, exact=False)
            try:
                if not button.count():
                    continue
                if not button.first.is_visible():
                    continue
            except PlaywrightError:
                continue
            click(self.page, button.first, self.rng)
            pause(self.page, self.rng, (800, 1500))
            return

    # -- screen reading ---------------------------------------------------

    def _step(self, name: str) -> None:
        if self.on_step:
            self.on_step(name)

    def _wait_for_state(self, seconds: int = 20) -> str:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            body = self._body()
            url = self.page.url

            if any(marker in body for marker in QR_MARKERS) or "crossflowverification" in url:
                return "qr"
            if any(marker in body for marker in DONE_MARKERS):
                return "done"
            if self._first_visible(PHONE_INPUTS) is not None:
                return "phone"
            if self._first_visible(CODE_INPUTS) is not None:
                return "code"
            if self._skip_button() is not None:
                return "skip"
            self.page.wait_for_timeout(500)
        return "unknown"

    def _wait_for_code_field(self, seconds: int) -> Locator | None:
        self.note = ""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            found = self._first_visible(CODE_INPUTS)
            if found is not None:
                return found
            body = self._body()
            for marker in PHONE_REJECTED:
                if marker in body:
                    self.note = f"Google rejected the number: {marker}"
                    return None
            self.page.wait_for_timeout(500)
        return None

    def _wait_for_any(self, selectors: tuple[str, ...], seconds: int) -> Locator | None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            found = self._first_visible(selectors)
            if found is not None:
                return found
            self.page.wait_for_timeout(500)
        return None

    def _wait_for_success(self, seconds: int) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            body = self._body()
            if "myaccount.google.com" in self.page.url:
                return True
            if any(marker in body for marker in DONE_MARKERS):
                return True
            if "/signup/" not in self.page.url and "verification" not in self.page.url:
                return True
            self.page.wait_for_timeout(500)
        return False

    def _first_visible(self, selectors: tuple[str, ...]) -> Locator | None:
        for selector in selectors:
            locator = self.page.locator(selector)
            try:
                count = locator.count()
            except PlaywrightError:
                continue
            for index in range(count):
                item = locator.nth(index)
                try:
                    if item.is_visible():
                        return item
                except PlaywrightError:
                    continue
        return None

    def _skip_button(self) -> Locator | None:
        try:
            buttons = self.page.get_by_role("button").all()
        except PlaywrightError:
            return None
        for button in buttons:
            try:
                if not button.is_visible():
                    continue
                text = button.inner_text().strip().lower()
            except PlaywrightError:
                continue
            if text in SKIP_TEXTS:
                return button
        return None

    def _submit(self) -> None:
        for name in ("Next", "Verify", "Confirm", "Submit"):
            button = self.page.get_by_role("button", name=name, exact=True)
            if button.count() and button.first.is_visible():
                click(self.page, button.first, self.rng)
                return
        pattern = re.compile(r"next|verify|confirm|submit", re.IGNORECASE)
        button = self.page.get_by_role("button", name=pattern)
        if button.count():
            click(self.page, button.first, self.rng)
            return
        self.page.keyboard.press("Enter")
        pause(self.page, self.rng)

    def _body(self) -> str:
        try:
            return self.page.inner_text("body").lower()
        except (PlaywrightError, PlaywrightTimeoutError):
            return ""
