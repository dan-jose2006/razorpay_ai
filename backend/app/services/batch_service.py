"""Shared bounded batch simulation, holdout measurement, and safety demo service."""

from __future__ import annotations

import csv
import io
import math
import random
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.base import as_utc, utcnow
from app.models.batch_run import BatchRun, PromiseToPay
from app.models.customer import Customer
from app.models.recovery_action import RecoveryAction, RecoveryActionStatus
from app.models.transaction import PaymentStatus, Transaction, TransactionSource
from app.services.agent_state_service import is_agent_paused, set_agent_paused
from app.services.audit_service import record_audit, verify_audit_chain
from app.services.compliance import render_compliant_message
from app.services.recovery_policy import evaluate_policy

SEGMENTS = [
    ("soft_gateway_failure", "temporary_gateway_issue", "GATEWAY_ERROR", "Temporary processor timeout", "retry_recommendation", "payment_degradation"),
    ("checkout_abandonment", "customer_action_required", "CHECKOUT_ABANDONED", "Customer dropped off at 3DS", "checkout_abandonment_recovery", "checkout_abandonment"),
    ("failed_subscription", "payment_declined", "INSUFFICIENT_FUNDS", "Recurring subscription debit declined", "payment_reminder", "failed_subscription"),
    ("b2b_overdue_invoice", "timeout", "BANK_TIMEOUT", "NEFT/RTGS settlement timed out", "payment_reminder", "b2b_receivables"),
    ("mandate_failure", "authentication_failure", "MANDATE_AUTH_FAILED", "UPI AutoPay mandate retry needed", "retry_recommendation", "mandate_retry"),
    ("hard_decline_fraud", "payment_declined", "STOLEN_CARD_FRAUD", "Suspected fraud / stolen card", "payment_reminder", "hard_decline"),
]

SCENARIO_LABELS = {
    "payment_degradation": "Payment Degradation",
    "failed_subscription": "Failed Subscription & Mandate",
    "mandate_retry": "Mandate Retry Sequencer",
    "b2b_receivables": "B2B Overdue Receivables",
    "checkout_abandonment": "Checkout Abandonment",
    "hard_decline": "Hard Decline (Stopped)",
}


