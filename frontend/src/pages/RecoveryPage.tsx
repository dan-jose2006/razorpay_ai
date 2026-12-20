import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Ban,
  CheckCircle2,
  CircleDollarSign,
  Clock3,
  ExternalLink,
  Link2,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";

import PageHeader from "../components/PageHeader";
import StatCard from "../components/StatCard";
import { ErrorState } from "../components/StateViews";
import VoiceRecoveryPanel from "../components/VoiceRecoveryPanel";
import { Badge, EmptyState, SkeletonRows, inputClass, type BadgeTone } from "../components/Ui";
import {
  approveRecovery,
  cancelRecovery,
  executeRecovery,
  fetchRecovery,
  fetchRecoverySummary,
  getApiError,
  previewRecoveryMessage,
} from "../lib/api";
import { formatDateTime, formatNumber, formatPaise, prettifyLabel } from "../lib/format";
import type { RecoveryAction, RecoveryListResponse, RecoverySummary } from "../types";

const STATUS_OPTIONS = ["pending_approval", "approved", "completed", "blocked", "failed", "cancelled"];
const TYPE_OPTIONS = [
  "payment_reminder",
  "checkout_abandonment_recovery",
  "retry_recommendation",
  "customer_support_escalation",
  "stop_recovery",
];

const STATUS_TONE: Record<string, BadgeTone> = {
  pending_approval: "warning",
  approved: "info",
  completed: "success",
  blocked: "danger",
  failed: "danger",
  cancelled: "neutral",
};

type ModalState =
  | { kind: "approve"; action: RecoveryAction }
  | { kind: "execute"; action: RecoveryAction }
  | { kind: "cancel"; action: RecoveryAction };

function policyTone(result: string | null): BadgeTone {
  if (result === "allowed" || result === "approved") return "success";
  if (result === "requires_approval") return "warning";
  if (result === "blocked" || result === "denied") return "danger";
  return "neutral";
}

