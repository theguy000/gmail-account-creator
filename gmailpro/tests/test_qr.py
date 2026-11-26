"""QR payload parsing, plus a decoder round trip when the libraries exist."""

from __future__ import annotations

import unittest
from io import BytesIO
from urllib.parse import quote

from gmailpro.phone.qr import (
    barcode_png_data_uri,
    bytes_from_data_uri,
    decode_image,
    normalize_number,
    parse_sms,
    sms_uri,
    url_from_src,
    verify_url_from_text,
)

DEVICE_URL = "https://accounts.google.com/devicephoneverification/consent?token=abc"

try:
    import zxingcpp
    from PIL import Image
except ImportError:
    zxingcpp = None
    Image = None


class UrlTests(unittest.TestCase):
    def test_direct_url(self) -> None:
        self.assertEqual(url_from_src(DEVICE_URL), DEVICE_URL)

    def test_chart_api_query(self) -> None:
        src = "https://chart.googleapis.com/chart?chs=200x200&chl=" + quote(DEVICE_URL, safe="")
        self.assertEqual(url_from_src(src), DEVICE_URL)

    def test_opaque_image_returns_nothing(self) -> None:
        self.assertEqual(url_from_src("https://example.com/qr.png"), "")

    def test_empty_source(self) -> None:
        self.assertEqual(url_from_src(""), "")

    def test_verification_url_in_page_html(self) -> None:
        html = (
            '<a href="https://accounts.google.com/devicephoneverification/start?x=1">'
            "open</a>"
        )
        self.assertEqual(
            verify_url_from_text(html),
            "https://accounts.google.com/devicephoneverification/start?x=1",
        )

    def test_plain_page_html_has_no_url(self) -> None:
        self.assertEqual(verify_url_from_text("<html><body>hello</body></html>"), "")

    def test_the_signup_wall_is_not_a_device_url(self) -> None:
        wall = (
            "https://accounts.google.com/lifecycle/steps/signup/"
            "crossflowverification/initial?TL=abc"
        )
        self.assertEqual(verify_url_from_text(f'<link href="{wall}">'), "")
        self.assertEqual(url_from_src(wall), "")
        self.assertEqual(url_from_src(""), "")


class SmsTests(unittest.TestCase):
    def test_sms_uri_encodes_the_body(self) -> None:
        uri = sms_uri("+8801969910400", "Send this message without editing. (ABC123)")
        self.assertTrue(uri.startswith("sms:+8801969910400?body="))
        self.assertIn("Send%20this%20message", uri)
        self.assertIn("%28ABC123%29", uri)

    def test_sms_uri_without_a_message(self) -> None:
        self.assertEqual(sms_uri("+8801", ""), "sms:+8801")

    @unittest.skipUnless(zxingcpp is not None and Image is not None, "zxing-cpp is not installed")
    def test_qr_png_is_generated(self) -> None:
        out = barcode_png_data_uri(sms_uri("+8801", "hello"))
        self.assertTrue(out.startswith("data:image/png;base64,"))

    @unittest.skipUnless(zxingcpp is not None and Image is not None, "zxing-cpp is not installed")
    def test_qr_png_round_trips_to_the_sms_uri(self) -> None:
        uri = sms_uri("+8801969910400", "Send this message without editing. (ugL6vnvdcbR5)")
        decoded = decode_image(bytes_from_data_uri(barcode_png_data_uri(uri)))
        self.assertEqual(decoded, uri)

    def test_body_is_decoded(self) -> None:
        number, message = parse_sms("sms:+16505550100?body=Hello%20there")
        self.assertEqual(number, "+16505550100")
        self.assertEqual(message, "Hello there")

    def test_ampersand_separator(self) -> None:
        number, message = parse_sms("sms:16505550100&body=ABC123")
        self.assertEqual(number, "16505550100")
        self.assertEqual(message, "ABC123")

    def test_bare_number(self) -> None:
        self.assertEqual(parse_sms("sms:+44 7700 900123"), ("+447700900123", ""))

    def test_double_slash_form_from_firefox_console(self) -> None:
        line = (
            'Prevented navigation to "sms://+8809638917778?body='
            'Send%20this%20message%20without%20editing.%20(t0ayOOMcTLAR)\u201d" '
            "due to an unknown protocol."
        )
        self.assertEqual(
            parse_sms(line),
            ("+8809638917778", "Send this message without editing. (t0ayOOMcTLAR)"),
        )

    def test_plain_text(self) -> None:
        self.assertEqual(parse_sms("no link here"), ("", ""))

    def test_number_normalising(self) -> None:
        self.assertEqual(normalize_number("+1 (650) 555-0100"), "+16505550100")
        self.assertEqual(normalize_number("nope"), "")


class DataUriTests(unittest.TestCase):
    def test_base64_payload(self) -> None:
        self.assertEqual(bytes_from_data_uri("data:image/png;base64,aGVsbG8="), b"hello")

    def test_non_data_source(self) -> None:
        self.assertEqual(bytes_from_data_uri("https://example.com/qr.png"), b"")


class DecoderTests(unittest.TestCase):
    def test_garbage_returns_nothing(self) -> None:
        self.assertEqual(decode_image(b"not an image"), "")

    @unittest.skipUnless(zxingcpp is not None and Image is not None, "zxing-cpp is not installed")
    def test_round_trip(self) -> None:
        barcode = zxingcpp.create_barcode(DEVICE_URL, zxingcpp.BarcodeFormat.QRCode)
        image = zxingcpp.write_barcode_to_image(barcode, scale=4)
        bitmap = Image.frombytes("L", image.shape, bytes(image))
        buffer = BytesIO()
        bitmap.save(buffer, format="PNG")
        self.assertEqual(decode_image(buffer.getvalue()), DEVICE_URL)


if __name__ == "__main__":
    unittest.main()
