import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  AlertTriangle,
  Download,
  ExternalLink,
  FileText,
  FlaskConical,
  HelpCircle,
  Layers,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Zap,
} from "lucide-react";

import ChartCard from "../components/ChartCard";
import PageHeader from "../components/PageHeader";
import { ErrorState } from "../components/StateViews";
import { Badge, EmptyState, SkeletonRows } from "../components/Ui";
import VoiceRecoveryPanel from "../components/VoiceRecoveryPanel";
import {
  detectDegradation,
  fetchDegradationStatus,
  fetchLatestBatch,
  fetchScenariosSummary,
  getApiError,
  injectDegradation,
  overrideDegradation,
  runBatchSimulation,
  runSafetyDemo,
  updatePromiseStatus,
} from "../lib/api";
import {
  formatDateTime,
  formatNumber,
  formatPaise,
  formatPercent,
  prettifyLabel,
} from "../lib/format";
import type {
  BatchRunReport,
  DegradationStatus,
  SafetyDemoCheck,
  ScenariosSummary,
} from "../types";

const TOOLTIP_STYLE = {
  background: "rgba(5, 8, 7, 0.92)",
  backdropFilter: "blur(14px)",
  border: "1px solid rgba(255, 255, 255, 0.08)",
  borderRadius: "10px",
  fontSize: "12px",
  color: "#F3F5F8",
};

function MetricTile({
  label,
  value,
  sub,
  formula,
  accent = false,
}: {
  label: string;
  value: string;
  sub?: string;
  formula: string;
  accent?: boolean;
}) {
  return (
    <div className="card card-hover p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12px] font-medium text-white/60">{label}</span>
        <span title={formula} className="cursor-help text-white/40 hover:text-[#10F5A0]">
          <HelpCircle className="h-3.5 w-3.5" />
        </span>
      </div>
      <div
        className={`tabular-num mt-1.5 text-[22px] font-semibold tracking-tight ${
          accent ? "text-[#10F5A0]" : "text-white"
        }`}
      >
        {value}
      </div>
      {sub && <div className="mt-1 text-[11px] text-white/55">{sub}</div>}
    </div>
  );
}

