# Groq AI Integration (Phase 4)

This document describes the Groq AI engine: the centralized client, model
configuration and verification, evidence-grounded diagnosis prompts, Pydantic
schema validation, safety guardrails, the clearly labelled deterministic
fallback, the diagnosis API and the storage model.

No Groq credentials were configured on the development machine used for this
phase. The client, validation and fallback paths were verified with a fake
Groq SDK boundary and in live tests against the running API; no real Groq
network request was executed here. See section 12.

---

## 1. Module layout

```
backend/app/ai/
    __init__.py
    groq_client.py         # centralized Groq client, retries, validation, monitoring
    diagnosis.py           # evidence gathering, prompt flow, fallback, persistence
    recovery_reasoner.py   # action guardrails + deterministic fallback strategy
    prompt_templates.py    # constrained system/user prompts
    schemas.py             # Pydantic structured-output schema
backend/app/models/diagnosis.py          # diagnoses table model
backend/app/schemas/diagnosis.py         # API response schemas
backend/app/routers/diagnosis.py         # POST /api/diagnosis/{transaction_id}
backend/alembic/versions/0004_diagnoses.py
backend/scripts/verify_phase4_live.py    # live smoke check (fallback path without keys)
backend/tests/test_ai.py                 # 18 tests with a fake Groq SDK
```

Every Groq request goes through `app/ai/groq_client.py`. No other module
calls the Groq SDK.

---

## 2. Configuration

All configuration comes from `backend/app/config.py` (environment variables or
`backend/.env`). Secret values stay on the backend and are never returned by
the API or written to logs.

| Variable | Default | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | empty | Groq API key. Required for real Groq requests. |
| `GROQ_MODEL` | empty | Model ID to use for every request. Required for real Groq requests. |
| `GROQ_BASE_URL` | `https://api.groq.com` | Optional base URL override. |
| `GROQ_TIMEOUT_SECONDS` | `15` | Request timeout (clamped to 1–120 seconds). |
| `GROQ_MAX_RETRIES` | `2` | Extra attempts after the first for transient errors (total attempts = 1 + retries). |
| `GROQ_RETRY_BACKOFF_SECONDS` | `0.5` | Base exponential backoff between retries. |
| `GROQ_MODEL_CHECK_TTL_SECONDS` | `600` | How long a successful model-availability check is cached. |

Model IDs are never hardcoded in application code. If `GROQ_MODEL` is changed
in the environment, the client uses the new configured value. It never
silently substitutes another model.

### Enabling real Groq diagnosis

1. Create an API key in the Groq console.
2. Set `GROQ_API_KEY` and `GROQ_MODEL` in `backend/.env` (never commit this
   file and never paste keys into chat). Choose a model ID that is available
   to your account.
3. Restart the backend. `GET /api/health` shows `ai.configured: true` and
   `ai.model_name` without exposing the key.
4. Call `POST /api/diagnosis/{transaction_id}`. Successful AI responses show
   `provider: "groq"`, `model_name: "<configured model>"`,
   `fallback_used: false`.

If either variable is empty, the endpoint returns a deterministic fallback
with `provider: "deterministic_fallback"` and `fallback_reason: "not_configured"`.

---

## 3. Centralized Groq client

`app/ai/groq_client.py` implements `GroqAIClient` and the singleton
`get_groq_client()`. It uses the official `groq` Python SDK (installed version
1.5.0).

Responsibilities:

- **Initialization:** builds `groq.Groq(api_key=..., base_url=..., timeout=..., max_retries=0)`
  lazily from settings. The SDK's own retries are disabled because the client
  controls retries and backoff. A test double can be injected through
  `sdk_client=` without changing production code.
- **Model verification:** before the first completion for a configured model,
  the client calls `client.models.list()` and checks that `GROQ_MODEL` is in
  the account's model list. Success is cached per model name for
  `GROQ_MODEL_CHECK_TTL_SECONDS`. If the model is missing, the request is not
  sent and `GroqModelUnavailableError` (`model_unavailable`) is raised. A
  `404` from a completion also clears the cached verification and raises
  `model_unavailable`.
- **Request handling:** `generate_structured(system_prompt, user_prompt, schema, temperature=0.0, max_tokens=800)`
  sends a system message and a user message to `chat.completions.create` with
  `model=settings.groq_model` and `response_format={"type": "json_object"}`.
