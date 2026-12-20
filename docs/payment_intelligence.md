# Payment Intelligence (Phase 2)

This document explains transaction management, CSV import, Razorpay event ingestion,
webhook idempotency, failure classification and the transaction-versus-order model.

---

## 1. Transaction versus order semantics

| Concept | Meaning | Stored as |
| --- | --- | --- |
| Payment attempt / transaction | One payment ID and one gateway attempt | One row in `transactions` |
| Order / payment obligation | The thing the customer must pay, possibly after several attempts | Group of rows sharing `order_id` |
| Customer | The payer | One row in `customers`, unique by lower-cased email |

Rules:

- A retry creates a **new transaction row** with a new `payment_id` and a higher `attempt_number` on the same `order_id`.
- A failed attempt can never change to `succeeded`. Status changes follow the state machine in section 2.
- Order-level financial metrics (revenue at risk, verified recovered revenue, recovery rate) group by `order_id`, so repeated attempts never double count an order.
- Attempt-level counts (total, successful, failed, pending) count transactions.

---

## 2. Payment status state machine

Allowed transitions (`app/services/status_machine.py`):

| Current state | Allowed next states |
| --- | --- |
| `created` | `pending`, `failed`, `succeeded`, `cancelled` |
| `pending` | `failed`, `succeeded`, `cancelled` |
| `failed` | `cancelled` |
| `succeeded` | `refunded` |
| `cancelled` | none |
| `refunded` | none |

- Sending the current status again is an idempotent no-op. For a `failed` attempt, new failure metadata may refine the classification.
- An invalid transition returns HTTP `409` and leaves the stored status unchanged.
- Failure fields (`failure_code`, `failure_description`) are accepted only for `failed` updates. Other statuses return `422`.

---

## 3. API endpoints

All endpoints are under `/api`. Interactive docs: `http://127.0.0.1:8000/docs`.

### Phase 1 endpoints (unchanged behavior)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Service and configuration status |
| GET | `/dashboard/overview` | Metrics and chart series |

### Phase 2 endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/transactions` | Paginated list with search, filters and sorting |
| POST | `/transactions` | Create one manual transaction |
| GET | `/transactions/facets` | Distinct values for filters |
| POST | `/transactions/import?preview=true\|false` | CSV preview (`true`, default) or import (`false`) |
| GET | `/transactions/{id}` | Transaction detail, attempt history and order summary |
| PATCH | `/transactions/{id}` | State-validated status update |
| GET | `/orders/{order_id}` | Order-level grouping with all attempts |
| POST | `/webhooks/razorpay` | Idempotent Razorpay webhook ingestion |

#### GET `/api/transactions` query parameters

- `page` (default 1), `page_size` (default 20, max 100)
- `search`: matches payment ID, order ID, customer name, customer email
- `status`: `created`, `pending`, `failed`, `succeeded`, `cancelled`, `refunded`
- `method`: `upi`, `card`, `netbanking`, `wallet`, `emi`, `paylater`
- `failure_category`: one of the six categories
- `source`: `synthetic_demo`, `razorpay_test`, `razorpay_mock`, `csv_import`, `manual`
- `date_from`, `date_to`: inclusive UTC dates (`YYYY-MM-DD`)
- `sort_by`: `created_at` (default), `amount_paise`, `payment_status`, `payment_method`, `failure_category`, `payment_id`
- `sort_order`: `desc` (default) or `asc`

#### POST `/api/transactions`

Request fields: `payment_id`, `order_id`, `customer_email`, `amount_paise`, `currency` (INR only),
`payment_status`, `payment_method`, `failure_code`, `failure_description`, `attempt_number`, `created_at`,
optional `customer_name`.

- Source is always `manual`; `is_synthetic` is `false`.
- Duplicate `payment_id` returns `409`.
- Unknown extra fields return `422`.

#### PATCH `/api/transactions/{id}`

Request fields: `payment_status` (required), optional `failure_code`, optional `failure_description`.

- `409` for an invalid transition or a missing transaction.
- `422` for invalid input.
- Failure classification runs again when a transaction becomes `failed`.

#### GET `/api/transactions/{id}`

Returns the transaction plus:

