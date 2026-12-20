# Phase 6 — Razorpay Test Mode

Phase 6 adds Test Mode configuration, payment retrieval, Payment Links,
webhook signature verification for payment link events, idempotent event
processing and payment status synchronization.

## Configuration

Set these backend environment variables (never in the frontend):

| Variable | Default | Purpose |
| --- | --- | --- |
| `RAZORPAY_KEY_ID` | empty | Test Mode key ID (starts with `rzp_test_`) |
| `RAZORPAY_KEY_SECRET` | empty | Test Mode key secret |
| `RAZORPAY_WEBHOOK_SECRET` | empty | Verifies `X-Razorpay-Signature` (HMAC-SHA256 of the raw body) |
| `RAZORPAY_TEST_MODE` | `true` | When true, live keys (`rzp_live_`) are blocked and the mock adapter is used |
| `RAZORPAY_BASE_URL` | `https://api.razorpay.com` | Razorpay API base URL |
| `RAZORPAY_TIMEOUT_SECONDS` | `10` | Razorpay API request timeout |

How to get Test Mode keys: Razorpay Dashboard → Account & Settings → API Keys
→ Generate Test Key. Copy the key ID and secret into `backend/.env`. Do not
paste secrets into chat or commit them.

`GET /api/health` exposes only status flags:
`payments.mode` (`mock`, `razorpay_test`, `razorpay_live`), `configured`,
`webhook_configured`, `test_mode`, `key_mode` (`not_configured`, `test`,
`live`, `unknown`), `live_keys_blocked` and `payment_links_supported`.
No key or secret value is returned.

When credentials are missing or live keys are blocked, the labelled mock
adapter is used: `provider = "razorpay_mock"`, `is_simulated = true`, and mock
payment data is marked `"mock": true`, `"verified": false`. Mock data can never
verify a payment or change a payment status.

## Razorpay client

`backend/app/integrations/razorpay/client.py`:

- `RazorpayPaymentClient` (provider `razorpay`, mode `razorpay_test`, Basic auth):
  - `fetch_payment(payment_id)` → `GET /v1/payments/{id}`
  - `fetch_payments(from_ts, to_ts, count, skip)` → `GET /v1/payments`
  - `create_payment_link(payload)` → `POST /v1/payment_links`
  - `fetch_payment_link(link_id)` → `GET /v1/payment_links/{id}`
  - `cancel_payment_link(link_id)` → `POST /v1/payment_links/{id}/cancel`
- `MockRazorpayPaymentClient` (provider `razorpay_mock`, mode `mock`,
  `simulated = true`): working in-memory mock for links and payments, clearly
  labelled.
- Errors: `RazorpayAuthError`, `RazorpayNotFoundError`, `RazorpayAPIError`,
  `RazorpayValidationError` (all subclass of `RazorpayClientError`).

The client never accepts card numbers, CVVs or UPI PINs.

## Payment Links

Table `payment_links` (migration `0006_payment_links`) stores local link id,
transaction id, recovery action id, order id, provider, provider link id,
short URL, reference id, amount, amount paid, currency, description, status,
payment id, simulated flag, provider payload and timestamps.

Creation rules:
- Provide `transaction_id` or `order_id`.
- A link is created only for failed, pending or created unpaid obligations.
- A verified successful payment, cancelled order or refunded order returns `409`.
- Duplicate open link for the same order and provider returns `409`.
- Payload sent to Razorpay: amount (paise), currency INR, `accept_partial=false`,
  `reference_id=order_id`, description, customer name/email, notifications off
  (`notify.email=false`, `notify.sms=false`), `reminder_enable=false`, and
  notes with local ids. No card or UPI secrets are involved.

Recovery execution (`payment_reminder`, `checkout_abandonment_recovery`,
`retry_recommendation`, `customer_support_escalation`) gets or creates a link
for the order and puts its `short_url` in the simulated notification. Link
metadata is stored in the action's `execution_result`. If link creation fails,
the action is marked `failed` and the endpoint returns `502`.