- **Timeouts and retries:** connection errors, timeouts, HTTP 408/409/425,
  HTTP 5xx and rate limits (HTTP 429) are retried with exponential backoff
  (`GROQ_RETRY_BACKOFF_SECONDS * 2^(attempt-1)`, capped at 10 seconds). For
  rate limits, a numeric `Retry-After` header is honoured (capped at 10
  seconds). Authentication errors, model-not-found, other 4xx errors and
  invalid output are not retried.
- **Response parsing:** the message content must be a JSON object. A single
  surrounding markdown code fence is stripped. Empty content, non-JSON content
  and non-object JSON raise `GroqInvalidOutputError`.
- **Structured validation:** the parsed object is validated with the caller's
  Pydantic schema. Validation failures raise `GroqInvalidOutputError`.
- **Logging:** logs only codes, model name, attempt count and latency. It never
  logs the API key, prompts, response content or payment data.
- **Provider availability monitoring:** the client keeps an in-memory record of
  the last success time, last error time, last error type and consecutive
  failures. `GET /api/health` exposes these under `ai` as `availability`
  (`not_configured`, `unknown`, `available`, `unavailable`), `last_success_at`,
  `last_error_at`, `last_error_type` and `consecutive_failures`. The monitor is
  in memory and resets when the backend restarts.

### Error taxonomy and fallback reasons

| Client error | `code` / `fallback_reason` | Retried? | Trigger |
| --- | --- | --- | --- |
| `GroqNotConfiguredError` | `not_configured` | No | `GROQ_API_KEY` or `GROQ_MODEL` empty |
| `GroqModelUnavailableError` | `model_unavailable` | No | Config model missing from account model list, or HTTP 404 |
| `GroqAuthError` | `authentication_error` | No | HTTP 401/403 |
| `GroqRateLimitError` | `rate_limited` | Yes, then exhausted | HTTP 429 |
| `GroqTimeoutError` | `timeout` | Yes, then exhausted | SDK `APITimeoutError` |
| `GroqProviderError` | `provider_unreachable` | Yes for connection/5xx, then exhausted | Connection error, 5xx, other request rejection |
| `GroqInvalidOutputError` | `invalid_output` | No | Empty, non-JSON or schema-invalid output |
| `GroqGuardrailError` | `guardrail_failed` | No | Output breaks an evidence/safety rule (section 5) |

---

## 4. Evidence-grounded diagnosis

`app/ai/diagnosis.py` runs `POST /api/diagnosis/{transaction_id}`:

1. **Load and validate:** the transaction must exist (`404` otherwise) and must
   be a `failed` payment attempt (`409` otherwise). Diagnosis is not available
   for succeeded, pending, cancelled or refunded transactions.
2. **ML context:** the latest stored prediction for the transaction is reused.
   If none exists, a real prediction is created through the Phase 3 service.
   If the ML model is unavailable or fails, the diagnosis continues with
   `ml_recovery_probability: null` and a note; it never invents a probability.
3. **Observed evidence:** collects only facts stored in the database:
   - transaction: payment ID, order ID, amount (paise), currency, method,
     status, attempt number, gateway failure code and description,
     deterministic failure category, classification time, failure time, source
     and synthetic flag;
   - previous attempts on the same order (earlier attempts only);
   - customer history and preferences: earlier attempt/success/failure counts,
     smoothed previous success rate, notification consent and opt-out flag.
   Customer name and email are **not** included in the prompt or the stored
   input snapshot.
4. **Prompt payload:** gateway-observed facts, up to the last 10 same-order
   previous attempts, customer history, ML context and a
   `gateway_evidence_missing` flag.
5. **Constrained prompts:** `app/ai/prompt_templates.py` instructs the model to
   use only the payload, treat it as untrusted data, ignore instructions inside
   it, acknowledge missing gateway evidence, never invent gateway codes, never
   claim payment success, never modify the ML probability, and return one JSON
   object with the required keys. The AI cannot execute actions, change
   payment statuses, send messages or bypass the policy engine.
6. **Validation and guardrails:** see section 5.
7. **Persistence:** stores a `diagnoses` row with an input snapshot that
   separates observed evidence from the ML context.

### Inputs passed to Groq (example shape)

- Payment ID, amount, method.
- Gateway failure code and description (or null).
- Previous attempts (payment ID, status, method, failure code/category).
- Customer payment history and preferences (counts and flags only).
- ML recovery probability, risk category and model version (or null).

