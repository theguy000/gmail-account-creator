"""5sim client.

Endpoints and status handling follow the original app:

    GET /v1/user/buy/activation/{country}/{operator}/{product}
    GET /v1/user/check/{id}
    GET /v1/user/finish/{id}
    GET /v1/user/cancel/{id}

Auth is a bearer token. Every response is JSON with the order state.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import requests

BASE_URL = "https://5sim.net/v1"
DEFAULT_PRODUCT = "google"

# Order states that will never produce an SMS.
TERMINAL = {"CANCELED", "CANCELLED", "TIMEOUT", "FINISHED"}

CODE_PATTERNS = (re.compile(r"\b(\d{6})\b"), re.compile(r"\b(\d{4,8})\b"))


class FiveSimError(RuntimeError):
    """5sim rejected a request, or the order cannot be used."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class Order:
    id: int
    phone: str
    status: str
    product: str = ""
    country: str = ""
    operator: str = ""
    price: float = 0.0
    sms: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> "Order":
        return cls(
            id=int(payload.get("id", 0)),
            phone=str(payload.get("phone", "")),
            status=str(payload.get("status", "")),
            product=str(payload.get("product", "")),
            country=str(payload.get("country", "")),
            operator=str(payload.get("operator", "")),
            price=float(payload.get("price", 0) or 0),
            sms=list(payload.get("sms") or []),
        )

    @property
    def international(self) -> str:
        """Digits with a leading +, which is what Google's phone field expects."""
        digits = re.sub(r"\D", "", self.phone)
        return f"+{digits}" if digits else ""

    def latest_code(self) -> str | None:
        for message in reversed(self.sms):
            code = extract_code(str(message.get("text", "")))
            if code:
                return code
            code = extract_code(str(message.get("code", "")))
            if code:
                return code
        return None


def extract_code(text: str) -> str | None:
    for pattern in CODE_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


class FiveSimClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        session: requests.Session | None = None,
        timeout: int = 30,
        product: str = DEFAULT_PRODUCT,
    ) -> None:
        if not api_key:
            raise FiveSimError(
                "no 5sim API key. Put one in config/config.py or config/5sim_config.txt"
            )
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout
        self.product = product

    # -- transport --------------------------------------------------------

    def _get(self, path: str) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        try:
            response = self.session.get(url, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            raise FiveSimError(f"5sim request failed: {exc}") from exc

        if response.status_code == 401:
            raise FiveSimError("5sim rejected the API key", 401)
        if response.status_code == 402:
            raise FiveSimError("5sim balance is empty", 402)
        if response.status_code == 404:
            raise FiveSimError("5sim order not found", 404)
        if response.status_code >= 400:
            body = (response.text or "").strip()[:200]
            raise FiveSimError(f"5sim returned {response.status_code}: {body}", response.status_code)

        try:
            payload = response.json()
        except ValueError:
            raise FiveSimError(f"5sim sent non-JSON: {(response.text or '')[:200]}") from None
        if not isinstance(payload, dict):
            raise FiveSimError(f"unexpected 5sim payload: {payload!r}")
        return payload

    # -- actions ----------------------------------------------------------

    def buy(self, country: str, operator: str = "any", product: str | None = None) -> Order:
        product = product or self.product
        payload = self._get(f"/user/buy/activation/{country}/{operator}/{product}")
        order = Order.from_json(payload)
        if not order.id or not order.phone:
            raise FiveSimError(f"5sim did not return an order: {payload!r}")
        return order

    def check(self, order_id: int) -> Order:
        return Order.from_json(self._get(f"/user/check/{order_id}"))

    def finish(self, order_id: int) -> Order:
        return Order.from_json(self._get(f"/user/finish/{order_id}"))

    def cancel(self, order_id: int) -> Order:
        return Order.from_json(self._get(f"/user/cancel/{order_id}"))

    def balance(self) -> float:
        payload = self._get("/user/profile")
        return float(payload.get("balance", 0) or 0)

    # -- waiting ----------------------------------------------------------

    def wait_for_code(
        self,
        order_id: int,
        *,
        timeout: int = 300,
        interval: int = 5,
        stop: Callable[[], bool] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> str:
        """Poll the order until an SMS code arrives.

        Raises FiveSimError when the order dies or the timeout expires.
        """
        deadline = time.monotonic() + timeout
        last_status = ""

        while time.monotonic() < deadline:
            if stop and stop():
                raise FiveSimError("cancelled by caller")

            order = self.check(order_id)
            last_status = order.status.upper()
            code = order.latest_code()
            if code:
                return code
            if last_status in TERMINAL:
                raise FiveSimError(f"5sim order ended as {last_status} without a code")

            sleep(interval)

        raise FiveSimError(
            f"no SMS after {timeout}s (last order status {last_status or 'unknown'})"
        )
