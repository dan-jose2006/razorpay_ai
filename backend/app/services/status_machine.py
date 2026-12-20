"""Payment attempt status transition rules.

An attempt is one payment ID. A retry is a new attempt, not a status change, so
a failed attempt can never become succeeded. Ordinary success can only move to
refunded. Every update to a transaction's status must pass these rules.
"""

from __future__ import annotations

from app.models.transaction import PaymentStatus

ALLOWED_TRANSITIONS: dict[PaymentStatus, set[PaymentStatus]] = {
    PaymentStatus.CREATED: {
        PaymentStatus.PENDING,
        PaymentStatus.FAILED,
        PaymentStatus.SUCCEEDED,
        PaymentStatus.CANCELLED,
    },
    PaymentStatus.PENDING: {
        PaymentStatus.FAILED,
        PaymentStatus.SUCCEEDED,
        PaymentStatus.CANCELLED,
    },
    PaymentStatus.FAILED: {PaymentStatus.CANCELLED},
    PaymentStatus.SUCCEEDED: {PaymentStatus.REFUNDED},
    PaymentStatus.CANCELLED: set(),
    PaymentStatus.REFUNDED: set(),
}


class InvalidStatusTransition(Exception):
    def __init__(self, current: PaymentStatus, target: PaymentStatus) -> None:
        self.current = current
        self.target = target
        allowed = allowed_next_statuses(current)
        allowed_text = ", ".join(status.value for status in allowed) or "none"
        super().__init__(
            f"Invalid status transition from '{current.value}' to '{target.value}'. "
            f"Allowed next states from '{current.value}': {allowed_text}."
        )


def allowed_next_statuses(status: PaymentStatus) -> set[PaymentStatus]:
    return set(ALLOWED_TRANSITIONS.get(status, set()))


def validate_transition(current: PaymentStatus, target: PaymentStatus) -> None:
    """Allow same-status updates (no-op) and transitions listed in the table."""
    if current == target:
        return
    if target not in ALLOWED_TRANSITIONS.get(current, set()):
        raise InvalidStatusTransition(current, target)
