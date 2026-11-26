"""Read the QR that Google shows on the device verification wall.

Since late 2026 the verification URL exists only inside the QR bitmap. The
``src`` attribute is a data URI or an opaque image URL, so the code has to be
decoded before the URL can be opened on a phone. zxing-cpp does the decoding
and Pillow turns the captured bytes into an image. Both are optional at import
time: without them the caller can still ask the user to scan the screen.

The ``sms:`` parser is separate because the page behind the QR hands back a
link of the form ``sms:+1650...?body=...`` and that link carries the number and
the message the user must send.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import parse_qs, quote, unquote, urlparse

GOOGLE_URL = re.compile(r"https://accounts\.google\.com/[^\s\"'<>\\]+", re.IGNORECASE)
DEVICE_URL = re.compile(
    r"https://accounts\.google\.com/[^\s\"'<>\\]*"
    r"devicephoneverification"
    r"[^\s\"'<>\\]*",
    re.IGNORECASE,
)
WALL_URL = re.compile(
    r"https://accounts\.google\.com/[^\s\"'<>\\]*"
    r"crossflowverification"
    r"[^\s\"'<>\\]*",
    re.IGNORECASE,
)
SMS_WITH_BODY = re.compile(
    r"sms:(?://)?([+0-9][0-9()\-\s]{4,})[?&](?:body|message)=([^&\"'\s<>]+)",
    re.IGNORECASE,
)
SMS_BARE = re.compile(r"sms:(?://)?([+0-9][0-9()\-\s]{4,})", re.IGNORECASE)
NON_DIGITS = re.compile(r"[^0-9]")
MESSAGE_TRAILING = re.compile(
    r"[\s\u200b-\u200f\u202a-\u202e\ufeff\ufffd\u201c\u201d]+$"
)


@dataclass(slots=True)
class QrPayload:
    url: str = ""
    number: str = ""
    message: str = ""

    @property
    def has_sms(self) -> bool:
        return bool(self.number)


def normalize_number(raw: str) -> str:
    digits = NON_DIGITS.sub("", raw)
    if not digits:
        return ""
    return f"+{digits}" if raw.strip().startswith("+") else digits


def url_from_src(src: str) -> str:
    """Pull a Google verification URL out of an image source or decoded text."""
    if not src:
        return ""

    match = DEVICE_URL.search(src)
    if match:
        return match.group(0)

    match = GOOGLE_URL.search(src)
    if match and "crossflowverification" not in match.group(0).lower():
        return match.group(0)

    parsed = urlparse(src)
    if parsed.scheme in ("http", "https") and parsed.netloc.endswith("google.com"):
        if "crossflowverification" not in src.lower():
            return src

    for key in ("chl", "data", "text", "q"):
        for value in parse_qs(parsed.query).get(key, []):
            match = DEVICE_URL.search(unquote(value))
            if match:
                return match.group(0)
    return ""


def verify_url_from_text(text: str) -> str:
    """Find a device verification URL in page HTML or a script body."""
    match = DEVICE_URL.search(text or "")
    return match.group(0) if match else ""


def clean_message(raw: str) -> str:
    """Drop invisible padding some browsers append to the sms: body."""
    return MESSAGE_TRAILING.sub("", raw or "").strip()


def parse_sms(text: str) -> tuple[str, str]:
    """Return the number and message from an ``sms:`` link or page text."""
    if not text:
        return "", ""

    match = SMS_WITH_BODY.search(text)
    if match:
        return normalize_number(match.group(1)), clean_message(unquote(match.group(2)))

    match = SMS_BARE.search(text)
    if match:
        return normalize_number(match.group(1)), ""
    return "", ""


def sms_uri(number: str, message: str = "") -> str:
    """Build an sms: link a phone camera can open."""
    if not number:
        return ""
    if not message:
        return f"sms:{number}"
    return f"sms:{number}?body={quote(message, safe='')}"


def barcode_png_data_uri(text: str) -> str:
    """Render text as a QR PNG data URI, or return an empty string."""
    if not text:
        return ""
    try:
        import zxingcpp
        from PIL import Image
    except ImportError:
        return ""
    try:
        barcode = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
        image = zxingcpp.write_barcode_to_image(barcode, scale=6)
        bitmap = Image.frombytes("L", image.shape, bytes(image))
        buffer = BytesIO()
        bitmap.save(buffer, format="PNG")
    except (OSError, ValueError, RuntimeError, AttributeError):
        return ""
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def bytes_from_data_uri(src: str) -> bytes:
    if not src.startswith("data:"):
        return b""

    header, _, payload = src.partition(",")
    if not payload:
        return b""
    if ";base64" in header:
        try:
            return base64.b64decode(payload, validate=False)
        except (ValueError, TypeError):
            return b""
    return unquote(payload).encode("utf-8", "replace")


def decode_image(data: bytes) -> str:
    """Decode the first barcode in the image, or return an empty string."""
    if not data:
        return ""

    try:
        import zxingcpp
        from PIL import Image
    except ImportError:
        return ""

    try:
        image = Image.open(BytesIO(data))
        result = zxingcpp.read_barcode(image)
    except (OSError, ValueError, RuntimeError):
        return ""
    if result is None:
        return ""
    return getattr(result, "text", "") or ""
