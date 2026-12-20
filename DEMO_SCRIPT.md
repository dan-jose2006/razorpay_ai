# RecoverAI — 5-Minute Demo Walkthrough

All demo data is synthetic (`Synthetic demo data` badges) or clearly labelled **Simulated**.
No real charge, message, voice call or live Razorpay call is made in mock mode.

## 0. Start the app (30s)

```bash
# terminal 1
cd backend
python -m alembic upgrade head
python -m app.seed --reset
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# terminal 2
cd frontend
npm run dev
```

Open <http://127.0.0.1:5173/> → **Start Recovering**.
In the header, point out the **Mode: Mock** chip (changes to **Mode: Razorpay Test** with test keys), the DB chip and **API Online**.
In **Settings**, show the current actor/role, the recovery policy limits and the Admin-only list.

## 1. Overview + live degradation alert (40s)

1. On **Overview**, show the hero metrics (verified recovered, revenue at risk), the synthetic data badge and the safety status.
2. Open **Batch & Scenarios** (Operations → Batch & Scenarios in the sidebar is `/app/batch`).
3. In **1. Live Payment Degradation Detector**, select method **Netbanking** and click **Inject degradation**.
   - This adds clearly labelled synthetic traffic (94% baseline → 61% recent).
   - The detector creates a degradation alert, switches automatic strategy for affected failed payments to
     `retry_recommendation` via alternate rail **UPI**, and logs `degradation_alert_created` and
     `degradation_strategy_switch` to the audit chain.
   - The time-series chart shows the drop, the **Baseline** line and the **Detected** marker.
4. Go back to **Overview**: the red **Live payment degradation alert** banner is visible.
5. Back on **Batch & Scenarios**, click **Manual override: clear alert** (Admin-only once `AUTH_ENABLED=true`).

## 2. Batch simulation, holdout proof and PDF report (50s)

1. On **Batch & Scenarios**, run a **500-case** batch in the **Demo** profile.
2. Show the headline: **Incremental recovered vs holdout** with 95% Newcombe-Wilson CI, holdout and treated
   rates with Wilson CIs, **Net after contact cost**, **Cost / Recovered ₹**, **Contacts / Recovery**,
   per-segment table, and **Stopped by Policy Rule**.
3. Click **PDF summary** to download the one-click executive summary
   (`GET /api/batch/{id}/pdf`): batch config, holdout vs treated with Wilson CIs, lift, net recovered,
   cost per recovered rupee, contacts per recovery, stopping-rule breakdown, audit chain status and the
   simulated-data disclaimer. **Export CSV** is still there.
4. Click **Safety demo** to show the live stopping-rule verification with audit IDs.

## 3. Checkout abandonment (40s)

1. In **5. Checkout Abandonment Recovery**, show treated vs holdout rates, drop stages (3DS, OTP, UPI collect),
   intent score, fallback rail (UPI Intent), channel and the **Simulated** badge.
2. Open **Transactions** → filter source/scenario → open an abandoned checkout order.
   - The order timeline now includes **Checkout Opened**, **Method Selected** and **Checkout Abandoned** entries,
     plus the **Payment Link** box when one exists.
3. Ingest a signed event (optional): `POST /api/checkout/events` with `checkout.dropped`, HMAC
   `X-Razorpay-Signature` (secret `RAZORPAY_WEBHOOK_SECRET`) and `X-Razorpay-Event-Id`; replay returns
   `duplicate: true`. Delay is +15 min by default and quiet-hours (08:00–19:00 IST) deferrals are logged.

## 4. Hinglish voice recovery (simulated) (40s)

1. On **Batch & Scenarios** (section 6) or in **Recovery Centre**, open **Voice Recovery (Simulated)**.
2. Pick a failed payment, choose **Hinglish**, **English** or **Hindi**. The script preview shows the
   guardrail badges: identity + purpose disclosure, opt-out instruction, no pressure language.
3. Click **Play TTS preview** (browser SpeechSynthesis).
4. Choose outcome **Promise captured** and click **Simulate call**:
   - the call log shows the transcript, `Simulated` badge and a new **Promise-to-Pay** row appears in the
     tracker (Batch & Scenarios section 4).
5. Run another simulated call with outcome **Opted out**: the customer is marked opted out, open workflows are
   cancelled, and later calls are blocked with `customer_opted_out`.
6. Calls outside 08:00–19:00 IST are blocked with `outside_allowed_hours_ist`; after 2 attempts per order
   the call is blocked with `voice_max_attempts_exceeded`. High-value orders require the operator approval box.

## 5. Recovery Centre, Razorpay Test Mode and live timeline (50s)

1. Open **Recovery Centre**: approve a pending action. In Razorpay Test Mode a real `rzp_test_` Payment Link is
   created at approval; in Mock mode a labelled mock link is created at execution.
2. Execute the action. The notification is simulated, the message and link are stored and the row shows
   **Completed**.
3. Open **Transactions** → click an order → **Order Timeline**. The drawer polls every 5 seconds and shows the
   **Payment Link** box (link URL, provider, status, `Razorpay Test Mode` or `Simulated mock link`).
4. **Audit Centre**: filter by `degradation_*` or `voice_*` events; show the **Chain verified** badge and
   **Export CSV**.

### Razorpay Test Mode runbook (real test keys)

1. Put test keys in gitignored `backend/.env`:
   `RAZORPAY_KEY_ID=rzp_test_...`, `RAZORPAY_KEY_SECRET=...`, `RAZORPAY_WEBHOOK_SECRET=...` (keep `RAZORPAY_TEST_MODE=true`). Restart the backend.
