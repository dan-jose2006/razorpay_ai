"""Live payment degradation detector with hysteresis and alternate-rail routing.

A rolling window of payment attempts is compared against a trailing baseline for
each payment method. A two-proportion z-test plus a minimum-sample guard decides
when a method is degraded. Active alerts route new failed payments to an
alternate rail through ``strategy_selector`` until the rate recovers.
"""

from __future__ import annotations

import math
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.base import as_utc, utcnow
from app.models.customer import Customer
from app.models.phase_features import DegradationAlert
from app.models.transaction import (
    FailureCategory,
    PaymentStatus,
    Transaction,
    TransactionSource,
)
from app.services.audit_service import record_audit

ALTERNATE_RAILS: dict[str, str] = {
    "netbanking": "upi",
    "card": "upi",
    "wallet": "upi",
    "upi": "card",
}
DEFAULT_ALTERNATE_RAIL = "upi"
SWITCH_STRATEGY = "retry_recommendation"
INJECTABLE_METHODS: tuple[str, ...] = ("netbanking", "card", "upi", "wallet")
SERIES_BUCKETS = 12


def alternate_rail_for(method: str | None) -> str:
    return ALTERNATE_RAILS.get((method or "").strip().lower(), DEFAULT_ALTERNATE_RAIL)


def two_proportion_z(
    baseline_success: int,
    baseline_total: int,
    current_success: int,
    current_total: int,
) -> float:
    """Two-proportion z statistic for (baseline rate - current rate)."""
    if baseline_total <= 0 or current_total <= 0:
        return 0.0
    p1 = baseline_success / baseline_total
    p2 = current_success / current_total
    pooled = (baseline_success + current_success) / (baseline_total + current_total)
    se = math.sqrt(pooled * (1.0 - pooled) * (1.0 / baseline_total + 1.0 / current_total))
    if se == 0:
        return 0.0
    return (p1 - p2) / se


