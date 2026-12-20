import { useCallback, useEffect, useMemo, useState } from "react";
import {
  BrainCircuit,
  CheckCircle2,
  Cpu,
  FlaskConical,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
} from "lucide-react";

import PageHeader from "../components/PageHeader";
import { Badge, EmptyState, SkeletonRows, inputClass } from "../components/Ui";
import {
  createDiagnosis,
  createPrediction,
  fetchDiagnosis,
  fetchPrediction,
  fetchTransactions,
  getApiError,
} from "../lib/api";
import { formatDateTime, formatNumber, formatPaise, formatPercent, prettifyLabel } from "../lib/format";
import type { DiagnosisResponse, PredictionResponse, Transaction } from "../types";

function isNotFound(err: unknown): boolean {
  return Boolean(
    err &&
      typeof err === "object" &&
      "response" in err &&
      (err as { response?: { status?: number } }).response?.status === 404,
  );
}

export default function DiagnosisPage() {
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const [prediction, setPrediction] = useState<PredictionResponse | null>(null);
  const [diagnosis, setDiagnosis] = useState<DiagnosisResponse | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"predict" | "diagnose" | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(searchInput.trim()), 350);
    return () => clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    let active = true;
    setLoadingList(true);
    setListError(null);
    fetchTransactions({
      page: 1,
      page_size: 50,
      status: "failed",
      search: debouncedSearch || undefined,
      sort_by: "created_at",
      sort_order: "desc",
    })
      .then((result) => {
        if (!active) return;
        setTransactions(result.items);
        setSelectedId((current) => {
          if (current && result.items.some((item) => item.id === current)) return current;
          return result.items[0]?.id ?? null;
        });
      })
      .catch((err) => {
        if (active) setListError(getApiError(err, "Failed transactions could not be loaded."));
      })
      .finally(() => {
        if (active) setLoadingList(false);
      });
    return () => {
      active = false;
    };
  }, [debouncedSearch, reloadKey]);

  const selected = useMemo(
    () => transactions.find((item) => item.id === selectedId) ?? null,
    [transactions, selectedId],
  );

  const loadIntelligence = useCallback(async (transactionId: number) => {
    setLoadingDetail(true);
    setDetailError(null);
    setActionNotice(null);
    const [predResult, diagResult] = await Promise.allSettled([
      fetchPrediction(transactionId),
      fetchDiagnosis(transactionId),
    ]);
    setPrediction(predResult.status === "fulfilled" ? predResult.value : null);
    setDiagnosis(diagResult.status === "fulfilled" ? diagResult.value : null);
    if (predResult.status === "rejected" && !isNotFound(predResult.reason)) {
      setDetailError(getApiError(predResult.reason, "Latest prediction could not be loaded."));
    } else if (diagResult.status === "rejected" && !isNotFound(diagResult.reason)) {
      setDetailError(getApiError(diagResult.reason, "Latest diagnosis could not be loaded."));
    }
    setLoadingDetail(false);
  }, []);

  useEffect(() => {
    if (selectedId === null) {
      setPrediction(null);
      setDiagnosis(null);
      return;
    }
    void loadIntelligence(selectedId);
  }, [selectedId, loadIntelligence]);

  const handlePredict = async () => {
    if (!selected) return;
    setBusy("predict");
    setActionNotice(null);
    setDetailError(null);
    try {
      const result = await createPrediction(selected.id);
      setPrediction(result);
      setActionNotice(`Prediction stored with model ${result.model_version}.`);
    } catch (err) {
      setDetailError(getApiError(err, "Prediction could not be created."));
    } finally {
      setBusy(null);
    }
  };

  const handleDiagnose = async () => {
    if (!selected) return;
    setBusy("diagnose");
    setActionNotice(null);
    setDetailError(null);
    try {
      const result = await createDiagnosis(selected.id);
      setDiagnosis(result);
      setActionNotice(
        result.fallback_used
          ? `Diagnosis stored by ${result.provider} (${result.fallback_reason ?? "fallback"}).`
          : `Diagnosis stored by ${result.provider} (${result.model_name ?? "model"}).`,
      );
      if (result.ml_recovery_probability !== null) {
        try {
          setPrediction(await fetchPrediction(selected.id));
        } catch {
          // optional
        }
      }
    } catch (err) {
      setDetailError(getApiError(err, "Diagnosis could not be created."));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Workspace"
        title="AI Diagnosis"
        description="Structured root-cause analysis, ML recovery scoring, and evidence-grounded recommendations for failed payments."
        meta={
          <Badge tone="info">
            <FlaskConical className="h-3 w-3" /> Evidence-grounded
          </Badge>
        }
        actions={
          <button
            type="button"
            onClick={() => setReloadKey((key) => key + 1)}
            disabled={loadingList}
            className="btn-ghost"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingList ? "animate-spin" : ""}`} />
            Refresh
          </button>
        }
      />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[340px_1fr]">
        {/* Failed transaction queue */}
        <section className="card flex max-h-[calc(100vh-195px)] flex-col overflow-hidden">
          <div className="border-b border-[#1D2229] p-4">
            <label className="block">
              <span className="field-label">Failed payment queue</span>
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#707987]" />
                <input
                  type="search"
                  value={searchInput}
                  onChange={(event) => setSearchInput(event.target.value)}
                  placeholder="Payment ID, order ID, customer"
                  className={`${inputClass} pl-9`}
                  aria-label="Search failed transactions"
                />
              </div>
            </label>
          </div>
          <div className="flex-1 overflow-y-auto">
            {loadingList && transactions.length === 0 && <SkeletonRows count={6} />}
            {listError && (
              <div className="p-4 text-[12px] text-[#EF4444]">
                {listError}
                <button
                  type="button"
                  onClick={() => setReloadKey((key) => key + 1)}
                  className="ml-2 underline"
                >
                  Retry
                </button>
              </div>
            )}
            {!loadingList && !listError && transactions.length === 0 && (
              <EmptyState
                icon={ShieldCheck}
                title="No failed payments found"
                message="Failed payment attempts appear here. Clear the search or seed demo data."
              />
            )}
            <ul className="divide-y divide-[#1D2229]">
              {transactions.map((txn) => {
                const isSelected = txn.id === selectedId;
                return (
                  <li key={txn.id}>
                    <button
                      type="button"
                      onClick={() => setSelectedId(txn.id)}
                      className={`w-full border-l-2 px-4 py-3 text-left transition-colors ${
                        isSelected
                          ? "border-[#3B82F6] bg-[#1B2027]"
                          : "border-transparent hover:bg-[#1B2027]/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-[12px] font-medium text-[#3B82F6]">
                          {txn.payment_id}
                        </span>
                        <span className="tabular-num shrink-0 text-[12px] font-semibold text-[#E8EAED]">
                          {formatPaise(txn.amount_paise)}
                        </span>
                      </div>
                      <div className="mt-1 truncate text-[12px] text-[#A0A7B2]">
                        {txn.customer.name} ·{" "}
                        {txn.failure_category ? prettifyLabel(txn.failure_category) : "Unclassified"}
                      </div>
                      <div className="mt-0.5 flex items-center justify-between text-[11px] text-[#707987]">
                        <span className="tabular-num">Attempt #{txn.attempt_number}</span>
                        <span className="tabular-num">{formatDateTime(txn.created_at)}</span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        </section>

        {/* Intelligence Detail Panel */}
        <div className="space-y-4">
          {selectedId === null && (
            <div className="card">
              <EmptyState
                icon={BrainCircuit}
                title="Select a failed payment"
                message="Choose a failed payment attempt from the queue to inspect gateway evidence, ML recovery probability, and AI diagnosis."
              />
            </div>
          )}

          {selected && (
            <>
              {/* Selected Transaction Telemetry */}
              <section className="card p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-[12px] font-medium text-[#707987]">Selected failed attempt</div>
                    <div className="mt-1 flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[15px] font-semibold text-[#E8EAED]">
                        {selected.payment_id}
                      </span>
                      <Badge tone="danger">
                        {prettifyLabel(selected.failure_category ?? "unknown_failure")}
                      </Badge>
                      <Badge tone={selected.is_synthetic ? "warning" : "success"}>
                        {prettifyLabel(selected.source)}
                      </Badge>
                    </div>
                    <div className="mt-1.5 text-[12px] text-[#A0A7B2]">
                      <span className="tabular-num font-semibold text-[#E8EAED]">
                        {formatPaise(selected.amount_paise)}
                      </span>{" "}
                      · {selected.customer.name} ({selected.customer.email}) · Order{" "}
                      <span className="font-mono text-[#E8EAED]">{selected.order_id}</span>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => void handlePredict()}
                      disabled={busy !== null}
                      className="btn-secondary"
                    >
                      <Cpu className="h-3.5 w-3.5 text-[#3B82F6]" />
                      {busy === "predict" ? "Scoring…" : "Run prediction"}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDiagnose()}
                      disabled={busy !== null}
                      className="btn-emerald"
                    >
                      {busy === "diagnose" ? (
                        <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="h-3.5 w-3.5" />
                      )}
                      {busy === "diagnose" ? "Diagnosing…" : "Run diagnosis"}
                    </button>
                  </div>
                </div>

                {actionNotice && (
                  <div className="mt-3 rounded-[8px] border border-[#10B981]/25 bg-[#10B981]/10 px-3 py-2 text-[12px] text-[#10B981]">
                    {actionNotice}
                  </div>
                )}
                {detailError && (
                  <div className="mt-3 rounded-[8px] border border-[#EF4444]/25 bg-[#EF4444]/10 px-3 py-2 text-[12px] text-[#EF4444]">
                    {detailError}
                  </div>
                )}

                <dl className="mt-4 grid grid-cols-2 gap-4 border-t border-[#1D2229] pt-4 text-[12px] sm:grid-cols-4">
                  <div>
                    <dt className="text-[#707987]">Payment method</dt>
                    <dd className="mt-0.5 font-medium text-[#E8EAED]">
                      {selected.payment_method ? prettifyLabel(selected.payment_method) : "Not provided"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Gateway failure code</dt>
                    <dd className="mt-0.5 break-words font-mono text-[12px] text-[#E8EAED]">
                      {selected.failure_code ?? "None"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Gateway description</dt>
                    <dd className="mt-0.5 text-[#E8EAED]">{selected.failure_description ?? "Not provided"}</dd>
                  </div>
                  <div>
                    <dt className="text-[#707987]">Attempt number</dt>
                    <dd className="tabular-num mt-0.5 font-mono text-[#E8EAED]">#{selected.attempt_number}</dd>
                  </div>
                </dl>

                {selected.failure_code === null && selected.failure_description === null && (
                  <div className="mt-3 flex items-start gap-2 rounded-[8px] border border-[#F59E0B]/25 bg-[#F59E0B]/[0.06] px-3 py-2 text-[12px] text-[#F59E0B]">
                    <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>
                      No gateway failure code or description was observed. Diagnosis must acknowledge missing
                      evidence and report low confidence.
                    </span>
                  </div>
                )}
              </section>

              {loadingDetail ? (
                <section className="card">
                  <SkeletonRows count={4} />
                </section>
              ) : (
                <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[1.35fr_1fr]">
                  {/* Root Cause & Recommended Action */}
                  <section className="card p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
                      <div className="flex items-center gap-2">
                        <BrainCircuit className="h-4 w-4 text-[#10B981]" />
                        <h3 className="section-title">Failure Diagnosis & Recommended Action</h3>
                      </div>
                      {diagnosis && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone={diagnosis.provider === "groq" ? "success" : "warning"}>
                            {diagnosis.provider === "groq" ? "Groq AI" : "Deterministic fallback"}
                          </Badge>
                          <Badge
                            tone={
                              diagnosis.confidence === "high"
                                ? "success"
                                : diagnosis.confidence === "medium"
                                  ? "warning"
                                  : "danger"
                            }
                          >
                            {prettifyLabel(diagnosis.confidence)} confidence
                          </Badge>
                        </div>
                      )}
                    </div>

                    {diagnosis ? (
                      <div className="mt-4 space-y-4 text-[13px]">
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#707987]">
                          <span>Provider: {diagnosis.provider}</span>
                          <span>·</span>
                          <span className="font-mono">{diagnosis.model_name ?? "Deterministic rules"}</span>
                          {diagnosis.fallback_used && (
                            <>
                              <span>·</span>
                              <span className="text-[#F59E0B]">
                                Fallback: {diagnosis.fallback_reason ?? "unknown"}
                              </span>
                            </>
                          )}
                          <span>·</span>
                          <span className="tabular-num">{formatDateTime(diagnosis.created_at)}</span>
                        </div>

                        <div>
                          <div className="text-[11px] font-medium text-[#707987]">Failure reason</div>
                          <p className="mt-1 text-[14px] font-semibold text-[#E8EAED]">{diagnosis.diagnosis}</p>
                        </div>

                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          <div className="card-subtle px-3.5 py-2.5">
                            <div className="text-[11px] font-medium text-[#707987]">Recommended recovery action</div>
                            <div className="mt-1 text-[13px] font-semibold text-[#10B981]">
                              {prettifyLabel(diagnosis.recommended_action)}
                            </div>
                          </div>
                          <div className="card-subtle px-3.5 py-2.5">
                            <div className="text-[11px] font-medium text-[#707987]">Approval policy gate</div>
                            <div className="mt-1 text-[13px] font-medium text-[#E8EAED]">
                              {diagnosis.requires_human_approval ? "Human approval required" : "Auto-eligible"}
                            </div>
                          </div>
                        </div>

                        <div>
                          <div className="text-[11px] font-medium text-[#707987]">Root cause analysis</div>
                          <p className="mt-1 text-[13px] leading-relaxed text-[#A0A7B2]">{diagnosis.reasoning}</p>
                        </div>

                        <div>
                          <div className="text-[11px] font-medium text-[#707987]">Supporting evidence</div>
                          <ul className="mt-2 space-y-1.5">
                            {diagnosis.evidence.map((item, index) => (
                              <li key={index} className="flex items-start gap-2 text-[12px] text-[#E8EAED]">
                                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#10B981]" />
                                <span>{item}</span>
                              </li>
                            ))}
                          </ul>
                        </div>

                        <div className="card-subtle p-3.5">
                          <div className="mb-2.5 text-[11px] font-medium text-[#707987]">
                            Supporting transaction & customer context
                          </div>
                          <dl className="grid grid-cols-2 gap-3 text-[12px] sm:grid-cols-3">
                            <div>
                              <dt className="text-[#707987]">Gateway evidence</dt>
                              <dd className="mt-0.5 font-medium text-[#E8EAED]">
                                {diagnosis.observed.transaction.gateway_failure_reason_present
                                  ? "Present"
                                  : "Missing"}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-[#707987]">Previous attempts</dt>
                              <dd className="tabular-num mt-0.5 font-medium text-[#E8EAED]">
                                {formatNumber(diagnosis.observed.previous_attempts.length)}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-[#707987]">Notification consent</dt>
                              <dd className="mt-0.5 font-medium text-[#E8EAED]">
                                {diagnosis.observed.customer_history.notification_consent ? "Yes" : "No"}
                                {diagnosis.observed.customer_history.opted_out ? " · Opted out" : ""}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-[#707987]">ML probability used</dt>
                              <dd className="tabular-num mt-0.5 font-medium text-[#E8EAED]">
                                {diagnosis.ml_recovery_probability !== null
                                  ? formatPercent(diagnosis.ml_recovery_probability * 100, 1)
                                  : "Unavailable"}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-[#707987]">ML model</dt>
                              <dd className="mt-0.5 font-mono text-[11px] text-[#E8EAED]">
                                {diagnosis.ml_model_version ?? "None"}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-[#707987]">Earlier failures</dt>
                              <dd className="tabular-num mt-0.5 font-medium text-[#E8EAED]">
                                {formatNumber(diagnosis.observed.customer_history.earlier_failures)}
                              </dd>
                            </div>
                          </dl>
                        </div>
                      </div>
                    ) : (
                      <div className="mt-4">
                        <EmptyState
                          icon={Sparkles}
                          title="No diagnosis stored yet"
                          message="Run a diagnosis to evaluate gateway evidence and generate a structured recovery recommendation."
                        />
                      </div>
                    )}
                  </section>

                  {/* ML Recovery Probability */}
                  <section className="card p-5">
                    <div className="flex items-center justify-between gap-2 border-b border-[#1D2229] pb-3.5">
                      <div className="flex items-center gap-2">
                        <Cpu className="h-4 w-4 text-[#3B82F6]" />
                        <h3 className="section-title">ML Recovery Scoring</h3>
                      </div>
                      <Badge tone="info">Scikit-learn</Badge>
                    </div>
                    {prediction ? (
                      <div className="mt-4 space-y-4">
                        <div className="flex items-end justify-between gap-3">
                          <div>
                            <div className="tabular-num text-[30px] font-semibold leading-none tracking-tight text-[#E8EAED]">
                              {formatPercent(prediction.recovery_probability * 100, 1)}
                            </div>
                            <div className="mt-1.5 text-[12px] text-[#707987]">
                              Estimated recovery likelihood
                            </div>
                          </div>
                          <Badge
                            tone={
                              prediction.risk_category === "low"
                                ? "success"
                                : prediction.risk_category === "medium"
                                  ? "warning"
                                  : "danger"
                            }
                          >
                            {prettifyLabel(prediction.risk_category)} risk
                          </Badge>
                        </div>

                        <div className="h-1.5 overflow-hidden rounded-full bg-[#1B2027]">
                          <div
                            className="h-full rounded-full bg-[#3B82F6]"
                            style={{
                              width: `${Math.min(100, Math.max(0, prediction.recovery_probability * 100))}%`,
                            }}
                          />
                        </div>

                        <dl className="grid grid-cols-1 gap-3 border-t border-[#1D2229] pt-4 text-[12px]">
                          <div className="flex items-center justify-between gap-3">
                            <dt className="text-[#707987]">Model version</dt>
                            <dd className="font-mono text-[#E8EAED]">{prediction.model_version}</dd>
                          </div>
                          <div className="flex items-center justify-between gap-3">
                            <dt className="text-[#707987]">Suggested strategy</dt>
                            <dd className="font-medium text-[#E8EAED]">
                              {prettifyLabel(prediction.recommended_strategy)}
                            </dd>
                          </div>
                          <div className="flex items-center justify-between gap-3">
                            <dt className="text-[#707987]">Scored at</dt>
                            <dd className="tabular-num text-[#E8EAED]">
                              {formatDateTime(prediction.prediction_timestamp)}
                            </dd>
                          </div>
                        </dl>

                        <p className="card-subtle px-3 py-2.5 text-[11px] leading-relaxed text-[#707987]">
                          ML scores inform prioritization. The deterministic policy engine gates every recovery action.
                        </p>
                      </div>
                    ) : (
                      <div className="mt-4">
                        <EmptyState
                          icon={Cpu}
                          title="No prediction stored yet"
                          message="Run a prediction to score this failed attempt with the saved ML pipeline."
                        />
                      </div>
                    )}
                  </section>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