Endpoints:
- `POST /api/payment-links` — create (`201`; `404` missing txn/order, `409`
  not eligible or duplicate, `502` provider error, `422` validation).
- `GET /api/payment-links` — pagination and filters `transaction_id`,
  `order_id`, `status`, `provider`.
- `GET /api/payment-links/{id}` — detail (`404` when missing).
- `POST /api/payment-links/{id}/sync` — refresh from provider; a paid link with
  a captured payment verifies the payment and updates transactions.
- `POST /api/payment-links/{id}/cancel` — cancel an open link (`409` when not
  open, `502` provider error).

## Payment synchronization

`backend/app/services/razorpay_sync_service.py`:

- Provider status mapping: `captured` → succeeded, `failed` → failed,
  `authorized`/`created` → pending, `refunded` → refunded. Any other status is
  skipped with an error. Only `captured` counts as a verified success.
- Before changing a transaction, amount, currency and `order_id` from the
  provider must match local data (`422` otherwise).
- Status changes go through the same state machine as every other path. A
  failed attempt cannot become succeeded (`409`); a retry is a new payment
  attempt on the same `order_id`.
- Verified new payments are created with `source = razorpay_test`,
  `is_synthetic = false`. A new attempt on an order with existing attempts is
  placed after them in time ordering even when provider timestamps are only
  second-precision.
- A verified success stops open recovery workflows through the Phase 5 hook.
- Every applied sync writes a `razorpay_payment_synced` audit log. Full sync
  writes a `razorpay_sync_completed` summary audit row.
- Mock mode changes no payment status and writes `razorpay_sync_skipped`.

Endpoints:
- `POST /api/payments/{transaction_id}/sync` — retrieve one payment from
  Razorpay and verify its status. Returns `mode`, `provider`, `verified`,
  `applied`, `provider_status`, `previous_status`, `new_status`, `changed`,
  `success_verified` and `message`. Errors: `404` transaction/payment missing,
  `409` state conflict, `422` data mismatch or mock data, `502` provider error.
- `POST /api/payments/sync` — full sync of recent payments. Body (all optional):
  `from_ts`, `to_ts` (Unix seconds, default last 7 days), `count` (1–100,
  default 100), `skip` (default 0). Returns `fetched`, `created`, `updated`,
  `unchanged`, `skipped`, `errors` and `results`.

## Webhooks

Existing payment events (`payment.failed`, `payment.authorized`,
`payment.captured`, `order.paid`) keep the Phase 2 behavior.

New payment link events:
- `payment_link.paid` — updates the local link to `paid` and, when the event
  includes the captured payment entity, creates or verifies the payment
  transaction. A verified success also stops open recovery workflows.
- `payment_link.cancelled` and `payment_link.expired` — update local link
  status and timestamps only; no transaction status change.

Signature and idempotency behave the same as Phase 2:
- When `RAZORPAY_WEBHOOK_SECRET` is set, `X-Razorpay-Signature` must match the
  HMAC-SHA256 of the raw body (`401` otherwise). Verified events use provider
  `razorpay` and `razorpay_test` transactions.
- Without the secret, events use the labelled `razorpay_mock` path and are not
  authenticated. Never present these as verified Razorpay events.
- Duplicate events are ignored through the unique
  `(provider, provider_event_id)` claim in `webhook_events`.
- Responses add `payment_link_id` for payment link events.

## Limitations

- No real Razorpay Test Mode request was executed on this machine because no
  Test Mode keys are configured. The real client is tested with an injected
  HTTP transport and the API services with a fake provider client.
- Mock payment links live in process memory. A mock link created before a
  server restart cannot be fetched or cancelled through the mock provider after
  the restart; the API returns a clear error.
- PostgreSQL live verification is still not available; migration
  `0006_payment_links` compiles offline for PostgreSQL and was applied on
  SQLite.
- No authentication yet; state-changing endpoints must be protected before
  production.