def _rate(successes: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round((successes / total) * 100.0, 2)


def _is_success(txn: Transaction) -> bool:
    return txn.payment_status == PaymentStatus.SUCCEEDED.value


def _alert_is_simulated(db: Session, alert: DegradationAlert) -> bool:
    """True when the alert's window contains clearly labelled synthetic traffic."""
    end = as_utc(alert.detected_at) or utcnow()
    start = end - timedelta(minutes=alert.window_minutes or settings.degradation_window_minutes)
    rows = list(
        db.execute(
            select(Transaction).where(
                Transaction.payment_method == alert.method,
                Transaction.is_synthetic.is_(True),
            )
        ).scalars()
    )
    for txn in rows:
        created = as_utc(txn.created_at)
        if created is not None and start <= created <= end:
            return True
    return False


def serialize_alert(db: Session, alert: DegradationAlert) -> dict[str, Any]:
    return {
        "id": alert.id,
        "method": alert.method,
        "status": alert.status,
        "window_minutes": alert.window_minutes,
        "baseline_minutes": alert.baseline_minutes,
        "baseline_rate_pct": alert.baseline_rate_pct,
        "current_rate_pct": alert.current_rate_pct,
        "drop_pct": alert.drop_pct,
        "baseline_sample": alert.baseline_sample,
        "current_sample": alert.current_sample,
        "z_score": alert.z_score,
        "alternate_rail": alert.alternate_rail,
        "strategy_switch": alert.strategy_switch,
        "detected_at": as_utc(alert.detected_at).isoformat() if alert.detected_at else None,
        "cleared_at": as_utc(alert.cleared_at).isoformat() if alert.cleared_at else None,
        "override_by": alert.override_by,
        "override_reason": alert.override_reason,
        "is_simulated": _alert_is_simulated(db, alert),
    }


def evaluate_degradation(
    db: Session,
    *,
    now: datetime | None = None,
    window_minutes: int | None = None,
    baseline_minutes: int | None = None,
    min_samples: int | None = None,
    baseline_min_samples: int | None = None,
    drop_threshold_pct: float | None = None,
    z_threshold: float | None = None,
    hysteresis_pct: float | None = None,
) -> dict[str, Any]:
    """Evaluate rolling-window success rates per method and open/clear alerts."""
    ref_now = as_utc(now) or utcnow()
    if not settings.degradation_enabled:
        return {
            "enabled": False,
            "evaluated_at": ref_now.isoformat(),
            "created": [],
            "cleared": [],
            "active_alerts": [],
        }

    win_mins = window_minutes if window_minutes is not None else settings.degradation_window_minutes
    base_mins = (
        baseline_minutes if baseline_minutes is not None else settings.degradation_baseline_minutes
    )
    min_cur = min_samples if min_samples is not None else settings.degradation_min_samples
    min_base = (
        baseline_min_samples
        if baseline_min_samples is not None
        else settings.degradation_baseline_min_samples
    )
    drop_limit = (
        drop_threshold_pct
        if drop_threshold_pct is not None
        else settings.degradation_drop_threshold_pct
    )
    z_limit = z_threshold if z_threshold is not None else settings.degradation_z_threshold
    hysteresis = (
        hysteresis_pct if hysteresis_pct is not None else settings.degradation_hysteresis_pct
    )

    window_start = ref_now - timedelta(minutes=win_mins)
    baseline_start = ref_now - timedelta(minutes=base_mins)

    recent = list(
        db.execute(
            select(Transaction).where(Transaction.created_at >= baseline_start)
        ).scalars()
    )
    recent = [
        t
        for t in recent
        if t.payment_method and (as_utc(t.created_at) or ref_now) <= ref_now
    ]

    active_by_method: dict[str, DegradationAlert] = {}
    for alert in db.execute(
        select(DegradationAlert)
        .where(DegradationAlert.status == "active")
        .order_by(DegradationAlert.id.asc())
    ).scalars():
        active_by_method[alert.method] = alert

    methods = sorted({t.payment_method for t in recent} | set(active_by_method))
    created: list[dict[str, Any]] = []
    cleared: list[dict[str, Any]] = []
    changed_alerts: list[DegradationAlert] = []

    for method in methods:
        method_txns = [t for t in recent if t.payment_method == method]
        window_txns = [
            t for t in method_txns if (as_utc(t.created_at) or ref_now) >= window_start
        ]
        baseline_txns = [
            t for t in method_txns if (as_utc(t.created_at) or ref_now) < window_start
        ]
        cur_total = len(window_txns)
        cur_success = sum(1 for t in window_txns if _is_success(t))
        base_total = len(baseline_txns)
        base_success = sum(1 for t in baseline_txns if _is_success(t))

        # Minimum-sample guard: never alert or clear on too little traffic.
        if cur_total < min_cur or base_total < min_base:
            continue

        cur_rate = _rate(cur_success, cur_total)
        base_rate = _rate(base_success, base_total)
        drop = round(base_rate - cur_rate, 2)
        z = two_proportion_z(base_success, base_total, cur_success, cur_total)
        active_alert = active_by_method.get(method)

        if active_alert is None:
            if drop < drop_limit or z < z_limit:
                continue
            alternate = alternate_rail_for(method)
            alert = DegradationAlert(
                method=method,
                status="active",
                window_minutes=win_mins,
                baseline_minutes=base_mins,
                baseline_rate_pct=base_rate,
                current_rate_pct=cur_rate,
                drop_pct=drop,
                baseline_sample=base_total,
                current_sample=cur_total,
                z_score=round(z, 4),
                alternate_rail=alternate,
                strategy_switch=SWITCH_STRATEGY,
                detected_at=ref_now,
                created_at=ref_now,
            )
            db.add(alert)
            db.flush()
            reason = (
                f"{method} success rate dropped from {base_rate:.1f}% to {cur_rate:.1f}% "
                f"(drop {drop:.1f} pp, z = {z:.2f}, {cur_total} attempts in {win_mins} min "
                f"vs {base_total} baseline). Switching failed payments to alternate rail "
                f"'{alternate}' via '{SWITCH_STRATEGY}'."
            )
            meta = {
                "alert_id": alert.id,
                "method": method,
                "baseline_rate_pct": base_rate,
                "current_rate_pct": cur_rate,
                "drop_pct": drop,
                "baseline_sample": base_total,
                "current_sample": cur_total,
                "z_score": round(z, 4),
                "alternate_rail": alternate,
                "strategy_switch": SWITCH_STRATEGY,
                "is_simulated": _alert_is_simulated(db, alert),
            }
            record_audit(
                db,
                transaction_id=None,
                actor_type="agent",
                event_type="degradation_alert_created",
                previous_state=f"{method}_normal",
                new_state="active",
                decision_reason=reason,
                policy_result="degradation_alert",
                metadata=meta,
                created_at=ref_now,
            )
            record_audit(
                db,
                transaction_id=None,
                actor_type="agent",
                event_type="degradation_strategy_switch",
                previous_state="default_strategy",
                new_state=SWITCH_STRATEGY,
                decision_reason=reason,
                policy_result="strategy_switched",
                metadata={**meta, "stage": "alert_creation"},
                created_at=ref_now,
            )
            changed_alerts.append(alert)
            created.append(alert)
        elif drop <= hysteresis:
            active_alert.status = "cleared"
            active_alert.cleared_at = ref_now
            active_alert.current_rate_pct = cur_rate
            active_alert.drop_pct = drop
            active_alert.current_sample = cur_total
            active_alert.baseline_rate_pct = base_rate
            active_alert.baseline_sample = base_total
            active_alert.z_score = round(z, 4)
            reason = (
                f"{method} success rate recovered to {cur_rate:.1f}% "
                f"(baseline {base_rate:.1f}%, drop {drop:.1f} pp within "
                f"{hysteresis:.1f} pp hysteresis). Alert #{active_alert.id} cleared."
            )
            record_audit(
                db,
                transaction_id=None,
                actor_type="agent",
                event_type="degradation_alert_cleared",
                previous_state="active",
                new_state="cleared",
                decision_reason=reason,
                policy_result="degradation_cleared",
                metadata={
                    "alert_id": active_alert.id,
                    "method": method,
                    "baseline_rate_pct": base_rate,
                    "current_rate_pct": cur_rate,
                    "drop_pct": drop,
                    "baseline_sample": base_total,
                    "current_sample": cur_total,
                    "z_score": round(z, 4),
                },
                created_at=ref_now,
            )
            changed_alerts.append(active_alert)
            cleared.append(active_alert)

    if changed_alerts:
        db.commit()

    active_rows = list(
        db.execute(
            select(DegradationAlert)
            .where(DegradationAlert.status == "active")
            .order_by(DegradationAlert.id.desc())
        ).scalars()
    )
    return {
        "enabled": True,
        "evaluated_at": ref_now.isoformat(),
        "created": [serialize_alert(db, a) for a in created],
        "cleared": [serialize_alert(db, a) for a in cleared],
        "active_alerts": [serialize_alert(db, a) for a in active_rows],
    }


def get_active_degradation_alert(db: Session, method: str | None) -> DegradationAlert | None:
    """Return the newest active degradation alert for a payment method."""
    clean = (method or "").strip().lower()
    if not clean:
        return None
    return db.execute(
        select(DegradationAlert)
        .where(DegradationAlert.method == clean, DegradationAlert.status == "active")
        .order_by(DegradationAlert.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def get_degradation_status(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Return alert rows, config summary and bucketed time-series for the UI."""
    ref_now = as_utc(now) or utcnow()
    win = settings.degradation_window_minutes
    alerts = list(
        db.execute(
            select(DegradationAlert).order_by(DegradationAlert.id.desc()).limit(20)
        ).scalars()
    )
    active = [a for a in alerts if a.status == "active"]

    bucket_seconds = max(60, win * 60)
    epoch_seconds = int(ref_now.timestamp())
    last_bucket_end = datetime.fromtimestamp(
        ((epoch_seconds // bucket_seconds) + 1) * bucket_seconds, tz=timezone.utc
    )
    first_bucket_start = last_bucket_end - timedelta(seconds=bucket_seconds * SERIES_BUCKETS)
    window_txns = list(
        db.execute(
            select(Transaction).where(
                Transaction.created_at >= first_bucket_start,
                Transaction.created_at <= last_bucket_end,
            )
        ).scalars()
    )
    methods = sorted(
        {t.payment_method for t in window_txns if t.payment_method}
        | {a.method for a in alerts}
    )
    series: list[dict[str, Any]] = []
    for method in methods:
        method_txns = [t for t in window_txns if t.payment_method == method]
        for idx in range(SERIES_BUCKETS):
            bucket_start = first_bucket_start + timedelta(seconds=bucket_seconds * idx)
            bucket_end = bucket_start + timedelta(seconds=bucket_seconds)
            bucket_txns = [
                t
                for t in method_txns
                if (as_utc(t.created_at) or ref_now) is not None
                and bucket_start <= (as_utc(t.created_at) or ref_now) < bucket_end
            ]
            total = len(bucket_txns)
            succeeded = sum(1 for t in bucket_txns if _is_success(t))
            series.append(
                {
                    "bucket_start": bucket_start.isoformat(),
                    "bucket_minutes": win,
                    "method": method,
                    "total": total,
                    "succeeded": succeeded,
                    "success_rate_pct": _rate(succeeded, total),
                }
            )

    return {
        "enabled": bool(settings.degradation_enabled),
        "evaluated_at": ref_now.isoformat(),
        "config": {
            "window_minutes": win,
            "baseline_minutes": settings.degradation_baseline_minutes,
            "min_samples": settings.degradation_min_samples,
            "baseline_min_samples": settings.degradation_baseline_min_samples,
            "drop_threshold_pct": settings.degradation_drop_threshold_pct,
            "z_threshold": settings.degradation_z_threshold,
            "hysteresis_pct": settings.degradation_hysteresis_pct,
        },
        "active_alerts": [serialize_alert(db, a) for a in active],
        "alerts": [serialize_alert(db, a) for a in alerts],
        "series": series,
        "alternate_rails": dict(ALTERNATE_RAILS),
    }


def inject_simulated_degradation(
    db: Session,
    *,
    method: str = "netbanking",
    dropped_rate_pct: float | None = None,
    baseline_rate_pct: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Insert labelled synthetic traffic so the detector triggers on demand."""
    clean = (method or "").strip().lower()
    if clean not in INJECTABLE_METHODS:
        raise ValueError(
            f"Unsupported payment method '{method}'. Allowed: {', '.join(INJECTABLE_METHODS)}."
        )
    ref_now = as_utc(now) or utcnow()
    base_target = 92.0 if baseline_rate_pct is None else max(0.0, min(100.0, float(baseline_rate_pct)))
    drop_target = 55.0 if dropped_rate_pct is None else max(0.0, min(100.0, float(dropped_rate_pct)))

    customer = db.execute(select(Customer).order_by(Customer.id.asc()).limit(1)).scalar_one_or_none()
    if customer is None:
        customer = Customer(
            name="Simulated Degradation Customer",
            email="sim.degradation@example.test",
            notification_consent=True,
            opted_out=False,
        )
        db.add(customer)
        db.flush()

    run_id = f"{int(ref_now.timestamp())}_{secrets.token_hex(3)}"
    baseline_total = 50
    current_total = 40
    baseline_success = round(baseline_total * base_target / 100.0)
    current_success = round(current_total * drop_target / 100.0)

    baseline_span = timedelta(minutes=135)  # ref_now-180m .. ref_now-45m (outside 30m window)
    for i in range(baseline_total):
        created = ref_now - timedelta(minutes=180) + baseline_span * ((i + 0.5) / baseline_total)
        ok = i < baseline_success
        db.add(
            Transaction(
                payment_id=f"pay_SIM_BASE_{clean}_{run_id}_{i}",
                order_id=f"order_SIM_BASE_{clean}_{run_id}_{i}",
                customer_id=customer.id,
                amount_paise=120000 + (i % 5) * 10000,
                currency="INR",
                payment_status=PaymentStatus.SUCCEEDED.value if ok else PaymentStatus.FAILED.value,
                payment_method=clean,
                failure_code=None if ok else "GATEWAY_ERROR",
                failure_description=None if ok else "Simulated baseline failure",
                failure_category=None if ok else FailureCategory.TEMPORARY_GATEWAY_ISSUE.value,
                attempt_number=1,
                scenario="payment_degradation",
                source=TransactionSource.SYNTHETIC_DEMO.value,
                is_synthetic=True,
                created_at=created,
                updated_at=created,
            )
        )

    current_span = timedelta(minutes=24)  # ref_now-25m .. ref_now-1m (inside 30m window)
    for i in range(current_total):
        created = ref_now - timedelta(minutes=25) + current_span * ((i + 0.5) / current_total)
        ok = i < current_success
        db.add(
            Transaction(
                payment_id=f"pay_SIM_DEG_{clean}_{run_id}_{i}",
                order_id=f"order_SIM_DEG_{clean}_{run_id}_{i}",
                customer_id=customer.id,
                amount_paise=120000 + (i % 5) * 10000,
                currency="INR",
                payment_status=PaymentStatus.SUCCEEDED.value if ok else PaymentStatus.FAILED.value,
                payment_method=clean,
                failure_code=None if ok else "ISSUER_TIMEOUT",
                failure_description=None if ok else f"Simulated {clean} issuer degradation",
                failure_category=None if ok else FailureCategory.TEMPORARY_GATEWAY_ISSUE.value,
                attempt_number=1,
                scenario="payment_degradation",
                source=TransactionSource.SYNTHETIC_DEMO.value,
                is_synthetic=True,
                created_at=created,
                updated_at=created,
            )
        )
    db.commit()

    injected_meta = {
        "simulated": True,
        "method": clean,
        "baseline_transactions": baseline_total,
        "degraded_transactions": current_total,
        "target_baseline_rate_pct": base_target,
        "target_dropped_rate_pct": drop_target,
    }
    record_audit(
        db,
        transaction_id=None,
        actor_type="agent",
        event_type="degradation_injected_simulated",
        previous_state="manual_demo",
        new_state="simulated_degradation_traffic",
        decision_reason=(
            f"Simulated {clean} degradation traffic injected: {baseline_total} baseline attempts "
            f"(~{base_target:.0f}% success) and {current_total} degraded attempts "
            f"(~{drop_target:.0f}% success). All rows are labelled synthetic."
        ),
        policy_result="simulated",
        metadata=injected_meta,
        created_at=ref_now + timedelta(milliseconds=1),
    )
    db.commit()

    evaluation = evaluate_degradation(db, now=ref_now)
    status = get_degradation_status(db, now=ref_now)
    return {
        **status,
        "created": evaluation["created"],
        "cleared": evaluation["cleared"],
        "injected": injected_meta,
    }


def override_degradation(
    db: Session,
    *,
    action: str,
    method: str | None = None,
    reason: str | None = None,
    actor_id: str = "human_operator",
    actor_role: str = "admin",
) -> dict[str, Any]:
    """Admin override: clear alerts for a method, or pause/resume detection."""
    clean_action = (action or "").strip().lower()
    now = utcnow()
    reason_text = (reason or "Manual admin override")[:255]
    method_clean = (method or "").strip().lower() or None
    cleared_ids: list[int] = []

    if clean_action == "clear":
        query = select(DegradationAlert).where(DegradationAlert.status == "active")
        if method_clean:
            query = query.where(DegradationAlert.method == method_clean)
        rows = list(db.execute(query).scalars())
        for alert in rows:
            alert.status = "cleared"
            alert.cleared_at = now
            alert.override_by = actor_id
            alert.override_reason = reason_text
            cleared_ids.append(alert.id)
        new_state = "cleared"
        decision_reason = (
            f"Admin override cleared {len(cleared_ids)} active degradation alert(s)"
            f"{' for ' + method_clean if method_clean else ''}: {reason_text}"
        )
    elif clean_action in ("pause_detection", "resume_detection"):
        paused = clean_action == "pause_detection"
        settings.degradation_enabled = not paused
        new_state = "detection_paused" if paused else "detection_resumed"
        decision_reason = (
            f"Admin override {'paused' if paused else 'resumed'} degradation detection: "
            f"{reason_text}"
        )
    else:
        raise ValueError(
            "Unsupported override action. Allowed: clear, pause_detection, resume_detection."
        )

    meta: dict[str, Any] = {
        "action": clean_action,
        "method": method_clean,
        "reason": reason_text,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "cleared_alert_ids": cleared_ids,
        "degradation_enabled": bool(settings.degradation_enabled),
    }
    record_audit(
        db,
        transaction_id=None,
        actor_type="human_operator",
        event_type="degradation_override",
        previous_state="active" if clean_action == "clear" else "detection_state",
        new_state=new_state,
        decision_reason=decision_reason,
        policy_result="manual_override",
        metadata=meta,
        created_at=now,
    )
    db.commit()
    return {
        "action": clean_action,
        "method": method_clean,
        "reason": reason_text,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "cleared_alert_ids": cleared_ids,
        "degradation_enabled": bool(settings.degradation_enabled),
    }


def override_degradation_alert(
    db: Session,
    alert_id: int,
    *,
    actor: str = "human_operator",
    reason: str | None = None,
) -> DegradationAlert | None:
    """Clear a single alert by id (kept for direct service callers)."""
    alert = db.get(DegradationAlert, alert_id)
    if alert is None:
        return None
    now = utcnow()
    alert.status = "cleared"
    alert.cleared_at = now
    alert.override_by = actor
    alert.override_reason = (reason or "Manual override")[:255]
    record_audit(
        db,
        transaction_id=None,
        actor_type="human_operator",
        event_type="degradation_override",
        previous_state="active",
        new_state="cleared",
        decision_reason=f"Manual override cleared degradation alert #{alert.id} for {alert.method}.",
        policy_result="manual_override",
        metadata={
            "alert_id": alert.id,
            "method": alert.method,
            "action": "clear",
            "actor_id": actor,
            "reason": alert.override_reason,
        },
        created_at=now,
    )
    db.commit()
    db.refresh(alert)
    return alert


__all__ = [
    "ALTERNATE_RAILS",
    "DEFAULT_ALTERNATE_RAIL",
    "INJECTABLE_METHODS",
    "SWITCH_STRATEGY",
    "alternate_rail_for",
    "evaluate_degradation",
    "get_active_degradation_alert",
    "get_degradation_status",
    "inject_simulated_degradation",
    "override_degradation",
    "override_degradation_alert",
    "serialize_alert",
    "two_proportion_z",
]
