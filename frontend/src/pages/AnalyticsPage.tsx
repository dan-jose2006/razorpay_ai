import { useCallback, useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  BrainCircuit,
  CircleDollarSign,
  Clock3,
  Database,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
  Workflow,
} from "lucide-react";

import ChartCard from "../components/ChartCard";
import PageHeader from "../components/PageHeader";
import StatCard from "../components/StatCard";
import { ErrorState } from "../components/StateViews";
import { Badge, EmptyState, SkeletonRows } from "../components/Ui";
import { fetchAnalyticsOverview, getApiError } from "../lib/api";
import {
  formatDateTime,
  formatNumber,
  formatPaise,
  formatPaiseCompact,
  formatPercent,
  prettifyLabel,
} from "../lib/format";
import type { AnalyticsOverview, MlEvaluation } from "../types";

const TOOLTIP_STYLE = {
  background: "#1B2027",
  border: "1px solid #252A32",
  borderRadius: 8,
  fontSize: 12,
  color: "#E8EAED",
  boxShadow: "0 12px 32px -8px rgba(0,0,0,0.6)",
};

const AXIS_TICK = { fill: "#707987", fontSize: 11 };

function metric(value: number | null | undefined, digits = 3): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "—";
}

function pctMetric(value: number | null | undefined, digits = 1): string {
  return typeof value === "number" && Number.isFinite(value) ? formatPercent(value * 100, digits) : "—";
}

