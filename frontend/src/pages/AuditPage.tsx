import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Download, FileClock, RefreshCw, RotateCcw, ShieldAlert, ShieldCheck } from "lucide-react";

import PageHeader from "../components/PageHeader";
import { ErrorState } from "../components/StateViews";
import { Badge, EmptyState, SkeletonRows, inputClass, type BadgeTone } from "../components/Ui";
import { fetchAudit, fetchAuditFacets, getApiError, verifyAuditChain } from "../lib/api";
import { formatDateTime, formatNumber, prettifyLabel } from "../lib/format";
import type { AuditFacets, AuditListResponse, AuditVerifyResponse } from "../types";

const POLICY_TONE: Record<string, BadgeTone> = {
  allowed: "success",
  approved: "success",
  requires_approval: "warning",
  blocked: "danger",
  denied: "danger",
  rejected: "danger",
};

const EVENT_TONE: Record<string, BadgeTone> = {
  agent_analysis: "info",
  recovery_recommended: "info",
  recovery_approved: "success",
  recovery_executed: "success",
  policy_blocked: "danger",
  recovery_execution_failed: "danger",
  recovery_cancelled: "neutral",
  workflow_stopped: "neutral",
  agent_paused: "warning",
  agent_resumed: "success",
  payment_link_created: "info",
  payment_link_paid: "success",
  payment_link_cancelled: "neutral",
  payment_link_synced: "info",
};

const PAGE_SIZE = 15;