- `order`: `order_id`, `attempts_count`, `first_attempt_at`, `latest_attempt_at`, `latest_status`, `at_risk`, `recovered`, `recovered_at`
- `attempts`: every attempt for the same order, ordered by creation time

#### GET `/api/orders/{order_id}`

Returns customer, order amount, latest status, `at_risk`, `recovered`, `recovered_at`, and the attempt list.
Returns `404` if the order does not exist.

---

## 4. CSV import

Implemented in `app/services/csv_import.py`. Endpoint: `POST /api/transactions/import`.

### Format

Required columns (header names are case-insensitive):

| Column | Rules |
| --- | --- |
| `payment_id` | 1–64 chars: letters, numbers, `_`, `-`. Unique across the database. |
| `order_id` | Same format as `payment_id`. |
| `customer_email` | Valid email. Stored lower-cased. Creates the customer when missing. |
| `amount` | Rupees, for example `499.00`. Positive, at most 2 decimal places, converted to integer paise. Commas and `₹` are accepted. |
| `payment_status` | Status or alias (see below). |

Optional columns:

| Column | Rules |
| --- | --- |
| `customer_name` | Up to 120 chars. Defaults to the email local part. |
| `currency` | Defaults to `INR`. Only INR is supported. |
| `payment_method` | Method or alias. Empty is allowed. |
| `attempt_number` | Integer 1–100. Default 1. |
| `failure_code` | Gateway code, up to 64 chars. Only allowed when status is `failed`. Unknown codes are allowed and classified as `unknown_failure`. |
| `failure_description` | Up to 255 chars. Only allowed when status is `failed`. |
| `created_at` | ISO-8601. Naive values are treated as UTC. Future values are rejected. Defaults to now. |

Unknown extra columns are ignored. Limits: 2 MB file size, 5,000 data rows, UTF-8 encoding.

### Example

```csv
payment_id,order_id,customer_email,customer_name,amount,currency,payment_method,payment_status,failure_code,failure_description,attempt_number,created_at
pay_CSV001,order_CSV001,alice@example.test,Alice Sharma,499.00,INR,Credit Card,captured,,,,1,2026-12-10T10:00:00Z
pay_CSV002,order_CSV002,bob@example.test,Bob,"1,299.50",INR,UPI,failed,GATEWAY_ERROR,Gateway timeout,1,2026-12-11T12:30:00Z
```

### Status aliases

| Normalized status | Accepted aliases |
| --- | --- |
| `created` | `created`, `new`, `initiated` |
| `pending` | `pending`, `in_progress`, `processing`, `authorized`, `awaiting_payment` |
| `failed` | `failed`, `failure`, `declined`, `error` |
| `succeeded` | `succeeded`, `success`, `successful`, `captured`, `paid`, `completed` |
| `cancelled` | `cancelled`, `canceled` |
| `refunded` | `refunded`, `refund` |

### Method aliases

| Normalized method | Accepted aliases |
| --- | --- |
| `upi` | `upi`, `vpa` |
| `card` | `card`, `cards`, `credit_card`, `debit_card`, `creditcard`, `debitcard`, `cc`, `dc` |
| `netbanking` | `netbanking`, `net_banking`, `net_bank` |
| `wallet` | `wallet`, `wallets` |
| `emi` | `emi` |
| `paylater` | `paylater`, `pay_later`, `bnpl` |

### Preview and import responses

`preview=true` (default) validates the file and returns parsed rows without writing to the database.
`preview=false` inserts valid rows and commits once.

Response fields:

- `preview`: whether this was a preview
- `total_rows`, `valid_rows`, `invalid_rows`, `duplicate_rows`, `imported_rows`
- `errors`: `[{row, payment_id, message}]` for malformed rows
- `duplicates`: `[{row, payment_id, reason}]` for duplicate payment IDs
- `preview_rows`: parsed valid rows (first 50) when `preview=true`

Guarantees:

