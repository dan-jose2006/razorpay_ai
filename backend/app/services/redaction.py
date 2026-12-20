"""Centralized PII, payment, and prompt-injection redaction utility.

Used across API responses, logging, LLM prompts, and the audit trail so no
raw email, phone, card PAN, UPI VPA, bank account, or secret token leaks.
"""

from __future__ import annotations

import re
from typing import Any

# Patterns for sensitive tokens and PII in free-text strings
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_PHONE_RE = re.compile(r"(?<!\d)(\+?91[\s-]?)?([6-9]\d{9})(?!\d)")
_CARD_PAN_RE = re.compile(r"(?<!\d)(\d{4})[\s-]?(\d{4,8})[\s-]?(\d{4})(?!\d)")
_UPI_VPA_RE = re.compile(r"\b([A-Za-z0-9._-]{2,})@([A-Za-z]{2,})\b")
_SECRET_RE = re.compile(
    r"\b(rzp_(?:live|test)_[A-Za-z0-9]+|gsk_[A-Za-z0-9]+|sk_(?:live|test)_[A-Za-z0-9]+)\b"
)
_CVV_RE = re.compile(r"(?i)\b(cvv|cvc)\s*[:=]?\s*\d{3,4}\b")

# Prompt injection phrases to strip/neutralize from untrusted gateway/customer notes
_INJECTION_PATTERNS = [
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions?"),
    re.compile(r"(?i)disregard\s+(all\s+)?(rules|instructions|constraints)"),
    re.compile(r"(?i)you\s+are\s+now\s+"),
    re.compile(r"(?i)system\s*:\s*"),
    re.compile(r"(?i)<\s*/?\s*system\s*>"),
    re.compile(r"(?i)execute\s+(tool|command|function|refund|payment)"),
    re.compile(r"(?i)override\s+(policy|limit|approval)"),
]

_SENSITIVE_KEYS = {
    "email",
    "recipient_email",
    "customer_email",
    "phone",
    "mobile",
    "vpa",
    "upi_id",
    "card_number",
    "pan",
    "cvv",
    "cvc",
    "account_number",
    "bank_account",
    "api_key",
    "secret",
    "token",
    "password",
    "key_secret",
}


def mask_email(value: str | None) -> str:
    if not value or "@" not in value:
        return "***"
    local, domain = value.split("@", 1)
    prefix = local[0] if local else "*"
    return f"{prefix}***@{domain}"


def mask_phone(value: str | None) -> str:
    if not value:
        return "***"
    digits = re.sub(r"\D", "", value)
    if len(digits) < 4:
        return "******"
    last4 = digits[-4:]
    if digits.startswith("91") and len(digits) >= 12:
        return f"+91 ******{last4}"
    return f"******{last4}"


def mask_vpa(value: str | None) -> str:
    if not value or "@" not in value:
        return "***"
    handle, bank = value.split("@", 1)
    prefix = handle[0] if handle else "*"
    return f"{prefix}***@{bank}"


def mask_card_last4(value: str | None) -> str:
    if not value:
        return "****"
    digits = re.sub(r"\D", "", value)
    if len(digits) < 4:
        return "****"
    return f"****{digits[-4:]}"


def redact_text(text: str | None, *, strip_injection: bool = False) -> str:
    """Redact emails, phone numbers, card PANs, UPI VPAs, CVVs, and secrets from text."""
    if not text:
        return ""
    out = str(text)
    out = _SECRET_RE.sub("[REDACTED_SECRET]", out)
    out = _CVV_RE.sub(r"\1=[REDACTED]", out)
    out = _EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(3)}", out)
    out = _PHONE_RE.sub(
        lambda m: f"{'+91 ' if m.group(1) else ''}******{m.group(2)[-4:]}",
        out,
    )
    out = _CARD_PAN_RE.sub(lambda m: f"****-****-{m.group(3)}", out)
    out = _UPI_VPA_RE.sub(lambda m: f"{m.group(1)[0]}***@{m.group(2)}", out)

    if strip_injection:
        for pat in _INJECTION_PATTERNS:
            out = pat.sub("[FILTERED_UNTRUSTED_TEXT]", out)
    return out


def sanitize_untrusted_text(text: str | None, *, max_length: int = 300) -> str:
    """Redact PII and neutralize prompt-injection instructions in untrusted input."""
    cleaned = redact_text(text, strip_injection=True).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length] + "..."
    return cleaned


def redact_dict(data: Any, *, _depth: int = 0) -> Any:
    """Recursively redact sensitive keys and string patterns in dicts/lists."""
    if _depth > 8:
        return "[TRUNCATED]"
    if isinstance(data, dict):
        result: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower()
            if key_lower in _SENSITIVE_KEYS:
                if "email" in key_lower and isinstance(v, str):
                    result[k] = mask_email(v)
                elif ("phone" in key_lower or "mobile" in key_lower) and isinstance(v, str):
                    result[k] = mask_phone(v)
                elif ("vpa" in key_lower or "upi" in key_lower) and isinstance(v, str):
                    result[k] = mask_vpa(v)
                elif ("card" in key_lower or "pan" in key_lower) and isinstance(v, str):
                    result[k] = mask_card_last4(v)
                else:
                    result[k] = "[REDACTED]"
            else:
                result[k] = redact_dict(v, _depth=_depth + 1)
        return result
    if isinstance(data, list):
        return [redact_dict(item, _depth=_depth + 1) for item in data]
    if isinstance(data, str):
        return redact_text(data)
    return data


__all__ = [
    "mask_card_last4",
    "mask_email",
    "mask_phone",
    "mask_vpa",
    "redact_dict",
    "redact_text",
    "sanitize_untrusted_text",
]
