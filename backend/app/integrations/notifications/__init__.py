"""Notification integrations (simulated provider only in Phase 5)."""

from app.integrations.notifications.simulated import (
    NotificationDeliveryError,
    NotificationMessage,
    NotificationResult,
    SimulatedNotificationAdapter,
    get_notification_adapter,
    reset_notification_adapter,
)

__all__ = [
    "NotificationDeliveryError",
    "NotificationMessage",
    "NotificationResult",
    "SimulatedNotificationAdapter",
    "get_notification_adapter",
    "reset_notification_adapter",
]