- `valid_rows + invalid_rows + duplicate_rows == total_rows`.
- Malformed rows are reported with the CSV line number and an understandable reason. They are never dropped silently.
- Valid rows are imported even when other rows are invalid.
- Duplicate payment IDs (inside the file or already in the database) are reported in `duplicates` and not inserted twice.
- File-level problems return HTTP `400` with a clear message: missing required columns, duplicate header columns, empty file, no data rows, invalid UTF-8, file too large or too many rows.
- Imported transactions have `source = csv_import`, `is_synthetic = false`.

---

## 5. Failure classification

`app/services/failure.py` is deterministic and uses only the gateway failure code:

| Gateway code examples | Category |
| --- | --- |
| `GATEWAY_ERROR`, `SERVER_ERROR`, `INTERNAL_ERROR`, `PROCESSOR_UNAVAILABLE` | `temporary_gateway_issue` |
| `TIMEOUT`, `GATEWAY_TIMEOUT`, `NETWORK_ERROR` | `timeout` |
| `CARD_DECLINED`, `PAYMENT_DECLINED`, `INSUFFICIENT_FUNDS`, `BAD_REQUEST_ERROR` | `payment_declined` |
| `AUTHENTICATION_ERROR`, `AUTH_FAILED`, `OTP_EXPIRED` | `authentication_failure` |
| `CUSTOMER_ACTION_REQUIRED`, `UPI_COLLECT_EXPIRED`, `PAYMENT_LINK_EXPIRED` | `customer_action_required` |
| Missing code or any other code | `unknown_failure` |

When a failure is recorded (manual create, PATCH to failed, CSV import, webhook), the service persists:

- `failure_code` (normalized to upper case, `None` when absent)
- `failure_description` (gateway text, or the default description for known codes)
- `failure_category` (deterministic classification)
- `failure_classified_at` (UTC timestamp)

AI is not involved in this classification and cannot invent gateway codes.

---

## 6. Razorpay event ingestion (Phase 2 architecture)

Code lives in `app/integrations/razorpay/`:

- `events.py`: envelope parsing, Pydantic validation of the payment entity, HMAC signature verification.
- `client.py`: `RazorpayPaymentClient` (Test Mode REST retrieval with Basic auth) and `MockRazorpayPaymentClient` (labelled `"mock": true`). `build_razorpay_client()` picks the real client only when `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` are set.
- `webhook_service.py`: idempotent claim, payment synchronization, status-transition validation.

### Supported events

| Razorpay event | Expected payment entity status | Stored status |
| --- | --- | --- |
| `payment.failed` | `failed` (or omitted) | `failed` (failure metadata extracted from `error_code` / `error_description`) |
| `payment.authorized` | `authorized` (or omitted) | `pending` (authorized but not captured) |
| `payment.captured` | `captured` (or omitted) | `succeeded` |
| `order.paid` | `captured` (or omitted) | `succeeded` |

- Duplicate provider event IDs are deduplicated per provider.
- Other event types are recorded with status `ignored` and acknowledged with HTTP `200`.
- Entity validation failures (missing payment entity, invalid amount, unsupported currency, mismatched entity status) return HTTP `422` and the event row is stored as `failed`.
- Status transition conflicts return HTTP `409`; the event row is stored as `failed` with `last_error`.

### Signature verification and mock mode

- If `RAZORPAY_WEBHOOK_SECRET` is set: the endpoint requires `X-Razorpay-Signature`, which must equal the hex HMAC-SHA256 of the raw request body. Missing or invalid signatures return HTTP `401` and are not stored or processed. Verified events use provider `razorpay`, and transactions get `source = razorpay_test`, `is_synthetic = false`.
- If `RAZORPAY_WEBHOOK_SECRET` is not set: events are **not authenticated**. They are processed through a labelled mock path with provider `razorpay_mock`, `source = razorpay_mock`, `is_synthetic = true`, and `signature_verified = false` in the response and event row. Do not present mock events as verified Razorpay payments.
- Event ID comes from the `X-Razorpay-Event-Id` header, falling back to the payload `id` field. At least one is required.
- Supported event fields extracted: `id`, `order_id` (falls back to payment `id`), `amount` (paise), `currency` (INR only), `method` (normalized), `error_code`, `error_description`, `email`, `notes.customer_name`, `created_at` (Unix seconds; milliseconds are converted defensively).
- New payment IDs create a transaction with `attempt_number = max(existing attempts on the order) + 1`. Unknown gateway failure codes are stored as-is and classified as `unknown_failure`.

