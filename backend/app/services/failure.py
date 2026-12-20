"""Deterministic payment failure classification (Phase 2).

Classification uses only gateway-observed failure codes. It never invents a
code. Unknown or missing codes map to ``unknown_failure``.
"""

from app.models.transaction import FailureCategory

# Gateway-observed code -> deterministic category.
_CODE_TO_CATEGORY: dict[str, FailureCategory] = {
    # Temporary gateway / processor problems
    "GATEWAY_ERROR": FailureCategory.TEMPORARY_GATEWAY_ISSUE,
    "SERVER_ERROR": FailureCategory.TEMPORARY_GATEWAY_ISSUE,
    "INTERNAL_ERROR": FailureCategory.TEMPORARY_GATEWAY_ISSUE,
    "PROCESSOR_UNAVAILABLE": FailureCategory.TEMPORARY_GATEWAY_ISSUE,
    # Timeouts
    "TIMEOUT": FailureCategory.TIMEOUT,
    "GATEWAY_TIMEOUT": FailureCategory.TIMEOUT,
    "NETWORK_ERROR": FailureCategory.TIMEOUT,
    # Declines
    "CARD_DECLINED": FailureCategory.PAYMENT_DECLINED,
    "PAYMENT_DECLINED": FailureCategory.PAYMENT_DECLINED,
    "INSUFFICIENT_FUNDS": FailureCategory.PAYMENT_DECLINED,
    "BAD_REQUEST_ERROR": FailureCategory.PAYMENT_DECLINED,
    # Authentication
    "AUTHENTICATION_ERROR": FailureCategory.AUTHENTICATION_FAILURE,
    "AUTH_FAILED": FailureCategory.AUTHENTICATION_FAILURE,
    "OTP_EXPIRED": FailureCategory.AUTHENTICATION_FAILURE,
    # Customer action
    "CUSTOMER_ACTION_REQUIRED": FailureCategory.CUSTOMER_ACTION_REQUIRED,
    "UPI_COLLECT_EXPIRED": FailureCategory.CUSTOMER_ACTION_REQUIRED,
    "PAYMENT_LINK_EXPIRED": FailureCategory.CUSTOMER_ACTION_REQUIRED,
}

# Default human-readable description for known codes. Only used when the
# gateway did not supply its own description.
_CODE_DESCRIPTIONS: dict[str, str] = {
    "GATEWAY_ERROR": "Temporary gateway error at the payment processor",
    "SERVER_ERROR": "Gateway server error",
    "INTERNAL_ERROR": "Internal payment processor error",
    "TIMEOUT": "Gateway request timed out",
    "GATEWAY_TIMEOUT": "Gateway timed out waiting for a response",
    "NETWORK_ERROR": "Network error while reaching the gateway",
    "CARD_DECLINED": "Card was declined by the issuing bank",
    "PAYMENT_DECLINED": "Payment was declined",
    "INSUFFICIENT_FUNDS": "Insufficient funds on the payment instrument",
    "BAD_REQUEST_ERROR": "Payment request was rejected by the gateway",
    "AUTHENTICATION_ERROR": "Customer authentication failed",
    "AUTH_FAILED": "Authentication with the issuing bank failed",
    "OTP_EXPIRED": "One-time password expired",
    "CUSTOMER_ACTION_REQUIRED": "Customer action is required to complete the payment",
    "UPI_COLLECT_EXPIRED": "UPI collect request expired before approval",
    "PAYMENT_LINK_EXPIRED": "Payment link expired before payment",
}


def normalize_code(failure_code: str | None) -> str | None:
    if failure_code is None:
        return None
    code = failure_code.strip().upper()
    return code or None


def classify_failure(failure_code: str | None) -> FailureCategory:
    """Return the deterministic failure category for a gateway failure code."""
    code = normalize_code(failure_code)
    if code is None:
        return FailureCategory.UNKNOWN_FAILURE
    return _CODE_TO_CATEGORY.get(code, FailureCategory.UNKNOWN_FAILURE)


def default_description(failure_code: str | None) -> str | None:
    code = normalize_code(failure_code)
    if code is None:
        return None
    return _CODE_DESCRIPTIONS.get(code)
