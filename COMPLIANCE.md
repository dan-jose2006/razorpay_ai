# Compliance & Responsible Recovery Policy — RecoverAI

> **Disclaimer**: These controls implement conservative operational guardrails for demonstration and pre-production readiness. They **must be verified by legal and compliance teams against current RBI, TRAI (DND/UCC), NPCI, and merchant-acquiring rules** before any real production deployment. This document does not constitute legal certification.

## 1. Contact Hours & Frequency Caps (India Context)
- **Allowed Contact Window**: `08:00` to `19:00` IST (`RECOVERY_QUIET_HOURS_START_IST=8`, `RECOVERY_QUIET_HOURS_END_IST=19`). Outbound customer-facing actions outside this window are blocked with `outside_allowed_hours_ist` when `RECOVERY_ENFORCE_QUIET_HOURS=true`.
- **Frequency Caps**:
  - Maximum `3` recovery attempts per transaction (`RECOVERY_MAX_ATTEMPTS_PER_TRANSACTION=3`).
  - Maximum `1` outbound contact per customer per 24 hours (`RECOVERY_MAX_CONTACTS_PER_CUSTOMER_24H=1`).
  - Maximum `5` outbound contacts per customer per 30 days (`RECOVERY_MAX_CONTACTS_PER_CUSTOMER_30D=5`).
  - Global daily and per-batch contact & budget caps halt automation when reached.

## 2. Consent, Opt-Out & Non-Coercive Messaging
- **Consent & DND/Opt-Out**: `Customer.notification_consent` and `Customer.opted_out` are checked deterministically before recommendation, approval, and execution.
- **Pre-Approved Templates (`app/services/compliance.py`)**: Messages are generated strictly from pre-approved templates in **English (`en`)**, **Hindi (`hi`)**, and **Hinglish (`hinglish`)**.
- **Required Disclosures**: Every message identifies the merchant, states the order and amount, provides a safe retry link, and offers an explicit `STOP` opt-out and support contact. No threats, legal-action claims, or third-party contact are permitted.

## 3. Hard-Decline & Escalation Rules
- **Hard Declines Never Retried**: Fraud, stolen/lost card, closed account, invalid/revoked mandate, and chargeback/dispute signals are blocked with `hard_decline_no_retry`.
- **Human-in-the-Loop**: High-value transactions (`> RECOVERY_AUTO_ACTION_AMOUNT_LIMIT_PAISE`) and customer-facing actions route to the Recovery Queue for operator approval.
- **Data Minimization & Retention**: Configurable retention (`DATA_RETENTION_DAYS=90`) and `anonymize_customer()` scrub PII while preserving aggregate financial integrity.

## 4. Checkout Abandonment Recovery
- Abandoned checkout contacts use the same pre-approved `checkout_abandonment_recovery` templates in English, Hindi and Hinglish, with merchant identity, order, amount, safe link, STOP opt-out and support contact.
- A delayed payment link (default 15 minutes) is a customer-facing action: policy checks apply (opt-out/DND, consent, 24h/30d frequency caps, daily/batch contact and budget caps, retry/reminder caps, duplicate check, kill switch, human approval).
- Contacts are deferred to 08:05 IST when the send time falls in quiet hours and the deferral is audit-logged.
- Drop-stage categories (3DS, OTP, UPI collect timeout, bank redirect) drive a non-pressuring fallback suggestion (for example UPI Intent).
- Holdout sessions get no intervention and are never counted as treated recoveries. Only confirmed payment success inside the 7-day attribution window is attributed.

## 5. Live Payment Degradation Detector
- Detection is statistical and deterministic (rolling window vs trailing baseline, minimum sample size, drop threshold, two-proportion z-test) with hysteresis so brief noise does not flap the switch.
- Strategy switching only selects an allowed recovery strategy and alternate rail; the policy engine still gates every action and all stopping rules still apply.
- Manual override (clear alert / pause detection) is Admin-only and audit-logged. The demo injection creates clearly labelled synthetic traffic only.

## 6. Simulated Voice Recovery (India context)
- Every voice call is simulated; no telephony provider or real customer contact is used. Calls and outcomes are labelled `Simulated` in the UI, API and exports.
- Pre-approved scripts in English, Hindi and Hinglish must include: automated-call identity and merchant name, purpose/order reference, explicit opt-out instruction (press 9 or say STOP), and support contact. Scripts with threats, legal-action claims, pressure or harassment language are rejected.
- Call window: 08:00–19:00 IST only. Maximum 2 call attempts per order (`VOICE_MAX_ATTEMPTS_PER_ORDER`), plus the existing customer 24h/30d frequency caps (voice calls count toward them), daily contact cap, kill switch, opt-out/DND and consent checks.
- High-value orders (`> RECOVERY_AUTO_ACTION_AMOUNT_LIMIT_PAISE`) require explicit operator approval before a simulated call.
- Outcome `opted_out` immediately sets the customer opt-out flag, removes consent and cancels open recovery workflows for the order. Outcome `promise_captured` creates a Promise-to-Pay record for follow-up.

## 7. Roles and Auditability
- Operators can view and approve/execute recovery actions. Only Admins can change the kill switch, budgets/policy settings, or degradation overrides; keys stay in backend `.env` only.
- The authenticated actor id and role are written to audit metadata on approvals, settings changes and overrides. (`AUTH_ENABLED=true` must be set; the local demo default is off for convenience.)
