import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BrainCircuit,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ChevronsUpDown,
  Cpu,
  FileText,
  History,
  Layers,
  RefreshCw,
  RotateCcw,
  Search,
  SearchX,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";

import PageHeader from "../components/PageHeader";
import OrderTimelineDrawer from "../components/OrderTimelineDrawer";
import { ErrorState } from "../components/StateViews";
import { Badge, inputClass, SkeletonRows, type BadgeTone } from "../components/Ui";
import {
  createDiagnosis,
  createPrediction,
  fetchAudit,
  fetchDiagnosis,
  fetchPrediction,
  fetchRecovery,
  fetchTransactionDetail,
  fetchTransactionFacets,
  fetchTransactions,
  getApiError,
  recommendRecovery,
} from "../lib/api";
import { formatDateTime, formatNumber, formatPaise, formatPercent, prettifyLabel } from "../lib/format";
import type {
  AuditLog,
  DiagnosisResponse,
  PredictionResponse,
  RecoveryAction,
  Transaction,
  TransactionDetail,
  TransactionFacets,
  TransactionListResponse,
} from "../types";

type SortKey =
  | "created_at"
  | "amount_paise"
  | "payment_status"
  | "payment_method"
  | "failure_category"
  | "payment_id";
type SortOrder = "asc" | "desc";

const DEFAULT_STATUSES = ["created", "pending", "failed", "succeeded", "cancelled", "refunded"];
const DEFAULT_METHODS = ["upi", "card", "netbanking", "wallet", "emi", "paylater"];
const DEFAULT_CATEGORIES = [
  "temporary_gateway_issue",
  "payment_declined",
  "customer_action_required",
  "timeout",
  "authentication_failure",
  "unknown_failure",
];
const DEFAULT_SOURCES = [
  "synthetic_demo",
  "razorpay_test",
  "razorpay_mock",
  "csv_import",
  "manual",
];

function mergeOptions(primary: string[], extra: string[] | undefined): string[] {
  return Array.from(new Set([...primary, ...(extra ?? [])]));
}

const STATUS_TONE: Record<string, BadgeTone> = {
  succeeded: "success",
  failed: "danger",
  pending: "warning",
  created: "info",
  cancelled: "neutral",
  refunded: "cyan",
};

const STATUS_DOTS: Record<string, string> = {
  succeeded: "bg-[#10B981]",
  failed: "bg-[#EF4444]",
  pending: "bg-[#F59E0B]",
  created: "bg-[#3B82F6]",
  cancelled: "bg-[#707987]",
  refunded: "bg-[#60A5FA]",
};

function StatusBadge({ status }: { status: string }) {
  return (
    <Badge tone={STATUS_TONE[status] ?? "neutral"} dot>
      {prettifyLabel(status)}
    </Badge>
  );
}

function sourceMeta(source: string): { label: string; tone: BadgeTone } {
  switch (source) {
    case "synthetic_demo":
      return { label: "Synthetic Demo", tone: "warning" };
    case "razorpay_test":
      return { label: "Razorpay Test", tone: "success" };
    case "razorpay_mock":
      return { label: "Razorpay Mock", tone: "warning" };
    case "csv_import":
      return { label: "CSV Import", tone: "info" };
    default:
      return { label: "Manual", tone: "neutral" };
  }
}

function SourceBadge({ source }: { source: string }) {
  const meta = sourceMeta(source);
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
}

interface SortHeaderProps {
  label: string;
  sortKey: SortKey;
  currentKey: SortKey;
  currentOrder: SortOrder;
  onSort: (key: SortKey) => void;
  align?: "left" | "right";
}

function SortHeader({ label, sortKey, currentKey, currentOrder, onSort, align = "left" }: SortHeaderProps) {
  const active = currentKey === sortKey;
  const Icon = active ? (currentOrder === "asc" ? ArrowUp : ArrowDown) : ChevronsUpDown;
  return (
    <th className={align === "right" ? "text-right" : "text-left"}>
      <button
        type="button"
        onClick={() => onSort(sortKey)}
        className={`inline-flex items-center gap-1 transition-colors hover:text-[#E8EAED] ${
          active ? "text-[#E8EAED]" : "text-[#707987]"
        } ${align === "right" ? "flex-row-reverse" : ""}`}
      >
        {label}
        <Icon className="h-3 w-3" />
      </button>
    </th>
  );
}

function FilterField({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="field-label">{label}</span>
      {children}
    </label>
  );
}

