"""Proxy pool, URL rebuilding and the IP check."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from gmailpro.proxy import (
    ProxyError,
    ProxyPool,
    check_proxy,
    read_proxies,
    requests_proxy,
)


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.payload = payload
        self.status_code = status
        self.text = str(payload)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"status {self.status_code}")

    def json(self) -> dict:
        return self.payload


class ProxyPoolTests(unittest.TestCase):
    def test_round_robin(self) -> None:
        pool = ProxyPool(["one:1", "two:2"])
        self.assertEqual([pool.next(), pool.next(), pool.next()], ["one:1", "two:2", "one:1"])

    def test_empty_pool_returns_none(self) -> None:
        self.assertIsNone(ProxyPool().next())
        self.assertFalse(ProxyPool())

    def test_build_dedupes_and_reads_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "proxies.txt"
            path.write_text("# comment\n\nthree:3\none:1\n", encoding="utf-8")
            pool = ProxyPool.build(["one:1", "two:2"], path)
            self.assertEqual(list(pool), ["one:1", "two:2", "three:3"])

    def test_read_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(read_proxies(Path(temp) / "none.txt"), [])

    def test_plain_host_port_gets_scheme(self) -> None:
        self.assertEqual(requests_proxy("host:8080"), "http://host:8080")

    def test_credentials_are_reencoded(self) -> None:
        url = requests_proxy("http://us%20er:p%40ss@host:8080")
        self.assertEqual(url, "http://us%20er:p%40ss@host:8080")

    def test_malformed_proxy_is_rejected(self) -> None:
        with self.assertRaises(ProxyError):
            requests_proxy("http://")


class ProxyCheckTests(unittest.TestCase):
    def test_direct_connection(self) -> None:
        with patch("gmailpro.proxy.requests.get", return_value=FakeResponse({"ip": "1.2.3.4"})) as get:
            report = check_proxy(None)
        self.assertTrue(report.ok)
        self.assertEqual(report.ip, "1.2.3.4")
        self.assertIsNone(get.call_args.kwargs["proxies"])

    def test_proxy_is_passed_through(self) -> None:
        with patch("gmailpro.proxy.requests.get", return_value=FakeResponse({"ip": "5.6.7.8"})) as get:
            report = check_proxy("host:8080")
        self.assertTrue(report.ok)
        self.assertEqual(
            get.call_args.kwargs["proxies"],
            {"http": "http://host:8080", "https": "http://host:8080"},
        )

    def test_network_failure_is_reported(self) -> None:
        with patch("gmailpro.proxy.requests.get", side_effect=requests.ConnectionError("down")):
            report = check_proxy("host:8080")
        self.assertFalse(report.ok)
        self.assertIn("down", report.error)

    def test_bad_proxy_never_calls_network(self) -> None:
        with patch("gmailpro.proxy.requests.get") as get:
            report = check_proxy("http://")
        self.assertFalse(report.ok)
        get.assert_not_called()

    def test_missing_ip_is_an_error(self) -> None:
        with patch("gmailpro.proxy.requests.get", return_value=FakeResponse({})):
            report = check_proxy(None)
        self.assertFalse(report.ok)
        self.assertIn("no ip", report.error)


if __name__ == "__main__":
    unittest.main()