Webhook HTTP status summary:

| Status | Meaning |
| --- | --- |
| `200` | Processed, duplicate ignored, or event type ignored |
| `400` | Empty body, invalid JSON, invalid envelope, missing event or event ID |
| `401` | Webhook secret configured and signature missing/invalid |
| `409` | Payment status transition not allowed |
| `422` | Payment entity validation failed |

Credentials stay on the backend. `/api/health` exposes only configuration booleans.

---

## 7. Webhook lifecycle and idempotency

```
POST /api/webhooks/razorpay
        │
        ├─ 1. Verify signature (when secret is configured) ── invalid → 401
        ├─ 2. Parse envelope (event ID + event type) ───────── invalid → 400
        ├─ 3. Atomic claim: INSERT webhook_events (provider, provider_event_id) + COMMIT
        │        └─ unique violation → duplicate response (existing status, no processing)
        ├─ 4. Unsupported event type → status "ignored" + 200
        ├─ 5. Validate payment entity ──────────────────────── invalid → status "failed" + 422
        ├─ 6. Synchronize transaction (create or validated transition)
        │        └─ invalid transition → status "failed" + last_error + 409
        ├─ 7. Mark event "processed", processed_at = now + 200
        └─ 8. Unexpected error → roll back payment changes, mark event "failed", re-raise
```

Why duplicate requests cannot process the same event twice:

1. The unique constraint `uq_webhook_provider_event (provider, provider_event_id)` is enforced by the database.
2. The event row is inserted and committed **before** any payment change. That commit is the claim.
3. A concurrent duplicate blocks or fails on the unique constraint, rolls back, and returns a duplicate response. Only the request that claimed the row updates transactions.
4. On PostgreSQL, the unique index handles concurrent inserts across connections. On SQLite, write locking plus the unique index gives the same guarantee for the supported single-writer setup.

Event processing statuses: `processing`, `processed`, `failed`, `ignored`. `last_error` holds the failure reason. All statuses are visible in `webhook_events` for audit.

---

## 8. Database changes

Migration `0002_payment_intelligence` (revises `0001_initial`):

- `transactions.failure_classified_at` `TIMESTAMPTZ NULL`
- Index `ix_transactions_created_at` on `transactions(created_at)`
- `webhook_events.last_error` `VARCHAR(500) NULL`
- `webhook_events.signature_verified` `BOOLEAN NOT NULL DEFAULT false`

Indexes supporting Phase 2 queries:

- `transactions(payment_id)` unique
- `transactions(order_id)`
- `transactions(customer_id)`
- `transactions(payment_status, created_at)`
- `transactions(failure_category)`
- `transactions(created_at)` (new)
- `webhook_events(provider, provider_event_id)` unique

SQLite and PostgreSQL notes:

- SQLAlchemy uses generic `String`, `Integer`, `Boolean`, `DateTime(timezone=True)` and `JSON` types. No SQLite-only or PostgreSQL-only types are used in models.
- Migration 0002 uses `batch_alter_table` and `sa.false()` as the server default so it works on SQLite and PostgreSQL.
- Verified in this workspace: SQLite only. PostgreSQL execution has **not** been tested because no PostgreSQL instance or Docker runtime was available here.

---

## 9. Tests

Run from `backend/`:

```bash
python -m pytest -q
```

Phase 2 coverage:

- Transaction creation (valid and invalid: amount, currency, email, method, future date, extra fields, duplicates)
- Failure classification on create/update/import/webhook, unknown codes remain `unknown_failure`
- State machine: valid transitions, invalid transitions, terminal states, refund path, `409`/`422`/`404`
- Attempt history, order-level grouping, metrics deduplication
- List search, filters (status, method, category, source, date range), sorting, facets, validation
- CSV preview, import, re-import duplicates, in-file duplicates, malformed rows, file-level errors
- Webhook valid processing, duplicate event, signature verification, invalid payloads, unsupported events, transition conflict, attempt increment, unknown failure codes
- Two concurrent identical webhook requests against a file-backed SQLite database: exactly one transaction and one webhook event are created