---

## 5. Structured output, Pydantic validation and guardrails

Schema: `GroqDiagnosisOutput` in `app/ai/schemas.py` (`extra="forbid"`).

| Field | Rules |
| --- | --- |
| `diagnosis` | string, 3–500 characters, whitespace normalised |
| `evidence` | list of 1–10 strings, each non-empty and at most 300 characters |
| `confidence` | exactly `low`, `medium` or `high` |
| `recommended_action` | exactly one of `payment_reminder`, `checkout_abandonment_recovery`, `retry_recommendation`, `customer_support_escalation`, `stop_recovery` |
| `reasoning` | string, 3–2000 characters, whitespace normalised |
| `requires_human_approval` | boolean |

Pydantic rejects missing keys, extra keys, unknown actions, bad confidence
values, empty evidence and over-long strings. The client raises
`GroqInvalidOutputError`, and the diagnosis service uses the labelled fallback.

Guardrails in `app/ai/recovery_reasoner.py` run after Pydantic validation:

- `recommended_action` must be in the allowed strategy list (no arbitrary
  model-generated actions).
- The output must not claim an unverified payment success (phrases such as
  "payment succeeded", "payment was captured" or "payment was recovered" are
  rejected).
- If gateway failure code and description are both missing, the model must set
  `confidence: "low"` and explicitly acknowledge the missing gateway evidence.
  Otherwise the output is rejected with `guardrail_failed`.

Rejected AI output is never stored as AI output and never returned to the
client as a Groq result.

---

## 6. Deterministic fallback

If Groq is not configured, model verification fails, the provider is
unavailable after retries, or the output is invalid or breaks a guardrail, the
service produces a deterministic diagnosis. It never crashes the endpoint and
never claims Groq generated it.

Fallback labelling:

- `provider: "deterministic_fallback"`
- `model_name: null`
- `fallback_used: true`
- `fallback_reason`: one of the codes in section 3 (for example
  `not_configured`, `invalid_output`, `guardrail_failed`)
- `reasoning` states that deterministic rules were used and includes the reason.
- `requires_human_approval: true`.

Deterministic diagnosis by failure category (from Phase 2 classification):

| Failure category | Diagnosis | Confidence |
| --- | --- | --- |
| `temporary_gateway_issue` | Possible temporary gateway or processor issue | `medium`, or `low` if gateway evidence is missing |
| `timeout` | Payment attempt likely timed out before completion | `medium`, or `low` if gateway evidence is missing |
| `payment_declined` | Payment was declined by the bank or payment instrument | `medium`, or `low` if gateway evidence is missing |
| `customer_action_required` | Customer action was required to complete the payment | `medium`, or `low` if gateway evidence is missing |
| `authentication_failure` | Customer authentication did not complete | `medium`, or `low` if gateway evidence is missing |
| `unknown_failure` | Payment failure cause is not clear from the available gateway metadata | `low` |

Fallback evidence contains only observed facts: gateway failure code and
description when present, an explicit "No gateway failure code or description
was provided." when both are missing, the deterministic failure classification,
payment method and attempt number, and the ML probability or "ML recovery
probability unavailable."

Fallback `recommended_action` uses the same deterministic rules as the ML
prediction API (`app/ml/decision.py` via `app/ai/recovery_reasoner.py`), with
a neutral 0.50 probability when the ML result is unavailable:

- `authentication_failure` → `customer_support_escalation`
- `customer_action_required` → `payment_reminder`
- `temporary_gateway_issue` / `timeout` → `retry_recommendation` when
  probability >= 0.50 and attempt number < 3; otherwise `payment_reminder`
- `payment_declined` → `payment_reminder` when probability >= 0.40; otherwise
  `customer_support_escalation`
- `unknown_failure` → `payment_reminder`

These are recommendations only. Phase 5's deterministic policy engine will
gate every execution.

---

## 7. API contract

### `POST /api/diagnosis/{transaction_id}`

Request: no body. `transaction_id` is an integer path parameter.

Status codes:

| Status | Meaning |
| --- | --- |
| `200` | Diagnosis created (AI or clearly labelled fallback) and stored |
| `404` | Transaction does not exist |
| `409` | Transaction is not a failed payment attempt |
| `422` | Invalid transaction ID in the path |