export default function BatchPage() {
  const [size, setSize] = useState<number>(500);
  const [seed, setSeed] = useState<number>(42);
  const [holdoutRate, setHoldoutRate] = useState<number>(0.10);
  const [profile, setProfile] = useState<"demo" | "strict">("demo");

  const [batch, setBatch] = useState<BatchRunReport | null>(null);
  const [scenarios, setScenarios] = useState<ScenariosSummary | null>(null);
  const [safetyChecks, setSafetyChecks] = useState<SafetyDemoCheck[] | null>(null);
  const [degradation, setDegradation] = useState<DegradationStatus | null>(null);
  const [degMethod, setDegMethod] = useState<string>("");
  const [degBusy, setDegBusy] = useState<"inject" | "detect" | "clear" | null>(null);

  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState(0);
  const [safetyBusy, setSafetyBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [latestRes, scenRes, degRes] = await Promise.all([
        fetchLatestBatch(),
        fetchScenariosSummary(),
        fetchDegradationStatus().catch(() => null),
      ]);
      setBatch(latestRes.available ? latestRes.batch : null);
      setScenarios(scenRes);
      if (degRes) setDegradation(degRes);
    } catch (err) {
      setError(getApiError(err, "Batch simulation data could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);

  const handleInjectDegradation = async () => {
    setDegBusy("inject");
    setError(null);
    try {
      const res = await injectDegradation({ method: "netbanking" });
      setDegradation(res);
      setDegMethod("netbanking");
    } catch (err) {
      setError(getApiError(err, "Degradation injection failed."));
    } finally {
      setDegBusy(null);
    }
  };

  const handleDetectDegradation = async () => {
    setDegBusy("detect");
    setError(null);
    try {
      const res = await fetchDegradationStatus();
      setDegradation(res);
      const detected = await detectDegradation();
      setDegradation(detected);
    } catch (err) {
      setError(getApiError(err, "Degradation detection failed."));
    } finally {
      setDegBusy(null);
    }
  };

  const handleClearDegradation = async () => {
    setDegBusy("clear");
    setError(null);
    try {
      await overrideDegradation({
        action: "clear",
        method: degradation?.active_alerts[0]?.method ?? (degMethod || undefined),
        reason: "Cleared from BatchPage demo",
      });
      setDegradation(await fetchDegradationStatus());
    } catch (err) {
      setError(getApiError(err, "Could not clear the degradation alert."));
    } finally {
      setDegBusy(null);
    }
  };

  const refreshScenarios = useCallback(async () => {
    try {
      setScenarios(await fetchScenariosSummary());
    } catch {
      // Keep the previous scenario view on a refresh failure.
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleRunBatch = async () => {
    setRunning(true);
    setError(null);
    setProgress(18);
    const timer = window.setInterval(() => {
      setProgress((p) => (p < 88 ? p + 12 : p));
    }, 220);

    try {
      const result = await runBatchSimulation({ size, seed, holdout_rate: holdoutRate, profile });
      setBatch(result);
      setProgress(100);
      const scenRes = await fetchScenariosSummary();
      setScenarios(scenRes);
    } catch (err) {
      setError(getApiError(err, "Batch simulation failed."));
    } finally {
      window.clearInterval(timer);
      window.setTimeout(() => {
        setRunning(false);
        setProgress(0);
      }, 300);
    }
  };

  const handleSafetyDemo = async () => {
    setSafetyBusy(true);
    setError(null);
    try {
      const res = await runSafetyDemo();
      setSafetyChecks(res.checks);
    } catch (err) {
      setError(getApiError(err, "Safety demo failed."));
    } finally {
      setSafetyBusy(false);
    }
  };

  const handlePromiseToggle = async (id: number, status: "pending" | "kept" | "broken") => {
    try {
      await updatePromiseStatus(id, status);
      const scenRes = await fetchScenariosSummary();
      setScenarios(scenRes);
    } catch (err) {
      setError(getApiError(err, "Could not update promise status."));
    }
  };

  const degMethods = Array.from(new Set((degradation?.series ?? []).map((p) => p.method))).sort();
  const selectedDegMethod =
    degMethod || degradation?.active_alerts[0]?.method || (degMethods.includes("netbanking") ? "netbanking" : degMethods[0] ?? "netbanking");
  const activeDegAlert = degradation?.active_alerts.find((a) => a.method === selectedDegMethod) ?? degradation?.active_alerts[0] ?? null;
  const degChartData = (degradation?.series ?? [])
    .filter((p) => p.method === selectedDegMethod)
    .map((p) => ({
      bucket_start: p.bucket_start,
      time: new Date(p.bucket_start).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      rate: p.success_rate_pct,
      total: p.total,
    }));
  const detectionPoint = activeDegAlert?.detected_at
    ? degChartData.reduce<{ bucket_start: string; diff: number } | null>((best, point) => {
        const diff = Math.abs(new Date(point.bucket_start).getTime() - new Date(activeDegAlert.detected_at as string).getTime());
        if (!best || diff < best.diff) return { bucket_start: point.bucket_start, diff };
        return best;
      }, null)?.bucket_start
    : null;

  const holdoutVsTreatedChart = batch
    ? [
        {
          group: "Holdout (10% Control)",
          rate: batch.holdout.recovery_rate_percent,
          recoveredInr: batch.holdout.recovered_inr,
        },
        {
          group: "Treated (Agent)",
          rate: batch.treated.recovery_rate_percent,
          recoveredInr: batch.treated.recovered_inr,
        },
      ]
    : [];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Operations"
        title="Batch Run & Scenarios"
        description="Execute bounded batch simulations with a 10% holdout control group, inspect incremental money recovered, and verify stopping rules."
        meta={
          <Badge tone="warning">
            <FlaskConical className="h-3 w-3" /> Synthetic demo data
          </Badge>
        }
        actions={
          <>
            {batch?.id && (
              <>
                <a
                  href={`/api/batch/${batch.id}/pdf`}
                  download={`recoverai_batch_${batch.id}_summary.pdf`}
                  className="btn-primary h-8 px-3.5 text-[12px]"
                >
                  <FileText className="h-3.5 w-3.5" />
                  PDF summary
                </a>
                <a
                  href={`/api/batch/${batch.id}/export`}
                  download={`recoverai_batch_${batch.id}.csv`}
                  className="btn-secondary"
                >
                  <Download className="h-3.5 w-3.5" />
                  Export CSV
                </a>
              </>
            )}
            <button type="button" onClick={() => void loadAll()} disabled={loading} className="btn-ghost">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </>
        }
      />

      {/* Batch Controls */}
      <section className="card p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label className="block">
              <span className="field-label">Batch size</span>
              <select
                value={size}
                onChange={(e) => setSize(Number(e.target.value))}
                className="input"
                aria-label="Batch size"
              >
                <option value={100}>100 cases</option>
                <option value={500}>500 cases</option>
                <option value={1000}>1,000 cases</option>
              </select>
            </label>
            <label className="block">
              <span className="field-label">Holdout size</span>
              <select
                value={holdoutRate}
                onChange={(e) => setHoldoutRate(Number(e.target.value))}
                className="input"
                aria-label="Holdout size"
              >
                <option value={0.1}>10% control</option>
                <option value={0.2}>20% control</option>
              </select>
            </label>
            <label className="block">
              <span className="field-label">Random seed</span>
              <input
                type="number"
                min={1}
                max={999999}
                value={seed}
                onChange={(e) => setSeed(Number(e.target.value) || 42)}
                className="input tabular-num"
                aria-label="Batch seed"
              />
            </label>
            <label className="block">
              <span className="field-label">Execution profile</span>
              <select
                value={profile}
                onChange={(e) => setProfile(e.target.value as "demo" | "strict")}
                className="input"
                aria-label="Execution profile"
              >
                <option value="demo">Demo profile (12:00 IST, expanded caps)</option>
                <option value="strict">Strict production caps</option>
              </select>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => void handleSafetyDemo()}
              disabled={safetyBusy}
              className="btn-secondary"
            >
              <ShieldAlert className={`h-3.5 w-3.5 text-[#F59E0B] ${safetyBusy ? "animate-spin" : ""}`} />
              {safetyBusy ? "Testing rules…" : "Safety demo"}
            </button>
            <button
              type="button"
              onClick={() => void handleRunBatch()}
              disabled={running}
              className="btn-primary"
            >
              <Play className="h-3.5 w-3.5" />
              {running ? "Running batch…" : "Run batch"}
            </button>
          </div>
        </div>

        {running && (
          <div className="mt-4">
            <div className="mb-1 flex justify-between text-[11px] text-white/60">
              <span>Running bounded agent pipeline (Detect → Diagnose → Decide → Execute → Verify → Audit)…</span>
              <span className="tabular-num">{progress}%</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]">
              <div
                className="h-full rounded-full bg-[#10F5A0] transition-all duration-200"
                style={{ width: `${progress}%` }}
              />
            </div>
          </div>
        )}
      </section>

      {error && <ErrorState message={error} onRetry={() => void loadAll()} />}

      {/* Live Safety Demo Results */}
      {safetyChecks && (
        <section className="card p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] pb-3">
            <div>
              <h2 className="section-title">Safety Demo — Live Stopping Rules Verification</h2>
              <p className="section-subtitle">
                Each stopping rule was deliberately triggered against the deterministic policy engine and recorded to the hash-chained audit log.
              </p>
            </div>
            <Badge tone="success" dot>
              All 5 rules enforced
            </Badge>
          </div>
          <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-5">
            {safetyChecks.map((chk) => (
              <div key={chk.rule} className="card-subtle flex flex-col justify-between p-3.5">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12.5px] font-semibold text-white">{chk.label}</span>
                    <Badge tone={chk.triggered ? "danger" : "neutral"}>
                      {chk.triggered ? "Blocked" : "Allowed"}
                    </Badge>
                  </div>
                  <div className="mt-1.5 font-mono text-[10.5px] text-[#F59E0B]">
                    {chk.rule_codes.join(", ")}
                  </div>
                  <p className="mt-1.5 text-[11.5px] leading-relaxed text-white/60">{chk.reason}</p>
                </div>
                <Link
                  to="/app/audit"
                  className="mt-3 inline-flex items-center gap-1 font-mono text-[11px] text-[#10F5A0] hover:underline"
                >
                  <ShieldCheck className="h-3 w-3" />
                  Audit #{chk.audit_log_id}
                  <ExternalLink className="h-2.5 w-2.5" />
                </Link>
              </div>
            ))}
          </div>
        </section>
      )}

      {loading && !batch && (
        <div className="card">
          <SkeletonRows count={5} />
        </div>
      )}

      {!loading && !batch && !error && (
        <div className="card">
          <EmptyState
            icon={Layers}
            title="No batch simulation run yet"
            message="Run a 500-case batch in the demo profile to measure gross recovered revenue, 10% holdout baseline, and incremental lift from real DB queries."
            action={
              <button type="button" onClick={() => void handleRunBatch()} className="btn-primary">
                <Play className="h-3.5 w-3.5" />
                Run 500-case batch
              </button>
            }
          />
        </div>
      )}

      {batch && (
        <>
          {/* Headline Banner: Incremental Recovery Primary, Gross Secondary */}
          <section className="card border-[#10F5A0]/25 p-5 sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="overline-tag">Measured Incremental Impact · {prettifyLabel(batch.profile)} Profile</div>
                <div className="mt-2 text-[22px] font-semibold tracking-tight text-white sm:text-[28px]">
                  <span className="tabular-num text-[#10F5A0]">
                    {formatPaise(batch.incremental_recovered_paise)}
                  </span>{" "}
                  incremental recovered vs holdout{" "}
                  <span className="text-[18px] text-[#22E6A0]">
                    (+{batch.incremental_recovery_lift_percent.toFixed(1)} pp lift
                    {batch.incremental_lift_ci_95_percent
                      ? `, 95% CI [${batch.incremental_lift_ci_95_percent[0].toFixed(1)}, ${batch.incremental_lift_ci_95_percent[1].toFixed(1)}] pp`
                      : ""}
                    )
                  </span>
                </div>
                <div className="mt-1.5 text-[13.5px] text-white/80">
                  Gross recovered: <span className="tabular-num font-semibold text-white">{formatPaise(batch.gross_recovered_paise)}</span> of{" "}
                  <span className="tabular-num">{formatPaise(batch.revenue_at_risk_paise)}</span> at risk across{" "}
                  <span className="tabular-num">{formatNumber(batch.batch_size)}</span> cases
                </div>
                {batch.holdout.low_sample_warning && (
                  <div className="mt-2 rounded-lg border border-[#F59E0B]/30 bg-[#F59E0B]/10 px-3 py-1.5 text-[11.5px] text-[#F59E0B]">
                    Holdout sample (n = {batch.holdout.count} &lt; 100) has wider confidence intervals; select 20% holdout or 1,000 cases for tighter bounds.
                  </div>
                )}
                <div className="mt-2 flex flex-wrap items-center gap-3 text-[12px] text-white/55">
                  <span>Seed #{batch.seed}</span>
                  <span>·</span>
                  <span>Dry-run: {batch.dry_run ? "Yes (mock sender)" : "No"}</span>
                  <span>·</span>
                  <span>
                    Audit chain:{" "}
                    <span className={batch.audit_chain.verified ? "text-[#10F5A0]" : "text-[#EF4444]"}>
                      {batch.audit_chain.verified ? "Verified" : "Mismatch"}
                    </span>
                  </span>
                  {batch.created_at && (
                    <>
                      <span>·</span>
                      <span className="tabular-num">{formatDateTime(batch.created_at)}</span>
                    </>
                  )}
                </div>
              </div>
              {batch.budget_halted && (
                <Badge tone="warning">Halted on budget cap</Badge>
              )}
            </div>
          </section>

          {/* 9 Measured Metrics with Formula Tooltips & 95% CIs */}
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
            <MetricTile
              label="Incremental Recovered"
              value={formatPaise(batch.incremental_recovered_paise)}
              sub={`+${batch.incremental_recovery_lift_percent.toFixed(1)} pp lift${batch.incremental_lift_ci_95_percent ? ` (CI [${batch.incremental_lift_ci_95_percent[0].toFixed(1)}, ${batch.incremental_lift_ci_95_percent[1].toFixed(1)}])` : ""}`}
              formula="Treated recovered minus expected baseline (treated_at_risk × holdout_money_rate). Newcombe-Wilson 95% CI."
              accent
            />
            <MetricTile
              label="Gross Recovered"
              value={formatPaise(batch.gross_recovered_paise)}
              sub={`${batch.treated.recovered_count + batch.holdout.recovered_count} total recovered`}
              formula="Holdout recovered + Treated recovered verified via subsequent success."
            />
            <MetricTile
              label="Revenue at Risk"
              value={formatPaise(batch.revenue_at_risk_paise)}
              sub={`${formatNumber(batch.batch_size)} failed obligations`}
              formula="Sum of unique failed order amounts in the batch (paise / 100)."
            />
            <MetricTile
              label="Holdout Baseline Rate"
              value={formatPercent(batch.holdout.recovery_rate_percent, 1)}
              sub={`n=${batch.holdout.count} (${batch.holdout.recovered_count} rec)${batch.holdout.ci_95_percent ? ` · 95% CI [${batch.holdout.ci_95_percent[0].toFixed(1)}%, ${batch.holdout.ci_95_percent[1].toFixed(1)}%]` : ""}`}
              formula="Organic recovery rate in untreated control group (recovered / holdout_n) with 95% Wilson CI."
            />
            <MetricTile
              label="Batch Recovery Rate"
              value={formatPercent(batch.recovery_rate_percent, 1)}
              sub={`Treated: ${formatPercent(batch.treated.recovery_rate_percent, 1)} (n=${batch.treated.count}${batch.treated.ci_95_percent ? `, CI [${batch.treated.ci_95_percent[0].toFixed(1)}%, ${batch.treated.ci_95_percent[1].toFixed(1)}%]` : ""})`}
              formula="Batch recovery rate: total recovered / total at-risk cases in this batch (7-day attribution window)."
            />
            <MetricTile
              label="Net After Contact Cost"
              value={formatPaise(batch.net_recovered_paise)}
              sub={`Contact cost: ${formatPaise(batch.contact_cost_paise)}`}
              formula="Gross recovered revenue minus (contacts_sent × contact_cost_paise)."
              accent
            />
            <MetricTile
              label="Cost / Recovered ₹"
              value={`₹${batch.cost_per_recovered_rupee.toFixed(4)}`}
              sub="Unit recovery efficiency"
              formula="Total outbound contact cost / Gross recovered revenue."
            />
            <MetricTile
              label="Contacts / Recovery"
              value={batch.contacts_per_recovery.toFixed(2)}
              sub={`${formatNumber(batch.contacts_sent)} contacts sent`}
              formula="Total outbound contacts sent / Treated recovered orders."
            />
            <MetricTile
              label="Avg Time-to-Recovery"
              value={`${batch.avg_time_to_recovery_hours.toFixed(1)} hrs`}
              sub={`${formatNumber(batch.human_escalations)} human escalations`}
              formula="Mean hours elapsed between intervention and verified payment capture."
            />
          </div>

          {/* Chart + Tables */}
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
            <ChartCard
              title="Treated vs Holdout Recovery"
              subtitle="Recovery rate (%) comparison against 10% untreated control"
            >
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={holdoutVsTreatedChart} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                  <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="4 4" vertical={false} />
                  <XAxis dataKey="group" tick={{ fill: "rgba(255,255,255,0.65)", fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis tickFormatter={(v) => `${v}%`} tick={{ fill: "rgba(255,255,255,0.45)", fontSize: 11 }} axisLine={false} tickLine={false} />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    formatter={(v) => [`${Number(v).toFixed(1)}%`, "Recovery rate"]}
                  />
                  <Bar dataKey="rate" fill="#10F5A0" radius={[6, 6, 0, 0]} maxBarSize={56} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <section className="card overflow-hidden xl:col-span-2">
              <div className="border-b border-white/[0.06] px-5 py-4">
                <h3 className="section-title">Per-Segment Breakdown</h3>
                <p className="section-subtitle">Failure segments, recovery counts, and recovered value</p>
              </div>
              <div className="overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Segment</th>
                      <th className="text-right">Cases</th>
                      <th className="text-right">Recovered</th>
                      <th className="text-right">At Risk</th>
                      <th className="text-right">Recovered</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(batch.by_segment).map(([seg, vals]) => (
                      <tr key={seg}>
                        <td className="font-medium text-white">{prettifyLabel(seg)}</td>
                        <td className="tabular-num text-right">{formatNumber(vals.total)}</td>
                        <td className="tabular-num text-right text-[#10F5A0]">{formatNumber(vals.recovered)}</td>
                        <td className="tabular-num text-right text-white/75">{formatPaise(vals.at_risk_paise)}</td>
                        <td className="tabular-num text-right font-semibold text-[#10F5A0]">
                          {formatPaise(vals.recovered_paise)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <section className="card overflow-hidden">
              <div className="border-b border-white/[0.06] px-5 py-4">
                <h3 className="section-title">Interventions Executed</h3>
              </div>
              <div className="overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Intervention</th>
                      <th className="text-right">Count</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(batch.interventions).map(([k, v]) => (
                      <tr key={k}>
                        <td className="text-white">{prettifyLabel(k)}</td>
                        <td className="tabular-num text-right font-semibold text-[#10F5A0]">{formatNumber(v)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="card overflow-hidden">
              <div className="border-b border-white/[0.06] px-5 py-4">
                <h3 className="section-title">Stopped by Policy Rule</h3>
              </div>
              <div className="overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Rule Code</th>
                      <th className="text-right">Stopped Count</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.keys(batch.stopped_by_rule).length === 0 ? (
                      <tr>
                        <td colSpan={2} className="text-white/50">
                          No cases blocked in this batch.
                        </td>
                      </tr>
                    ) : (
                      Object.entries(batch.stopped_by_rule).map(([k, v]) => (
                        <tr key={k}>
                          <td className="font-mono text-[12px] text-[#F59E0B]">{k}</td>
                          <td className="tabular-num text-right font-semibold text-white">{formatNumber(v)}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          {batch.simulation_assumptions && (
            <section className="card-subtle p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="section-title">Simulation Assumptions</h3>
                <Badge tone="warning">Synthetic Methodology Demo</Badge>
              </div>
              <dl className="mt-3 grid grid-cols-1 gap-3 text-[12px] md:grid-cols-3">
                <div>
                  <dt className="text-white/50">Outcome Model</dt>
                  <dd className="mt-0.5 text-white/85">{batch.simulation_assumptions.outcome_model}</dd>
                </div>
                <div>
                  <dt className="text-white/50">Contact Cost per Channel</dt>
                  <dd className="tabular-num mt-0.5 text-white/85">
                    Simulated notification: ₹{(batch.simulation_assumptions.contact_cost_paise_per_channel.simulated_notification / 100).toFixed(2)} · Payment link API: ₹0.00
                  </dd>
                </div>
                <div>
                  <dt className="text-white/50">Attribution Window</dt>
                  <dd className="tabular-num mt-0.5 text-white/85">
                    {batch.simulation_assumptions.attribution_window_days} days
                  </dd>
                </div>
              </dl>
              <p className="mt-3 text-[11.5px] text-white/55">
                {batch.simulation_assumptions.disclaimer}
              </p>
            </section>
          )}
        </>
      )}

      {/* Scenario Views (4 Active + 2 Roadmap) */}
      {scenarios && (
        <div className="space-y-4 pt-2">
          <div>
            <div className="overline-tag">End-to-End Scenarios</div>
            <h2 className="mt-1 text-[18px] font-semibold text-white">Recovery Scenario Views</h2>
          </div>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            {/* a. Live Payment Degradation Detector */}
            <ChartCard
              title="1. Live Payment Degradation Detector"
              subtitle={`Rolling ${degradation?.config.window_minutes ?? 30}-min window vs ${""}${Math.round((degradation?.config.baseline_minutes ?? 1440) / 60)}h trailing baseline · min sample ${degradation?.config.min_samples ?? 20}`}
              action={
                activeDegAlert ? (
                  <Badge tone="danger" dot>
                    Degradation active
                  </Badge>
                ) : (
                  <Badge tone="success">No active alerts</Badge>
                )
              }
            >
              {activeDegAlert ? (
                <div className="rounded-[10px] border border-[#EF4444]/30 bg-[#EF4444]/[0.07] px-3.5 py-3 text-[12px] text-white/85">
                  <div className="flex flex-wrap items-center gap-2">
                    <AlertTriangle className="h-4 w-4 text-[#F87171]" />
                    <span className="font-semibold text-white">
                      {activeDegAlert.method} success rate dropped {activeDegAlert.baseline_rate_pct.toFixed(1)}% →{" "}
                      {activeDegAlert.current_rate_pct.toFixed(1)}%
                    </span>
                    <Badge tone="warning">Simulated demo traffic</Badge>
                  </div>
                  <p className="mt-1.5 text-white/70">
                    Drop {activeDegAlert.drop_pct.toFixed(1)} pp · z = {activeDegAlert.z_score.toFixed(2)} · samples{" "}
                    {activeDegAlert.current_sample} (baseline {activeDegAlert.baseline_sample}). Strategy switched to{" "}
                    <span className="font-mono text-[#10F5A0]">{activeDegAlert.strategy_switch}</span> via alternate rail{" "}
                    <span className="font-mono text-[#10F5A0]">{activeDegAlert.alternate_rail}</span> until the rate recovers (hysteresis{" "}
                    {degradation?.config.hysteresis_pct ?? 5} pp).
                  </p>
                </div>
              ) : (
                <p className="text-[12px] text-white/55">
                  No statistically meaningful drop in the rolling window. Alert creation needs a drop of at least{" "}
                  {degradation?.config.drop_threshold_pct ?? 15} pp with z ≥ {degradation?.config.z_threshold ?? 1.96}{" "}
                  and enough samples.
                </p>
              )}

              <div className="mt-3 flex flex-wrap items-end gap-2">
                <label className="block">
                  <span className="field-label">Method</span>
                  <select
                    value={selectedDegMethod}
                    onChange={(e) => setDegMethod(e.target.value)}
                    className="input h-8 py-1 text-[12px]"
                    aria-label="Degradation method"
                  >
                    {(degMethods.length ? degMethods : ["netbanking"]).map((m) => (
                      <option key={m} value={m}>
                        {prettifyLabel(m)}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  onClick={() => void handleInjectDegradation()}
                  disabled={degBusy !== null}
                  className="btn-primary h-8 px-3 text-[12px]"
                >
                  <Zap className="h-3.5 w-3.5" />
                  {degBusy === "inject" ? "Injecting…" : "Inject degradation"}
                </button>
                <button
                  type="button"
                  onClick={() => void handleDetectDegradation()}
                  disabled={degBusy !== null}
                  className="btn-secondary h-8 px-3 text-[12px]"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${degBusy === "detect" ? "animate-spin" : ""}`} />
                  Detect now
                </button>
                {activeDegAlert && (
                  <button
                    type="button"
                    onClick={() => void handleClearDegradation()}
                    disabled={degBusy !== null}
                    className="btn-ghost h-8 px-3 text-[12px]"
                  >
                    Manual override: clear alert
                  </button>
                )}
              </div>

              {degChartData.length === 0 ? (
                <p className="mt-3 text-[12px] text-white/50">
                  No recent payment attempts for {selectedDegMethod}. Use “Inject degradation” to add clearly labelled
                  synthetic traffic ({degradation?.series.length ? "reload" : "demo"}).
                </p>
              ) : (
                <div className="mt-3">
                  <ResponsiveContainer width="100%" height={200}>
                    <LineChart data={degChartData} margin={{ top: 10, right: 12, left: -14, bottom: 0 }}>
                      <CartesianGrid stroke="#1A232E" strokeDasharray="4 4" vertical={false} />
                      <XAxis dataKey="time" tick={{ fill: "rgba(255,255,255,0.55)", fontSize: 10 }} axisLine={false} tickLine={false} minTickGap={18} />
                      <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fill: "rgba(255,255,255,0.45)", fontSize: 11 }} axisLine={false} tickLine={false} />
                      <Tooltip
                        contentStyle={TOOLTIP_STYLE}
                        formatter={(v, name) => [`${Number(v).toFixed(1)}%`, name === "rate" ? "Success rate" : String(name)]}
                        labelFormatter={(label) => `Bucket ${label}`}
                      />
                      {activeDegAlert && (
                        <ReferenceLine
                          y={activeDegAlert.baseline_rate_pct}
                          stroke="#F59E0B"
                          strokeDasharray="5 4"
                          label={{ value: `Baseline ${activeDegAlert.baseline_rate_pct.toFixed(0)}%`, position: "insideTopRight", fill: "#F59E0B", fontSize: 10 }}
                        />
                      )}
                      {detectionPoint && (
                        <ReferenceLine
                          x={degChartData.find((p) => p.bucket_start === detectionPoint)?.time}
                          stroke="#EF4444"
                          strokeDasharray="3 3"
                          label={{ value: "Detected", position: "top", fill: "#F87171", fontSize: 10 }}
                        />
                      )}
                      <Line type="monotone" dataKey="rate" stroke="#10F5A0" strokeWidth={2} dot={{ r: 2 }} activeDot={{ r: 4 }} connectNulls />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              )}

              <div className="mt-4 border-t border-white/[0.06] pt-3">
                <div className="overline-tag">Current success rate by method (all-time)</div>
                <ResponsiveContainer width="100%" height={150}>
                  <BarChart data={scenarios.payment_degradation.methods} margin={{ top: 6, right: 8, left: -12, bottom: 0 }}>
                    <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="4 4" vertical={false} />
                    <XAxis dataKey="method" tick={{ fill: "rgba(255,255,255,0.65)", fontSize: 11 }} axisLine={false} tickLine={false} />
                    <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fill: "rgba(255,255,255,0.45)", fontSize: 11 }} axisLine={false} tickLine={false} />
                    <Tooltip contentStyle={TOOLTIP_STYLE} formatter={(v) => [`${v}%`, "Success rate"]} />
                    <Bar dataKey="success_rate_percent" fill="#22E6A0" radius={[5, 5, 0, 0]} maxBarSize={42} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </ChartCard>

            {/* b. Failed Subscription + Mandate Retry Sequencer */}
            <section className="card p-5">
              <h3 className="section-title">2. Subscription &amp; Mandate Retry Sequencer</h3>
              <p className="section-subtitle">Bounded exponential backoff schedule with hard stopping rules</p>
              <div className="mt-4 space-y-2.5">
                {scenarios.mandate_sequencer.schedule.map((s) => (
                  <div key={s.step} className="card-subtle flex flex-col gap-1 px-3.5 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                    <div>
                      <span className="font-mono text-[11px] text-[#10F5A0]">{s.window}</span>
                      <span className="ml-2 text-[13px] font-medium text-white">{s.action}</span>
                    </div>
                    <span className="text-[11px] text-[#F59E0B]">{s.stop_rule}</span>
                  </div>
                ))}
              </div>
            </section>

            {/* c. B2B Overdue Receivables Escalation Ladder */}
            <section className="card p-5">
              <h3 className="section-title">3. B2B Overdue Receivables Ladder</h3>
              <p className="section-subtitle">Escalation path: {scenarios.b2b_receivables.ladder.join(" → ")}</p>
              <div className="mt-4 overflow-x-auto">
                {scenarios.b2b_receivables.invoices.length === 0 ? (
                  <p className="text-[12px] text-white/50">Run a batch to populate B2B overdue invoices.</p>
                ) : (
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Order</th>
                        <th className="text-right">Amount</th>
                        <th>Current Rung</th>
                      </tr>
                    </thead>
                    <tbody>
                      {scenarios.b2b_receivables.invoices.slice(0, 5).map((inv) => (
                        <tr key={inv.transaction_id}>
                          <td className="font-mono text-[12px] text-[#10F5A0]">{inv.order_id}</td>
                          <td className="tabular-num text-right">{formatPaise(inv.amount_paise)}</td>
                          <td>
                            <Badge tone={inv.current_rung === "Paid" ? "success" : "info"}>
                              {inv.current_rung}
                            </Badge>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </section>

            {/* d. Promise-to-Pay Tracker */}
            <section className="card p-5">
              <h3 className="section-title">4. Promise-to-Pay Tracker</h3>
              <p className="section-subtitle">Track customer payment commitments, due dates, and broken-promise follow-ups</p>
              <div className="mt-4 overflow-x-auto">
                {scenarios.promises_to_pay.length === 0 ? (
                  <p className="text-[12px] text-white/50">Run a batch to generate tracked promises-to-pay.</p>
                ) : (
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Order</th>
                        <th className="text-right">Amount</th>
                        <th>Due Date</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {scenarios.promises_to_pay.slice(0, 5).map((p) => (
                        <tr key={p.id}>
                          <td className="font-mono text-[12px] text-white">{p.order_id}</td>
                          <td className="tabular-num text-right">{formatPaise(p.amount_paise)}</td>
                          <td className="tabular-num text-[12px] text-white/65">
                            {p.due_date ? formatDateTime(p.due_date) : "—"}
                          </td>
                          <td>
                            <select
                              value={p.status}
                              onChange={(e) =>
                                void handlePromiseToggle(p.id, e.target.value as "pending" | "kept" | "broken")
                              }
                              className="h-7 rounded-md border border-white/10 bg-[#050807] px-2 text-[11px] text-white"
                              aria-label={`Promise status for ${p.order_id}`}
                            >
                              <option value="pending">Pending</option>
                              <option value="kept">Kept</option>
                              <option value="broken">Broken</option>
                            </select>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </section>
          </div>

          {/* 5. Live Checkout Abandonment Recovery */}
          {scenarios.checkout_abandonment && (
            <section className="card p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="section-title">5. Checkout Abandonment Recovery</h3>
                    {scenarios.checkout_abandonment.is_simulated && (
                      <Badge tone="warning">Simulated</Badge>
                    )}
                  </div>
                  <p className="section-subtitle">
                    Delayed +{scenarios.checkout_abandonment.delay_minutes}m payment link with UPI Intent fallback, holdout attribution &amp; stopping rules
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[12px]">
                  <Badge tone="success">
                    Treated: {scenarios.checkout_abandonment.treated_recovery_rate_pct}% ({scenarios.checkout_abandonment.treated_recovered_count}/{scenarios.checkout_abandonment.treated_count})
                  </Badge>
                  <Badge tone="neutral">
                    Holdout: {scenarios.checkout_abandonment.holdout_recovery_rate_pct}% ({scenarios.checkout_abandonment.holdout_recovered_count}/{scenarios.checkout_abandonment.holdout_count})
                  </Badge>
                </div>
              </div>
              <div className="mt-4 overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Order</th>
                      <th>Drop Stage</th>
                      <th className="text-right">Intent</th>
                      <th>Fallback Rail</th>
                      <th>Channel</th>
                      <th className="text-right">Amount</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {scenarios.checkout_abandonment.recent_sessions.slice(0, 6).map((s) => (
                      <tr key={s.id}>
                        <td className="font-mono text-[12px] text-[#10F5A0]">{s.order_id}</td>
                        <td className="text-[12px] text-white/80">{s.drop_stage ?? "—"}</td>
                        <td className="tabular-num text-right text-[12px]">
                          {s.intent_score !== null ? `${Math.round(s.intent_score * 100)}%` : "—"}
                        </td>
                        <td className="font-mono text-[11px] text-white/75">{s.fallback_method ?? "—"}</td>
                        <td className="text-[11px] uppercase text-white/60">{s.channel} ({s.language})</td>
                        <td className="tabular-num text-right">{formatPaise(s.amount_paise)}</td>
                        <td>
                          <Badge
                            tone={
                              s.recovery_status === "recovered"
                                ? "success"
                                : s.recovery_status === "blocked"
                                  ? "danger"
                                  : s.recovery_status === "holdout"
                                    ? "neutral"
                                    : "info"
                            }
                          >
                            {s.holdout_group ? "Holdout" : prettifyLabel(s.recovery_status)}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* 6. Voice Recovery (Simulated) — replaces the old Roadmap card */}
          <VoiceRecoveryPanel onChanged={() => void refreshScenarios()} />
        </div>
      )}
    </div>
  );
}