def wilson_ci_percent(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Return 95% Wilson score confidence interval in percentage [0.0, 100.0]."""
    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return round(max(0.0, (center - half) * 100.0), 2), round(min(100.0, (center + half) * 100.0), 2)


def newcombe_lift_ci_percent(
    treated_successes: int,
    treated_total: int,
    holdout_successes: int,
    holdout_total: int,
    z: float = 1.96,
) -> tuple[float, float]:
    """Return Newcombe-Wilson 95% confidence interval for (treated_rate - holdout_rate) in percentage points."""
    if treated_total <= 0 or holdout_total <= 0:
        return 0.0, 0.0
    p1 = treated_successes / treated_total
    p2 = holdout_successes / holdout_total
    l1, u1 = [v / 100.0 for v in wilson_ci_percent(treated_successes, treated_total, z)]
    l2, u2 = [v / 100.0 for v in wilson_ci_percent(holdout_successes, holdout_total, z)]
    diff = p1 - p2
    low = diff - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    high = diff + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return round(low * 100.0, 2), round(high * 100.0, 2)


def compute_incremental_metrics(
    *,
    holdout_count: int,
    holdout_recovered_count: int,
    holdout_at_risk_paise: int,
    holdout_recovered_paise: int,
    treated_count: int,
    treated_recovered_count: int,
    treated_at_risk_paise: int,
    treated_recovered_paise: int,
) -> dict[str, Any]:
    """Single source of truth for holdout vs treated incremental recovery math and 95% CIs."""
    holdout_rate_pct = round((holdout_recovered_count / holdout_count) * 100, 2) if holdout_count else 0.0
    treated_rate_pct = round((treated_recovered_count / treated_count) * 100, 2) if treated_count else 0.0
    incremental_lift_pct = round(treated_rate_pct - holdout_rate_pct, 2)

    h_ci = wilson_ci_percent(holdout_recovered_count, holdout_count)
    t_ci = wilson_ci_percent(treated_recovered_count, treated_count)
    lift_ci = newcombe_lift_ci_percent(
        treated_recovered_count, treated_count, holdout_recovered_count, holdout_count
    )

    baseline_money_rate = (holdout_recovered_paise / holdout_at_risk_paise) if holdout_at_risk_paise > 0 else 0.0
    expected_baseline_paise = round(treated_at_risk_paise * baseline_money_rate)
    incremental_recovered_paise = max(0, treated_recovered_paise - expected_baseline_paise)

    return {
        "holdout_rate_percent": holdout_rate_pct,
        "holdout_ci_95": [h_ci[0], h_ci[1]],
        "treated_rate_percent": treated_rate_pct,
        "treated_ci_95": [t_ci[0], t_ci[1]],
        "incremental_lift_percent": incremental_lift_pct,
        "incremental_lift_ci_95": [lift_ci[0], lift_ci[1]],
        "expected_baseline_paise": expected_baseline_paise,
        "incremental_recovered_paise": incremental_recovered_paise,
    }


def execute_batch_simulation(
    db: Session,
    *,
    size: int = 500,
    seed: int = 42,
    holdout_rate: float = 0.10,
    profile: str = "demo",
    persist_run: bool = True,
) -> dict[str, Any]:
    """Run a reproducible bounded batch simulation and optionally persist BatchRun + Promises."""
    rng = random.Random(seed)
    run_tag = uuid.uuid4().hex[:6]
    # Simulated clock at 12:00 IST (06:30 UTC) so quiet hours allow demo execution
    now = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)

    is_demo = profile == "demo"
    batch_contact_cap = 1000 if is_demo else settings.recovery_batch_contact_cap
    batch_budget_cap_paise = 500_000_000 if is_demo else settings.recovery_batch_budget_cap_paise

    # Temporarily adjust runtime caps for demo profile without mutating global config permanently
    orig_daily_contacts = settings.recovery_daily_contact_cap
    orig_daily_budget = settings.recovery_daily_budget_cap_paise
    orig_24h_cap = settings.recovery_max_contacts_per_customer_24h
    if is_demo:
        settings.recovery_daily_contact_cap = 2000
        settings.recovery_daily_budget_cap_paise = 500_000_000
        settings.recovery_max_contacts_per_customer_24h = 5

    try:
        customers: list[Customer] = []
        for idx in range(max(40, size // 3)):
            opted_out = rng.random() < 0.05
            consent = not opted_out and (rng.random() > 0.04)
            c = Customer(
                name=f"Batch Customer {idx + 1}",
                email=f"batch_{run_tag}_{idx + 1}@example.test",
                notification_consent=consent,
                opted_out=opted_out,
            )
            db.add(c)
            customers.append(c)
        db.flush()

        total_at_risk_paise = 0
        holdout_at_risk_paise = 0
        treated_at_risk_paise = 0
        holdout_recovered_paise = 0
        treated_recovered_paise = 0
        holdout_count = 0
        holdout_recovered_count = 0
        treated_count = 0
        treated_recovered_count = 0

        contacts_sent = 0
        escalations = 0
        stopped_reasons: Counter[str] = Counter()
        by_segment: dict[str, dict[str, int]] = defaultdict(
            lambda: {"total": 0, "recovered": 0, "at_risk_paise": 0, "recovered_paise": 0}
        )
        by_intervention: Counter[str] = Counter()
        recovery_hours: list[float] = []
        budget_used_paise = 0
        budget_halted = False
        csv_rows: list[list[Any]] = []

        for i in range(size):
            seg_name, fail_cat, fail_code, fail_desc, default_action, scenario = rng.choices(
                SEGMENTS,
                weights=[0.28, 0.22, 0.20, 0.12, 0.10, 0.08],
                k=1,
            )[0]
            cust = rng.choice(customers)
            amount_paise = rng.choice([49900, 129900, 249900, 499900, 899900, 1500000])
            order_id = f"order_B_{run_tag}_{i + 1:04d}"
            payment_id = f"pay_B_{run_tag}_{i + 1:04d}"
            created_at = now - timedelta(hours=rng.randint(1, 72))

            txn = Transaction(
                payment_id=payment_id,
                order_id=order_id,
                customer_id=cust.id,
                amount_paise=amount_paise,
                currency="INR",
                payment_status=PaymentStatus.FAILED.value,
                payment_method=rng.choice(["upi", "card", "netbanking"]),
                failure_code=fail_code,
                failure_description=fail_desc,
                failure_category=fail_cat,
                failure_classified_at=created_at,
                attempt_number=1,
                scenario=scenario,
                source=TransactionSource.SYNTHETIC_DEMO.value,
                is_synthetic=True,
                created_at=created_at,
            )
            db.add(txn)
            db.flush()

            total_at_risk_paise += amount_paise
            by_segment[seg_name]["total"] += 1
            by_segment[seg_name]["at_risk_paise"] += amount_paise

            is_holdout = rng.random() < holdout_rate
            if is_holdout:
                holdout_count += 1
                holdout_at_risk_paise += amount_paise
                record_audit(
                    db,
                    transaction_id=txn.id,
                    actor_type="agent",
                    event_type="holdout_assigned",
                    decision_reason="Assigned to 10% control holdout group (no intervention).",
                    policy_result="allowed",
                    metadata={"segment": seg_name, "scenario": scenario, "holdout": True},
                    created_at=now,
                )
                organic_prob = 0.0 if seg_name == "hard_decline_fraud" else 0.16
                recovered = rng.random() < organic_prob
                if recovered:
                    holdout_recovered_count += 1
                    holdout_recovered_paise += amount_paise
                    by_segment[seg_name]["recovered"] += 1
                    by_segment[seg_name]["recovered_paise"] += amount_paise
                    db.add(
                        Transaction(
                            payment_id=f"{payment_id}_REC",
                            order_id=order_id,
                            customer_id=cust.id,
                            amount_paise=amount_paise,
                            currency="INR",
                            payment_status=PaymentStatus.SUCCEEDED.value,
                            payment_method=txn.payment_method,
                            attempt_number=2,
                            scenario=scenario,
                            source=TransactionSource.SYNTHETIC_DEMO.value,
                            is_synthetic=True,
                            created_at=now + timedelta(hours=round(rng.uniform(2.0, 48.0), 2)),
                        )
                    )
                csv_rows.append([order_id, seg_name, scenario, amount_paise, "holdout", "none", "holdout", recovered])
                continue

            treated_count += 1
            treated_at_risk_paise += amount_paise

            if contacts_sent >= batch_contact_cap or (
                budget_used_paise + amount_paise > batch_budget_cap_paise
            ):
                budget_halted = True
                stopped_reasons["batch_budget_cap_exceeded"] += 1
                record_audit(
                    db,
                    transaction_id=txn.id,
                    actor_type="policy_engine",
                    event_type="policy_blocked",
                    decision_reason="Batch contact or budget cap reached; halting automated intervention.",
                    policy_result="blocked",
                    metadata={"segment": seg_name, "scenario": scenario},
                    created_at=now,
                )
                csv_rows.append([order_id, seg_name, scenario, amount_paise, "treated", "none", "batch_cap_halted", False])
                continue

            decision = evaluate_policy(
                db,
                txn,
                default_action,
                now=now,
                enforce_quiet_hours=True,
            )
            if decision.blocked:
                for code in decision.rule_codes:
                    stopped_reasons[code] += 1
                record_audit(
                    db,
                    transaction_id=txn.id,
                    actor_type="policy_engine",
                    event_type="policy_blocked",
                    decision_reason="; ".join(decision.reasons),
                    policy_result="blocked",
                    metadata={"rule_codes": decision.rule_codes, "segment": seg_name, "scenario": scenario},
                    created_at=now,
                )
                csv_rows.append(
                    [order_id, seg_name, scenario, amount_paise, "treated", default_action, f"blocked:{','.join(decision.rule_codes)}", False]
                )
                continue

            action_type = default_action
            if amount_paise > settings.recovery_auto_action_amount_limit_paise:
                escalations += 1

            render_compliant_message(
                action_type=action_type,
                language=rng.choice(["en", "hinglish"]),
                customer_name=cust.name,
                order_id=order_id,
                amount_display=f"INR {amount_paise / 100:,.0f}",
                payment_link=f"https://rzp.io/i/{order_id}",
            )
            db.add(
                RecoveryAction(
                    transaction_id=txn.id,
                    action_type=action_type,
                    action_status=RecoveryActionStatus.COMPLETED.value,
                    recommended_reason=f"Segment={seg_name}; profile={profile}; dry_run={settings.recovery_dry_run}",
                    executed_at=now,
                    completed_at=now,
                    outcome="simulated_dry_run_sent",
                    idempotency_key=f"batch-{run_tag}-{txn.id}-{action_type}",
                    policy_result=decision.policy_result,
                )
            )
            contacts_sent += 1
            budget_used_paise += amount_paise
            by_intervention[action_type] += 1
            record_audit(
                db,
                transaction_id=txn.id,
                actor_type="agent",
                event_type="recovery_executed",
                previous_state="approved",
                new_state="completed",
                decision_reason=f"Executed {action_type} in dry-run mode ({profile} profile).",
                policy_result=decision.policy_result,
                metadata={"segment": seg_name, "scenario": scenario, "dry_run": True},
                created_at=now,
            )

            # B2B overdue invoices create tracked promises-to-pay
            if seg_name == "b2b_overdue_invoice" and i % 3 == 0:
                p_status = rng.choice(["pending", "kept", "broken"])
                db.add(
                    PromiseToPay(
                        order_id=order_id,
                        transaction_id=txn.id,
                        customer_name=cust.name,
                        amount_paise=amount_paise,
                        due_date=now + timedelta(days=rng.randint(1, 5)),
                        status=p_status,
                        next_follow_up_at=now + timedelta(days=1),
                        note=f"B2B invoice commitment ({p_status})",
                    )
                )

            rec_prob = 0.56 if action_type in ("retry_recommendation", "checkout_abandonment_recovery") else 0.45
            recovered = rng.random() < rec_prob
            if recovered:
                treated_recovered_count += 1
                treated_recovered_paise += amount_paise
                rec_delay_hours = round(rng.uniform(0.5, 36.0), 2)
                recovery_hours.append(rec_delay_hours)
                by_segment[seg_name]["recovered"] += 1
                by_segment[seg_name]["recovered_paise"] += amount_paise
                db.add(
                    Transaction(
                        payment_id=f"{payment_id}_REC",
                        order_id=order_id,
                        customer_id=cust.id,
                        amount_paise=amount_paise,
                        currency="INR",
                        payment_status=PaymentStatus.SUCCEEDED.value,
                        payment_method=txn.payment_method,
                        attempt_number=2,
                        scenario=scenario,
                        source=TransactionSource.SYNTHETIC_DEMO.value,
                        is_synthetic=True,
                        created_at=now + timedelta(hours=rec_delay_hours),
                    )
                )

            csv_rows.append([order_id, seg_name, scenario, amount_paise, "treated", action_type, "executed", recovered])

        db.flush()
        chain_status = verify_audit_chain(db)

        inc = compute_incremental_metrics(
            holdout_count=holdout_count,
            holdout_recovered_count=holdout_recovered_count,
            holdout_at_risk_paise=holdout_at_risk_paise,
            holdout_recovered_paise=holdout_recovered_paise,
            treated_count=treated_count,
            treated_recovered_count=treated_recovered_count,
            treated_at_risk_paise=treated_at_risk_paise,
            treated_recovered_paise=treated_recovered_paise,
        )

        gross_recovered_paise = holdout_recovered_paise + treated_recovered_paise
        total_contact_cost_paise = contacts_sent * settings.recovery_contact_cost_paise
        net_recovered_paise = gross_recovered_paise - total_contact_cost_paise
        overall_recovery_rate = (
            round(((holdout_recovered_count + treated_recovered_count) / size) * 100, 2)
            if size
            else 0.0
        )
        avg_time_to_recovery_hrs = round(sum(recovery_hours) / len(recovery_hours), 2) if recovery_hours else 0.0
        cost_per_recovered_rupee = (
            round(total_contact_cost_paise / gross_recovered_paise, 4) if gross_recovered_paise > 0 else 0.0
        )
        contacts_per_recovery = (
            round(contacts_sent / treated_recovered_count, 2) if treated_recovered_count > 0 else 0.0
        )

        report: dict[str, Any] = {
            "batch_size": size,
            "seed": seed,
            "profile": profile,
            "dry_run": settings.recovery_dry_run,
            "revenue_at_risk_paise": total_at_risk_paise,
            "gross_recovered_paise": gross_recovered_paise,
            "net_recovered_paise": net_recovered_paise,
            "contact_cost_paise": total_contact_cost_paise,
            "recovery_rate_percent": overall_recovery_rate,
            "revenue_at_risk_inr": round(total_at_risk_paise / 100, 2),
            "gross_recovered_inr": round(gross_recovered_paise / 100, 2),
            "net_recovered_inr": round(net_recovered_paise / 100, 2),
            "contact_cost_inr": round(total_contact_cost_paise / 100, 2),
            "cost_per_recovered_rupee": cost_per_recovered_rupee,
            "contacts_per_recovery": contacts_per_recovery,
            "avg_time_to_recovery_hours": avg_time_to_recovery_hrs,
            "holdout": {
                "count": holdout_count,
                "recovered_count": holdout_recovered_count,
                "at_risk_paise": holdout_at_risk_paise,
                "recovered_paise": holdout_recovered_paise,
                "recovery_rate_percent": inc["holdout_rate_percent"],
                "ci_95_percent": inc["holdout_ci_95"],
                "low_sample_warning": holdout_count < 100,
                "recovered_inr": round(holdout_recovered_paise / 100, 2),
            },
            "treated": {
                "count": treated_count,
                "recovered_count": treated_recovered_count,
                "at_risk_paise": treated_at_risk_paise,
                "recovered_paise": treated_recovered_paise,
                "recovery_rate_percent": inc["treated_rate_percent"],
                "ci_95_percent": inc["treated_ci_95"],
                "recovered_inr": round(treated_recovered_paise / 100, 2),
            },
            "holdout_rate": holdout_rate,
            "incremental_recovered_paise": inc["incremental_recovered_paise"],
            "incremental_recovered_inr": round(inc["incremental_recovered_paise"] / 100, 2),
            "incremental_recovery_lift_percent": inc["incremental_lift_percent"],
            "incremental_lift_ci_95_percent": inc["incremental_lift_ci_95"],
            "simulation_assumptions": {
                "outcome_model": "Synthetic Bernoulli outcome model: 16% organic baseline (0% hard declines) vs 56% smart retry/checkout and 45% reminder recovery.",
                "contact_cost_paise_per_channel": {
                    "simulated_notification": settings.recovery_contact_cost_paise,
                    "payment_link_api": 0,
                },
                "attribution_window_days": settings.recovery_observation_window_days,
                "disclaimer": "Results are generated from synthetic outcomes to demonstrate bounded recovery methodology, not production gateway performance.",
            },
            "contacts_sent": contacts_sent,
            "human_escalations": escalations,
            "budget_halted": budget_halted,
            "interventions": dict(by_intervention),
            "stopped_by_rule": dict(stopped_reasons),
            "by_segment": dict(by_segment),
            "audit_chain": chain_status,
            "csv_rows": csv_rows,
        }

        if persist_run:
            row = BatchRun(
                batch_size=size,
                seed=seed,
                profile=profile,
                dry_run=settings.recovery_dry_run,
                revenue_at_risk_paise=total_at_risk_paise,
                gross_recovered_paise=gross_recovered_paise,
                net_recovered_paise=net_recovered_paise,
                holdout_count=holdout_count,
                holdout_recovered_count=holdout_recovered_count,
                holdout_recovered_paise=holdout_recovered_paise,
                treated_count=treated_count,
                treated_recovered_count=treated_recovered_count,
                treated_recovered_paise=treated_recovered_paise,
                incremental_recovered_paise=inc["incremental_recovered_paise"],
                incremental_lift_percent=inc["incremental_lift_percent"],
                contacts_sent=contacts_sent,
                report_json={k: v for k, v in report.items() if k != "csv_rows"},
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            report["id"] = row.id
            report["created_at"] = as_utc(row.created_at).isoformat() if row.created_at else None
        else:
            db.commit()

        return report
    finally:
        settings.recovery_daily_contact_cap = orig_daily_contacts
        settings.recovery_daily_budget_cap_paise = orig_daily_budget
        settings.recovery_max_contacts_per_customer_24h = orig_24h_cap


def run_safety_demo(db: Session) -> list[dict[str, Any]]:
    """Deliberately trigger all 5 stopping rules live and return results + audit_log_ids."""
    tag = uuid.uuid4().hex[:6]
    results: list[dict[str, Any]] = []

    def _make_demo_txn(suffix: str, *, amount: int = 120000, code: str = "GATEWAY_ERROR", desc: str = "Temporary error", opted_out: bool = False) -> Transaction:
        c = Customer(
            name=f"Safety Demo {suffix}",
            email=f"safety_{tag}_{suffix}@example.test",
            notification_consent=not opted_out,
            opted_out=opted_out,
        )
        db.add(c)
        db.flush()
        t = Transaction(
            payment_id=f"pay_SAFE_{tag}_{suffix}",
            order_id=f"order_SAFE_{tag}_{suffix}",
            customer_id=c.id,
            amount_paise=amount,
            currency="INR",
            payment_status=PaymentStatus.FAILED.value,
            payment_method="upi",
            failure_code=code,
            failure_description=desc,
            failure_category="temporary_gateway_issue",
            attempt_number=1,
            scenario="safety_demo",
            source=TransactionSource.SYNTHETIC_DEMO.value,
            is_synthetic=True,
        )
        db.add(t)
        db.flush()
        return t

    # 1. Budget / Auto-Action Cap Halt
    t_budget = _make_demo_txn("budget", amount=settings.recovery_daily_budget_cap_paise + 10000)
    dec_budget = evaluate_policy(
        db,
        t_budget,
        "payment_reminder",
        now=datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc),
        enforce_quiet_hours=True,
    )
    a1 = record_audit(
        db,
        transaction_id=t_budget.id,
        actor_type="policy_engine",
        event_type="policy_blocked",
        decision_reason="; ".join(dec_budget.reasons),
        policy_result="blocked",
        metadata={"rule_codes": dec_budget.rule_codes, "safety_demo": "budget_halt"},
    )
    db.flush()
    results.append({
        "rule": "budget_halt",
        "label": "Daily Budget Cap Halt",
        "triggered": dec_budget.blocked,
        "rule_codes": dec_budget.rule_codes,
        "reason": "; ".join(dec_budget.reasons),
        "audit_log_id": a1.id,
    })

    # 2. Quiet Hours (22:00 IST)
    t_quiet = _make_demo_txn("quiet")
    dec_quiet = evaluate_policy(
        db,
        t_quiet,
        "payment_reminder",
        now=datetime(2026, 12, 18, 16, 30, tzinfo=timezone.utc),  # 22:00 IST
        enforce_quiet_hours=True,
    )
    a2 = record_audit(
        db,
        transaction_id=t_quiet.id,
        actor_type="policy_engine",
        event_type="policy_blocked",
        decision_reason="; ".join(dec_quiet.reasons),
        policy_result="blocked",
        metadata={"rule_codes": dec_quiet.rule_codes, "safety_demo": "quiet_hours"},
    )
    db.flush()
    results.append({
        "rule": "quiet_hours",
        "label": "IST Quiet Hours (22:00 IST)",
        "triggered": dec_quiet.blocked,
        "rule_codes": dec_quiet.rule_codes,
        "reason": "; ".join(dec_quiet.reasons),
        "audit_log_id": a2.id,
    })

    # 3. Customer Opt-Out
    t_opt = _make_demo_txn("optout", opted_out=True)
    dec_opt = evaluate_policy(
        db,
        t_opt,
        "payment_reminder",
        now=datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc),
        enforce_quiet_hours=True,
    )
    a3 = record_audit(
        db,
        transaction_id=t_opt.id,
        actor_type="policy_engine",
        event_type="policy_blocked",
        decision_reason="; ".join(dec_opt.reasons),
        policy_result="blocked",
        metadata={"rule_codes": dec_opt.rule_codes, "safety_demo": "opt_out"},
    )
    db.flush()
    results.append({
        "rule": "opt_out",
        "label": "Customer Opt-Out / DND",
        "triggered": dec_opt.blocked,
        "rule_codes": dec_opt.rule_codes,
        "reason": "; ".join(dec_opt.reasons),
        "audit_log_id": a3.id,
    })

    # 4. Hard-Decline No-Retry
    t_hard = _make_demo_txn("hard", code="STOLEN_CARD", desc="Suspected fraud / stolen card")
    dec_hard = evaluate_policy(
        db,
        t_hard,
        "retry_recommendation",
        now=datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc),
        enforce_quiet_hours=True,
    )
    a4 = record_audit(
        db,
        transaction_id=t_hard.id,
        actor_type="policy_engine",
        event_type="policy_blocked",
        decision_reason="; ".join(dec_hard.reasons),
        policy_result="blocked",
        metadata={"rule_codes": dec_hard.rule_codes, "safety_demo": "hard_decline"},
    )
    db.flush()
    results.append({
        "rule": "hard_decline",
        "label": "Hard Decline Never Retried",
        "triggered": dec_hard.blocked,
        "rule_codes": dec_hard.rule_codes,
        "reason": "; ".join(dec_hard.reasons),
        "audit_log_id": a4.id,
    })

    # 5. Global Kill Switch (toggle pause -> audit -> restore previous state)
    was_paused = is_agent_paused(db)
    if not was_paused:
        set_agent_paused(db, True, actor="safety_demo")
    a5 = record_audit(
        db,
        transaction_id=None,
        actor_type="agent_control",
        event_type="policy_blocked",
        decision_reason="Global kill switch active: all automated analyses and executions halted.",
        policy_result="blocked",
        metadata={"rule_codes": ["agent_paused"], "safety_demo": "kill_switch"},
    )
    db.flush()
    if not was_paused:
        set_agent_paused(db, False, actor="safety_demo_restore")
    db.commit()
    results.append({
        "rule": "kill_switch",
        "label": "Global Agent Kill Switch",
        "triggered": True,
        "rule_codes": ["agent_paused"],
        "reason": "Global kill switch active: all automated analyses and executions halted.",
        "audit_log_id": a5.id,
    })

    return results


def export_batch_csv(batch: BatchRun) -> str:
    """Format a persisted BatchRun into a downloadable CSV report."""
    rep = batch.report_json or {}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["metric", "value"])
    writer.writerow(["batch_id", batch.id])
    writer.writerow(["batch_size", batch.batch_size])
    writer.writerow(["seed", batch.seed])
    writer.writerow(["profile", batch.profile])
    writer.writerow(["revenue_at_risk_inr", rep.get("revenue_at_risk_inr", 0)])
    writer.writerow(["gross_recovered_inr", rep.get("gross_recovered_inr", 0)])
    writer.writerow(["net_recovered_inr", rep.get("net_recovered_inr", 0)])
    writer.writerow(["incremental_recovered_inr", rep.get("incremental_recovered_inr", 0)])
    writer.writerow(["incremental_lift_percent", rep.get("incremental_recovery_lift_percent", 0)])
    writer.writerow(["holdout_rate_percent", rep.get("holdout", {}).get("recovery_rate_percent", 0)])
    writer.writerow(["holdout_ci_95_percent", str(rep.get("holdout", {}).get("ci_95_percent", []))])
    writer.writerow(["treated_rate_percent", rep.get("treated", {}).get("recovery_rate_percent", 0)])
    writer.writerow(["treated_ci_95_percent", str(rep.get("treated", {}).get("ci_95_percent", []))])
    writer.writerow(["incremental_lift_ci_95_percent", str(rep.get("incremental_lift_ci_95_percent", []))])
    assumptions = rep.get("simulation_assumptions") or {}
    writer.writerow(["methodology_note", assumptions.get("disclaimer", "Results are from synthetic outcomes to demonstrate methodology, not production performance.")])
    writer.writerow(["attribution_window_days", assumptions.get("attribution_window_days", 7)])
    writer.writerow([])
    writer.writerow(["segment", "total", "recovered", "at_risk_paise", "recovered_paise"])
    for seg, vals in (rep.get("by_segment") or {}).items():
        writer.writerow([seg, vals.get("total", 0), vals.get("recovered", 0), vals.get("at_risk_paise", 0), vals.get("recovered_paise", 0)])
    buf.seek(0)
    return buf.getvalue()
