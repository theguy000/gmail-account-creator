"""5sim client: parsing, endpoints, polling."""

from __future__ import annotations

import unittest

import requests

from gmailpro.phone.fivesim import FiveSimClient, FiveSimError, Order, extract_code


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.payload = payload
        self.status_code = status
        self.text = str(payload)

    def json(self) -> dict:
        return self.payload


class FakeSession:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers or {}))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class ParsingTests(unittest.TestCase):
    def test_extract_six_digit_code(self) -> None:
        self.assertEqual(extract_code("G-123456 is your Google verification code"), "123456")

    def test_extract_four_digit_code(self) -> None:
        self.assertEqual(extract_code("Your code: 4821"), "4821")

    def test_extract_returns_none_without_digits(self) -> None:
        self.assertIsNone(extract_code("no code here"))

    def test_order_from_json(self) -> None:
        order = Order.from_json({
            "id": 7,
            "phone": "+1 555 000 1111",
            "status": "WAITING",
            "product": "google",
            "country": "usa",
            "operator": "any",
            "price": 0.25,
            "sms": [],
        })
        self.assertEqual(order.id, 7)
        self.assertEqual(order.international, "+15550001111")
        self.assertEqual(order.price, 0.25)

    def test_order_without_phone(self) -> None:
        order = Order.from_json({"id": 1, "status": "PENDING"})
        self.assertEqual(order.international, "")

    def test_latest_code_reads_newest_message(self) -> None:
        order = Order.from_json({
            "id": 1,
            "phone": "15550001111",
            "status": "RECEIVED",
            "sms": [
                {"text": "old code 111111"},
                {"text": "new code 222222"},
            ],
        })
        self.assertEqual(order.latest_code(), "222222")

    def test_latest_code_reads_code_field(self) -> None:
        order = Order.from_json({
            "id": 1,
            "phone": "15550001111",
            "status": "RECEIVED",
            "sms": [{"code": "7777"}],
        })
        self.assertEqual(order.latest_code(), "7777")


class ClientTests(unittest.TestCase):
    def test_missing_key_is_rejected(self) -> None:
        with self.assertRaises(FiveSimError):
            FiveSimClient("")

    def test_buy_calls_expected_endpoint(self) -> None:
        session = FakeSession([FakeResponse({"id": 9, "phone": "15550001111", "status": "WAITING"})])
        client = FiveSimClient("key", session=session)
        order = client.buy("usa", "any")
        self.assertEqual(order.id, 9)
        url, headers = session.calls[0]
        self.assertTrue(url.endswith("/user/buy/activation/usa/any/google"))
        self.assertEqual(headers["Authorization"], "Bearer key")

    def test_bad_key_is_reported(self) -> None:
        session = FakeSession([FakeResponse({"error": "no"}, status=401)])
        client = FiveSimClient("key", session=session)
        with self.assertRaises(FiveSimError) as caught:
            client.check(1)
        self.assertEqual(caught.exception.status, 401)

    def test_empty_balance_is_reported(self) -> None:
        session = FakeSession([FakeResponse({"error": "no money"}, status=402)])
        client = FiveSimClient("key", session=session)
        with self.assertRaises(FiveSimError) as caught:
            client.buy("usa", "any")
        self.assertEqual(caught.exception.status, 402)

    def test_connection_error_is_wrapped(self) -> None:
        session = FakeSession([requests.ConnectionError("offline")])
        client = FiveSimClient("key", session=session)
        with self.assertRaises(FiveSimError):
            client.finish(1)

    def test_non_json_is_reported(self) -> None:
        class BadResponse(FakeResponse):
            def json(self):
                raise ValueError("not json")

        client = FiveSimClient("key", session=FakeSession([BadResponse({})]))
        with self.assertRaises(FiveSimError):
            client.check(1)


class StubClient(FiveSimClient):
    def __init__(self, orders) -> None:
        super().__init__("key")
        self.orders = list(orders)

    def check(self, order_id: int) -> Order:
        return self.orders.pop(0)


class WaitTests(unittest.TestCase):
    def test_polls_until_code_arrives(self) -> None:
        client = StubClient([
            Order(id=1, phone="15550001111", status="WAITING"),
            Order(id=1, phone="15550001111", status="RECEIVED",
                  sms=[{"text": "G-999999 is your code"}]),
        ])
        code = client.wait_for_code(1, timeout=5, interval=0, sleep=lambda _: None)
        self.assertEqual(code, "999999")

    def test_timeout_is_reported(self) -> None:
        client = StubClient([Order(id=1, phone="15550001111", status="WAITING")] * 3)
        with self.assertRaises(FiveSimError):
            client.wait_for_code(1, timeout=0, interval=0, sleep=lambda _: None)

    def test_terminal_order_stops_the_wait(self) -> None:
        client = StubClient([Order(id=1, phone="15550001111", status="CANCELED")])
        with self.assertRaises(FiveSimError):
            client.wait_for_code(1, timeout=5, interval=0, sleep=lambda _: None)


if __name__ == "__main__":
    unittest.main()
