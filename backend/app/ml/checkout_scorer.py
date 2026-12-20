"""Abandonment-intent scorer for checkout drop-offs."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AbandonmentScore:
    intent_score: float
    drop_reason_category: str
    recommended_strategy: str
    fallback_method: str
    rationale: str


_STAGE_CONFIG: dict[str, tuple[float, str, str, str]] = {
    "3ds": (
        0.78,
        "3ds_friction",
        "upi_intent",
        "Customer dropped at 3DS authentication; UPI Intent removes OTP/3DS friction.",
    ),
    "otp": (
        0.74,
        "otp_drop_off",
        "upi_intent",
        "Customer exited during OTP verification; switching to UPI Intent accelerates completion.",
    ),
    "upi_collect": (
        0.71,
        "upi_collect_timeout",
        "upi_intent",
        "UPI collect request timed out or was ignored; UPI Intent deep-link improves completion.",
    ),
    "bank_redirect": (
        0.65,
        "bank_redirect_latency",
        "upi_intent",
        "Customer dropped during slow netbanking redirect; suggest instant UPI Intent.",
    ),
    "method_selection": (
        0.52,
        "payment_method_hesitation",
        "upi",
        "Customer exited at method selection; gentle reminder with UPI/card payment link.",
    ),
}


def score_checkout_abandonment(
    *,
    drop_stage: str | None,
    payment_method: str | None,
    amount_paise: int,
    had_method_selected: bool = True,
) -> AbandonmentScore:
    """Compute bounded abandonment-intent score, drop reason, and fallback rail."""
    stage_key = (drop_stage or "method_selection").strip().lower()
    base_score, reason_cat, fallback_method, rationale = _STAGE_CONFIG.get(
        stage_key,
        (
            0.55,
            "checkout_friction",
            "upi_intent",
            "Customer abandoned checkout prior to authorization; send delayed payment link with UPI fallback.",
        ),
    )

    score = base_score
    if had_method_selected:
        score += 0.06
    if amount_paise >= 500000:  # >= INR 5,000 slightly lower instant conversion
        score -= 0.07
    elif amount_paise <= 100000:  # <= INR 1,000 higher impulse recovery
        score += 0.04

    if (payment_method or "").lower() == "upi" and fallback_method == "upi_intent":
        fallback_method = "upi_intent"
    elif (payment_method or "").lower() == "card" and stage_key in ("3ds", "otp"):
        fallback_method = "upi_intent"

    clamped = round(max(0.05, min(0.95, score)), 4)
    return AbandonmentScore(
        intent_score=clamped,
        drop_reason_category=reason_cat,
        recommended_strategy="checkout_abandonment_recovery",
        fallback_method=fallback_method,
        rationale=rationale,
    )
