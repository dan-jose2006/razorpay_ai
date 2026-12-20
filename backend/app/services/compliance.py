"""Compliant escalation templates, IST quiet hours, and customer anonymization (India context)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import settings
from app.models.customer import Customer
from app.services.redaction import mask_email

IST = timezone(timedelta(hours=5, minutes=30))

SUPPORTED_LANGUAGES = ("en", "hi", "hinglish")

# Pre-approved, non-coercive templates. Every message identifies the merchant
# and includes a clear opt-out & support instruction.
TEMPLATES: dict[str, dict[str, dict[str, str]]] = {
    "payment_reminder": {
        "en": {
            "subject": "Payment reminder for order {order_id}",
            "body": (
                "Hi {customer_name}, your payment of {amount} for order {order_id} with {merchant} "
                "did not complete. You can retry safely using this link: {payment_link}. "
                "Reply STOP to opt out or contact support@recoverai.example for help."
            ),
        },
        "hi": {
            "subject": "ऑर्डर {order_id} के लिए भुगतान अनुस्मारक",
            "body": (
                "नमस्ते {customer_name}, {merchant} के साथ ऑर्डर {order_id} ({amount}) का भुगतान पूरा नहीं हुआ। "
                "कृपया इस सुरक्षित लिंक से पुनः प्रयास करें: {payment_link}। "
                "संदेश बंद करने के लिए STOP लिखें या सहायता के लिए support@recoverai.example पर संपर्क करें।"
            ),
        },
        "hinglish": {
            "subject": "Order {order_id} ke payment ka reminder",
            "body": (
                "Hi {customer_name}, {merchant} par aapka order {order_id} ({amount}) ka payment complete nahi ho paya. "
                "Aap is safe link se dubara try kar sakte hain: {payment_link}. "
                "Opt-out ke liye STOP reply karein ya support@recoverai.example par contact karein."
            ),
        },
    },
    "checkout_abandonment_recovery": {
        "en": {
            "subject": "Complete your order {order_id}",
            "body": (
                "Hi {customer_name}, your checkout for order {order_id} ({amount}) at {merchant} is still waiting. "
                "Complete it anytime here: {payment_link}. Reply STOP to opt out or contact support@recoverai.example."
            ),
        },
        "hi": {
            "subject": "अपना ऑर्डर {order_id} पूरा करें",
            "body": (
                "नमस्ते {customer_name}, {merchant} पर आपका ऑर्डर {order_id} ({amount}) अभी भी प्रतीक्षा में है। "
                "आप इस सुरक्षित लिंक से भुगतान पूरा कर सकते हैं: {payment_link}। बंद करने के लिए STOP लिखें या support@recoverai.example पर संपर्क करें।"
            ),
        },
        "hinglish": {
            "subject": "Apna order {order_id} complete karein",
            "body": (
                "Hi {customer_name}, {merchant} par aapka checkout ({order_id}, {amount}) abhi pending hai. "
                "Yahan se aasaani se complete karein: {payment_link}. Band karne ke liye STOP likhein ya support@recoverai.example par contact karein."
            ),
        },
    },
    "retry_recommendation": {
        "en": {
            "subject": "Retry payment for order {order_id}",
            "body": (
                "Hi {customer_name}, a temporary bank or network issue affected order {order_id} ({amount}) at {merchant}. "
                "You can retry or switch to UPI/card via {payment_link}. Reply STOP to opt out."
            ),
        },
        "hinglish": {
            "subject": "Order {order_id} ka payment dubara try karein",
            "body": (
                "Hi {customer_name}, temporary network issue ki wajah se {merchant} par order {order_id} ({amount}) fail hua. "
                "Aap UPI ya card se yahan retry kar sakte hain: {payment_link}. Opt-out ke liye STOP reply karein."
            ),
        },
    },
}


def is_within_allowed_hours_ist(now: datetime | None = None) -> bool:
    """Return True if current IST hour is within [start_ist, end_ist)."""
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    ist_now = ref.astimezone(IST)
    return settings.recovery_quiet_hours_start_ist <= ist_now.hour < settings.recovery_quiet_hours_end_ist


def render_compliant_message(
    *,
    action_type: str,
    language: str = "en",
    customer_name: str,
    order_id: str,
    amount_display: str,
    payment_link: str,
    merchant: str = "RecoverAI Merchant",
) -> tuple[str, str]:
    """Render a pre-approved, compliant message in en/hi/hinglish."""
    lang = language if language in SUPPORTED_LANGUAGES else "en"
    action_map = TEMPLATES.get(action_type, TEMPLATES["payment_reminder"])
    tpl = action_map.get(lang, action_map["en"])
    safe_name = (customer_name or "Customer").split("@")[0][:40]
    ctx = {
        "customer_name": safe_name,
        "order_id": order_id,
        "amount": amount_display,
        "payment_link": payment_link,
        "merchant": merchant,
    }
    return tpl["subject"].format(**ctx), tpl["body"].format(**ctx)


def anonymize_customer(db: Session, customer_id: int) -> Customer | None:
    """Anonymize a customer's PII for data minimization / retention compliance."""
    customer = db.get(Customer, customer_id)
    if customer is None:
        return None
    customer.name = f"Anonymized Customer #{customer.id}"
    customer.email = f"anonymized-{customer.id}@redacted.invalid"
    customer.notification_consent = False
    customer.opted_out = True
    db.flush()
    return customer


__all__ = [
    "IST",
    "SUPPORTED_LANGUAGES",
    "anonymize_customer",
    "is_within_allowed_hours_ist",
    "render_compliant_message",
]
