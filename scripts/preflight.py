#!/usr/bin/env python3
"""Read-only preflight diagnostics for the RecoverAI live demo.

Run from the repository root:

    python scripts/preflight.py

The script only reads configuration, local health endpoints and the SQLite
database. It never prints secrets (only set / not set and value lengths).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
os.chdir(BACKEND)
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models.payment_link import OPEN_LINK_STATUSES, PaymentLink  # noqa: E402
from app.models.recovery_action import RecoveryAction  # noqa: E402
from app.models.webhook_event import WebhookEvent  # noqa: E402
from app.services.audit_service import verify_audit_chain  # noqa: E402

LOCAL_HEALTH_URL = "http://127.0.0.1:8000/api/health"
CLOUDFLARED_METRICS_URL = "http://127.0.0.1:20241/quicktunnel"
TUNNEL_FILE = ROOT / "tunnel_url.txt"


def _http_get(url: str, timeout: float = 8.0) -> tuple[int | None, dict | None, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            try:
                return response.status, json.loads(body), ""
            except json.JSONDecodeError:
                return response.status, None, "invalid JSON"
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - diagnostics must not crash
        return None, None, type(exc).__name__


def read_tunnel_url() -> str | None:
    """Return the tunnel URL from tunnel_url.txt, env, or cloudflared metrics."""
    if TUNNEL_FILE.exists():
        for line in TUNNEL_FILE.read_text(encoding="utf-8").splitlines():
            candidate = line.strip()
            if candidate.startswith("http"):
                return candidate.rstrip("/")
    env_url = os.getenv("TUNNEL_URL", "").strip()
    if env_url.startswith("http"):
        return env_url.rstrip("/")
    status, data, _ = _http_get(CLOUDFLARED_METRICS_URL, timeout=3.0)
    if status == 200 and isinstance(data, dict) and isinstance(data.get("hostname"), str):
        return f"https://{data['hostname']}".rstrip("/")
    return None


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def main() -> int:
    print("RecoverAI preflight (read-only)")
    print("=" * 60)
    print(f"mode: {settings.razorpay_effective_mode} (test_mode={_yes_no(settings.razorpay_test_mode)})")
    print(
        "razorpay keys: "
        f"key_id={_yes_no(bool(settings.razorpay_key_id))} "
        f"(len {len(settings.razorpay_key_id or '')}), "
        f"key_secret={_yes_no(bool(settings.razorpay_key_secret))} "
        f"(len {len(settings.razorpay_key_secret or '')}), "
        f"key_mode={settings.razorpay_key_mode}"
    )
    print(
        "webhook secret: "
        f"{_yes_no(settings.razorpay_webhook_configured)} "
        f"(len {len(settings.razorpay_webhook_secret or '')})"
    )
    print(f"auth enabled: {_yes_no(settings.auth_enabled)}")
    print(f"api keys configured: {len([k for k in settings.api_keys.split(',') if k.strip()])}")

    print("-" * 60)
    local_status, local_body, local_err = _http_get(LOCAL_HEALTH_URL)
    local_ok = local_status == 200 and isinstance(local_body, dict) and local_body.get("status") == "ok"
    print(f"backend local health: {local_status or local_err} ({_yes_no(local_ok)})")

    tunnel_url = read_tunnel_url()
    if tunnel_url is None:
        print("tunnel URL: not found (write it to tunnel_url.txt)")
    else:
        print(f"tunnel URL: {tunnel_url}")
        print(f"webhook URL: {tunnel_url}/api/webhooks/razorpay")
        tun_status, tun_body, tun_err = _http_get(f"{tunnel_url}/api/health")
        tun_ok = (
            tun_status == 200
            and isinstance(tun_body, dict)
            and tun_body.get("status") == "ok"
        )
        if isinstance(tun_body, dict):
            payments = tun_body.get("payments") or {}
            print(
                f"tunnel reachable: {_yes_no(tun_ok)} "
                f"(http={tun_status or tun_err}, mode={payments.get('mode')}, "
                f"webhook_configured={payments.get('webhook_configured')})"
            )
        else:
            print(f"tunnel reachable: {_yes_no(tun_ok)} (http={tun_status or tun_err})")

    print("-" * 60)
    with SessionLocal() as db:
        events = list(
            db.execute(
                select(WebhookEvent).order_by(WebhookEvent.id.desc()).limit(5)
            ).scalars()
        )
        print(f"last webhook events: {len(events)}")
        for event in events:
            print(
                "  "
                f"{event.received_at.isoformat() if event.received_at else '-'} | "
                f"type={event.event_type} | id={event.provider_event_id} | "
                f"status={event.processing_status} | "
                f"signature_valid={_yes_no(bool(event.signature_verified))} | "
                f"provider={event.provider}"
            )
        if not events:
            print("  (none: no webhook delivery has been stored)")

        chain = verify_audit_chain(db)
        print(
            f"audit chain: verified={_yes_no(bool(chain.get('verified')))} "
            f"checked={chain.get('checked_entries')}/{chain.get('total_entries')}"
            + (
                f" broken_at_id={chain.get('broken_at_id')} reason={chain.get('reason')}"
                if not chain.get("verified")
                else ""
            )
        )

        rows = list(
            db.execute(
                select(PaymentLink, RecoveryAction)
                .join(RecoveryAction, RecoveryAction.id == PaymentLink.recovery_action_id)
                .where(
                    PaymentLink.is_simulated.is_(False),
                    PaymentLink.provider == "razorpay",
                    PaymentLink.status.in_(OPEN_LINK_STATUSES),
                    RecoveryAction.action_status == "approved",
                )
                .order_by(PaymentLink.id.desc())
            ).all()
        )
        print(f"approved actions with an unpaid real link: {len(rows)}")
        for link, action in rows:
            print(
                "  "
                f"order={link.order_id} | action={action.id} ({action.action_status}) | "
                f"link={link.id} ({link.provider_link_id}, {link.status}) | "
                f"amount_paise={link.amount_paise} | url={link.short_url}"
            )
        if not rows:
            print("  (none)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