export default function TransactionsPage() {
  const [searchParams] = useSearchParams();
  const initialSearch = searchParams.get("search") ?? "";
  const [searchInput, setSearchInput] = useState(initialSearch);
  const [debouncedSearch, setDebouncedSearch] = useState(initialSearch.trim());
  const [status, setStatus] = useState("");
  const [method, setMethod] = useState("");
  const [category, setCategory] = useState("");
  const [source, setSource] = useState("");
  const [scenario, setScenario] = useState("");
  const [timelineOrderId, setTimelineOrderId] = useState<string | null>(null);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [sortBy, setSortBy] = useState<SortKey>("created_at");
  const [sortOrder, setSortOrder] = useState<SortOrder>("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  const [data, setData] = useState<TransactionListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [facets, setFacets] = useState<TransactionFacets | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const requestSeq = useRef(0);
  const backgroundReload = useRef(false);

  // Auto-refresh so a signed webhook or reconciliation updates the table live.
  useEffect(() => {
    const refresh = () => {
      backgroundReload.current = true;
      setReloadKey((key) => key + 1);
    };
    const timer = window.setInterval(refresh, 5000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(searchInput.trim()), 350);
    return () => clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    setPage(1);
  }, [debouncedSearch]);

  useEffect(() => {
    let active = true;
    fetchTransactionFacets()
      .then((result) => {
        if (active) setFacets(result);
      })
      .catch(() => {
        // Fallback options used if facets fail.
      });
    return () => {
      active = false;
    };
  }, [reloadKey]);

  const dateRangeInvalid = Boolean(dateFrom && dateTo && dateFrom > dateTo);

  useEffect(() => {
    const seq = ++requestSeq.current;
    const isBackground = backgroundReload.current;
    backgroundReload.current = false;
    if (dateRangeInvalid) {
      setLoading(false);
      setError("The start date must be on or before the end date.");
      return;
    }
    if (!isBackground) {
      setLoading(true);
      setError(null);
    }
    fetchTransactions({
      page,
      page_size: pageSize,
      search: debouncedSearch || undefined,
      status: status || undefined,
      method: method || undefined,
      failure_category: category || undefined,
      source: source || undefined,
      scenario: scenario || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      sort_by: sortBy,
      sort_order: sortOrder,
    })
      .then((result) => {
        if (seq === requestSeq.current) {
          setData(result);
          setError(null);
        }
      })
      .catch(() => {
        if (seq === requestSeq.current) {
          setError("Transactions could not be loaded. Confirm the FastAPI server is running on port 8000.");
        }
      })
      .finally(() => {
        if (seq === requestSeq.current) setLoading(false);
      });
  }, [
    page,
    pageSize,
    debouncedSearch,
    status,
    method,
    category,
    source,
    scenario,
    dateFrom,
    dateTo,
    sortBy,
    sortOrder,
    reloadKey,
    dateRangeInvalid,
  ]);

  const statusOptions = useMemo(() => mergeOptions(DEFAULT_STATUSES, facets?.statuses), [facets]);
  const methodOptions = useMemo(() => mergeOptions(DEFAULT_METHODS, facets?.methods), [facets]);
  const categoryOptions = useMemo(
    () => mergeOptions(DEFAULT_CATEGORIES, facets?.failure_categories),
    [facets],
  );
  const sourceOptions = useMemo(() => mergeOptions(DEFAULT_SOURCES, facets?.sources), [facets]);

  const hasFilters = Boolean(searchInput || status || method || category || source || scenario || dateFrom || dateTo);

  const resetFilters = () => {
    setSearchInput("");
    setDebouncedSearch("");
    setStatus("");
    setMethod("");
    setCategory("");
    setSource("");
    setScenario("");
    setDateFrom("");
    setDateTo("");
    setPage(1);
  };

  const handleSort = (key: SortKey) => {
    if (sortBy === key) {
      setSortOrder((order) => (order === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(key);
      setSortOrder(key === "created_at" || key === "amount_paise" ? "desc" : "asc");
    }
    setPage(1);
  };

  const closeDrawer = useCallback(() => setSelectedId(null), []);

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const from = data && total > 0 ? (data.page - 1) * data.page_size + 1 : 0;
  const to = data ? Math.min(data.page * data.page_size, total) : 0;
  const pages = data?.pages ?? 0;
  const showSkeleton = loading && data === null;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Workspace"
        title="Transactions"
        description="Search payment attempts, inspect failure evidence, and follow each order across retries."
        actions={
          <>
            {data && (
              <span className="tabular-num hidden text-[12px] text-[#707987] sm:inline">
                {formatNumber(total)} attempts
              </span>
            )}
            <button type="button" onClick={() => setReloadKey((key) => key + 1)} disabled={loading} className="btn-ghost">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </>
        }
      />

      {/* Filters */}
      <section className="card space-y-3.5 p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <label className="block flex-1">
            <span className="field-label">Search</span>
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#707987]" />
              <input
                type="search"
                value={searchInput}
                onChange={(event) => setSearchInput(event.target.value)}
                placeholder="Payment ID, order ID, customer name or email"
                className={`${inputClass} pl-9`}
                aria-label="Search transactions"
              />
            </div>
          </label>
          <button
            type="button"
            onClick={resetFilters}
            disabled={!hasFilters}
            className="btn-ghost shrink-0"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset filters
          </button>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-7">
          <FilterField label="Status">
            <select
              value={status}
              onChange={(event) => {
                setStatus(event.target.value);
                setPage(1);
              }}
              className={inputClass}
              aria-label="Filter by status"
            >
              <option value="">All statuses</option>
              {statusOptions.map((option) => (
                <option key={option} value={option}>
                  {prettifyLabel(option)}
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Method">
            <select
              value={method}
              onChange={(event) => {
                setMethod(event.target.value);
                setPage(1);
              }}
              className={inputClass}
              aria-label="Filter by payment method"
            >
              <option value="">All methods</option>
              {methodOptions.map((option) => (
                <option key={option} value={option}>
                  {prettifyLabel(option)}
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Failure category">
            <select
              value={category}
              onChange={(event) => {
                setCategory(event.target.value);
                setPage(1);
              }}
              className={inputClass}
              aria-label="Filter by failure category"
            >
              <option value="">All categories</option>
              {categoryOptions.map((option) => (
                <option key={option} value={option}>
                  {prettifyLabel(option)}
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Source">
            <select
              value={source}
              onChange={(event) => {
                setSource(event.target.value);
                setPage(1);
              }}
              className={inputClass}
              aria-label="Filter by data source"
            >
              <option value="">All sources</option>
              {sourceOptions.map((option) => (
                <option key={option} value={option}>
                  {sourceMeta(option).label}
                </option>
              ))}
            </select>
          </FilterField>
          <FilterField label="Scenario">
            <select
              value={scenario}
              onChange={(event) => {
                setScenario(event.target.value);
                setPage(1);
              }}
              className={inputClass}
              aria-label="Filter by scenario"
            >
              <option value="">All scenarios</option>
              <option value="payment_degradation">Payment Degradation</option>
              <option value="failed_subscription">Failed Subscription</option>
              <option value="mandate_retry">Mandate Retry</option>
              <option value="b2b_receivables">B2B Receivables</option>
              <option value="checkout_abandonment">Checkout Abandonment</option>
              <option value="hard_decline">Hard Decline</option>
            </select>
          </FilterField>
          <FilterField label="From date">
            <input
              type="date"
              value={dateFrom}
              onChange={(event) => {
                setDateFrom(event.target.value);
                setPage(1);
              }}
              max={dateTo || undefined}
              className={`${inputClass} [color-scheme:dark]`}
              aria-label="Filter from date"
            />
          </FilterField>
          <FilterField label="To date">
            <input
              type="date"
              value={dateTo}
              onChange={(event) => {
                setDateTo(event.target.value);
                setPage(1);
              }}
              min={dateFrom || undefined}
              className={`${inputClass} [color-scheme:dark]`}
              aria-label="Filter to date"
            />
          </FilterField>
        </div>
      </section>

      {error && <ErrorState message={error} onRetry={() => setReloadKey((key) => key + 1)} />}

      {!error && (
        <section className={`card overflow-hidden ${loading && data ? "opacity-75" : ""}`}>
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1D2229] px-4 py-3">
            <div className="tabular-num text-[12px] text-[#A0A7B2]">
              {loading && data
                ? "Refreshing…"
                : data
                  ? `Showing ${formatNumber(from)}–${formatNumber(to)} of ${formatNumber(total)} attempts`
                  : "Loading…"}
            </div>
            <div className="flex items-center gap-2 text-[12px] text-[#707987]">
              <span>Rows</span>
              <select
                value={pageSize}
                onChange={(event) => {
                  setPageSize(Number(event.target.value));
                  setPage(1);
                }}
                className="h-7 rounded-[6px] border border-[#252A32] bg-[#111419] px-2 text-[12px] text-[#E8EAED] outline-none focus:border-[#3B82F6]/60"
                aria-label="Rows per page"
              >
                {[10, 20, 50].map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {showSkeleton ? (
            <SkeletonRows count={8} />
          ) : items.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
              <div className="grid h-10 w-10 place-items-center rounded-[10px] border border-[#252A32] bg-[#111419] text-[#707987]">
                <SearchX className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-[14px] font-medium text-[#E8EAED]">
                  {hasFilters ? "No transactions match these filters" : "No transactions yet"}
                </h3>
                <p className="mx-auto mt-1 max-w-sm text-[12px] leading-relaxed text-[#707987]">
                  {hasFilters
                    ? "Adjust the search text, filters, or date range to see more payment attempts."
                    : "Create transactions through the API, import a CSV file, or send a Razorpay webhook."}
                </p>
              </div>
              {hasFilters && (
                <button type="button" onClick={resetFilters} className="btn-secondary mt-1">
                  <RotateCcw className="h-3.5 w-3.5" />
                  Clear filters
                </button>
              )}
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="data-table min-w-[1040px]">
                  <thead>
                    <tr>
                      <SortHeader
                        label="Payment reference"
                        sortKey="payment_id"
                        currentKey={sortBy}
                        currentOrder={sortOrder}
                        onSort={handleSort}
                      />
                      <th>Customer</th>
                      <SortHeader
                        label="Amount"
                        sortKey="amount_paise"
                        currentKey={sortBy}
                        currentOrder={sortOrder}
                        onSort={handleSort}
                        align="right"
                      />
                      <SortHeader
                        label="Method"
                        sortKey="payment_method"
                        currentKey={sortBy}
                        currentOrder={sortOrder}
                        onSort={handleSort}
                      />
                      <SortHeader
                        label="Status"
                        sortKey="payment_status"
                        currentKey={sortBy}
                        currentOrder={sortOrder}
                        onSort={handleSort}
                      />
                      <SortHeader
                        label="Failure category"
                        sortKey="failure_category"
                        currentKey={sortBy}
                        currentOrder={sortOrder}
                        onSort={handleSort}
                      />
                      <th className="text-center">Attempt</th>
                      <SortHeader
                        label="Created"
                        sortKey="created_at"
                        currentKey={sortBy}
                        currentOrder={sortOrder}
                        onSort={handleSort}
                      />
                      <th>Source</th>
                      <th className="text-right">Proof</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((txn) => (
                      <tr
                        key={txn.id}
                        onClick={() => setSelectedId(txn.id)}
                        className="cursor-pointer"
                      >
                        <td>
                          <button
                            type="button"
                            onClick={(event) => {
                              event.stopPropagation();
                              setSelectedId(txn.id);
                            }}
                            className="font-mono text-[12px] font-medium text-[#3B82F6] hover:underline"
                          >
                            {txn.payment_id}
                          </button>
                          <div className="mt-0.5 font-mono text-[11px] text-[#707987]">{txn.order_id}</div>
                        </td>
                        <td>
                          <div className="max-w-[190px] truncate text-[13px] font-medium text-[#E8EAED]">
                            {txn.customer.name}
                          </div>
                          <div className="max-w-[190px] truncate text-[11px] text-[#707987]">
                            {txn.customer.email}
                          </div>
                        </td>
                        <td className="tabular-num text-right font-semibold text-[#E8EAED]">
                          {formatPaise(txn.amount_paise)}
                        </td>
                        <td className="text-[12px] text-[#A0A7B2]">
                          {txn.payment_method ? prettifyLabel(txn.payment_method) : "—"}
                        </td>
                        <td>
                          <StatusBadge status={txn.payment_status} />
                        </td>
                        <td className="text-[12px] text-[#A0A7B2]">
                          {txn.failure_category ? (
                            <span className={txn.failure_category === "unknown_failure" ? "text-[#707987]" : ""}>
                              {prettifyLabel(txn.failure_category)}
                            </span>
                          ) : (
                            <span className="text-[#707987]">—</span>
                          )}
                        </td>
                        <td className="tabular-num text-center font-mono text-[12px] text-[#A0A7B2]">
                          #{txn.attempt_number}
                        </td>
                        <td className="tabular-num whitespace-nowrap text-[12px] text-[#A0A7B2]">
                          {formatDateTime(txn.created_at)}
                        </td>
                        <td>
                          <SourceBadge source={txn.source} />
                        </td>
                        <td className="text-right">
                          <button
                            type="button"
                            onClick={(event) => {
                              event.stopPropagation();
                              setTimelineOrderId(txn.order_id);
                            }}
                            className="btn-ghost h-7 px-2.5 text-[11px]"
                          >
                            Timeline
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-col items-center justify-between gap-3 border-t border-[#1D2229] px-4 py-3 sm:flex-row">
                <div className="tabular-num text-[12px] text-[#707987]">
                  Page {data?.page ?? 1} of {Math.max(pages, 1)} · {formatNumber(total)} attempts
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setPage((current) => Math.max(1, current - 1))}
                    disabled={loading || page <= 1}
                    className="btn-ghost h-8 px-2.5 text-[12px]"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    Previous
                  </button>
                  <button
                    type="button"
                    onClick={() => setPage((current) => current + 1)}
                    disabled={loading || page >= pages}
                    className="btn-ghost h-8 px-2.5 text-[12px]"
                  >
                    Next
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
      )}

      {selectedId !== null && <TransactionDrawer transactionId={selectedId} onClose={closeDrawer} />}
      {timelineOrderId !== null && (
        <OrderTimelineDrawer orderId={timelineOrderId} onClose={() => setTimelineOrderId(null)} />
      )}
    </div>
  );
}

function TransactionDrawer({
  transactionId,
  onClose,
}: {
  transactionId: number;
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<TransactionDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [prediction, setPrediction] = useState<PredictionResponse | null>(null);
  const [diagnosis, setDiagnosis] = useState<DiagnosisResponse | null>(null);
  const [recoveryActions, setRecoveryActions] = useState<RecoveryAction[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditLog[]>([]);
  const [intelLoading, setIntelLoading] = useState(true);
  const [intelBusy, setIntelBusy] = useState<"predict" | "diagnose" | "recommend" | null>(null);
  const [intelError, setIntelError] = useState<string | null>(null);
  const [intelNotice, setIntelNotice] = useState<string | null>(null);
  const [intelReload, setIntelReload] = useState(0);

  useEffect(() => {
    let active = true;
    setIntelLoading(true);
    setIntelError(null);
    Promise.allSettled([
      fetchPrediction(transactionId),
      fetchDiagnosis(transactionId),
      fetchRecovery({ page: 1, page_size: 5, transaction_id: transactionId }),
      fetchAudit({ page: 1, page_size: 8, transaction_id: transactionId }),
    ]).then(([predResult, diagResult, recoveryResult, auditResult]) => {
      if (!active) return;
      setPrediction(predResult.status === "fulfilled" ? predResult.value : null);
      setDiagnosis(diagResult.status === "fulfilled" ? diagResult.value : null);
      setRecoveryActions(recoveryResult.status === "fulfilled" ? recoveryResult.value.items : []);
      setAuditEvents(auditResult.status === "fulfilled" ? auditResult.value.items : []);
      if (recoveryResult.status === "rejected" || auditResult.status === "rejected") {
        const rejected =
          recoveryResult.status === "rejected"
            ? recoveryResult.reason
            : (auditResult as PromiseRejectedResult).reason;
        setIntelError(getApiError(rejected, "Recovery actions or audit events could not be loaded."));
      }
      setIntelLoading(false);
    });
    return () => {
      active = false;
    };
  }, [transactionId, intelReload]);

  const runPrediction = async () => {
    setIntelBusy("predict");
    setIntelError(null);
    setIntelNotice(null);
    try {
      const result = await createPrediction(transactionId);
      setPrediction(result);
      setIntelNotice(`Prediction stored with model ${result.model_version}.`);
    } catch (err) {
      setIntelError(getApiError(err, "Prediction could not be created."));
    } finally {
      setIntelBusy(null);
    }
  };

  const runDiagnosis = async () => {
    setIntelBusy("diagnose");
    setIntelError(null);
    setIntelNotice(null);
    try {
      const result = await createDiagnosis(transactionId);
      setDiagnosis(result);
      setIntelNotice(
        result.fallback_used
          ? `Diagnosis stored using ${result.provider} fallback.`
          : `Diagnosis stored using ${result.provider} (${result.model_name ?? "model"}).`,
      );
      setIntelReload((key) => key + 1);
    } catch (err) {
      setIntelError(getApiError(err, "Diagnosis could not be created."));
    } finally {
      setIntelBusy(null);
    }
  };

  const createRecommendation = async () => {
    setIntelBusy("recommend");
    setIntelError(null);
    setIntelNotice(null);
    try {
      const action = await recommendRecovery(transactionId);
      setIntelNotice(`Recovery action #${action.id} created (${prettifyLabel(action.action_status)}).`);
      setIntelReload((key) => key + 1);
    } catch (err) {
      setIntelError(getApiError(err, "Recovery recommendation could not be created."));
    } finally {
      setIntelBusy(null);
    }
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    fetchTransactionDetail(transactionId)
      .then((result) => {
        if (active) setDetail(result);
      })
      .catch(() => {
        if (active) setError("Transaction details could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [transactionId, reloadKey]);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label="Transaction details">
      <button
        type="button"
        aria-label="Close transaction details"
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-black/70"
      />
      <aside className="relative z-10 flex h-full w-full max-w-xl animate-slide-in flex-col border-l border-[#252A32] bg-[#111419] shadow-elevated">
        <div className="flex items-start justify-between gap-3 border-b border-[#1D2229] bg-[#14171C] px-6 py-4">
          <div className="min-w-0">
            <div className="text-[11px] font-medium text-[#707987]">Payment attempt</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-[14px] font-semibold text-[#E8EAED]">
                {detail?.payment_id ?? `#${transactionId}`}
              </span>
              {detail && <StatusBadge status={detail.payment_status} />}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="btn-icon"
            aria-label="Close details"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5">
          {loading && (
            <div className="space-y-3" aria-label="Loading transaction details">
              <div className="card p-4">
                <div className="skeleton h-4 w-24" />
                <div className="skeleton mt-3 h-7 w-40" />
              </div>
              <div className="card p-4">
                <div className="skeleton h-4 w-32" />
                <div className="skeleton mt-3 h-12 w-full" />
              </div>
            </div>
          )}

          {error && !loading && (
            <div className="card flex flex-col items-center gap-3 px-5 py-10 text-center">
              <AlertTriangle className="h-5 w-5 text-[#EF4444]" />
              <p className="text-[12px] text-[#A0A7B2]">{error}</p>
              <button
                type="button"
                onClick={() => setReloadKey((key) => key + 1)}
                className="btn-secondary"
              >
                Retry
              </button>
            </div>
          )}

          {detail && !loading && !error && (
            <>
              {/* Summary */}
              <section className="card p-4">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="text-[11px] font-medium text-[#707987]">Amount</div>
                    <div className="tabular-num mt-1 text-[24px] font-semibold tracking-tight text-[#E8EAED]">
                      {formatPaise(detail.amount_paise)}
                    </div>
                  </div>
                  <SourceBadge source={detail.source} />
                </div>

                <dl className="mt-4 grid grid-cols-1 gap-x-4 gap-y-3 border-t border-[#1D2229] pt-4 text-[12px] sm:grid-cols-2">
                  <div>
                    <dt className="text-[#707987]">Customer</dt>
                    <dd className="mt-0.5 font-medium text-[#E8EAED]">{detail.customer.name}</dd>
                    <dd className="break-all text-[#A0A7B2]">{detail.customer.email}</dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Order ID</dt>
                    <dd className="mt-0.5 break-all font-mono text-[#E8EAED]">{detail.order_id}</dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Payment method</dt>
                    <dd className="mt-0.5 text-[#E8EAED]">
                      {detail.payment_method ? prettifyLabel(detail.payment_method) : "Not provided"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Attempt</dt>
                    <dd className="tabular-num mt-0.5 text-[#E8EAED]">#{detail.attempt_number} for this order</dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Created</dt>
                    <dd className="tabular-num mt-0.5 text-[#E8EAED]">{formatDateTime(detail.created_at)}</dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Last updated</dt>
                    <dd className="tabular-num mt-0.5 text-[#E8EAED]">{formatDateTime(detail.updated_at)}</dd>
                  </div>
                </dl>
              </section>

              {/* Order summary */}
              <section className="card p-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Layers className="h-4 w-4 text-[#A0A7B2]" />
                    <h3 className="section-title">Order obligation</h3>
                  </div>
                  <div className="flex flex-wrap items-center justify-end gap-1.5">
                    {detail.order.at_risk ? (
                      <Badge tone="warning">
                        <ShieldAlert className="h-3 w-3" />
                        At risk
                      </Badge>
                    ) : (
                      <Badge tone="neutral">Not at risk</Badge>
                    )}
                    {detail.order.recovered && (
                      <Badge tone="success">
                        <CheckCircle2 className="h-3 w-3" />
                        Verified recovery
                      </Badge>
                    )}
                  </div>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-3 text-[12px]">
                  <div>
                    <div className="text-[#707987]">Attempts on order</div>
                    <div className="tabular-num mt-0.5 font-medium text-[#E8EAED]">
                      {detail.order.attempts_count}
                    </div>
                  </div>
                  <div>
                    <div className="text-[#707987]">Latest status</div>
                    <div className="mt-0.5 font-medium text-[#E8EAED]">
                      {prettifyLabel(detail.order.latest_status)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[#707987]">First attempt</div>
                    <div className="tabular-num mt-0.5 text-[#E8EAED]">
                      {formatDateTime(detail.order.first_attempt_at)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[#707987]">Latest attempt</div>
                    <div className="tabular-num mt-0.5 text-[#E8EAED]">
                      {formatDateTime(detail.order.latest_attempt_at)}
                    </div>
                  </div>
                </div>
                {detail.order.recovered_at && (
                  <div className="mt-3 text-[12px] text-[#10B981]">
                    Verified success after failure on {formatDateTime(detail.order.recovered_at)}.
                  </div>
                )}
              </section>

              {/* ML prediction and AI diagnosis */}
              <section className="card p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <BrainCircuit className="h-4 w-4 text-[#3B82F6]" />
                    <h3 className="section-title">ML & AI Intelligence</h3>
                  </div>
                  {detail.payment_status === "failed" && (
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => void runPrediction()}
                        disabled={intelBusy !== null}
                        className="btn-secondary h-7 px-2.5 text-[11px]"
                      >
                        <Cpu className="h-3 w-3" />
                        {intelBusy === "predict" ? "Running…" : prediction ? "Re-run ML" : "Run ML"}
                      </button>
                      <button
                        type="button"
                        onClick={() => void runDiagnosis()}
                        disabled={intelBusy !== null}
                        className="btn-emerald h-7 px-2.5 text-[11px]"
                      >
                        <Sparkles className="h-3 w-3" />
                        {intelBusy === "diagnose" ? "Diagnosing…" : diagnosis ? "Re-diagnose" : "Run diagnosis"}
                      </button>
                    </div>
                  )}
                </div>
                {intelNotice && (
                  <div className="mt-3 rounded-[8px] border border-[#10B981]/25 bg-[#10B981]/10 px-3 py-2 text-[12px] text-[#10B981]">
                    {intelNotice}
                  </div>
                )}
                {intelError && (
                  <div className="mt-3 rounded-[8px] border border-[#EF4444]/25 bg-[#EF4444]/10 px-3 py-2 text-[12px] text-[#EF4444]">
                    {intelError}
                  </div>
                )}
                {intelLoading ? (
                  <div className="mt-3 space-y-2">
                    <div className="skeleton h-4 w-2/3" />
                    <div className="skeleton h-4 w-1/2" />
                  </div>
                ) : (
                  <div className="mt-3 space-y-3 text-[12px]">
                    <div className="card-subtle p-3">
                      <div className="text-[11px] font-medium text-[#707987]">ML recovery probability</div>
                      {prediction ? (
                        <div className="mt-1.5 flex flex-wrap items-center gap-2">
                          <span className="tabular-num text-[16px] font-semibold text-[#E8EAED]">
                            {formatPercent(prediction.recovery_probability * 100, 1)}
                          </span>
                          <Badge tone="info">{prettifyLabel(prediction.risk_category)} risk</Badge>
                          <span className="text-[11px] text-[#707987]">
                            {prettifyLabel(prediction.recommended_strategy)} ·{" "}
                            <span className="font-mono">{prediction.model_version}</span>
                          </span>
                        </div>
                      ) : (
                        <div className="mt-1 text-[12px] text-[#707987]">
                          {detail.payment_status === "failed"
                            ? "No prediction stored for this attempt."
                            : "Predictions run on failed attempts only."}
                        </div>
                      )}
                    </div>
                    <div className="card-subtle p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] font-medium text-[#707987]">AI diagnosis</span>
                        {diagnosis && (
                          <span className="text-[11px] text-[#707987]">
                            {diagnosis.provider} · {prettifyLabel(diagnosis.confidence)} confidence
                          </span>
                        )}
                      </div>
                      {diagnosis ? (
                        <div className="mt-1.5 space-y-1.5">
                          <div className="font-medium text-[#E8EAED]">{diagnosis.diagnosis}</div>
                          <div className="text-[12px] text-[#A0A7B2]">{diagnosis.reasoning}</div>
                          <div className="text-[12px] font-medium text-[#10B981]">
                            Recommended: {prettifyLabel(diagnosis.recommended_action)}
                          </div>
                        </div>
                      ) : (
                        <div className="mt-1 text-[12px] text-[#707987]">
                          {detail.payment_status === "failed"
                            ? "No diagnosis stored for this attempt."
                            : "Diagnosis runs on failed attempts only."}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </section>

              {/* Recovery actions */}
              <section className="card p-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ShieldAlert className="h-4 w-4 text-[#F59E0B]" />
                    <h3 className="section-title">Recovery actions</h3>
                  </div>
                  {detail.payment_status === "failed" && (
                    <button
                      type="button"
                      onClick={() => void createRecommendation()}
                      disabled={intelBusy !== null}
                      className="btn-secondary h-7 px-2.5 text-[11px]"
                    >
                      {intelBusy === "recommend" ? "Creating…" : "Recommend recovery"}
                    </button>
                  )}
                </div>
                {intelLoading ? (
                  <div className="skeleton mt-3 h-4 w-2/3" />
                ) : recoveryActions.length === 0 ? (
                  <p className="mt-2 text-[12px] text-[#707987]">
                    No recovery actions exist for this payment attempt yet.
                  </p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {recoveryActions.map((action) => (
                      <li key={action.id} className="card-subtle px-3 py-2.5 text-[12px]">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[11px] text-[#707987]">#{action.id}</span>
                            <span className="font-medium text-[#E8EAED]">{prettifyLabel(action.action_type)}</span>
                            <Badge tone="neutral">{prettifyLabel(action.action_status)}</Badge>
                          </div>
                          <span className="tabular-num text-[11px] text-[#707987]">
                            {formatDateTime(action.created_at)}
                          </span>
                        </div>
                        {(action.outcome || action.recommended_reason) && (
                          <div className="mt-1 text-[11px] leading-relaxed text-[#A0A7B2]">
                            {action.outcome ?? action.recommended_reason}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                <Link to="/app/recovery" className="mt-3 inline-block text-[12px] font-medium text-[#10F5A0] hover:underline">
                  Open Recovery Centre →
                </Link>
              </section>

              {/* Audit events */}
              <section className="card p-4">
                <div className="flex items-center gap-2">
                  <History className="h-4 w-4 text-[#A0A7B2]" />
                  <h3 className="section-title">Audit events</h3>
                </div>
                {intelLoading ? (
                  <div className="skeleton mt-3 h-4 w-2/3" />
                ) : auditEvents.length === 0 ? (
                  <p className="mt-2 text-[12px] text-[#707987]">No audit events recorded for this transaction yet.</p>
                ) : (
                  <ul className="mt-3 divide-y divide-[#1D2229] text-[12px]">
                    {auditEvents.map((event) => (
                      <li key={event.id} className="py-2 first:pt-0 last:pb-0">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium text-[#E8EAED]">{prettifyLabel(event.event_type)}</span>
                          <span className="tabular-num text-[11px] text-[#707987]">
                            {formatDateTime(event.created_at)}
                          </span>
                        </div>
                        {event.decision_reason && (
                          <div className="mt-0.5 text-[11px] leading-relaxed text-[#A0A7B2]">
                            {event.decision_reason}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                <Link to="/app/audit" className="mt-3 inline-block text-[12px] font-medium text-[#10F5A0] hover:underline">
                  Open Audit Centre →
                </Link>
              </section>

              {/* Failure details */}
              <section className="card p-4">
                <div className="flex items-center gap-2">
                  <FileText className="h-4 w-4 text-[#A0A7B2]" />
                  <h3 className="section-title">Failure details</h3>
                </div>
                {detail.payment_status === "failed" ||
                detail.failure_code ||
                detail.failure_description ||
                detail.failure_category ? (
                  <div className="mt-3 space-y-2.5 text-[12px]">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone="danger">{prettifyLabel(detail.failure_category ?? "unknown_failure")}</Badge>
                      {detail.failure_code ? (
                        <span className="rounded-[6px] border border-[#252A32] bg-[#111419] px-2 py-0.5 font-mono text-[11px] text-[#E8EAED]">
                          {detail.failure_code}
                        </span>
                      ) : (
                        <span className="text-[#707987]">No gateway failure code</span>
                      )}
                    </div>
                    <div>
                      <div className="text-[#707987]">Gateway description</div>
                      <p className="mt-0.5 leading-relaxed text-[#E8EAED]">
                        {detail.failure_description ??
                          (detail.payment_status === "failed"
                            ? "The gateway returned no failure description. Classified as unknown_failure."
                            : "No failure description recorded.")}
                      </p>
                    </div>
                    <div className="text-[11px] text-[#707987]">
                      Classification: deterministic rules
                      {detail.failure_classified_at ? ` · classified ${formatDateTime(detail.failure_classified_at)}` : ""}
                    </div>
                  </div>
                ) : (
                  <p className="mt-2 text-[12px] text-[#707987]">
                    No failure was recorded for this payment attempt.
                  </p>
                )}
              </section>

              {/* Attempt timeline */}
              <section className="card p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="section-title">Payment attempt timeline</h3>
                  <span className="tabular-num text-[11px] text-[#707987]">
                    {formatNumber(detail.attempts.length)} {detail.attempts.length === 1 ? "attempt" : "attempts"}
                  </span>
                </div>
                <div className="mt-4">
                  {detail.attempts.map((attempt: Transaction, index: number) => (
                    <div key={attempt.id} className="relative flex gap-3 pb-4 last:pb-0">
                      <div className="flex flex-col items-center">
                        <span
                          className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${
                            STATUS_DOTS[attempt.payment_status] ?? "bg-[#707987]"
                          }`}
                        />
                        {index < detail.attempts.length - 1 && <span className="mt-1 w-px flex-1 bg-[#252A32]" />}
                      </div>
                      <div
                        className={`min-w-0 flex-1 rounded-[8px] border px-3 py-2.5 ${
                          attempt.id === detail.id
                            ? "border-[#3B82F6]/40 bg-[#3B82F6]/[0.05]"
                            : "border-[#1D2229] bg-[#111419]"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-[12px] font-semibold text-[#E8EAED]">
                              Attempt {attempt.attempt_number}
                            </span>
                            <StatusBadge status={attempt.payment_status} />
                            {attempt.id === detail.id && <Badge tone="info">Selected</Badge>}
                          </div>
                          <span className="tabular-num text-[12px] font-semibold text-[#E8EAED]">
                            {formatPaise(attempt.amount_paise)}
                          </span>
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[#707987]">
                          <span className="font-mono">{attempt.payment_id}</span>
                          <span className="tabular-num">{formatDateTime(attempt.created_at)}</span>
                          <span>{attempt.payment_method ? prettifyLabel(attempt.payment_method) : "—"}</span>
                        </div>
                        {attempt.payment_status === "failed" && (
                          <div className="mt-2 rounded-[6px] border border-[#EF4444]/20 bg-[#EF4444]/[0.06] px-2.5 py-1.5 text-[11px] text-[#E8EAED]">
                            <span className="font-medium text-[#EF4444]">
                              {prettifyLabel(attempt.failure_category ?? "unknown_failure")}
                            </span>
                            {attempt.failure_code && (
                              <span className="font-mono text-[#A0A7B2]"> · {attempt.failure_code}</span>
                            )}
                            {attempt.failure_description && (
                              <div className="mt-0.5 text-[#A0A7B2]">{attempt.failure_description}</div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
