"""Razorpay Test Mode API client adapters.

The real adapter uses Test Mode credentials (backend only). When credentials
are not configured, or when live keys are blocked by Test Mode, a clearly
labelled mock adapter is returned so the rest of the application can run
without secrets.

Supported REST calls (Razorpay API v1):
- GET  /v1/payments/{payment_id}
- GET  /v1/payments?from=&to=&count=&skip=
- POST /v1/payment_links
- GET  /v1/payment_links/{payment_link_id}
- POST /v1/payment_links/{payment_link_id}/cancel

Secrets never leave the backend. No card number, CVV or UPI PIN is accepted or
stored by this client.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

import httpx

from app.config import settings

_PAYMENT_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


class RazorpayClientError(Exception):
    """Raised when the Razorpay API cannot complete a request."""

    code = "razorpay_error"
    status_code: int | None = None

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RazorpayAuthError(RazorpayClientError):
    code = "razorpay_auth"


class RazorpayNotFoundError(RazorpayClientError):
    code = "razorpay_not_found"


class RazorpayAPIError(RazorpayClientError):
    code = "razorpay_api_error"


class RazorpayValidationError(RazorpayClientError):
    code = "razorpay_invalid_response"


def _validate_id(value: str, label: str = "payment_id") -> str:
    if not isinstance(value, str) or not _PAYMENT_ID_RE.match(value):
        raise RazorpayClientError(f"Invalid {label} format.")
    return value


def _validate_link_response(data: Any) -> dict:
    if not isinstance(data, dict):
        raise RazorpayValidationError("Razorpay API returned an invalid payment link response.")
    link_id = data.get("id")
    short_url = data.get("short_url")
    if not isinstance(link_id, str) or not link_id or not isinstance(short_url, str) or not short_url:
        raise RazorpayValidationError(
            "Razorpay payment link response is missing 'id' or 'short_url'."
        )
    return data


class RazorpayPaymentClient:
    """Razorpay REST client for Test Mode payments and payment links."""

    mode = "razorpay_test"
    provider = "razorpay"
    simulated = False

    def __init__(
        self,
        key_id: str,
        key_secret: str,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not key_id or not key_secret:
            raise RazorpayClientError("Razorpay Test Mode credentials are not configured.")
        self._base_url = (base_url or settings.razorpay_base_url).rstrip("/")
        self._timeout = timeout if timeout is not None else settings.razorpay_timeout_seconds
        self._client = httpx.Client(
            auth=(key_id, key_secret),
            base_url=self._base_url,
            timeout=self._timeout,
            transport=transport,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict:
        try:
            response = self._client.request(
                method, path, params=params, json=json_body
            )
        except httpx.HTTPError as exc:
            raise RazorpayClientError(
                f"Razorpay API request failed: {type(exc).__name__}",
                status_code=None,
            ) from exc

        if response.status_code == 404:
            raise RazorpayNotFoundError("Razorpay resource was not found.", status_code=404)
        if response.status_code in (401, 403):
            raise RazorpayAuthError(
                "Razorpay rejected the configured credentials.", status_code=response.status_code
            )
        if response.status_code >= 400:
            detail = ""
            try:
                body = response.json()
                if isinstance(body, dict):
                    error = body.get("error")
                    if isinstance(error, dict):
                        detail = str(error.get("description") or error.get("message") or "")
                    elif isinstance(error, str):
                        detail = error
            except ValueError:
                detail = ""
            message = f"Razorpay API returned HTTP {response.status_code}."
            if detail:
                message = f"{message} {detail[:200]}"
            raise RazorpayAPIError(message, status_code=response.status_code)

        try:
            data = response.json()
        except ValueError as exc:
            raise RazorpayValidationError("Razorpay API returned a non-JSON response.") from exc
        if not isinstance(data, dict):
            raise RazorpayValidationError("Razorpay API returned an unexpected JSON payload.")
        return data

    def fetch_payment(self, payment_id: str) -> dict:
        payment_id = _validate_id(payment_id)
        data = self._request("GET", f"/v1/payments/{payment_id}")
        if data.get("entity") not in (None, "payment"):
            raise RazorpayValidationError("Razorpay returned a non-payment entity.")
        if data.get("id") != payment_id:
            raise RazorpayValidationError("Razorpay returned a different payment ID.")
        return data

    def fetch_payments(
        self,
        *,
        from_ts: int,
        to_ts: int,
        count: int = 100,
        skip: int = 0,
    ) -> dict:
        if from_ts < 0 or to_ts < from_ts:
            raise RazorpayClientError("Invalid payment sync time range.")
        data = self._request(
            "GET",
            "/v1/payments",
            params={"from": int(from_ts), "to": int(to_ts), "count": int(count), "skip": int(skip)},
        )
        items = data.get("items")
        if items is None or not isinstance(items, list):
            raise RazorpayValidationError("Razorpay payments response is missing 'items'.")
        return data

    def create_payment_link(self, payload: dict[str, Any]) -> dict:
        data = self._request("POST", "/v1/payment_links", json_body=payload)
        return _validate_link_response(data)

    def fetch_payment_link(self, link_id: str) -> dict:
        link_id = _validate_id(link_id, "payment_link_id")
        data = self._request("GET", f"/v1/payment_links/{link_id}")
        return _validate_link_response(data)

    def cancel_payment_link(self, link_id: str) -> dict:
        link_id = _validate_id(link_id, "payment_link_id")
        data = self._request("POST", f"/v1/payment_links/{link_id}/cancel")
        return _validate_link_response(data)


class MockRazorpayPaymentClient:
    """Clearly labelled mock adapter used when Test Mode credentials are absent."""

    mode = "mock"
    provider = "razorpay_mock"
    simulated = True

    def __init__(self) -> None:
        self._links: dict[str, dict] = {}

    def fetch_payment(self, payment_id: str) -> dict:
        payment_id = _validate_id(payment_id)
        return {
            "id": payment_id,
            "entity": "payment",
            "amount": 49900,
            "currency": "INR",
            "status": "authorized",
            "order_id": f"order_MOCK_{payment_id[-8:]}",
            "method": "upi",
            "email": "mock.customer@example.test",
            "created_at": int(time.time()),
            "mock": True,
            "provider": self.provider,
            "verified": False,
        }

    def fetch_payments(
        self,
        *,
        from_ts: int,
        to_ts: int,
        count: int = 100,
        skip: int = 0,
    ) -> dict:
        return {
            "entity": "collection",
            "count": 0,
            "items": [],
            "mock": True,
            "provider": self.provider,
        }

    def create_payment_link(self, payload: dict[str, Any]) -> dict:
        suffix = uuid.uuid4().hex[:12]
        link_id = f"plink_MOCK{suffix}"
        reference = str(payload.get("reference_id") or "order")
        short_url = (
            f"https://checkout.recoverai.test/pay/{reference}"
            f"?token=mock_{suffix}&provider=mock"
        )
        now = int(time.time())
        response = {
            "id": link_id,
            "entity": "payment_link",
            "amount": int(payload.get("amount", 0)),
            "amount_paid": 0,
            "currency": str(payload.get("currency", "INR")),
            "accept_partial": bool(payload.get("accept_partial", False)),
            "reference_id": payload.get("reference_id"),
            "description": payload.get("description"),
            "customer": payload.get("customer") or {},
            "notify": payload.get("notify") or {"email": False, "sms": False},
            "reminder_enable": False,
            "notes": payload.get("notes") or {},
            "short_url": short_url,
            "status": "created",
            "created_at": now,
            "updated_at": now,
            "mock": True,
            "simulated": True,
            "provider": self.provider,
        }
        self._links[link_id] = response
        return dict(response)

    def fetch_payment_link(self, link_id: str) -> dict:
        link_id = _validate_id(link_id, "payment_link_id")
        if link_id not in self._links:
            raise RazorpayNotFoundError(
                "Mock payment link was not found. Mock links exist only in this process.",
                status_code=404,
            )
        return dict(self._links[link_id])

    def cancel_payment_link(self, link_id: str) -> dict:
        link_id = _validate_id(link_id, "payment_link_id")
        if link_id not in self._links:
            raise RazorpayNotFoundError(
                "Mock payment link was not found. Mock links exist only in this process.",
                status_code=404,
            )
        link = dict(self._links[link_id])
        if link.get("status") == "paid":
            raise RazorpayClientError("A paid payment link cannot be cancelled.")
        link["status"] = "cancelled"
        link["cancelled_at"] = int(time.time())
        link["updated_at"] = int(time.time())
        self._links[link_id] = link
        return dict(link)


_mock_client_instance: MockRazorpayPaymentClient | None = None


def build_razorpay_client() -> RazorpayPaymentClient | MockRazorpayPaymentClient:
    if settings.razorpay_configured:
        return RazorpayPaymentClient(
            settings.razorpay_key_id,
            settings.razorpay_key_secret,
            base_url=settings.razorpay_base_url,
            timeout=settings.razorpay_timeout_seconds,
        )
    global _mock_client_instance
    if _mock_client_instance is None:
        _mock_client_instance = MockRazorpayPaymentClient()
    return _mock_client_instance


def reset_mock_client() -> None:
    """Clear the process-wide mock link registry (used by tests)."""
    global _mock_client_instance
    _mock_client_instance = None


__all__ = [
    "MockRazorpayPaymentClient",
    "RazorpayAPIError",
    "RazorpayAuthError",
    "RazorpayClientError",
    "RazorpayNotFoundError",
    "RazorpayPaymentClient",
    "RazorpayValidationError",
    "build_razorpay_client",
    "reset_mock_client",
]