function ExecutionSummary({ action }: { action: RecoveryAction }) {
  const result = action.execution_result ?? {};
  const record = result as Record<string, unknown>;
  const shortUrl = typeof record.short_url === "string" ? record.short_url : null;
  const provider = typeof record.provider === "string" ? record.provider : null;
  const simulated = typeof record.simulated === "boolean" ? record.simulated : null;
  return (
    <div className="space-y-1 text-[12px] text-[#A0A7B2]">
      {action.outcome && <div className="text-[#E8EAED]">{action.outcome}</div>}
      <div className="flex flex-wrap items-center gap-1.5">
        {provider && <Badge tone="info">{provider}</Badge>}
        {simulated === true && <Badge tone="warning">Simulated</Badge>}
        {shortUrl && (
          <a
            href={shortUrl}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-[12px] font-medium text-[#3B82F6] hover:underline"
          >
            Payment link <ExternalLink className="h-3 w-3" />
          </a>
        )}
      </div>
      {action.recommended_reason && (
        <div className="line-clamp-2 text-[11px] text-[#707987]" title={action.recommended_reason}>
          {action.recommended_reason}
        </div>
      )}
    </div>
  );
}

function ActionModal({
  modal,
  busy,
  error,
  onClose,
  onSubmit,
}: {
  modal: ModalState;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (fields: { actor: string; note: string }) => void;
}) {
  const [actor, setActor] = useState("human_operator");
  const [note, setNote] = useState("");
  const [lang, setLang] = useState<"en" | "hi" | "hinglish">("en");
  const [preview, setPreview] = useState<{ subject: string; body: string } | null>(null);

  useEffect(() => {
    if (modal.kind !== "approve") return;
    let active = true;
    previewRecoveryMessage({
      transaction_id: modal.action.transaction_id,
      action_type: modal.action.action_type,
      language: lang,
    })
      .then((res) => {
        if (active) setPreview({ subject: res.subject, body: res.body });
      })
      .catch(() => {
        if (active) setPreview(null);
      });
    return () => {
      active = false;
    };
  }, [modal, lang]);

  const titles: Record<ModalState["kind"], string> = {
    approve: "Approve recovery action",
    execute: "Execute recovery action",
    cancel: "Cancel recovery action",
  };
  const descriptions: Record<ModalState["kind"], string> = {
    approve: "Approval authorizes this action for execution after the policy engine re-validates all constraints.",
    execute:
      "The policy engine is re-checked prior to execution. Simulated notifications and payment links may be generated.",
    cancel: "Cancelling permanently stops this recovery action from executing.",
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" role="dialog" aria-modal="true">
      <div className="card-elevated animate-scale-in w-full max-w-md p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-[15px] font-semibold text-[#E8EAED]">{titles[modal.kind]}</h3>
            <p className="mt-1 text-[12px] leading-relaxed text-[#A0A7B2]">{descriptions[modal.kind]}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="btn-icon"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="card-subtle mt-4 px-3.5 py-2.5 text-[12px]">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono font-medium text-[#E8EAED]">Action #{modal.action.id}</span>
            <Badge tone="info">{prettifyLabel(modal.action.action_type)}</Badge>
            <Badge tone={STATUS_TONE[modal.action.action_status] ?? "neutral"}>
              {prettifyLabel(modal.action.action_status)}
            </Badge>
          </div>
          <div className="mt-1 font-mono text-[11px] text-[#707987]">
            Transaction #{modal.action.transaction_id}
          </div>
        </div>

        <div className="mt-4 space-y-3">
          <label className="block">
            <span className="field-label">{modal.kind === "approve" ? "Approver" : "Actor"}</span>
            <input
              value={actor}
              onChange={(event) => setActor(event.target.value)}
              maxLength={80}
              className={inputClass}
              placeholder="human_operator"
            />
          </label>
          {modal.kind === "approve" && (
            <div className="card-subtle p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium text-white/60">Compliant Message Preview</span>
                <div className="flex gap-1">
                  {(["en", "hi", "hinglish"] as const).map((code) => (
                    <button
                      key={code}
                      type="button"
                      onClick={() => setLang(code)}
                      className={`rounded px-2 py-0.5 text-[10.5px] font-medium uppercase ${
                        lang === code
                          ? "bg-[#10F5A0]/20 text-[#10F5A0]"
                          : "bg-white/[0.04] text-white/55 hover:text-white"
                      }`}
                    >
                      {code}
                    </button>
                  ))}
                </div>
              </div>
              {preview && (
                <div className="mt-2 space-y-1 text-[11.5px]">
                  <div className="font-medium text-white">{preview.subject}</div>
                  <div className="leading-relaxed text-white/65">{preview.body}</div>
                </div>
              )}
            </div>
          )}
          {modal.kind !== "execute" && (
            <label className="block">
              <span className="field-label">
                {modal.kind === "approve" ? "Approval note (optional)" : "Cancellation reason (required)"}
              </span>
              <textarea
                value={note}
                onChange={(event) => setNote(event.target.value)}
                rows={3}
                maxLength={500}
                className="w-full rounded-[8px] border border-[#252A32] bg-[#111419] px-3 py-2 text-[13px] text-[#E8EAED] outline-none placeholder:text-[#707987] focus:border-[#3B82F6]/60 focus:ring-2 focus:ring-[#3B82F6]/15"
                placeholder={modal.kind === "approve" ? "Reviewed evidence and policy" : "Reason for cancelling"}
              />
            </label>
          )}
          {error && (
            <div className="rounded-[8px] border border-[#EF4444]/30 bg-[#EF4444]/10 px-3 py-2 text-[12px] text-[#EF4444]">
              {error}
            </div>
          )}
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button type="button" onClick={onClose} disabled={busy} className="btn-ghost">
            Close
          </button>
          <button
            type="button"
            disabled={busy || (modal.kind === "cancel" && note.trim().length === 0)}
            onClick={() => onSubmit({ actor: actor.trim() || "human_operator", note: note.trim() })}
            className={
              modal.kind === "cancel"
                ? "btn-danger"
                : modal.kind === "approve"
                  ? "btn-emerald"
                  : "btn-primary"
            }
          >
            {busy && <RefreshCw className="h-3.5 w-3.5 animate-spin" />}
            {modal.kind === "approve" ? "Approve" : modal.kind === "execute" ? "Execute" : "Cancel action"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default function RecoveryPage() {
  const [statusFilter, setStatusFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<RecoveryListResponse | null>(null);
  const [summary, setSummary] = useState<RecoverySummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [modal, setModal] = useState<ModalState | null>(null);
  const [modalBusy, setModalBusy] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const pageSize = 10;

  useEffect(() => {
    setPage(1);
  }, [statusFilter, typeFilter]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    Promise.all([
      fetchRecovery({
        page,
        page_size: pageSize,
        action_status: statusFilter || undefined,
        action_type: typeFilter || undefined,
      }),
      fetchRecoverySummary(),
    ])
      .then(([listResult, summaryResult]) => {
        if (!active) return;
        setData(listResult);
        setSummary(summaryResult);
      })
      .catch((err) => {
        if (active) setError(getApiError(err, "Recovery data could not be loaded."));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [statusFilter, typeFilter, page, reloadKey]);

  const refresh = useCallback(() => setReloadKey((key) => key + 1), []);

  const handleModalSubmit = async ({ actor, note }: { actor: string; note: string }) => {
    if (!modal) return;
    setModalBusy(true);
    setModalError(null);
    try {
      if (modal.kind === "approve") {
        await approveRecovery(modal.action.id, actor, note || undefined);
        setNotice(`Action #${modal.action.id} approved.`);
      } else if (modal.kind === "execute") {
        const result = await executeRecovery(modal.action.id, actor);
        setNotice(
          result.action_status === "completed"
            ? `Action #${modal.action.id} executed (${result.outcome ?? "completed"}).`
            : `Action #${modal.action.id} finished with status ${prettifyLabel(result.action_status)}.`,
        );
      } else {
        await cancelRecovery(modal.action.id, note, actor);
        setNotice(`Action #${modal.action.id} cancelled.`);
      }
      setModal(null);
      refresh();
    } catch (err) {
      setModalError(getApiError(err, "The recovery action could not be updated."));
    } finally {
      setModalBusy(false);
    }
  };

  const summaryCards = useMemo(() => {
    if (!summary) return [];
    return [
      {
        label: "Pending approvals",
        value: formatNumber(summary.pending_approvals),
        sub: "Awaiting human sign-off",
        icon: Clock3,
        tone: "warning" as const,
      },
      {
        label: "Approved / scheduled",
        value: formatNumber(summary.approved_actions),
        sub: `${formatNumber(summary.scheduled_reminders)} reminder steps`,
        icon: Send,
        tone: "info" as const,
      },
      {
        label: "Executed actions",
        value: formatNumber(summary.executed_notifications),
        sub: "Completed recovery steps",
        icon: CheckCircle2,
        tone: "success" as const,
      },
      {
        label: "Blocked by policy",
        value: formatNumber(summary.blocked_actions),
        sub: `${formatNumber(summary.failed_actions)} failed, ${formatNumber(summary.cancelled_actions)} cancelled`,
        icon: ShieldAlert,
        tone: "danger" as const,
      },
      {
        label: "Verified recovered",
        value: formatPaise(summary.verified_recovered_revenue_paise),
        sub: `${formatNumber(summary.verified_recovered_orders)} verified orders`,
        icon: CircleDollarSign,
        tone: "success" as const,
      },
      {
        label: "Payment links",
        value: formatNumber(summary.payment_links.open),
        sub: `Open of ${formatNumber(summary.payment_links.total)} total`,
        icon: Link2,
        tone: "neutral" as const,
      },
    ];
  }, [summary]);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Operations"
        title="Recovery Centre"
        description="Review recovery proposals, manage approval workflows, execute actions, and verify recovered revenue."
        actions={
          <button type="button" onClick={refresh} disabled={loading} className="btn-ghost">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        }
      />

      {notice && (
        <div className="flex items-center justify-between gap-3 rounded-[8px] border border-[#10B981]/25 bg-[#10B981]/10 px-4 py-2.5 text-[12px] text-[#10B981]">
          <span>{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            aria-label="Dismiss"
            className="text-[#10B981]/70 hover:text-[#10B981]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {summary && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
          {summaryCards.map((card) => (
            <StatCard
              key={card.label}
              label={card.label}
              value={card.value}
              sub={card.sub}
              icon={card.icon}
              tone={card.tone}
            />
          ))}
        </div>
      )}

      {/* Actions table */}
      <section className="card overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-[#1D2229] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="section-title">Recovery queue & execution history</h2>
            <p className="section-subtitle">
              Every action is validated by the deterministic policy engine before approval and execution.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <select
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value)}
              className={`${inputClass} w-40`}
              aria-label="Filter by status"
            >
              <option value="">All statuses</option>
              {STATUS_OPTIONS.map((status) => (
                <option key={status} value={status}>
                  {prettifyLabel(status)}
                </option>
              ))}
            </select>
            <select
              value={typeFilter}
              onChange={(event) => setTypeFilter(event.target.value)}
              className={`${inputClass} w-52`}
              aria-label="Filter by action type"
            >
              <option value="">All action types</option>
              {TYPE_OPTIONS.map((type) => (
                <option key={type} value={type}>
                  {prettifyLabel(type)}
                </option>
              ))}
            </select>
          </div>
        </div>

        {loading && !data ? (
          <SkeletonRows count={6} />
        ) : error ? (
          <ErrorState message={error} onRetry={refresh} />
        ) : data && data.items.length === 0 ? (
          <EmptyState
            icon={ShieldCheck}
            title="No recovery actions match"
            message="Create recommendations from a failed transaction in AI Diagnosis or Transactions, or clear the filters."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="data-table min-w-[960px]">
              <thead>
                <tr>
                  <th>Proposed action</th>
                  <th>Status</th>
                  <th>Policy gate</th>
                  <th>Outcome / rationale</th>
                  <th>Approval</th>
                  <th>Created</th>
                  <th className="text-right">Controls</th>
                </tr>
              </thead>
              <tbody>
                {data?.items.map((action) => (
                  <tr key={action.id} className="align-top">
                    <td>
                      <div className="font-mono text-[11px] text-[#707987]">#{action.id}</div>
                      <div className="mt-0.5 font-medium text-[#E8EAED]">
                        {prettifyLabel(action.action_type)}
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-[#3B82F6]">
                        Txn #{action.transaction_id}
                      </div>
                    </td>
                    <td>
                      <Badge tone={STATUS_TONE[action.action_status] ?? "neutral"} dot>
                        {prettifyLabel(action.action_status)}
                      </Badge>
                      {action.executed_at && (
                        <div className="tabular-num mt-1 text-[11px] text-[#707987]">
                          Executed {formatDateTime(action.executed_at)}
                        </div>
                      )}
                    </td>
                    <td>
                      {action.policy_result ? (
                        <Badge tone={policyTone(action.policy_result)}>
                          {prettifyLabel(action.policy_result)}
                        </Badge>
                      ) : (
                        <span className="text-[#707987]">—</span>
                      )}
                      {action.scheduled_at && (
                        <div className="tabular-num mt-1 text-[11px] text-[#707987]">
                          Scheduled {formatDateTime(action.scheduled_at)}
                        </div>
                      )}
                    </td>
                    <td className="max-w-[280px]">
                      <ExecutionSummary action={action} />
                    </td>
                    <td>
                      {action.approved_by ? (
                        <div className="text-[12px]">
                          <div className="font-medium text-[#E8EAED]">{action.approved_by}</div>
                          {action.approved_at && (
                            <div className="tabular-num mt-0.5 text-[11px] text-[#707987]">
                              {formatDateTime(action.approved_at)}
                            </div>
                          )}
                          {action.approval_note && (
                            <div className="mt-0.5 text-[11px] text-[#A0A7B2]" title={action.approval_note}>
                              “{action.approval_note}”
                            </div>
                          )}
                        </div>
                      ) : (
                        <span className="text-[#707987]">—</span>
                      )}
                    </td>
                    <td className="tabular-num whitespace-nowrap text-[12px] text-[#A0A7B2]">
                      {formatDateTime(action.created_at)}
                    </td>
                    <td>
                      <div className="flex justify-end gap-1.5">
                        {action.action_status === "pending_approval" && (
                          <button
                            type="button"
                            onClick={() => {
                              setModalError(null);
                              setModal({ kind: "approve", action });
                            }}
                            className="btn-emerald h-7 px-2.5 text-[11px]"
                          >
                            <ShieldCheck className="h-3 w-3" /> Approve
                          </button>
                        )}
                        {action.action_status === "approved" && (
                          <button
                            type="button"
                            onClick={() => {
                              setModalError(null);
                              setModal({ kind: "execute", action });
                            }}
                            className="btn-primary h-7 px-2.5 text-[11px]"
                          >
                            <Play className="h-3 w-3" /> Execute
                          </button>
                        )}
                        {(action.action_status === "pending_approval" ||
                          action.action_status === "approved") && (
                          <button
                            type="button"
                            onClick={() => {
                              setModalError(null);
                              setModal({ kind: "cancel", action });
                            }}
                            className="btn-danger h-7 px-2.5 text-[11px]"
                          >
                            <Ban className="h-3 w-3" /> Cancel
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {data && data.total > 0 && (
          <div className="flex items-center justify-between gap-3 border-t border-[#1D2229] px-4 py-3 text-[12px] text-[#707987]">
            <span className="tabular-num">
              Showing {formatNumber((data.page - 1) * data.page_size + 1)}–
              {formatNumber(Math.min(data.page * data.page_size, data.total))} of{" "}
              {formatNumber(data.total)} actions
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={data.page <= 1 || loading}
                onClick={() => setPage((current) => Math.max(1, current - 1))}
                className="btn-ghost h-8 px-2.5 text-[12px]"
              >
                Previous
              </button>
              <span className="tabular-num">
                Page {data.page} / {Math.max(1, data.pages)}
              </span>
              <button
                type="button"
                disabled={data.page >= data.pages || loading}
                onClick={() => setPage((current) => current + 1)}
                className="btn-ghost h-8 px-2.5 text-[12px]"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Verified recoveries and payment links */}
      {summary && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.6fr_1fr]">
          <section className="card overflow-hidden">
            <div className="flex items-center justify-between border-b border-[#1D2229] px-5 py-4">
              <div>
                <h2 className="section-title">Recent verified recoveries</h2>
                <p className="section-subtitle">
                  Only orders with a subsequent verified successful payment attempt are counted as recovered.
                </p>
              </div>
              <Badge tone="success" dot>
                Payment verified
              </Badge>
            </div>
            {summary.recent_verified_recoveries.length === 0 ? (
              <EmptyState
                icon={CircleDollarSign}
                title="No verified recoveries yet"
                message="Recovered orders appear when a customer completes a later successful attempt within the observation window."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="data-table min-w-[560px]">
                  <thead>
                    <tr>
                      <th>Order</th>
                      <th>Customer</th>
                      <th className="text-right">Revenue impact</th>
                      <th>Recovered at</th>
                      <th>First failure</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.recent_verified_recoveries.map((item) => (
                      <tr key={item.order_id}>
                        <td className="font-mono text-[12px] text-[#3B82F6]">{item.order_id}</td>
                        <td className="text-[13px] text-[#E8EAED]">{item.customer_name ?? "Unknown"}</td>
                        <td className="tabular-num text-right font-semibold text-[#10B981]">
                          {formatPaise(item.amount_paise)}
                        </td>
                        <td className="tabular-num whitespace-nowrap text-[12px] text-[#A0A7B2]">
                          {item.recovered_at ? formatDateTime(item.recovered_at) : "—"}
                        </td>
                        <td className="text-[12px] text-[#A0A7B2]">
                          {item.first_failure_category ? prettifyLabel(item.first_failure_category) : "Unknown"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card p-5">
            <div className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-[#3B82F6]" />
              <h2 className="section-title">Recovery payment links</h2>
            </div>
            <p className="section-subtitle">
              Payment links generated through the configured Razorpay client.
            </p>
            <dl className="mt-4 grid grid-cols-2 gap-3 text-[12px]">
              <div className="card-subtle p-3">
                <dt className="text-[#707987]">Total links</dt>
                <dd className="tabular-num mt-1 text-[20px] font-semibold text-[#E8EAED]">
                  {formatNumber(summary.payment_links.total)}
                </dd>
              </div>
              <div className="card-subtle p-3">
                <dt className="text-[#707987]">Open links</dt>
                <dd className="tabular-num mt-1 text-[20px] font-semibold text-[#3B82F6]">
                  {formatNumber(summary.payment_links.open)}
                </dd>
              </div>
            </dl>
            <div className="mt-4 space-y-2">
              <div className="text-[11px] font-medium text-[#707987]">Links by status</div>
              {Object.keys(summary.payment_links.by_status).length === 0 ? (
                <div className="text-[12px] text-[#707987]">No payment links created yet.</div>
              ) : (
                <ul className="space-y-1.5 text-[12px]">
                  {Object.entries(summary.payment_links.by_status).map(([status, count]) => (
                    <li
                      key={status}
                      className="flex items-center justify-between rounded-[8px] border border-[#1D2229] bg-[#111419] px-3 py-2"
                    >
                      <span className="text-[#A0A7B2]">{prettifyLabel(status)}</span>
                      <span className="tabular-num font-semibold text-[#E8EAED]">{formatNumber(count)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="mt-4 space-y-1.5 border-t border-[#1D2229] pt-3">
              <div className="text-[11px] font-medium text-[#707987]">Providers</div>
              {Object.keys(summary.payment_links.by_provider).length === 0 ? (
                <div className="text-[12px] text-[#707987]">No provider usage yet.</div>
              ) : (
                Object.entries(summary.payment_links.by_provider).map(([provider, count]) => (
                  <div key={provider} className="flex items-center justify-between text-[12px]">
                    <span className="font-mono text-[#A0A7B2]">{provider}</span>
                    <span className="tabular-num font-medium text-[#E8EAED]">{formatNumber(count)}</span>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      )}

      <VoiceRecoveryPanel onChanged={refresh} />

      {modal && (
        <ActionModal
          modal={modal}
          busy={modalBusy}
          error={modalError}
          onClose={() => setModal(null)}
          onSubmit={(fields) => void handleModalSubmit(fields)}
        />
      )}
    </div>
  );
}