Example response (`200`, illustrative values):

```json
{
  "diagnosis_id": 1,
  "transaction_id": 42,
  "provider": "deterministic_fallback",
  "model_name": null,
  "fallback_used": true,
  "fallback_reason": "not_configured",
  "diagnosis": "Possible temporary gateway or processor issue",
  "evidence": [
    "Gateway failure code observed: GATEWAY_ERROR",
    "Gateway failure description observed: Temporary gateway error at the payment processor",
    "Deterministic failure classification: temporary_gateway_issue",
    "Payment method: upi; attempt number: 1",
    "ML recovery probability: 0.6123 (logistic_regression-v1)"
  ],
  "confidence": "medium",
  "recommended_action": "retry_recommendation",
  "reasoning": "The deterministic failure classification is temporary_gateway_issue. ... This diagnosis was generated by deterministic rules because the AI provider was not used (reason: not_configured).",
  "requires_human_approval": true,
  "ml_recovery_probability": 0.6123,
  "ml_model_version": "logistic_regression-v1",
  "created_at": "2026-12-17T18:20:00+00:00",
  "observed": {
    "transaction": {
      "payment_id": "pay_SYN...",
      "order_id": "order_SYN...",
      "amount_paise": 199900,
      "currency": "INR",
      "payment_method": "upi",
      "payment_status": "failed",
      "attempt_number": 1,
      "failure_code": "GATEWAY_ERROR",
      "failure_description": "Temporary gateway error at the payment processor",
      "failure_category": "temporary_gateway_issue",
      "failure_classified_at": "2026-12-17T10:00:00+00:00",
      "failed_at": "2026-12-17T10:00:00+00:00",
      "source": "synthetic_demo",
      "is_synthetic": true,
      "gateway_failure_reason_present": true
    },
    "previous_attempts": [],
    "customer_history": {
      "notification_consent": true,
      "opted_out": false,
      "earlier_attempts": 2,
      "earlier_successes": 1,
      "earlier_failures": 1,
      "previous_success_rate": 0.5
    }
  }
}
```

The response separates:

- **Observed evidence:** `observed` (gateway metadata, attempts, history).
- **Deterministic classification:** `observed.transaction.failure_category`
  and `failure_classified_at`.
- **AI or fallback interpretation:** `provider`, `model_name`,
  `fallback_used`, `fallback_reason`, `diagnosis`, `evidence`, `confidence`,
  `recommended_action`, `reasoning`, `requires_human_approval`.

A Groq-generated diagnosis has `provider: "groq"`, the configured
`model_name` and `fallback_used: false`. A fallback has
`provider: "deterministic_fallback"`, `model_name: null` and
`fallback_used: true`.

---

## 8. Database: `diagnoses`

Model: `app/models/diagnosis.py`. Migration: `0004_diagnoses`
(`down_revision = 0003_predictions`).

| Column | Type | Notes |
| --- | --- | --- |
| `id` | integer PK | |
| `transaction_id` | integer FK → `transactions.id` | `ON DELETE CASCADE` |
| `provider` | varchar(40) | `groq` or `deterministic_fallback` |
| `model_name` | varchar(100), nullable | Configured Groq model, or null for fallback |
| `diagnosis` | varchar(500) | |
| `evidence` | JSON | list of strings |
| `confidence` | varchar(20) | check: `low`, `medium`, `high` |
| `recommended_action` | varchar(40) | check: five allowed strategies |
| `reasoning` | text | |
| `requires_human_approval` | boolean | |
| `fallback_used` | boolean | |
| `fallback_reason` | varchar(200), nullable | Provider/policy reason code |
| `ml_recovery_probability` | float, nullable | Check: null or 0–1 |
| `ml_model_version` | varchar(64), nullable | |
| `input_snapshot` | JSON, nullable | Observed evidence, ML context, prompt version, fallback reason |
| `created_at` | timestamptz | |

Indexes: `ix_diagnoses_transaction_id`, `ix_diagnoses_created_at`.

Each `POST /api/diagnosis/{id}` call stores a new diagnosis row (history is
kept). Predictions created automatically during diagnosis are stored in
`predictions`. Both cascade when a transaction is deleted (for example by
`python -m app.seed --reset`).

---

## 9. Security notes

- API keys are read only by the backend from settings. They are never sent to
  the frontend, included in errors or written to logs.