2. The header chip changes to **Mode: Razorpay Test**.
3. Keep ONE tunnel process running, for example
   `cloudflared tunnel --url http://127.0.0.1:8000` or `ngrok http 8000`. The public URL changes on each restart.
   Write the current URL to `tunnel_url.txt` in the repository root so you can read it easily.
   Before recording, run `python scripts/preflight.py` from the repository root (read-only: mode, keys set,
   webhook secret set, tunnel URL and reachability, auth, last 5 webhook events, audit chain, and the approved
   action with an unpaid real link).
4. In the Razorpay Dashboard → Settings → Webhooks, add `https://<tunnel-host>/api/webhooks/razorpay`
   (read the current host from `tunnel_url.txt`; the webhook URL is exactly that path, no trailing slash)
   with events `payment_link.paid`, `payment_link.cancelled`, `payment_link.expired`, `payment.captured`,
   `payment.failed`, `payment.authorized` and `order.paid` (any other event type is stored as `ignored`
   and returns 200 so Razorpay does not retry). The dashboard secret must equal `RAZORPAY_WEBHOOK_SECRET`.
   Every delivery is logged at INFO as `razorpay webhook path=... event_type=... event_id=...
   signature_valid=yes/no duplicate=... status_code=...` without secrets or payload.
5. From Recovery Centre, approve an action → a real `rzp_test_` Payment Link is created and shown in the Order
   Timeline. Pay it with Razorpay test payment details.
6. The signed webhook verifies `X-Razorpay-Signature`, deduplicates on the event id, maps the payment to the
   local order through the link `reference_id` / `recoverai_order_id` note, marks the order
   **Verified Recovered**, updates the payment link, attributes the checkout session (if any) and stops open
   workflows. The timeline and the Transactions and Overview pages refresh on the next 5-second poll or when
   the window gains focus.
7. Without test keys the app stays in labelled Mock mode. Never present mock or simulated results as real.

#### Manual checklist for the live test payment

1. Keep the tunnel running and open the Razorpay Dashboard → Settings → Webhooks → **Add new webhook**.
2. Webhook URL: read the host from `tunnel_url.txt` in the repository root and use
   `https://<tunnel-host>/api/webhooks/razorpay`.
3. Secret: paste the value of `RAZORPAY_WEBHOOK_SECRET` from `backend/.env`.
4. Active events: `payment_link.paid`, `payment_link.cancelled`, `payment_link.expired`,
   `payment.captured`, `payment.failed`, `payment.authorized`, `order.paid`.
5. Open **Transactions** → search the fresh demo order → **Timeline**. Confirm the Payment Link box shows the
   `https://rzp.io/rzp/...` link and `Razorpay Test Mode`.
6. Open the payment link and pay with test details: test card `4111 1111 1111 1111`, any future expiry,
   CVV `123`, OTP shown on the test page (usually `1234`), or test UPI `success@razorpay`.
7. A successful result looks like this in the app:
   - The webhook endpoint logs HTTP 200 with `processing_status: processed` and `signature_verified: true`.
   - The Order Timeline shows the **Verified Paid** badge, the **Paid (Verified)** step is completed with an
     audit ID, and the Payment Link badge changes to `paid`.
   - The **Transactions** table shows the new succeeded attempt with source `Razorpay Test` and the order
     counts as recovered, refreshed automatically within 5 seconds (also on window focus).
   - Overview **Verified Recovered** count and revenue increase automatically within 5 seconds.
   - **Audit Centre** shows `payment_link_paid` with **Chain verified**. A second delivery of the same event
     returns `duplicate: true` and changes nothing.
8. If the webhook does not arrive, check Razorpay Dashboard → Settings → Webhooks → your endpoint →
   **Delivery logs**:
   - Status `401`: the dashboard secret does not equal `RAZORPAY_WEBHOOK_SECRET`; fix the secret and resend.
   - Status `404` or no delivery attempt: wrong URL, tunnel stopped, or the backend is not on port 8000;
     restart the tunnel, update the URL and resend.
   - Status `5xx` / `530`: tunnel or backend down; start both and resend the event.
   - Status `409`: the payment status change is not allowed (for example the order is already paid).
   - Status `422`: payload validation error; open the response body for the exact field.
   - If the event is `processed` but the timeline is unchanged, open the payment link order id in the app and
     confirm the link `reference_id` matches the order id. Each Razorpay payment link `reference_id` must be
     unique; an order that already has a paid link on Razorpay needs a different order for a new link.
   - If no delivery arrived at all, you can reconcile a paid link from Razorpay Test Mode:
     `POST /api/payment-links/{link_id}/sync` (with the Operator/Admin `X-API-Key`). This marks the link paid,
     creates the verified succeeded attempt and writes `payment_link_synced` + `razorpay_payment_synced` to the
     audit log with `source: "reconciliation"` and `reconciliation: true`. The Audit Centre and the Order
     Timeline show a **Reconciliation** badge, and it is never presented as a signed webhook delivery.

## 6. Audit chain and CLI proof (30s)

1. In **Audit Centre**, click **Verify chain** → **Chain verified**.
2. In the terminal: `cd backend && python run_batch.py --size 500 --seed 42` → holdout lift, net recovered,
   audit chain verification.
3. Roles check (enabled for recording): set `AUTH_ENABLED=true` and
   `API_KEYS=<operator-token>:operator:ops,<admin-token>:admin:admin,<viewer-token>:viewer:viewer` in `backend/.env`.
   Open the app and use the **Sign in** screen with your Operator or Admin token from `backend/.env`. The header shows
   the actor and role with **Switch user**. API requests use `X-API-Key`. Operators can view, approve and
   execute recovery actions. Only admins can pause/resume the agent (kill switch), change budgets/policy
   (`PATCH /api/settings/policy`) or override degradation. Actor ids are written to each audit entry.