function MlSection({ ml }: { ml: MlEvaluation }) {
  if (!ml.available) {
    return (
      <section className="card p-5">
        <div className="flex items-center gap-2">
          <BrainCircuit className="h-4 w-4 text-[#3B82F6]" />
          <h2 className="section-title">ML model evaluation</h2>
        </div>
        <EmptyState
          icon={Database}
          title="Model evaluation is unavailable"
          message={ml.message ?? "Model metadata was not found. Run the training pipeline."}
        />
      </section>
    );
  }

  const selected = ml.selected_test_metrics ?? {};
  const selectedModel = ml.selected_model ?? "selected_model";
  const models = Object.entries(ml.models ?? {});
  const headline = [
    { label: "PR-AUC", value: metric(selected.pr_auc), hint: "Precision–recall AUC (test)" },
    { label: "ROC-AUC", value: metric(selected.roc_auc), hint: "Ranking quality (test)" },
    { label: "Precision", value: metric(selected.precision), hint: `Threshold ${metric(selected.threshold, 2)}` },
    { label: "Recall", value: metric(selected.recall), hint: `Threshold ${metric(selected.threshold, 2)}` },
    { label: "F1 score", value: metric(selected.f1), hint: "Harmonic mean" },
    { label: "Brier score", value: metric(selected.brier_score, 4), hint: `ECE ${metric(selected.ece, 4)}` },
  ];

  return (
    <section className="card overflow-hidden">
      <div className="flex flex-col gap-3 border-b border-[#1D2229] px-5 py-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <BrainCircuit className="h-4 w-4 text-[#3B82F6]" />
            <h2 className="section-title">ML model evaluation</h2>
            <Badge tone="info">Saved artifact metadata</Badge>
            {ml.synthetic_data && <Badge tone="warning">Synthetic training data</Badge>}
          </div>
          <p className="section-subtitle max-w-3xl">
            Metrics read from the backend model metadata artifact. Reflects the saved training run.
          </p>
        </div>
        <div className="text-right text-[11px] text-[#707987]">
          <div className="font-mono text-[#E8EAED]">{ml.model_version ?? "Unknown version"}</div>
          <div className="tabular-num mt-0.5">
            {ml.training_date ? formatDateTime(ml.training_date) : "Unknown training date"}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 border-b border-[#1D2229] p-5 lg:grid-cols-[1.5fr_1fr]">
        <div>
          <div className="text-[11px] font-medium text-[#707987]">Selected model</div>
          <div className="mt-1 text-[16px] font-semibold text-[#E8EAED]">
            {ml.display_name ?? prettifyLabel(selectedModel)}
          </div>
          <div className="mt-1 text-[12px] text-[#A0A7B2]">
            {ml.target ? ml.target.definition : "Recovery probability for failed payment attempts."}
          </div>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3">
            {headline.map((item) => (
              <div key={item.label} className="card-subtle p-3">
                <div className="text-[11px] text-[#707987]">{item.label}</div>
                <div className="tabular-num mt-1 text-[18px] font-semibold text-[#E8EAED]">{item.value}</div>
                <div className="mt-0.5 text-[11px] text-[#707987]">{item.hint}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="card-subtle p-4 text-[12px]">
          <div className="text-[11px] font-medium text-[#707987]">Dataset and split</div>
          <dl className="mt-3 space-y-2.5">
            <div className="flex items-center justify-between gap-3">
              <dt className="text-[#707987]">Dataset version</dt>
              <dd className="font-mono text-[#E8EAED]">{ml.dataset_version ?? "—"}</dd>
            </div>
            <div className="flex items-center justify-between gap-3">
              <dt className="text-[#707987]">Rows</dt>
              <dd className="tabular-num text-[#E8EAED]">
                {ml.dataset_rows !== undefined ? formatNumber(ml.dataset_rows) : "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-3">
              <dt className="text-[#707987]">Positive rate</dt>
              <dd className="tabular-num text-[#E8EAED]">{pctMetric(ml.dataset_positive_rate)}</dd>
            </div>
            <div className="flex items-center justify-between gap-3">
              <dt className="text-[#707987]">Split method</dt>
              <dd className="tabular-num text-right text-[#E8EAED]">
                {ml.split
                  ? `${prettifyLabel(ml.split.method)} · ${formatNumber(ml.split.train_rows)} / ${formatNumber(ml.split.test_rows)}`
                  : "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-3">
              <dt className="text-[#707987]">Risk thresholds</dt>
              <dd className="tabular-num text-right text-[#E8EAED]">
                {ml.risk_thresholds
                  ? `High ≥ ${ml.risk_thresholds.high ?? ml.risk_thresholds.medium}, Med ≥ ${ml.risk_thresholds.medium}`
                  : "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-3">
              <dt className="text-[#707987]">Source</dt>
              <dd className="text-right text-[#E8EAED]">{ml.dataset_source ?? "—"}</dd>
            </div>
          </dl>
        </div>
      </div>

      <div className="p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h3 className="section-title">Model comparison</h3>
          <span className="text-[12px] text-[#707987]">Cross-validation and held-out test metrics</span>
        </div>
        {models.length === 0 ? (
          <div className="text-[12px] text-[#707987]">No model comparison data is stored.</div>
        ) : (
          <div className="overflow-x-auto rounded-[8px] border border-[#1D2229]">
            <table className="data-table min-w-[820px]">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>CV PR-AUC</th>
                  <th>CV ROC-AUC</th>
                  <th>Test PR-AUC</th>
                  <th>Test ROC-AUC</th>
                  <th>Precision</th>
                  <th>Recall</th>
                  <th>F1</th>
                  <th>Brier</th>
                </tr>
              </thead>
              <tbody>
                {models.map(([key, value]) => (
                  <tr key={key} className={key === selectedModel ? "bg-[#1B2027]/70" : ""}>
                    <td>
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-[#E8EAED]">
                          {value.display_name ?? prettifyLabel(key)}
                        </span>
                        {key === selectedModel && <Badge tone="success">Selected</Badge>}
                      </div>
                    </td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.cv.pr_auc_mean)}</td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.cv.roc_auc_mean)}</td>
                    <td className="tabular-num font-semibold text-[#E8EAED]">{metric(value.test.pr_auc)}</td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.test.roc_auc)}</td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.test.precision)}</td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.test.recall)}</td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.test.f1)}</td>
                    <td className="tabular-num text-[#A0A7B2]">{metric(value.test.brier_score, 4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {ml.notes && ml.notes.length > 0 && (
          <ul className="card-subtle mt-4 space-y-1.5 p-3.5 text-[12px] leading-relaxed text-[#A0A7B2]">
            {ml.notes.map((note, index) => (
              <li key={index}>• {note}</li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

export default function AnalyticsPage() {
  const [data, setData] = useState<AnalyticsOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchAnalyticsOverview());
    } catch (err) {
      setError(getApiError(err, "Analytics could not be loaded."));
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

  const { metrics, recovery_summary: summary } = data;
  const trend = data.daily_trend.map((point) => ({ ...point, label: point.date.slice(5) }));
  const methodData = data.payment_method_distribution.map((item) => ({
    ...item,
    label: prettifyLabel(item.method),
  }));
  const categoryData = data.at_risk_by_failure_category.map((item) => ({
    ...item,
    label: prettifyLabel(item.category),
  }));
  const recoveryTimeData = data.recovery_time_distribution.map((item) => ({
    ...item,
    label: prettifyLabel(item.bucket).replace(/_/g, " "),
  }));
  const categoryRateData = data.recovery_by_category.map((item) => ({
    ...item,
    label: prettifyLabel(item.category),
  }));

  const cards = [
    {
      label: "Revenue at risk",
      value: formatPaiseCompact(metrics.revenue_at_risk_paise),
      sub: `${formatNumber(metrics.at_risk_orders)} at-risk orders`,
      icon: ShieldAlert,
      tone: "warning" as const,
    },
    {
      label: "Verified recovered",
      value: formatPaiseCompact(metrics.verified_recovered_revenue_paise),
      sub: `${formatNumber(metrics.recovered_orders)} orders recovered`,
      icon: CircleDollarSign,
      tone: "success" as const,
    },
    {
      label: "Recovery rate",
      value: formatPercent(metrics.recovery_rate_percent, 1),
      sub: `Within ${metrics.observation_window_days}-day window`,
      icon: TrendingUp,
      tone: "info" as const,
    },
    {
      label: "Active workflows",
      value: formatNumber(metrics.active_workflows),
      sub: `${formatNumber(summary.executed_notifications)} executed`,
      icon: Workflow,
      tone: "neutral" as const,
    },
    {
      label: "Blocked by policy",
      value: formatNumber(summary.blocked_actions),
      sub: `${formatNumber(summary.pending_approvals)} pending approval`,
      icon: ShieldAlert,
      tone: "danger" as const,
    },
    {
      label: "Payment links",
      value: formatNumber(summary.payment_links.total),
      sub: `${formatNumber(summary.payment_links.open)} open`,
      icon: Clock3,
      tone: "neutral" as const,
    },
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Intelligence"
        title="Analytics"
        description="Recovery trends, payment success and failure analysis, revenue at risk, and ML evaluation."
        actions={
          <button type="button" onClick={() => void load()} disabled={loading} className="btn-ghost">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        }
      />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
        {cards.map((card) => (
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

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <ChartCard
          title="Revenue at risk vs verified recovered"
          subtitle="Daily amounts in INR from payment attempts"
        >
          <div className="h-64">
            {trend.length === 0 ? (
              <EmptyState icon={TrendingUp} title="No daily data" message="Seed or create transactions to see this chart." />
            ) : (
              <ResponsiveContainer width="100%" height={256}>
                <BarChart data={trend} margin={{ top: 4, right: 8, left: -8, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1D2229" vertical={false} />
                  <XAxis dataKey="label" tick={AXIS_TICK} axisLine={false} tickLine={false} />
                  <YAxis
                    tickFormatter={(value) => formatPaiseCompact(Number(value))}
                    tick={AXIS_TICK}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    cursor={{ fill: "rgba(255,255,255,0.03)" }}
                    formatter={(value, name) => [
                      formatPaise(Number(value)),
                      name === "at_risk_paise" ? "At risk" : "Verified recovered",
                    ]}
                    labelFormatter={(label) => `Day ${label}`}
                  />
                  <Legend
                    wrapperStyle={{ fontSize: 11, color: "#A0A7B2" }}
                    formatter={(value) => (value === "at_risk_paise" ? "At risk" : "Verified recovered")}
                  />
                  <Bar dataKey="at_risk_paise" fill="#F59E0B" fillOpacity={0.85} radius={[3, 3, 0, 0]} maxBarSize={20} />
                  <Bar dataKey="recovered_paise" fill="#10B981" radius={[3, 3, 0, 0]} maxBarSize={20} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
        </ChartCard>

        <ChartCard
          title="Payment method volume"
          subtitle="Total volume by payment method across all attempts"
        >
          <div className="h-64">
            {methodData.length === 0 ? (
              <EmptyState
                icon={TrendingUp}
                title="No payment methods"
                message="Payment method data appears after transactions are stored."
              />
            ) : (
              <ResponsiveContainer width="100%" height={256}>
                <BarChart data={methodData} margin={{ top: 4, right: 8, left: -8, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1D2229" vertical={false} />
                  <XAxis dataKey="label" tick={AXIS_TICK} axisLine={false} tickLine={false} />
                  <YAxis
                    tickFormatter={(value) => formatPaiseCompact(Number(value))}
                    tick={AXIS_TICK}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    cursor={{ fill: "rgba(255,255,255,0.03)" }}
                    formatter={(value) => [formatPaise(Number(value)), "Amount"]}
                  />
                  <Bar dataKey="amount_paise" fill="#3B82F6" radius={[4, 4, 0, 0]} maxBarSize={42} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
        </ChartCard>

        <ChartCard
          title="At-risk amount by failure category"
          subtitle="Open failed obligations grouped by first failure category"
        >
          <div className="h-72">
            {categoryData.length === 0 ? (
              <EmptyState
                icon={ShieldAlert}
                title="No at-risk failure categories"
                message="Current at-risk orders appear after failed payments are classified."
              />
            ) : (
              <ResponsiveContainer width="100%" height={288}>
                <BarChart data={categoryData} layout="vertical" margin={{ top: 4, right: 16, left: 12, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1D2229" horizontal={false} />
                  <XAxis
                    type="number"
                    tickFormatter={(value) => formatPaiseCompact(Number(value))}
                    tick={AXIS_TICK}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    type="category"
                    dataKey="label"
                    width={120}
                    tick={{ fill: "#A0A7B2", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    cursor={{ fill: "rgba(255,255,255,0.03)" }}
                    formatter={(value, name, item) => [
                      String(name) === "amount_paise"
                        ? `${formatPaise(Number(value))} · ${formatNumber(Number((item?.payload as { orders?: number } | undefined)?.orders ?? 0))} orders`
                        : String(value),
                      "At risk",
                    ]}
                  />
                  <Bar dataKey="amount_paise" fill="#F59E0B" radius={[0, 4, 4, 0]} maxBarSize={20} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
        </ChartCard>

        <ChartCard
          title="Recovery time distribution"
          subtitle="Time between first failure and verified successful payment"
        >
          <div className="h-72">
            {recoveryTimeData.length === 0 ? (
              <EmptyState
                icon={Clock3}
                title="No recovery timing data"
                message="Recovery timing appears after verified recovered orders exist."
              />
            ) : (
              <ResponsiveContainer width="100%" height={288}>
                <BarChart data={recoveryTimeData} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1D2229" vertical={false} />
                  <XAxis dataKey="label" tick={AXIS_TICK} axisLine={false} tickLine={false} />
                  <YAxis allowDecimals={false} tick={AXIS_TICK} axisLine={false} tickLine={false} />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    cursor={{ fill: "rgba(255,255,255,0.03)" }}
                    formatter={(value) => [`${formatNumber(Number(value))} orders`, "Recovered"]}
                  />
                  <Bar dataKey="count" fill="#3B82F6" radius={[4, 4, 0, 0]} maxBarSize={44} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>
        </ChartCard>

        <ChartCard
          className="xl:col-span-2"
          title="Recovery rate by failure category"
          subtitle={`Completed failed orders recovered within ${metrics.observation_window_days} days, by first failure category`}
        >
          {categoryRateData.length === 0 ? (
            <EmptyState
              icon={TrendingUp}
              title="No category recovery data"
              message="Completed orders appear here after successful or unresolved failures."
            />
          ) : (
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1.2fr_1fr]">
              <div className="h-64">
                <ResponsiveContainer width="100%" height={256}>
                  <BarChart data={categoryRateData} margin={{ top: 4, right: 8, left: -8, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1D2229" vertical={false} />
                    <XAxis dataKey="label" tick={AXIS_TICK} axisLine={false} tickLine={false} />
                    <YAxis
                      domain={[0, 100]}
                      tickFormatter={(value) => `${value}%`}
                      tick={AXIS_TICK}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      contentStyle={TOOLTIP_STYLE}
                      cursor={{ fill: "rgba(255,255,255,0.03)" }}
                      formatter={(value) => [formatPercent(Number(value), 1), "Recovery rate"]}
                    />
                    <Bar dataKey="recovery_rate_percent" fill="#10B981" radius={[4, 4, 0, 0]} maxBarSize={44} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <div className="overflow-x-auto rounded-[8px] border border-[#1D2229]">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Category</th>
                      <th className="text-right">Failed</th>
                      <th className="text-right">Recovered</th>
                      <th className="text-right">Rate</th>
                    </tr>
                  </thead>
                  <tbody>
                    {categoryRateData.map((item) => (
                      <tr key={item.category}>
                        <td className="text-[12px] text-[#E8EAED]">{prettifyLabel(item.category)}</td>
                        <td className="tabular-num text-right text-[12px] text-[#A0A7B2]">
                          {formatNumber(item.failed_orders)}
                        </td>
                        <td className="tabular-num text-right text-[12px] font-medium text-[#10B981]">
                          {formatNumber(item.recovered_orders)}
                        </td>
                        <td className="tabular-num text-right text-[12px] font-semibold text-[#E8EAED]">
                          {formatPercent(item.recovery_rate_percent, 1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </ChartCard>
      </div>

      <MlSection ml={data.ml_evaluation} />

      <p className="tabular-num text-[12px] text-[#707987]">
        Analytics generated at {formatDateTime(data.generated_at)}. Recovered revenue counts only orders with a later
        successful payment attempt.
      </p>
    </div>
  );
}
