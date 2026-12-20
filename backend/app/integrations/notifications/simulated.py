"""Simulated notification adapter.

This adapter never sends real email, SMS or chat messages. Every result is
labelled with ``provider = "simulated_notification"`` and ``simulated = True``
so callers and audit records never present it as a real delivery.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


class NotificationDeliveryError(RuntimeError):
    """The notification provider did not accept the message."""


@dataclass
class NotificationMessage:
    transaction_id: int
    order_id: str
    action_type: str
    recipient_email: str
    recipient_name: str
    subject: str
    body: str
    payment_link: str


@dataclass
class NotificationResult:
    provider: str
    channel: str
    delivered: bool
    message_id: str | None
    detail: str
    simulated: bool = True
    metadata: dict = field(default_factory=dict)


class SimulatedNotificationAdapter:
    """In-memory notification provider used for the demo and tests."""

    provider_name = "simulated_notification"
    simulated = True

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[NotificationMessage] = []

    def send(self, message: NotificationMessage) -> NotificationResult:
        if self.fail:
            raise NotificationDeliveryError("Simulated notification provider failure.")
        self.sent.append(message)
        message_id = f"sim-{uuid.uuid4().hex[:12]}"
        return NotificationResult(
            provider=self.provider_name,
            channel="email",
            delivered=True,
            message_id=message_id,
            detail=(
                "Simulated notification recorded. No real email was sent. "
                "This is not proof of payment."
            ),
            simulated=True,
            metadata={"label": "SIMULATED_NOTIFICATION"},
        )


_adapter = SimulatedNotificationAdapter()


def get_notification_adapter() -> SimulatedNotificationAdapter:
    """Return the process-wide simulated notification adapter."""
    return _adapter


def reset_notification_adapter() -> None:
    """Replace the adapter with a fresh instance (used by tests)."""
    global _adapter
    _adapter = SimulatedNotificationAdapter()


__all__ = [
    "NotificationDeliveryError",
    "NotificationMessage",
    "NotificationResult",
    "SimulatedNotificationAdapter",
    "get_notification_adapter",
    "reset_notification_adapter",
]
