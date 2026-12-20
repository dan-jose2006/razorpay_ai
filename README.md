# RecoverAI

**Agentic payment recovery and revenue intelligence for Razorpay.**

RecoverAI finds failed payments and abandoned checkouts, predicts which ones can be recovered, explains why each payment failed, and runs policy-checked recovery actions with a verifiable audit trail.

Built for the **Razorpay AI Buildathon — Track 3: AI Revenue Recovery**.

![RecoverAI landing page](docs/screenshots/landing.png)

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white" />
  <img alt="React" src="https://img.shields.io/badge/React-18%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black" />
  <img alt="SQLAlchemy" src="https://img.shields.io/badge/SQLAlchemy-2.x-D71F00" />
  <img alt="Razorpay Test Mode" src="https://img.shields.io/badge/Razorpay-Test%20Mode-0C2451?logo=razorpay&logoColor=white" />
  <img alt="Groq" src="https://img.shields.io/badge/AI-Groq%20%2B%20deterministic%20fallback-F55036" />
</p>

---

## Contents

- [What RecoverAI does](#what-recoverai-does)
- [Screenshots](#screenshots)
- [Feature highlights](#feature-highlights)
- [How it works](#how-it-works)
- [Razorpay Test Mode end to end](#razorpay-test-mode-end-to-end)
- [Tech stack](#tech-stack)
- [Repository layout](#repository-layout)
- [Quick start](#quick-start)
- [Environment variables](#environment-variables)
- [API overview](#api-overview)
- [Demo walkthrough](#demo-walkthrough)
- [Tests and verification](#tests-and-verification)
- [Security and honest notes](#security-and-honest-notes)
- [Documentation](#documentation)

---

## What RecoverAI does

Most payment recovery tools stop at sending a reminder. RecoverAI closes the loop:

1. **Detect** failed payments and abandoned checkouts from real payment events, CSV imports, or clearly labelled synthetic demo data.
2. **Diagnose** the failure with gateway evidence and a Groq-backed explanation, with a labelled deterministic fallback when Groq is unavailable.
3. **Predict** recovery likelihood with a trained scikit-learn model that uses only information available at the time of failure.
4. **Decide** the recovery action through a deterministic policy engine: consent, opt-out, retry limits, contact caps, quiet hours, spend limits, duplicate checks and human approval.
5. **Execute** the approved action through a simulated notification adapter or a Razorpay Test Mode Payment Link.
6. **Verify** recovery only when a captured payment is confirmed, then attribute the revenue and stop open workflows.
7. **Audit** every recommendation, policy decision, approval, execution, webhook and reconciliation in a hash-chained audit log.

Every synthetic record is marked `is_synthetic` / **Synthetic Demo**. Every simulated action is marked **Simulated**. A payment is never counted as recovered just because a message was sent.

---

## Screenshots

### Overview dashboard

Revenue metrics computed from order-level data in integer paise: verified recovered revenue, revenue at risk, windowed recovery rate, total attempts, active workflows, trends and payment-method mix.

![Overview dashboard](docs/screenshots/overview.png)

### Transactions

Search, filter, sort and inspect every payment attempt. The drawer shows order history, failure evidence, ML scoring, AI diagnosis, recovery actions, payment links and a live-updating order timeline.

![Transactions page](docs/screenshots/transactions.png)

### AI Diagnosis

Evidence-grounded diagnosis with the configured Groq model, validated output, guardrails and a clearly labelled deterministic fallback. The right panel shows model version, recovery probability, risk category and recommended strategy.

![AI Diagnosis page](docs/screenshots/diagnosis.png)

### Recovery Centre

Human-in-the-loop approval queue with policy gates, execution history, verified recoveries and payment link status. Approving an action in Razorpay Test Mode creates a real `rzp_test_` Payment Link.

![Recovery Centre](docs/screenshots/recovery.png)

### Batch Run & Scenarios

Run bounded batch simulations with a 10% holdout group, compare treated and holdout recovery rates with confidence intervals, inspect stopping rules, export CSV and download a one-click PDF executive summary. The page also hosts scenario views for degradation detection, checkout abandonment and simulated voice recovery.

![Batch Run and Scenarios](docs/screenshots/batch.png)

### Audit Centre

An immutable, hash-chained ledger of payment events, AI recommendations, policy checks, approvals, executions, webhooks and reconciliations. Includes filters, CSV export and chain verification.

![Audit Centre](docs/screenshots/audit.png)

### Analytics

Recovery trends, failure analysis, payment-method volume, revenue at risk versus verified recovered, and the saved ML evaluation metadata.

![Analytics page](docs/screenshots/analytics.png)

### Agent Control

Pause/resume kill switch for the recovery agent, pending approvals, blocked actions, execution history and recent decisions. Pause/resume is restricted to Admin when RBAC is enabled.

![Agent Control](docs/screenshots/agent.png)

> Screenshots show the local app with **Razorpay Test Mode** enabled and synthetic demo data. The header exposes database, mode and API status only, never secrets.

---

## Feature highlights

### Payment intelligence and ingestion
- Transaction CRUD with a strict status state machine and deterministic failure classification.
- CSV import with preview mode, row-level validation, normalization and duplicate detection.
- Razorpay webhook ingestion with HMAC-SHA256 signature verification and atomic, unique event-id deduplication.
- Order-level metrics so repeated attempts on the same order are never double counted.

### ML recovery scoring
- Synthetic dataset of 7,500 failed-payment observations generated by a reproducible process.
- Leakage-safe features computed only from information available before the failure outcome.
- Logistic Regression, Random Forest and Histogram Gradient Boosting compared with a chronological holdout and 5-fold `TimeSeriesSplit` cross-validation. Selection uses PR-AUC, not accuracy.
- Selected model: `logistic_regression-v1` with test PR-AUC 0.7550, ROC-AUC 0.7533, Brier 0.2005 and calibration ECE 0.0506.
- Saved with Joblib; predictions are persisted with a feature snapshot.

### Evidence-grounded AI diagnosis
- Groq client verifies the configured model against the account model list and never silently switches models.
- Structured Pydantic output with guardrails that reject unsupported claims, such as claiming a payment succeeded when gateway evidence does not show it.
- Customer name and email are not sent to Groq.
- When Groq is not configured or fails validation, the response is stored as `deterministic_fallback` with a reason code. It never claims Groq produced it.

### Policy-gated recovery agent
- Five recovery strategies selected from diagnosis, ML context and deterministic rules.
- Policy checks run at recommendation, approval and execution time.
- Blocks paid orders, cancelled or refunded orders, opted-out or non-consenting customers, duplicates, retry limits, reminder limits, contact-frequency caps, quiet hours, spend caps and kill-switch rules.
- Customer-facing actions require human approval.
- Simulated notification adapter sends a personalized message with a test payment link and records delivery metadata.

### Checkout abandonment recovery
- Signed HMAC checkout events: `checkout.opened`, `checkout.method_selected`, `checkout.dropped`.
- Intent scoring, drop-reason categories and fallback rail recommendation.
- Delayed payment link (default +15 minutes), quiet-hours deferral, deterministic 10% holdout assignment and attribution on confirmed payment only.

### Live payment degradation detector
- Rolling-window anomaly detection compared with a 24-hour trailing baseline using a two-proportion z-test.
- Hysteresis prevents alert flapping.
- While active, affected failed payments switch to `retry_recommendation` through an alternate payment rail.
- Audit entries for alert creation, strategy switch and clear.
- Operator-only demo injection button adds clearly labelled simulated traffic.

### Hinglish voice recovery — 100% simulated
- Templates in English, Hindi and Hinglish with mandatory identity/purpose disclosure, opt-out instruction and no pressure language.
- 08:00–19:00 IST call window, maximum attempts per order, frequency caps and approval rules.
- Browser SpeechSynthesis preview, transcript log, Promise-to-Pay tracker and opt-out propagation.
- Speed/urgency words and threats are rejected by script guardrails.

### Razorpay Test Mode Payment Links and webhooks
- On approval, creates a real Test Mode Payment Link and stores it against the recovery action.
- Order Timeline exposes the link URL, provider, status and a 5-second polling refresh.
- Signed webhooks verify `X-Razorpay-Signature` against the raw request body and bind events to the local order through the link `reference_id` / `recoverai_order_id` note.
- Only a captured payment is treated as a verified recovery.
- If a paid link needs manual reconciliation, `POST /api/payment-links/{id}/sync` uses the same sync path and is labelled **Reconciliation** in the audit log and UI — never as a signed webhook.

### Batch simulation, holdout proof and PDF
- Bounded batch runs with a deterministic holdout group.
- Treated versus holdout recovery rates with Wilson/Newcombe-Wilson confidence intervals, incremental lift, net recovered, cost per recovered rupee and contacts per recovery.
- Stopping-rule breakdown, audit-chain verification and a dependency-free PDF executive summary.

### RBAC, kill switch and audit chain
- `AUTH_ENABLED=true` with `API_KEYS=token:role:actor` supports `viewer < operator < admin`.
- Operators can view, approve and execute recovery actions. Admins can pause/resume the agent, change runtime policy and override degradation.
- Actor id and role are recorded in audit metadata.
- Audit entries are linked with a SHA-256 hash chain and can be verified through the API or the Audit Centre.
- Runtime policy overrides persist in `policy_settings`; secret or unknown fields are rejected.

---

## How it works

```mermaid
flowchart LR
    subgraph Sources
        A[Razorpay webhooks]
        B[CSV import / API]
        C[Synthetic demo data]
    end

    A --> D[Payment event processor]
    B --> D
    C --> D

    D --> E[(Transactions & Customers)]
    E --> F[ML recovery scoring]
    E --> G[Groq diagnosis + guardrails]
    F --> H[Strategy selector]
    G --> H
    H --> I{Policy engine}
    I -- blocked --> J[Audit log<br/>hash chain]
    I -- approval required --> K[Recovery Centre]
    K -- approve --> L[Execute action]
    L --> M[Payment Link / simulated message]
    M --> N[Order Timeline]
    A --> N
    N -- captured payment --> O[Verified recovery]
    O --> J
    O --> P[Stop open workflows]
    P --> J
```

### Recovery pipeline

| Stage | What happens | Where it lives |
| --- | --- | --- |
| Detect | Webhook, API, CSV or seed creates a payment attempt with failure classification | `backend/app/routers`, `backend/app/services` |
| Diagnose | Point-in-time features, ML probability, gateway evidence, Groq diagnosis with fallback | `backend/app/ml`, `backend/app/ai` |
| Decide | Strategy selection and deterministic policy evaluation | `backend/app/services/strategy_selector.py`, `recovery_policy.py` |
| Execute | Approved action runs through simulated notification or Test Mode link | `backend/app/services` |
| Verify | Provider status, webhook signature, link binding and sync reconciliation | `backend/app/integrations/razorpay`, `razorpay_sync_service.py` |
| Audit | Every step appends a hash-chained audit entry with actor and policy result | `backend/app/services/audit_service.py` |

---

## Razorpay Test Mode end to end

1. Put **test** keys and a webhook secret in gitignored `backend/.env`:
   `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`. Keep `RAZORPAY_TEST_MODE=true`; live keys are blocked in this mode.
2. Restart the backend and confirm the header shows **Mode: Razorpay Test**.
3. Expose the backend with one tunnel process, for example `ngrok http 8000` or `cloudflared tunnel --url http://127.0.0.1:8000`, and write the public URL to `tunnel_url.txt` (gitignored).
4. Add this webhook URL in Razorpay Dashboard → Settings → Webhooks:
   `https://<tunnel-host>/api/webhooks/razorpay`
   Use the same secret as `RAZORPAY_WEBHOOK_SECRET` and subscribe to `payment_link.paid`, `payment_link.cancelled`, `payment_link.expired`, `payment.captured`, `payment.failed`, `payment.authorized` and `order.paid`.
5. Run the read-only preflight check:

   ```bash
   python scripts/preflight.py
   ```

   It reports mode, key/secret presence (never values), auth status, tunnel URL and reachability, last webhook events, audit chain status and approved actions with unpaid real links.
6. Approve an action in **Recovery Centre**. A real `rzp_test_` Payment Link is created and shown in **Transactions → Order Timeline**.
7. Pay the link with Razorpay test payment details (for example test card `4111 1111 1111 1111`, any future expiry, CVV `123`, OTP shown on the test page).
8. The signed webhook verifies the HMAC, deduplicates the event id, resolves the local order from the link binding, marks the order **Verified Recovered**, attributes any checkout session and stops open workflows. The Order Timeline, Transactions and Overview pages refresh within 5 seconds.

If no webhook arrives, check the Razorpay Dashboard delivery logs. When a link is paid on Razorpay but not reflected locally, reconcile it with `POST /api/payment-links/{id}/sync` using an Operator or Admin key. The app labels that path **Reconciliation** in the audit trail and in the Order Timeline.

---

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend API | Python 3.11+, FastAPI, Pydantic v2, Uvicorn |
| Data | SQLAlchemy 2, Alembic migrations, SQLite (local default) or PostgreSQL 16 via Docker Compose |
| Machine learning | scikit-learn, pandas, NumPy, Joblib, Matplotlib |
| AI diagnosis | Groq Python SDK with structured output validation and deterministic fallback |
| Payments | Razorpay Test Mode REST API, Payment Links, HMAC-SHA256 webhooks |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, Recharts, Lucide icons, Axios, Framer Motion |
| Testing | Pytest with isolated SQLite databases and injected provider/SDK fakes |
| Deployment helper | Docker Compose for PostgreSQL + backend; Vite dev server or static build for frontend |

---

## Repository layout

```text
.
├── backend/
│   ├── alembic/                  # Migrations 0001–0011
│   ├── app/
│   │   ├── main.py               # FastAPI app, CORS, lifespan
│   │   ├── config.py             # Centralized settings (secrets stay in .env)
│   │   ├── models/               # SQLAlchemy models
│   │   ├── schemas/              # Pydantic request/response models
│   │   ├── routers/              # health, dashboard, transactions, orders, webhooks,
│   │   │                         # predictions, diagnosis, recovery, agent, batch,
│   │   │                         # checkout, degradation, voice, audit, analytics, settings
│   │   ├── ml/                   # dataset, features, pipelines, training, predictor, checkout scorer
│   │   ├── ai/                   # Groq client, prompts, diagnosis, guardrails
│   │   ├── services/             # metrics, policy, strategy, notification, voice,
│   │   │                         # degradation, payment links, Razorpay sync, audit chain
│   │   ├── integrations/razorpay/# client adapters, signature verification, webhook service
│   │   └── seed.py               # Reproducible synthetic demo data
│   ├── scripts/                  # Live verification scripts
│   ├── tests/                    # 129 Pytest tests
│   ├── run_batch.py              # CLI batch run with holdout proof and audit verification
│   ├── requirements.txt
│   ├── .env.example
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── components/           # Layout, Sidebar, AuthGate, OrderTimelineDrawer, UI primitives
│   │   ├── pages/                # Landing, Overview, Transactions, Diagnosis, Recovery,
│   │   │                         # Batch, Agent, Analytics, Audit, Settings
│   │   ├── lib/                  # API client and formatters
│   │   ├── types.ts
│   │   └── App.tsx
│   ├── package.json
│   └── vite.config.ts
├── docs/                         # Deep-dive docs and screenshots
├── scripts/preflight.py          # Read-only live demo diagnostics
├── docker-compose.yml            # PostgreSQL 16 + backend
├── DEMO_SCRIPT.md                # 5-minute recording walkthrough
├── SECURITY.md
├── COMPLIANCE.md
└── README.md
```

---

## Quick start

Requirements: **Python 3.11/3.12** and **Node.js 18+**.

### 1. Backend (local SQLite)

```bash
cd backend
python -m pip install -r requirements.txt
cp .env.example .env
python -m alembic upgrade head
python -m app.seed --reset
python -m app.ml.train
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- API docs: <http://127.0.0.1:8000/docs>
- The server auto-seeds an empty database, but `python -m app.seed --reset` gives a clean demo state.
- `python -m app.ml.train` generates the synthetic ML dataset and saves the model artifacts required for predictions.

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open <http://127.0.0.1:5173>.

If `AUTH_ENABLED=true`, the sign-in screen asks for an Operator or Admin API key token from `backend/.env` (`API_KEYS`). The browser sends it as `X-API-Key`.

### 3. PostgreSQL with Docker Compose (optional)

```bash
# from the repository root
docker compose up --build -d
# backend: http://localhost:8000 (runs alembic upgrade head on start)
cd frontend && npm install && npm run dev
```

To use a local PostgreSQL instance without Docker, set this in `backend/.env` and run `python -m alembic upgrade head` from `backend/`:

```text
DATABASE_URL=postgresql+psycopg://recoverai:recoverai@localhost:5432/recoverai
```

---

## Environment variables

Copy `backend/.env.example` to `backend/.env`. **Never commit `.env`.** The full list with comments is in [`backend/.env.example`](backend/.env.example); the main settings are:

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | SQLAlchemy connection string | `sqlite:///./recoverai.db` |
| `CORS_ORIGINS` | Comma-separated allowed origins | localhost Vite origins |
| `AUTO_SEED` | Seed demo data when the transactions table is empty | `true` |
| `GROQ_API_KEY`, `GROQ_MODEL` | Groq diagnosis. Empty = labelled deterministic fallback | empty |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | Razorpay Test Mode API credentials (backend only) | empty = mock adapter |
| `RAZORPAY_WEBHOOK_SECRET` | Verifies `X-Razorpay-Signature` on webhooks | empty = labelled mock path |
| `RAZORPAY_TEST_MODE` | Blocks live `rzp_live_` keys | `true` |
| `AUTH_ENABLED` | Enables backend RBAC | `false` in example |
| `API_KEYS` | `token:role:actor` entries for `viewer`, `operator`, `admin` | empty |
| `RECOVERY_REQUIRE_APPROVAL` | Human approval for customer-facing actions | `true` |
| `RECOVERY_MAX_RETRY_RECOMMENDATIONS` | Retry recommendations per order | `2` |
| `RECOVERY_MAX_REMINDERS_PER_ORDER` | Reminders per order | `2` |
| `RECOVERY_DAILY_BUDGET_CAP_PAISE`, `RECOVERY_DAILY_CONTACT_CAP` | Agent spend and contact budgets | `5000000`, `200` |
| `CHECKOUT_RECOVERY_DELAY_MINUTES` | Delay before checkout recovery contact | `15` |
| `CHECKOUT_HOLDOUT_RATIO` | Deterministic checkout holdout share | `0.10` |
| `DEGRADATION_ENABLED`, `DEGRADATION_DROP_THRESHOLD_PCT`, `DEGRADATION_Z_THRESHOLD` | Degradation detector controls | `true`, `15`, `1.96` |
| `VOICE_MAX_ATTEMPTS_PER_ORDER` | Simulated voice attempt limit | `2` |

`GET /api/health` and `GET /api/settings` return only configuration status and never expose secret values. Tunnel URLs and `tunnel_url.txt` are local-only and gitignored.

---

## API overview

Interactive docs are available at `/docs` when the backend is running.

| Area | Main endpoints |
| --- | --- |
| Health and metrics | `GET /api/health`, `GET /api/dashboard/overview`, `GET /api/analytics/overview` |
| Transactions | `GET/POST /api/transactions`, `PATCH /api/transactions/{id}`, `POST /api/transactions/import`, `GET /api/orders/{order_id}`, `GET /api/orders/{order_id}/timeline` |
| ML and diagnosis | `POST/GET /api/predictions/{transaction_id}`, `POST/GET /api/diagnosis/{transaction_id}` |
| Recovery agent | `POST /api/agent/analyze/{transaction_id}`, `GET /api/recovery`, `POST /api/recovery/{transaction_id}/recommend`, `POST /api/recovery/{id}/approve`, `POST /api/recovery/{id}/execute`, `POST /api/recovery/{id}/cancel`, `GET /api/recovery/summary` |
| Agent control | `GET /api/agent/status`, `POST /api/agent/pause`, `POST /api/agent/resume` |
| Razorpay | `POST /api/webhooks/razorpay`, `GET/POST /api/payment-links`, `POST /api/payment-links/{id}/sync`, `POST /api/payment-links/{id}/cancel`, `POST /api/payments/{transaction_id}/sync`, `POST /api/payments/sync` |
| Checkout and degradation | `POST /api/checkout/events`, `GET /api/checkout/summary`, `GET /api/degradation/status`, `POST /api/degradation/detect`, `POST /api/degradation/inject`, `POST /api/degradation/override` |
| Simulated voice | `GET /api/voice/summary`, `GET /api/voice/script`, `POST /api/voice/calls/simulate` |
| Batch, safety and PDF | `POST /api/batch/run`, `GET /api/batch/latest`, `POST /api/batch/safety-demo`, `GET /api/batch/{id}/pdf`, `GET /api/scenarios/summary`, `PATCH /api/promises/{id}` |
| Audit and settings | `GET /api/audit`, `GET /api/audit/facets`, `GET /api/audit/verify`, `GET /api/settings`, `PATCH /api/settings/policy` |

When RBAC is enabled, send `X-API-Key: <token>` (or `Authorization: Bearer <token>`). Admin-only routes reject Operator and Viewer tokens with HTTP 403.

---

## Demo walkthrough

[`DEMO_SCRIPT.md`](DEMO_SCRIPT.md) contains a 5-minute recording runbook:

1. Overview and live degradation alert injection.
2. 500-case batch simulation with holdout proof and PDF report.
3. Checkout abandonment recovery.
4. Hinglish voice recovery (simulated).
5. Recovery Centre, Razorpay Test Mode Payment Link and live Order Timeline.
6. Audit chain verification and CLI proof.

All demo data is synthetic or clearly labelled **Simulated** unless you connect your own Razorpay Test Mode keys. No real charge, message or voice call is made.

---

## Tests and verification

```bash
cd backend
python -m pytest -q
```

- **129 tests pass** on an isolated SQLite database. The tests cover health and metrics, transaction state rules, CSV import, webhook idempotency, ML leakage guards and prediction eligibility, Groq retries/guardrails/fallback, policy engine and approvals, Razorpay client/links/sync/webhooks, checkout events, degradation hysteresis, simulated voice, RBAC/audit/PDF and Test Mode link creation on approval.
- Frontend build:

  ```bash
  cd frontend
  npm run build
  ```

- Live demo diagnostics:

  ```bash
  python scripts/preflight.py
  ```

- Live verification scripts live in `backend/scripts/` and the root `run_batch.py` runs a batch with holdout lift and audit-chain verification. They change local demo data; re-seed with `python -m app.seed --reset` afterwards.

---

## Security and honest notes

- **No secrets in git.** `backend/.env`, tunnel URLs, local SQLite files, ML artifacts, `node_modules` and build output are gitignored. Use `.env.example` as the template.
- **Synthetic data is labelled.** Seeded transactions use `source=synthetic_demo` and `is_synthetic=true`; the ML dataset uses `source=synthetic_ml_demo`. Demo metrics are not real payment data.
- **Simulated actions are labelled.** Notifications use `provider=simulated_notification` and `simulated=true`. Voice recovery is 100% simulated with no telephony provider.
- **AI output is grounded and guarded.** Groq diagnosis uses only observed evidence and validated schemas. When Groq is missing or invalid, the `deterministic_fallback` provider is recorded explicitly.
- **No faked recoveries.** Revenue counts as recovered only from a verified successful capture. Manual link sync is labelled **Reconciliation** and never presented as a signed webhook delivery.
- **ML is trained on synthetic data.** Metrics show learning on the synthetic dataset and do not guarantee performance on real payment traffic.
- **Test Mode only by default.** Live Razorpay keys (`rzp_live_`) are blocked while `RAZORPAY_TEST_MODE=true`. Real webhook delivery needs a public tunnel and matching webhook secret in the Razorpay Dashboard.
- **Auth is API-key based.** RBAC uses static tokens, not user accounts or SSO. Use a real identity provider before production.
- **PostgreSQL is configured, not live-verified here.** Migrations and SQLAlchemy models support PostgreSQL and Docker Compose is included; local verification ran on SQLite.
- **Frontend was visually checked on the pages shown in this README** in a headless browser at 1440×900. Other screen sizes and interactive flows should be checked in a browser before a production demo.

See [`SECURITY.md`](SECURITY.md) and [`COMPLIANCE.md`](COMPLIANCE.md) for more detail.

---

## Documentation

| Document | What it covers |
| --- | --- |
| [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md) | 5-minute recording walkthrough and live Razorpay Test Mode runbook |
| [`docs/payment_intelligence.md`](docs/payment_intelligence.md) | CSV format, transaction APIs, failure classification, webhooks and idempotency |
| [`docs/ml_evaluation.md`](docs/ml_evaluation.md) | ML dataset, leakage prevention, validation, metrics and API contract |
| [`docs/groq_integration.md`](docs/groq_integration.md) | Groq client, model verification, prompts, guardrails and fallback |
| [`docs/agentic_recovery.md`](docs/agentic_recovery.md) | Policy engine, approvals, execution, notifications and audit |
| [`docs/razorpay_test_mode.md`](docs/razorpay_test_mode.md) | Razorpay Test Mode client, Payment Links, sync and webhooks |
| [`SECURITY.md`](SECURITY.md) | Secrets handling, RBAC, audit integrity and safety controls |
| [`COMPLIANCE.md`](COMPLIANCE.md) | Consent, quiet hours, opt-out and communication guardrails |

---

**RecoverAI** — diagnose the failure, prove the recovery, keep the audit trail.
