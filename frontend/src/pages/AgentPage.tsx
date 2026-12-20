import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  ArrowRight,
  Ban,
  Clock3,
  History,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Workflow,
} from "lucide-react";

import PageHeader from "../components/PageHeader";
import StatCard from "../components/StatCard";
import { ErrorState } from "../components/StateViews";
import { Badge, EmptyState, SkeletonRows, type BadgeTone } from "../components/Ui";
import {
  fetchAgentStatus,
  fetchHealth,
  fetchRecovery,
  getApiError,
  pauseAgent,
  resumeAgent,
} from "../lib/api";
import { formatDateTime, formatNumber, prettifyLabel } from "../lib/format";
import type { AgentDecision, AgentStatus, HealthResponse, RecoveryAction } from "../types";

const EVENT_TONE: Record<string, BadgeTone> = {
  agent_paused: "warning",
  agent_resumed: "success",
  recovery_recommended: "info",
  recovery_approved: "success",
  recovery_executed: "success",
  policy_blocked: "danger",
  recovery_execution_failed: "danger",
  workflow_stopped: "neutral",
  recovery_cancelled: "neutral",
  agent_analysis: "info",
};

const ACTION_STATUS_TONE: Record<string, BadgeTone> = {
  pending_approval: "warning",
  approved: "info",
  completed: "success",
  blocked: "danger",
  failed: "danger",
  cancelled: "neutral",
};

function DecisionRow({ decision }: { decision: AgentDecision }) {
  return (
    <li className="flex flex-col gap-1.5 px-5 py-3.5 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={EVENT_TONE[decision.event_type] ?? "neutral"}>
            {prettifyLabel(decision.event_type)}
          </Badge>
          {decision.policy_result && (
            <span className="text-[11px] text-[#707987]">
              Policy: {prettifyLabel(decision.policy_result)}
            </span>
          )}
          {decision.transaction_id !== null && (
            <span className="font-mono text-[11px] text-[#3B82F6]">Txn #{decision.transaction_id}</span>
          )}
        </div>
        {decision.decision_reason && (
          <p className="mt-1 text-[12px] leading-relaxed text-[#A0A7B2]">{decision.decision_reason}</p>
        )}
        {(decision.previous_state || decision.new_state) && (
          <div className="mt-1 flex items-center gap-1.5 text-[11px] text-[#707987]">
            <span className="font-mono">{decision.previous_state ?? "—"}</span>
            <ArrowRight className="h-3 w-3" />
            <span className="font-mono text-[#E8EAED]">{decision.new_state ?? "—"}</span>
          </div>
        )}
      </div>
      <div className="shrink-0 text-right text-[11px] text-[#707987]">
        <div className="tabular-num">{formatDateTime(decision.created_at)}</div>
        <div className="mt-0.5 capitalize">{prettifyLabel(decision.actor_type)}</div>
      </div>
    </li>
  );
}