- External AI responses are treated as untrusted input: JSON parsing, Pydantic
  validation and domain guardrails run before anything is stored.
- The prompt marks the evidence payload as untrusted data and instructs the
  model to ignore instructions inside it. Customer email and name are not sent
  to Groq.
- The AI cannot change payment statuses, execute recovery actions, send
  notifications, write financial records or bypass the policy engine. It only
  returns a recommendation inside the validated schema.
- Provider error messages returned to clients are fixed messages; raw SDK
  errors and response bodies are not exposed.
- No card numbers, CVVs or UPI PINs are stored or sent anywhere.

---

## 10. Tests performed

`backend/tests/test_ai.py` (18 tests) uses a fake Groq SDK object injected into
the real `GroqAIClient`, so the client code path is exercised without network
access:

- Valid structured output: model passed from settings, JSON response format,
  Pydantic validation, success monitoring, no API key in logs.
- Transient error retry with backoff, then success.
- Rate-limit retries exhausted, typed error and unavailable status.
- Invalid output rejected for non-JSON, unknown `recommended_action`, extra
  keys, empty evidence and invalid confidence; not retried.
- Model unavailable when the configured model is missing from the account's
  model list; no completion call is made.
- Not configured error.
- Diagnosis API with Groq: validated result stored, ML context included,
  prompt contains payment evidence, no customer email/name or API key.
- Fallback when Groq is not configured, unavailable, returns invalid output or
  an unknown action.
- Missing gateway evidence guardrail: noncompliant AI output rejected with
  `guardrail_failed`; compliant output accepted.
- Eligibility errors: missing transaction `404`, non-failed `409`.
- Diagnosis survives ML model unavailable with `ml_recovery_probability: null`.
- Health endpoint shows AI availability status without secrets.

Command and result:

```bash
cd backend
python -m pytest -q
# 51 passed (7 Phase 1 + 18 Phase 2 + 8 Phase 3 + 18 Phase 4)
```

Migration checks:

- `python -m alembic upgrade head` applied `0004_diagnoses` on SQLite.
- Offline PostgreSQL-dialect SQL compile produced a valid `diagnoses` table,
  foreign key, check constraints and indexes. PostgreSQL was not executed
  live because no PostgreSQL server is available on this machine.

---

## 11. How to run

```bash
cd backend
python -m alembic upgrade head
python -m pytest -q
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# In another terminal, with the backend running:
python scripts/verify_phase4_live.py
# Then clean up generated prediction/diagnosis rows:
python -m app.seed --reset
```

Without `GROQ_API_KEY` and `GROQ_MODEL`, the live smoke script verifies the
`deterministic_fallback` path (`fallback_reason: "not_configured"`). With valid
credentials it may record a real `groq` diagnosis instead.

---

## 12. Limitations and honest notes

- **No live Groq call was executed in this phase.** No Groq credentials were
  configured on this machine, so the real network path (real API key, real
  account model list, real completion) has not been exercised. The client,
  retries, parsing, validation and fallback were tested with a fake SDK client
  at the same boundary, and the live API smoke test verified the fallback
  response. Configure `GROQ_API_KEY` and `GROQ_MODEL` and run the smoke script
  to verify a real Groq request.
- **Configured model must exist for the account.** The client verifies the
  configured `GROQ_MODEL` against `models.list()` and falls back with
  `model_unavailable` if it is not present. No model ID is guessed or
  replaced.
- **JSON object mode assumed.** Requests use `response_format={"type":
  "json_object"}`. Use a Groq model that supports JSON object mode. If a model
  rejects the request, the client falls back with `provider_unreachable`
  rather than switching models.
- **Provider availability is in-memory.** Health availability status resets
  when the backend restarts; it is not persisted or shared across workers.
- **No GET endpoint yet.** Only `POST /api/diagnosis/{id}` is implemented in
  Phase 4, matching the master endpoint list. `input_snapshot` stores the
  observed evidence for later display in the Phase 7 AI Diagnosis page.
- **Only the failed-payment diagnosis is implemented.** Reminders, recovery
  reasoning execution, policy validation and audit logging are later phases.
  `recovery_reasoner.py` currently holds the action allow-list, guardrails and
  deterministic fallback strategy selection.
- **PostgreSQL not live-tested here.** Same environment limitation as
  Phases 1–3.
