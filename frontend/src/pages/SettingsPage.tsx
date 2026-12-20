import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  BellRing,
  BrainCircuit,
  CreditCard,
  KeyRound,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Workflow,
} from "lucide-react";

import PageHeader from "../components/PageHeader";
import { ErrorState } from "../components/StateViews";
import { Badge, SkeletonRows, type BadgeTone } from "../components/Ui";
import { fetchSettings, getApiError } from "../lib/api";
import { formatDateTime, formatNumber, prettifyLabel } from "../lib/format";
import type { SettingsResponse } from "../types";

function ConfigRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 border-b border-[#1D2229] py-2.5 last:border-b-0 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
      <span className="text-[12px] text-[#A0A7B2]">{label}</span>
      <span className="text-[12px] font-medium text-[#E8EAED] sm:text-right">{children}</span>
    </div>
  );
}

function StatusBadge({
  ok,
  okText,
  badText,
  tone = "warning",
}: {
  ok: boolean;
  okText: string;
  badText: string;
  tone?: BadgeTone;
}) {
  return <Badge tone={ok ? "success" : tone}>{ok ? okText : badText}</Badge>;
}

export default function SettingsPage() {
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchSettings());
    } catch (err) {
      setError(getApiError(err, "Settings status could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading && !data) {
    return (
      <div className="card">
        <SkeletonRows count={7} />
      </div>
    );
  }
  if (error && !data) {
    return <ErrorState message={error} onRetry={() => void load()} />;
  }
  if (!data) return null;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Intelligence"
        title="Settings"
        description="Runtime configuration for AI diagnosis, payment gateways, recovery policy limits, and security posture."
        actions={
          <button type="button" onClick={() => void load()} disabled={loading} className="btn-ghost">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        }
      />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* AI Provider */}
        <section className="card p-5">
          <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
            <div className="flex items-center gap-2">
              <BrainCircuit className="h-4 w-4 text-[#10B981]" />
              <h2 className="section-title">AI diagnosis provider</h2>
            </div>
            <StatusBadge ok={data.ai.configured} okText="Configured" badText="Fallback mode" />
          </div>
          <p className="mt-2.5 text-[12px] leading-relaxed text-[#707987]">
            Groq is optional. Without it, diagnosis uses a clearly labelled deterministic fallback based on observed
            gateway evidence.
          </p>
          <div className="mt-3">
            <ConfigRow label="Provider">
              <span className="font-mono">{data.ai.provider}</span>
            </ConfigRow>
            <ConfigRow label="API key configured">
              <StatusBadge ok={data.ai.configured} okText="Yes" badText="No" />
            </ConfigRow>
            <ConfigRow label="Model configured">
              <span className="font-mono">{data.ai.model_name ?? "Not set"}</span>
            </ConfigRow>
            <ConfigRow label="Runtime availability">
              <Badge
                tone={
                  data.ai.availability === "healthy" || data.ai.availability === "configured"
                    ? "success"
                    : data.ai.availability === "not_configured"
                      ? "neutral"
                      : "warning"
                }
              >
                {prettifyLabel(data.ai.availability)}
              </Badge>
            </ConfigRow>
            <ConfigRow label="Consecutive failures">
              <span className="tabular-num">{formatNumber(data.ai.consecutive_failures)}</span>
            </ConfigRow>
            <ConfigRow label="Last error type">{data.ai.last_error_type ?? "None"}</ConfigRow>
            <ConfigRow label="Last success">
              <span className="tabular-num">
                {data.ai.last_success_at ? formatDateTime(data.ai.last_success_at) : "No live call yet"}
              </span>
            </ConfigRow>
          </div>
          <p className="card-subtle mt-3 px-3 py-2 text-[11px] leading-relaxed text-[#707987]">
            {data.ai.fallback}
          </p>
        </section>

        {/* Payments */}
        <section className="card p-5">
          <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
            <div className="flex items-center gap-2">
              <CreditCard className="h-4 w-4 text-[#3B82F6]" />
              <h2 className="section-title">Payment provider</h2>
            </div>
            <Badge tone={data.payments.mode === "test" ? "info" : data.payments.configured ? "success" : "warning"}>
              {prettifyLabel(data.payments.mode)} mode
            </Badge>
          </div>
          <p className="mt-2.5 text-[12px] leading-relaxed text-[#707987]">
            Razorpay integration status. Payment links operate safely in test mode; live keys are blocked when live
            mode is disabled.
          </p>
          <div className="mt-3">
            <ConfigRow label="Provider">
              <span className="font-mono">{data.payments.provider}</span>
            </ConfigRow>
            <ConfigRow label="Mode">
              <StatusBadge
                ok={data.payments.mode === "test" || data.payments.mode === "live"}
                okText={`${prettifyLabel(data.payments.mode)} mode`}
                badText={prettifyLabel(data.payments.mode)}
              />
            </ConfigRow>
            <ConfigRow label="API keys configured">
              <StatusBadge ok={data.payments.configured} okText="Yes" badText="No (mock client)" tone="neutral" />
            </ConfigRow>
            <ConfigRow label="Key type">
              <span>
                {data.payments.key_mode === "none"
                  ? "No keys"
                  : data.payments.key_mode === "test"
                    ? "Test keys"
                    : "Live keys"}
              </span>
            </ConfigRow>
            <ConfigRow label="Webhook secret configured">
              <StatusBadge ok={data.payments.webhook_configured} okText="Yes" badText="No" tone="neutral" />
            </ConfigRow>
            <ConfigRow label="Test mode enforced">
              <StatusBadge ok={data.payments.test_mode} okText="Enabled" badText="Disabled" tone="neutral" />
            </ConfigRow>
            <ConfigRow label="Live keys blocked">
              <StatusBadge
                ok={data.payments.live_keys_blocked}
                okText="Yes, live keys rejected"
                badText="No restriction"
                tone="warning"
              />
            </ConfigRow>
            <ConfigRow label="Payment links supported">
              <StatusBadge ok={data.payments.payment_links_supported} okText="Yes" badText="No" />
            </ConfigRow>
          </div>
        </section>

        {/* Recovery Policy */}
        <section className="card p-5">
          <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="h-4 w-4 text-[#F59E0B]" />
              <h2 className="section-title">Recovery policy limits</h2>
            </div>
            <Badge tone="success">Deterministic rules</Badge>
          </div>
          <p className="mt-2.5 text-[12px] leading-relaxed text-[#707987]">
            Read-only environment limits enforced before every recommendation, approval, and execution.
          </p>
          <div className="mt-3">
            <ConfigRow label="Observation window">
              <span className="tabular-num">{formatNumber(data.recovery_policy.observation_window_days)} days</span>
            </ConfigRow>
            <ConfigRow label="Human approval required">
              <StatusBadge
                ok={data.recovery_policy.require_approval}
                okText="Yes"
                badText="No"
                tone="warning"
              />
            </ConfigRow>
            <ConfigRow label="Max retry recommendations per order">
              <span className="tabular-num">{formatNumber(data.recovery_policy.max_retry_recommendations)}</span>
            </ConfigRow>
            <ConfigRow label="Max reminders per order">
              <span className="tabular-num">{formatNumber(data.recovery_policy.max_reminders_per_order)}</span>
            </ConfigRow>
            {data.recovery_policy.max_attempts_per_transaction !== undefined && (
              <ConfigRow label="Max recovery attempts per transaction">
                <span className="tabular-num">{formatNumber(data.recovery_policy.max_attempts_per_transaction)}</span>
              </ConfigRow>
            )}
            {data.recovery_policy.max_contacts_per_customer_24h !== undefined && (
              <ConfigRow label="Contact caps (24h / 30d)">
                <span className="tabular-num">
                  {formatNumber(data.recovery_policy.max_contacts_per_customer_24h)} /{" "}
                  {formatNumber(data.recovery_policy.max_contacts_per_customer_30d ?? 0)}
                </span>
              </ConfigRow>
            )}
            {data.recovery_policy.quiet_hours_ist && (
              <ConfigRow label="Allowed contact window">
                <span className="tabular-num">{data.recovery_policy.quiet_hours_ist}</span>
              </ConfigRow>
            )}
            {data.recovery_policy.daily_budget_cap_paise !== undefined && (
              <ConfigRow label="Daily / batch budget caps">
                <span className="tabular-num">
                  ₹{formatNumber(Math.round(data.recovery_policy.daily_budget_cap_paise / 100))} /{" "}
                  ₹{formatNumber(Math.round((data.recovery_policy.batch_budget_cap_paise ?? 0) / 100))}
                </span>
              </ConfigRow>
            )}
            {data.recovery_policy.checkout_recovery_delay_minutes !== undefined && (
              <ConfigRow label="Checkout recovery delay">
                <span className="tabular-num">{formatNumber(data.recovery_policy.checkout_recovery_delay_minutes)} min</span>
              </ConfigRow>
            )}
          </div>
          <p className="mt-3 rounded-[8px] border border-[#F59E0B]/25 bg-[#F59E0B]/[0.05] px-3 py-2 text-[11px] leading-relaxed text-[#F59E0B]">
            AI recommendations cannot override these limits. Blocked actions are logged in the Audit Centre.
          </p>
        </section>

        {/* Notifications */}
        <section className="card p-5">
          <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
            <div className="flex items-center gap-2">
              <BellRing className="h-4 w-4 text-[#3B82F6]" />
              <h2 className="section-title">Notification preferences</h2>
            </div>
            <Badge tone={data.notifications.simulated ? "warning" : "success"}>
              {data.notifications.simulated ? "Simulated" : "Live"}
            </Badge>
          </div>
          <p className="mt-2.5 text-[12px] leading-relaxed text-[#707987]">
            Notifications are simulated in this build. No external email, SMS, or WhatsApp message is dispatched.
          </p>
          <div className="mt-3">
            <ConfigRow label="Provider">
              <span className="font-mono">{data.notifications.provider}</span>
            </ConfigRow>
            <ConfigRow label="Channel">{prettifyLabel(data.notifications.channel)}</ConfigRow>
            <ConfigRow label="Simulation">
              <StatusBadge
                ok={data.notifications.simulated}
                okText="Simulated only"
                badText="Real sending"
                tone="warning"
              />
            </ConfigRow>
          </div>
          <p className="card-subtle mt-3 px-3 py-2 text-[11px] leading-relaxed text-[#707987]">
            {data.notifications.detail}
          </p>
        </section>

        {/* Agent Workflow */}
        <section className="card p-5">
          <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
            <div className="flex items-center gap-2">
              <Workflow className="h-4 w-4 text-[#10B981]" />
              <h2 className="section-title">Agent workflow</h2>
            </div>
            <Badge tone={data.agent.paused ? "warning" : "success"} dot>
              {data.agent.paused ? "Paused" : "Running"}
            </Badge>
          </div>
          <p className="mt-2.5 text-[12px] leading-relaxed text-[#707987]">
            Pausing blocks new analyses, recommendations, and executions while allowing pending approvals to complete.
          </p>
          <div className="mt-3">
            <ConfigRow label="Agent status">
              <StatusBadge ok={!data.agent.paused} okText="Running" badText="Paused" tone="warning" />
            </ConfigRow>
            <ConfigRow label="Last state change">
              <span className="tabular-num">{formatDateTime(data.agent.updated_at)}</span>
            </ConfigRow>
            <ConfigRow label="Human approval gate">
              <span>Required before execution</span>
            </ConfigRow>
          </div>
          <Link to="/app/agent" className="btn-secondary mt-4">
            Manage in Agent Control <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </section>

        {/* Security */}
        <section className="card p-5">
          <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
            <div className="flex items-center gap-2">
              <KeyRound className="h-4 w-4 text-[#EF4444]" />
              <h2 className="section-title">Security and credentials</h2>
            </div>
            <Badge tone="success">
              <ShieldCheck className="h-3 w-3" /> No secrets exposed
            </Badge>
          </div>
          <p className="mt-2.5 text-[12px] leading-relaxed text-[#707987]">
            Credentials reside strictly in backend environment variables. Only configuration status is surfaced here.
          </p>
          <div className="mt-3">
            <ConfigRow label="Secrets sent to browser">
              <StatusBadge ok={!data.security.secrets_exposed} okText="Never" badText="Exposed" tone="danger" />
            </ConfigRow>
            <ConfigRow label="Authentication">
              <StatusBadge
                ok={data.security.authentication_enabled}
                okText="Enabled"
                badText="Not enabled yet"
                tone="warning"
              />
            </ConfigRow>
            {data.current_actor && (
              <ConfigRow label="Current actor (from request credentials)">
                <span className="font-mono">
                  {data.current_actor.actor_id} · {data.current_actor.role}
                </span>
              </ConfigRow>
            )}
            {data.security.roles && (
              <ConfigRow label="Roles (viewer < operator < admin)">
                <span className="font-mono text-[11px]">{data.security.roles.join(" · ")}</span>
              </ConfigRow>
            )}
            {data.security.operator_can && (
              <ConfigRow label="Operators can">{data.security.operator_can.join(", ")}</ConfigRow>
            )}
            {data.security.admin_only && (
              <ConfigRow label="Admin only">{data.security.admin_only.join(", ")}</ConfigRow>
            )}
            <ConfigRow label="Backend env variables (names only)">
              <span className="block font-mono text-[11px] leading-relaxed text-[#A0A7B2]">
                GROQ_API_KEY · GROQ_MODEL · RAZORPAY_KEY_ID · RAZORPAY_KEY_SECRET · RAZORPAY_WEBHOOK_SECRET
              </span>
            </ConfigRow>
          </div>
          <p className="mt-3 rounded-[8px] border border-[#EF4444]/25 bg-[#EF4444]/[0.05] px-3 py-2 text-[11px] leading-relaxed text-[#A0A7B2]">
            {data.security.note}
          </p>
        </section>
      </div>

      <p className="tabular-num text-[12px] text-[#707987]">
        Status generated at {formatDateTime(data.generated_at)}. Configuration changes require a backend restart
        with updated environment variables.
      </p>
    </div>
  );
}