function ActionMiniList({
  actions,
  emptyTitle,
  emptyMessage,
}: {
  actions: RecoveryAction[];
  emptyTitle: string;
  emptyMessage: string;
}) {
  if (actions.length === 0) {
    return <EmptyState icon={ShieldCheck} title={emptyTitle} message={emptyMessage} />;
  }
  return (
    <ul className="divide-y divide-[#1D2229]">
      {actions.map((action) => (
        <li key={action.id} className="flex flex-col gap-1.5 px-5 py-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-[11px] text-[#707987]">#{action.id}</span>
              <span className="text-[13px] font-medium text-[#E8EAED]">
                {prettifyLabel(action.action_type)}
              </span>
              <Badge tone={ACTION_STATUS_TONE[action.action_status] ?? "neutral"} dot>
                {prettifyLabel(action.action_status)}
              </Badge>
            </div>
            <span className="tabular-num text-[11px] text-[#707987]">
              {formatDateTime(action.created_at)}
            </span>
          </div>
          <div className="text-[12px] leading-relaxed text-[#A0A7B2]">
            <span className="font-mono text-[#3B82F6]">Txn #{action.transaction_id}</span>
            {action.outcome
              ? ` · ${action.outcome}`
              : action.recommended_reason
                ? ` · ${action.recommended_reason}`
                : ""}
          </div>
          {action.policy_result && (
            <div className="text-[11px] text-[#707987]">
              Policy: {prettifyLabel(action.policy_result)}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

export default function AgentPage() {
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [proposed, setProposed] = useState<RecoveryAction[]>([]);
  const [blocked, setBlocked] = useState<RecoveryAction[]>([]);
  const [executed, setExecuted] = useState<RecoveryAction[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toggling, setToggling] = useState(false);
  const [toggleError, setToggleError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [statusResult, pendingResult, blockedResult, executedResult, healthResult] =
        await Promise.all([
          fetchAgentStatus(),
          fetchRecovery({ page: 1, page_size: 8, action_status: "pending_approval" }),
          fetchRecovery({ page: 1, page_size: 8, action_status: "blocked" }),
          fetchRecovery({ page: 1, page_size: 8, action_status: "completed" }),
          fetchHealth().catch(() => null),
        ]);
      setStatus(statusResult);
      setProposed(pendingResult.items);
      setBlocked(blockedResult.items);
      setExecuted(executedResult.items);
      setHealth(healthResult);
    } catch (err) {
      setError(getApiError(err, "Agent status could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleToggle = async () => {
    if (!status) return;
    setToggling(true);
    setToggleError(null);
    setNotice(null);
    try {
      const result = status.paused ? await resumeAgent() : await pauseAgent();
      setStatus(result);
      setNotice(
        result.paused
          ? "Agent paused. New analyses, recommendations and executions are blocked. Approval and cancellation remain active."
          : "Agent resumed. New analyses, recommendations and executions are enabled.",
      );
    } catch (err) {
      setToggleError(getApiError(err, "Agent state could not be changed."));
    } finally {
      setToggling(false);
    }
  };

  const cards = status
    ? [
        {
          label: "Active workflows",
          value: status.active_workflows,
          icon: Workflow,
          tone: "info" as const,
          sub: "Pending or approved",
        },
        {
          label: "Pending approvals",
          value: status.pending_approvals,
          icon: Clock3,
          tone: "warning" as const,
          sub: "Awaiting human review",
        },
        {
          label: "Proposed actions",
          value: status.proposed_actions,
          icon: Activity,
          tone: "neutral" as const,
          sub: "In-flight proposals",
        },
        {
          label: "Blocked by policy",
          value: status.blocked_actions,
          icon: ShieldAlert,
          tone: "danger" as const,
          sub: "Stopped by rules",
        },
        {
          label: "Executed actions",
          value: status.executed_actions,
          icon: ShieldCheck,
          tone: "success" as const,
          sub: "Completed steps",
        },
        {
          label: "Failed actions",
          value: status.failed_actions,
          icon: Ban,
          tone: "danger" as const,
          sub: "Failed safely",
        },
      ]
    : [];

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Operations"
        title="Agent Control"
        description="Automation infrastructure state, operational health, active workflows, and decision audit trail."
        actions={
          <>
            <button type="button" onClick={() => void load()} disabled={loading} className="btn-ghost">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => void handleToggle()}
              disabled={!status || loading || toggling}
              className={status?.paused ? "btn-emerald" : "btn-danger"}
            >
              {toggling ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : status?.paused ? (
                <Play className="h-3.5 w-3.5" />
              ) : (
                <Pause className="h-3.5 w-3.5" />
              )}
              {status?.paused ? "Resume agent" : "Pause agent"}
            </button>
          </>
        }
      />

      {notice && (
        <div className="rounded-[8px] border border-[#10B981]/25 bg-[#10B981]/10 px-4 py-2.5 text-[12px] text-[#10B981]">
          {notice}
        </div>
      )}
      {toggleError && (
        <div className="rounded-[8px] border border-[#EF4444]/25 bg-[#EF4444]/10 px-4 py-2.5 text-[12px] text-[#EF4444]">
          {toggleError}
        </div>
      )}

      {loading && !status ? (
        <div className="card">
          <SkeletonRows count={5} />
        </div>
      ) : error && !status ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : status ? (
        <>
          {/* Infrastructure Status & Health Banner */}
          <section
            className={`card flex flex-col gap-4 p-5 lg:flex-row lg:items-center lg:justify-between ${
              status.paused ? "border-[#F59E0B]/40" : ""
            }`}
          >
            <div className="flex items-start gap-3.5">
              <div
                className={`mt-0.5 grid h-10 w-10 shrink-0 place-items-center rounded-[8px] border ${
                  status.paused
                    ? "border-[#F59E0B]/30 bg-[#F59E0B]/10 text-[#F59E0B]"
                    : "border-[#10B981]/30 bg-[#10B981]/10 text-[#10B981]"
                }`}
              >
                {status.paused ? <Pause className="h-4 w-4" /> : <Activity className="h-4 w-4" />}
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[15px] font-semibold text-[#E8EAED]">
                    Recovery agent is {status.paused ? "paused" : "running"}
                  </h2>
                  <Badge tone={status.paused ? "warning" : "success"} dot>
                    {prettifyLabel(status.status)}
                  </Badge>
                </div>
                <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[#A0A7B2]">
                  {status.paused
                    ? "New analyses, recommendations and execution requests are blocked with HTTP 409. Existing approvals and cancellations remain operational."
                    : "Automated analyses, recommendations and executions are active. Every action remains gated by deterministic policy rules and human approval."}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-[#707987]">
                  <span className="tabular-num">
                    Last state change: {formatDateTime(status.updated_at)}
                  </span>
                  {health && (
                    <>
                      <span>
                        Database:{" "}
                        <span className="text-[#E8EAED]">
                          {health.database.connected ? "Connected" : "Disconnected"}
                        </span>
                      </span>
                      <span>
                        AI:{" "}
                        <span className="text-[#E8EAED]">{prettifyLabel(health.ai.availability ?? "ready")}</span>
                      </span>
                      <span>
                        Payments:{" "}
                        <span className="text-[#E8EAED]">{prettifyLabel(health.payments.mode)}</span>
                      </span>
                    </>
                  )}
                </div>
              </div>
            </div>
            <Link to="/app/recovery" className="btn-secondary shrink-0 self-start lg:self-auto">
              Open Recovery Centre <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </section>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
            {cards.map((card) => (
              <StatCard
                key={card.label}
                label={card.label}
                value={formatNumber(card.value)}
                sub={card.sub}
                icon={card.icon}
                tone={card.tone}
              />
            ))}
          </div>

          {status.workflow_stages && (
            <section className="card p-5">
              <div className="flex items-center justify-between border-b border-white/[0.06] pb-3">
                <div>
                  <h2 className="section-title">Live Workflow Stages</h2>
                  <p className="section-subtitle">
                    Real-time pipeline counts across queued, approval, execution, payment wait, recovery, and stopped states
                  </p>
                </div>
                <Badge tone="info" dot>Live DB state</Badge>
              </div>
              <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                {[
                  { label: "Queued", val: status.workflow_stages.queued },
                  { label: "Awaiting Approval", val: status.workflow_stages.awaiting_approval },
                  { label: "Executing", val: status.workflow_stages.executing },
                  { label: "Waiting for Payment", val: status.workflow_stages.waiting_for_payment },
                  { label: "Recovered", val: status.workflow_stages.recovered, accent: true },
                  { label: "Stopped", val: status.workflow_stages.stopped },
                ].map((st) => (
                  <div key={st.label} className="card-subtle p-3">
                    <div className="text-[11px] text-white/55">{st.label}</div>
                    <div className={`tabular-num mt-1 text-[20px] font-semibold ${st.accent ? "text-[#10F5A0]" : "text-white"}`}>
                      {formatNumber(st.val)}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <section className="card overflow-hidden">
              <div className="flex items-center justify-between border-b border-[#1D2229] px-5 py-3.5">
                <div className="flex items-center gap-2">
                  <ShieldAlert className="h-4 w-4 text-[#F59E0B]" />
                  <h2 className="section-title">Pending approvals</h2>
                </div>
                <Badge tone="warning">{formatNumber(status.pending_approvals)} waiting</Badge>
              </div>
              <ActionMiniList
                actions={proposed}
                emptyTitle="No actions waiting for approval"
                emptyMessage="Recommendations that need human approval appear here."
              />
            </section>

            <section className="card overflow-hidden">
              <div className="flex items-center justify-between border-b border-[#1D2229] px-5 py-3.5">
                <div className="flex items-center gap-2">
                  <Ban className="h-4 w-4 text-[#EF4444]" />
                  <h2 className="section-title">Blocked by policy</h2>
                </div>
                <Badge tone="danger">{formatNumber(status.blocked_actions)} blocked</Badge>
              </div>
              <ActionMiniList
                actions={blocked}
                emptyTitle="No blocked actions"
                emptyMessage="Actions stopped by the policy engine appear here with their reason."
              />
            </section>

            <section className="card overflow-hidden">
              <div className="flex items-center justify-between border-b border-[#1D2229] px-5 py-3.5">
                <div className="flex items-center gap-2">
                  <History className="h-4 w-4 text-[#10B981]" />
                  <h2 className="section-title">Execution history</h2>
                </div>
                <Badge tone="success">{formatNumber(status.executed_actions)} completed</Badge>
              </div>
              <ActionMiniList
                actions={executed}
                emptyTitle="No executed actions"
                emptyMessage="Approved actions that were executed appear here."
              />
            </section>

            <section className="card overflow-hidden">
              <div className="flex items-center justify-between border-b border-[#1D2229] px-5 py-3.5">
                <div className="flex items-center gap-2">
                  <Activity className="h-4 w-4 text-[#3B82F6]" />
                  <h2 className="section-title">Agent activity & decisions</h2>
                </div>
                <Badge tone="info">Audit linked</Badge>
              </div>
              {status.recent_decisions.length === 0 ? (
                <EmptyState
                  icon={Activity}
                  title="No agent decisions yet"
                  message="Run an analysis or create a recommendation to start the audit trail."
                />
              ) : (
                <ul className="max-h-[420px] divide-y divide-[#1D2229] overflow-y-auto">
                  {status.recent_decisions.map((decision) => (
                    <DecisionRow key={decision.id} decision={decision} />
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      ) : null}
    </div>
  );
}
