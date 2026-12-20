# Phase 5 — Agentic Recovery

Phase 5 adds the recovery agent, strategy selector, deterministic policy engine,
approval workflow, simulated notification execution, workflow monitoring and
audit logging.

## Guarantees

- Every recovery action is checked by the deterministic policy engine at
  recommendation time, at approval time and again at execution time.
- ML (Scikit-learn) only predicts a recovery probability. Groq (or the
  labelled deterministic fallback) only recommends a strategy. Neither can
  execute an action or bypass policy.
- No customer-facing action executes without human approval by default.
- `stop_recovery` is safe and auto-allowed by policy.
- Execution uses a clearly labelled simulated notification adapter
  (`provider = "simulated_notification"`, `simulated = true`). No real email
  is sent.
- No action changes payment status, starts a live retry or creates a charge.
- Verified recovered revenue comes only from a verified successful payment
  attempt, never from a sent notification.
- Duplicate actions are prevented by policy checks and a unique
  `idempotency_key`.

## Strategies

| Strategy | Meaning |
| --- | --- |
| `payment_reminder` | Personalized reminder with a secure payment link |
| `checkout_abandonment_recovery` | Reminder to finish an incomplete checkout |
| `retry_recommendation` | Sends a retry recommendation. Does not auto-charge or retry |
| `customer_support_escalation` | Sends a support follow-up message |
| `stop_recovery` | Stops all open workflows for the order |

## Policy rules

The policy engine (`backend/app/services/recovery_policy.py`) returns
`allowed`, `approval_required` or `blocked`, with rule codes:

| Rule code | Effect |
| --- | --- |
| `invalid_action_type` | Block: not one of the five strategies |
| `payment_succeeded` | Block recovery actions: a verified success exists on the order |
| `order_cancelled_or_refunded` | Block recovery actions: order cancelled or refunded |
| `payment_state_invalid` | Block recovery actions: attempt is not `failed` |
| `customer_opted_out` | Block customer-facing actions |
| `customer_consent_missing` | Block customer-facing actions without consent |
| `duplicate_action_exists` | Block: active action on the transaction, or same action already completed |
| `retry_limit_exceeded` | Block: order reached `RECOVERY_MAX_RETRY_RECOMMENDATIONS` |
| `reminder_limit_exceeded` | Block: order reached `RECOVERY_MAX_REMINDERS_PER_ORDER` |

When no rule blocks an action, customer-facing actions return
`approval_required` (unless `RECOVERY_REQUIRE_APPROVAL=false`).
`stop_recovery` returns `allowed`.

## Action statuses

`pending_approval` → `approved` → `completed`, with `blocked`, `cancelled` and
`failed` as other outcomes.

- Blocked recommendations are stored with status `blocked`.
- Approval re-checks policy. If policy now blocks, the action becomes
  `blocked` and the endpoint returns `409`.
- Execution re-checks policy. Only `approved` actions can execute. A policy
  block returns `409` and stores `blocked`.
- A notification failure marks the action `failed` and returns `502`.
- `pending_approval` and `approved` actions are counted in `active_workflows`.

## Workflow stopping

Open actions for an order are cancelled and audited (`workflow_stopped`) when:

- a verified successful payment attempt is added for the order,
- an attempt becomes `cancelled` or `refunded`,
- the customer is opted out.

This hook runs on manual transaction creation/update, CSV import and Razorpay
webhook synchronization.

## API

### `POST /api/agent/analyze/{transaction_id}`

Runs diagnosis (Groq or labelled fallback), ML context, strategy selection and
a policy preview. Writes an `agent_analysis` audit event. Does not create or
execute an action. Only failed attempts are accepted (`409` otherwise, `404`
when missing).

### `GET /api/recovery`

Pagination (`page`, `page_size`) and filters `transaction_id`, `action_type`,
`action_status`. Invalid filters return `422`.

### `GET /api/recovery/{action_id}`

Returns one recovery action. `404` when missing.

### `POST /api/recovery/{transaction_id}/recommend`

`{id}` is the **transaction ID**. Body is optional:
`{"action_type": "<strategy>"}`. Without `action_type` the strategy selector
chooses a valid strategy from the diagnosis, ML context and deterministic
rules. Returns `201` with the stored action:

- `pending_approval` when approval is required,
- `approved` for auto-allowed `stop_recovery`,
- `blocked` with rule codes when policy blocks it.

Unknown transaction → `404`, non-failed transaction → `409`, invalid action
type → `422`. Every recommendation or block writes an audit log.

### `POST /api/recovery/{action_id}/approve`

Body optional: `{"approver": "human_operator", "note": "..."}`. Only
`pending_approval` actions can be approved (`409` otherwise). Policy is
re-checked. Records approver, time and note, and writes `recovery_approved`.

### `POST /api/recovery/{action_id}/execute`

Body optional: `{"actor": "system"}`. Only `approved` actions can execute;
other statuses return `409`. Policy is re-checked. Customer-facing actions
send through the simulated adapter and store a labelled `execution_result`.
Repeated execution returns `409`. Notification failure returns `502` and marks
the action `failed`.

### `POST /api/recovery/{action_id}/cancel`

Body optional: `{"reason": "...", "actor": "human_operator"}`. Only pending or
approved actions can be cancelled (`409` otherwise). Writes
`recovery_cancelled`.

### `GET /api/audit`

Pagination and filters `transaction_id`, `event_type`, `actor_type`,
`policy_result`. Each row has `actor_type`, `event_type`, `previous_state`,
`new_state`, `decision_reason`, `policy_result`, `metadata`, `created_at`.

## Database

Migration `0005_recovery_audit` adds:

- `recovery_actions`: id, transaction_id (FK cascade), action_type,
  action_status, recommended_reason, scheduled_at, executed_at, completed_at,
  outcome, unique idempotency_key, policy_result, approved_by, approved_at,
  approval_note, execution_result (JSON), created_at, updated_at.
- `audit_logs`: id, transaction_id (FK cascade, nullable), actor_type,
  event_type, previous_state, new_state, decision_reason, policy_result,
  `metadata` (JSON), created_at.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `RECOVERY_REQUIRE_APPROVAL` | `true` | Require approval for customer-facing actions |
| `RECOVERY_MAX_RETRY_RECOMMENDATIONS` | `2` | Retry recommendations per order |
| `RECOVERY_MAX_REMINDERS_PER_ORDER` | `2` | Reminders per order |

## Limitations

- No authentication yet. `approver` and `actor` values are caller-supplied
  labels until authentication is added.
- The notification adapter is simulated only. No real email provider is
  connected.
- PostgreSQL migration SQL compiles offline, but live verification used SQLite.