export default function AuditPage() {
  const [facets, setFacets] = useState<AuditFacets | null>(null);
  const [data, setData] = useState<AuditListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [eventType, setEventType] = useState("");
  const [actorType, setActorType] = useState("");
  const [policyResult, setPolicyResult] = useState("");
  const [txnInput, setTxnInput] = useState("");
  const [txnFilter, setTxnFilter] = useState<number | undefined>(undefined);
  const [expandId, setExpandId] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [chainStatus, setChainStatus] = useState<AuditVerifyResponse | null>(null);

  useEffect(() => {
    fetchAuditFacets()
      .then(setFacets)
      .catch(() => {
        // Fallback empty options if facets fail
      });
    verifyAuditChain()
      .then(setChainStatus)
      .catch(() => {
        setChainStatus(null);
      });
  }, [reloadKey]);

  useEffect(() => {
    setPage(1);
  }, [eventType, actorType, policyResult, txnFilter]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    fetchAudit({
      page,
      page_size: PAGE_SIZE,
      event_type: eventType || undefined,
      actor_type: actorType || undefined,
      policy_result: policyResult || undefined,
      transaction_id: txnFilter,
    })
      .then((result) => {
        if (!active) return;
        setData(result);
        setExpandId(null);
      })
      .catch((err) => {
        if (active) setError(getApiError(err, "Audit events could not be loaded."));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [page, eventType, actorType, policyResult, txnFilter, reloadKey]);

  const applyTxnFilter = () => {
    const trimmed = txnInput.trim();
    if (!trimmed) {
      setTxnFilter(undefined);
      return;
    }
    const parsed = Number(trimmed);
    if (Number.isInteger(parsed) && parsed > 0) {
      setTxnFilter(parsed);
    } else {
      setError("Transaction filter must be a positive whole number.");
    }
  };

  const resetFilters = () => {
    setEventType("");
    setActorType("");
    setPolicyResult("");
    setTxnInput("");
    setTxnFilter(undefined);
    setError(null);
    setPage(1);
  };

  const refresh = useCallback(() => setReloadKey((key) => key + 1), []);

  const hasFilters = Boolean(eventType || actorType || policyResult || txnFilter);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Intelligence"
        title="Audit Centre"
        description="Immutable ledger of payment events, AI recommendations, policy evaluations, approvals, and executions."
        meta={
          chainStatus ? (
            <Badge tone={chainStatus.verified ? "success" : "danger"} dot>
              {chainStatus.verified ? (
                <ShieldCheck className="h-3 w-3" />
              ) : (
                <ShieldAlert className="h-3 w-3" />
              )}
              {chainStatus.verified
                ? `Chain verified (${formatNumber(chainStatus.checked_entries)} entries)`
                : `Chain mismatch at #${chainStatus.broken_at_id ?? "?"}`}
            </Badge>
          ) : undefined
        }
        actions={
          <>
            <a
              href="/api/audit/export"
              download="recoverai_audit_export.csv"
              className="btn-secondary"
            >
              <Download className="h-3.5 w-3.5" />
              Export CSV
            </a>
            <button type="button" onClick={refresh} disabled={loading} className="btn-ghost">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </>
        }
      />

      <section className="card overflow-hidden">
        <div className="border-b border-[#1D2229] p-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-[1fr_1fr_1fr_1fr_auto]">
            <label className="block">
              <span className="field-label">Event type</span>
              <select
                value={eventType}
                onChange={(event) => setEventType(event.target.value)}
                className={inputClass}
              >
                <option value="">All events</option>
                {(facets?.event_types ?? []).map((item) => (
                  <option key={item} value={item}>
                    {prettifyLabel(item)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="field-label">Actor</span>
              <select
                value={actorType}
                onChange={(event) => setActorType(event.target.value)}
                className={inputClass}
              >
                <option value="">All actors</option>
                {(facets?.actor_types ?? []).map((item) => (
                  <option key={item} value={item}>
                    {prettifyLabel(item)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="field-label">Policy result</span>
              <select
                value={policyResult}
                onChange={(event) => setPolicyResult(event.target.value)}
                className={inputClass}
              >
                <option value="">All results</option>
                {(facets?.policy_results ?? []).map((item) => (
                  <option key={item} value={item}>
                    {prettifyLabel(item)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="field-label">Transaction ID</span>
              <div className="flex gap-2">
                <input
                  value={txnInput}
                  onChange={(event) => setTxnInput(event.target.value.replace(/[^0-9]/g, ""))}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") applyTxnFilter();
                  }}
                  placeholder="e.g. 123"
                  inputMode="numeric"
                  className={inputClass}
                />
                <button type="button" onClick={applyTxnFilter} className="btn-secondary shrink-0">
                  Apply
                </button>
              </div>
            </label>
            <div className="flex items-end">
              <button
                type="button"
                onClick={resetFilters}
                disabled={!hasFilters && txnInput === ""}
                className="btn-ghost"
              >
                <RotateCcw className="h-3.5 w-3.5" /> Reset
              </button>
            </div>
          </div>
        </div>

        {loading && !data ? (
          <SkeletonRows count={7} />
        ) : error && !data ? (
          <ErrorState message={error} onRetry={refresh} />
        ) : data && data.items.length === 0 ? (
          <EmptyState
            icon={FileClock}
            title="No audit events match"
            message="Adjust the filters or run an agent analysis, recommendation, or approval to create audit events."
          />
        ) : (
          <>
            {error && (
              <div className="border-b border-[#1D2229] bg-[#EF4444]/10 px-4 py-2 text-[12px] text-[#EF4444]">
                {error}
                <button type="button" onClick={() => setError(null)} className="ml-2 underline">
                  Dismiss
                </button>
              </div>
            )}
            <div className="overflow-x-auto">
              <table className="data-table min-w-[980px]">
                <thead>
                  <tr>
                    <th className="w-9" aria-label="Expand metadata" />
                    <th>Timestamp</th>
                    <th>Event</th>
                    <th>Reference</th>
                    <th>Actor</th>
                    <th>State transition</th>
                    <th>Policy</th>
                    <th>Action description</th>
                  </tr>
                </thead>
                <tbody>
                  {data?.items.map((log) => {
                    const expanded = expandId === log.id;
                    const hasMeta = Boolean(log.metadata && Object.keys(log.metadata).length > 0);
                    return (
                      <FragmentRow
                        key={log.id}
                        log={log}
                        expanded={expanded}
                        hasMeta={hasMeta}
                        onToggle={() => setExpandId(expanded ? null : log.id)}
                      />
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}

        {data && data.total > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#1D2229] px-4 py-3 text-[12px] text-[#707987]">
            <span className="tabular-num">
              Showing {formatNumber((data.page - 1) * data.page_size + 1)}–
              {formatNumber(Math.min(data.page * data.page_size, data.total))} of{" "}
              {formatNumber(data.total)} events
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
    </div>
  );
}

function FragmentRow({
  log,
  expanded,
  hasMeta,
  onToggle,
}: {
  log: AuditListResponse["items"][number];
  expanded: boolean;
  hasMeta: boolean;
  onToggle: () => void;
}) {
  return (
    <>
      <tr className="align-top">
        <td>
          <button
            type="button"
            onClick={onToggle}
            disabled={!hasMeta}
            aria-label={expanded ? "Hide event metadata" : "Show event metadata"}
            className="rounded-[6px] p-1 text-[#707987] transition-colors hover:bg-[#1B2027] hover:text-[#E8EAED] disabled:opacity-25"
          >
            {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          </button>
        </td>
        <td className="tabular-num whitespace-nowrap text-[12px] text-[#A0A7B2]">
          {formatDateTime(log.created_at)}
        </td>
        <td>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone={EVENT_TONE[log.event_type] ?? "neutral"}>{prettifyLabel(log.event_type)}</Badge>
            {log.metadata?.reconciliation === true && <Badge tone="info">Reconciliation</Badge>}
          </div>
        </td>
        <td>
          {log.transaction_id !== null ? (
            <span className="font-mono text-[12px] text-[#3B82F6]">Txn #{log.transaction_id}</span>
          ) : (
            <span className="text-[#707987]">—</span>
          )}
        </td>
        <td className="text-[12px] text-[#E8EAED]">{prettifyLabel(log.actor_type)}</td>
        <td className="whitespace-nowrap text-[12px]">
          {log.previous_state || log.new_state ? (
            <span className="font-mono text-[11px] text-[#A0A7B2]">
              {log.previous_state ?? "—"} <span className="text-[#707987]">→</span>{" "}
              <span className="text-[#E8EAED]">{log.new_state ?? "—"}</span>
            </span>
          ) : (
            <span className="text-[#707987]">—</span>
          )}
        </td>
        <td>
          {log.policy_result ? (
            <Badge tone={POLICY_TONE[log.policy_result] ?? "neutral"}>
              {prettifyLabel(log.policy_result)}
            </Badge>
          ) : (
            <span className="text-[#707987]">—</span>
          )}
        </td>
        <td className="max-w-[340px] text-[12px] leading-relaxed text-[#A0A7B2]">
          {log.decision_reason ?? <span className="text-[#707987]">—</span>}
        </td>
      </tr>
      {expanded && hasMeta && (
        <tr className="bg-[#111419]">
          <td colSpan={8} className="px-5 py-3.5">
            <div className="mb-1.5 font-mono text-[11px] text-[#707987]">
              Event metadata · log #{log.id}
            </div>
            <pre className="max-h-64 overflow-auto rounded-[8px] border border-[#252A32] bg-[#0B0D10] p-3 font-mono text-[11px] leading-relaxed text-[#A0A7B2]">
              {JSON.stringify(log.metadata, null, 2)}
            </pre>
          </td>
        </tr>
      )}
    </>
  );
}
