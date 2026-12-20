import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  ArrowRight,
  Bot,
  CheckCircle2,
  Clock,
  FlaskConical,
  IndianRupee,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
  Wallet,
  XCircle,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import ChartCard from "../components/ChartCard";
import PageHeader from "../components/PageHeader";
import StatCard from "../components/StatCard";
import { ErrorState, OverviewSkeleton } from "../components/StateViews";
import { Badge, type BadgeTone } from "../components/Ui";
import { fetchAudit, fetchDegradationStatus, fetchOverview } from "../lib/api";
import {
  formatDateTime,
  formatDayLabel,
  formatNumber,
  formatPaise,
  formatPaiseCompact,
  formatPercent,
  prettifyLabel,
} from "../lib/format";
import type { AuditLog, DashboardOverview, DegradationStatus } from "../types";

const METHOD_COLORS: Record<string, string> = {
  upi: "#10F5A0",
  card: "#0FBF7F",
  netbanking: "#F59E0B",
  wallet: "#4DA4BB",
  unknown: "#6B7280",
};
const FALLBACK_COLORS = ["#10F5A0", "#0FBF7F", "#F59E0B", "#4DA4BB", "#6B7280"];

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
};

const tooltipStyle = {
  background: "rgba(5, 8, 7, 0.92)",
  backdropFilter: "blur(14px)",
  border: "1px solid rgba(255, 255, 255, 0.08)",
  borderRadius: "10px",
  fontSize: "12px",
  color: "#F3F5F8",
  boxShadow: "0 16px 40px -12px rgba(0, 0, 0, 0.85)",
};

const axisTick = { fill: "rgba(255, 255, 255, 0.42)", fontSize: 11 };

export default function OverviewPage() {
  const [data, setData] = useState<DashboardOverview | null>(null);
  const [degradation, setDegradation] = useState<DegradationStatus | null>(null);
  const [recentActivity, setRecentActivity] = useState<AuditLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hoveredMethodIdx, setHoveredMethodIdx] = useState<number | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const [overviewResult, auditResult, degradationResult] = await Promise.allSettled([
        fetchOverview(),
        fetchAudit({ page: 1, page_size: 6 }),
        fetchDegradationStatus(),
      ]);
      if (overviewResult.status === "rejected") {
        throw overviewResult.reason;
      }
      setData(overviewResult.value);
      setRecentActivity(auditResult.status === "fulfilled" ? auditResult.value.items : []);
      if (degradationResult.status === "fulfilled") {
        setDegradation(degradationResult.value);
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? "The backend API did not respond. Confirm the FastAPI server is running on port 8000."
          : "Unknown error",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    // Auto-refresh so verified payments appear without a manual reload.
    const timer = window.setInterval(() => void load(true), 5000);
    const onFocus = () => void load(true);
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [load]);

  const metrics = data?.metrics;
  const hasSynthetic = data?.source_mix.some((item) => item.is_synthetic) ?? false;
  const hasNonSynthetic = data?.source_mix.some((item) => !item.is_synthetic) ?? false;

  // Smooth 3-point moving average on daily trend so curves flow cleanly without jagged spikes
  const smoothedTrend = useMemo(() => {
    const raw = data?.daily_trend ?? [];
    return raw.map((point, idx) => {
      const slice = raw.slice(Math.max(0, idx - 1), Math.min(raw.length, idx + 2));
      const avgRecovered = Math.round(
        slice.reduce((acc, p) => acc + p.recovered_paise, 0) / slice.length,
      );
      const avgRisk = Math.round(
        slice.reduce((acc, p) => acc + p.at_risk_paise, 0) / slice.length,
      );
      return {
        ...point,
        smooth_recovered: avgRecovered,
        smooth_risk: avgRisk,
      };
    });
  }, [data?.daily_trend]);

  const recoveredSpark = useMemo(
    () => (data?.daily_trend ?? []).slice(-10).map((d) => d.recovered_paise),
    [data?.daily_trend],
  );
  const riskSpark = useMemo(
    () => (data?.daily_trend ?? []).slice(-10).map((d) => d.at_risk_paise),
    [data?.daily_trend],
  );
  const volumeSpark = useMemo(
    () => (data?.daily_trend ?? []).slice(-10).map((d) => d.successful + d.failed),
    [data?.daily_trend],
  );

  const totalMethodOrders = useMemo(
    () => (data?.payment_method_distribution ?? []).reduce((sum, s) => sum + s.count, 0),
    [data?.payment_method_distribution],
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Revenue Intelligence"
        description="Here's your payment recovery and revenue summary for today."
        meta={
          hasSynthetic ? (
            <Badge tone="warning">
              <FlaskConical className="h-3 w-3" />
              {hasNonSynthetic ? "Includes synthetic demo data" : "Synthetic demo data"}
            </Badge>
          ) : undefined
        }
        actions={
          <>
            {data && (
              <span className="hidden text-[12px] text-white/45 sm:inline">
                Updated {formatDateTime(data.generated_at)}
              </span>
            )}
            <button type="button" onClick={() => void load()} disabled={loading} className="btn-ghost">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </>
        }
      />

      {loading && !data && <OverviewSkeleton />}

      {error && !loading && <ErrorState message={error} onRetry={() => void load()} />}

      {data && metrics && !error && (
        <>
          {degradation && degradation.active_alerts.length > 0 && (
            <div
              role="alert"
              className="card animate-fade-up border-[#EF4444]/35 bg-[#EF4444]/[0.07] p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-[#F87171]" />
                  <div>
                    <div className="flex flex-wrap items-center gap-2 text-[13px] font-semibold text-white">
                      Live payment degradation alert
                      <Badge tone="warning">Simulated demo traffic</Badge>
                    </div>
                    <ul className="mt-1.5 space-y-1 text-[12px] text-white/75">
                      {degradation.active_alerts.map((alert) => (
                        <li key={alert.id}>
                          <span className="font-semibold capitalize text-white">{alert.method}</span> success rate dropped{" "}
                          {alert.baseline_rate_pct.toFixed(1)}% → {alert.current_rate_pct.toFixed(1)}% (drop{" "}
                          {alert.drop_pct.toFixed(1)} pp, z = {alert.z_score.toFixed(2)}). Strategy switched to{" "}
                          <span className="font-mono text-[#10F5A0]">{alert.strategy_switch}</span> via alternate rail{" "}
                          <span className="font-mono text-[#10F5A0]">{alert.alternate_rail}</span>.
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
                <Link to="/app/batch" className="btn-secondary h-8 px-3 text-[12px]">
                  View detector <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
            </div>
          )}

          {metrics.total_transactions === 0 && (
            <div className="card border-[#F59E0B]/30 bg-[#F59E0B]/[0.05] p-4 text-[13px] text-white">
              No transactions yet. Run{" "}
              <code className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-[12px] text-[#F59E0B]">
                python -m app.seed
              </code>{" "}
              in the backend folder to generate clearly labelled synthetic demo data.
            </div>
          )}

          {/* 5-Column Glass KPI Row */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
            <StatCard
              label="Verified Recovered"
              value={formatPaise(metrics.verified_recovered_revenue_paise)}
              sub={`${formatNumber(metrics.recovered_orders)} verified orders`}
              icon={IndianRupee}
              tone="success"
              sparkline={recoveredSpark}
              lit
            />
            <StatCard
              label="Revenue at Risk"
              value={formatPaise(metrics.revenue_at_risk_paise)}
              sub={`${formatNumber(metrics.at_risk_orders)} unpaid orders`}
              icon={ShieldAlert}
              tone="warning"
              sparkline={riskSpark}
            />
            <StatCard
              label={`Overview ${metrics.observation_window_days}-Day Recovery Rate`}
              value={formatPercent(metrics.recovery_rate_percent)}
              sub={`${metrics.recovered_in_window_orders}/${metrics.completed_failed_orders} completed windows`}
              icon={TrendingUp}
              tone="success"
              lit
            />
            <StatCard
              label="Total Transactions"
              value={formatNumber(metrics.total_transactions)}
              sub={`${formatNumber(metrics.total_orders)} unique orders`}
              icon={Activity}
              tone="info"
              sparkline={volumeSpark}
            />
            <StatCard
              label="Active Workflows"
              value={formatNumber(metrics.active_workflows)}
              sub={`${formatNumber(metrics.unresolved_failed_orders)} unresolved`}
              icon={Bot}
              tone="neutral"
            />
          </div>

          {/* Primary Smooth Spline Chart + Thin-Ring Donut */}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
            <ChartCard
              className="xl:col-span-2"
              title="Recovery & Cash Flow Trends"
              subtitle="Smoothed daily recovery velocity vs newly failed revenue (last 30 days)"
              action={
                <div className="flex items-center gap-4 text-[12px] text-white/65">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-[#10F5A0] shadow-[0_0_8px_#10F5A0]" />
                    Recovered
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-[#F59E0B]" /> At risk
                  </span>
                </div>
              }
            >
              <ResponsiveContainer width="100%" height={290}>
                <AreaChart data={smoothedTrend} margin={{ top: 10, right: 8, left: -4, bottom: 0 }}>
                  <defs>
                    <linearGradient id="recoveredGlow" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#10F5A0" stopOpacity={0.22} />
                      <stop offset="100%" stopColor="#10F5A0" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="riskGlow" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#F59E0B" stopOpacity={0.12} />
                      <stop offset="100%" stopColor="#F59E0B" stopOpacity={0} />
                    </linearGradient>
                    <filter id="emeraldLineGlow" x="-10%" y="-20%" width="120%" height="140%">
                      <feGaussianBlur stdDeviation="3" result="blur" />
                      <feMerge>
                        <feMergeNode in="blur" />
                        <feMergeNode in="SourceGraphic" />
                      </feMerge>
                    </filter>
                  </defs>
                  <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="4 4" vertical={false} />
                  <XAxis
                    dataKey="date"
                    tick={axisTick}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(value) => formatDayLabel(String(value))}
                    minTickGap={28}
                    tickMargin={10}
                  />
                  <YAxis
                    tick={axisTick}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(value) => formatPaiseCompact(Number(value))}
                    width={60}
                  />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    labelStyle={{ color: "rgba(255,255,255,0.55)", marginBottom: 4, fontWeight: 500 }}
                    itemStyle={{ color: "#FFFFFF" }}
                    cursor={{ stroke: "rgba(16,245,160,0.28)", strokeWidth: 1, strokeDasharray: "3 3" }}
                    labelFormatter={(label) => formatDayLabel(String(label))}
                    formatter={(value, name) => [formatPaise(Number(value)), String(name)]}
                  />
                  <Area
                    type="monotone"
                    dataKey="smooth_risk"
                    name="At risk (smoothed)"
                    stroke="#F59E0B"
                    strokeWidth={1.75}
                    fill="url(#riskGlow)"
                  />
                  <Area
                    type="monotone"
                    dataKey="smooth_recovered"
                    name="Verified recovered (smoothed)"
                    stroke="#10F5A0"
                    strokeWidth={2}
                    fill="url(#recoveredGlow)"
                    filter="url(#emeraldLineGlow)"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Payment Method Distribution"
              subtitle="Unique orders by latest payment method"
            >
              <div className="flex flex-col items-center">
                <div className="relative h-[200px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={data.payment_method_distribution}
                        dataKey="amount_paise"
                        nameKey="method"
                        innerRadius={64}
                        outerRadius={80}
                        paddingAngle={4}
                        cornerRadius={6}
                        stroke="none"
                        onMouseEnter={(_, idx) => setHoveredMethodIdx(idx)}
                        onMouseLeave={() => setHoveredMethodIdx(null)}
                      >
                        {data.payment_method_distribution.map((entry, index) => (
                          <Cell
                            key={entry.method}
                            fill={METHOD_COLORS[entry.method] ?? FALLBACK_COLORS[index % FALLBACK_COLORS.length]}
                            fillOpacity={hoveredMethodIdx === null || hoveredMethodIdx === index ? 1 : 0.35}
                            style={{ transition: "fill-opacity 180ms ease" }}
                          />
                        ))}
                      </Pie>
                      <Tooltip
                        contentStyle={tooltipStyle}
                        itemStyle={{ color: "#FFFFFF" }}
                        formatter={(value, name) => [formatPaise(Number(value)), prettifyLabel(String(name))]}
                      />
                    </PieChart>
                  </ResponsiveContainer>

                  {/* Center Total Overlay */}
                  <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                    <span className="text-[11px] font-medium text-white/45">
                      {hoveredMethodIdx !== null && data.payment_method_distribution[hoveredMethodIdx]
                        ? prettifyLabel(data.payment_method_distribution[hoveredMethodIdx].method)
                        : "Total Orders"}
                    </span>
                    <span className="tabular-num mt-0.5 text-[22px] font-semibold tracking-tight text-white">
                      {hoveredMethodIdx !== null && data.payment_method_distribution[hoveredMethodIdx]
                        ? formatNumber(data.payment_method_distribution[hoveredMethodIdx].count)
                        : formatNumber(totalMethodOrders)}
                    </span>
                  </div>
                </div>

                <div className="mt-3 w-full space-y-2 border-t border-white/[0.06] pt-3.5">
                  {data.payment_method_distribution.map((slice, index) => (
                    <div
                      key={slice.method}
                      onMouseEnter={() => setHoveredMethodIdx(index)}
                      onMouseLeave={() => setHoveredMethodIdx(null)}
                      className={`flex cursor-default items-center justify-between gap-2 rounded-lg px-2 py-1 text-[12px] transition-colors ${
                        hoveredMethodIdx === index ? "bg-white/[0.04]" : ""
                      }`}
                    >
                      <span className="flex items-center gap-2 text-white/65">
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{
                            background:
                              METHOD_COLORS[slice.method] ?? FALLBACK_COLORS[index % FALLBACK_COLORS.length],
                          }}
                        />
                        <span className="text-white/90">{prettifyLabel(slice.method)}</span>
                        <span className="text-white/40">· {formatNumber(slice.count)}</span>
                      </span>
                      <span className="tabular-num font-medium text-white">
                        {formatPaiseCompact(slice.amount_paise)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </ChartCard>
          </div>

          {/* Payment Outcome Breakdown Strip */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <StatCard
              label="Successful Payments"
              value={formatNumber(metrics.successful_payments)}
              sub="Verified attempts"
              icon={CheckCircle2}
              tone="success"
            />
            <StatCard
              label="Failed Payments"
              value={formatNumber(metrics.failed_payments)}
              sub="Failed attempts"
              icon={XCircle}
              tone="danger"
            />
            <StatCard
              label="Pending Payments"
              value={formatNumber(metrics.pending_payments)}
              sub="Awaiting confirmation"
              icon={Clock}
              tone="warning"
            />
          </div>

          {/* Secondary Charts Row */}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
            <ChartCard
              title="Payment Success vs Failure"
              subtitle="Daily payment attempts by outcome"
            >
              <ResponsiveContainer width="100%" height={232}>
                <AreaChart data={data.daily_trend} margin={{ top: 4, right: 4, left: -14, bottom: 0 }}>
                  <defs>
                    <linearGradient id="successFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#10F5A0" stopOpacity={0.2} />
                      <stop offset="100%" stopColor="#10F5A0" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="failureFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#EF4444" stopOpacity={0.16} />
                      <stop offset="100%" stopColor="#EF4444" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="4 4" vertical={false} />
                  <XAxis
                    dataKey="date"
                    tick={axisTick}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(value) => formatDayLabel(String(value))}
                    minTickGap={30}
                    tickMargin={8}
                  />
                  <YAxis tick={axisTick} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    labelStyle={{ color: "rgba(255,255,255,0.55)", marginBottom: 4 }}
                    itemStyle={{ color: "#FFFFFF" }}
                    labelFormatter={(label) => formatDayLabel(String(label))}
                  />
                  <Area
                    type="monotone"
                    dataKey="successful"
                    name="Successful"
                    stroke="#10F5A0"
                    strokeWidth={2}
                    fill="url(#successFill)"
                  />
                  <Area
                    type="monotone"
                    dataKey="failed"
                    name="Failed"
                    stroke="#EF4444"
                    strokeWidth={1.75}
                    fill="url(#failureFill)"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Recovery by Category"
              subtitle={`Recovered within ${metrics.observation_window_days} days`}
            >
              {data.recovery_by_category.length === 0 ? (
                <div className="grid h-[232px] place-items-center text-[12px] text-white/45">
                  No failed payments yet
                </div>
              ) : (
                <ResponsiveContainer width="100%" height={232}>
                  <BarChart
                    data={data.recovery_by_category.map((item) => ({
                      ...item,
                      label: prettifyLabel(item.category),
                    }))}
                    layout="vertical"
                    margin={{ top: 0, right: 16, left: 4, bottom: 0 }}
                  >
                    <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="4 4" horizontal={false} />
                    <XAxis
                      type="number"
                      domain={[0, 100]}
                      tick={axisTick}
                      tickLine={false}
                      axisLine={false}
                      tickFormatter={(value) => `${value}%`}
                    />
                    <YAxis
                      type="category"
                      dataKey="label"
                      width={120}
                      tick={{ fill: "rgba(255,255,255,0.65)", fontSize: 11 }}
                      tickLine={false}
                      axisLine={false}
                    />
                    <Tooltip
                      contentStyle={tooltipStyle}
                      itemStyle={{ color: "#FFFFFF" }}
                      cursor={{ fill: "rgba(255,255,255,0.03)" }}
                      formatter={(value, _name, item) => [
                        `${Number(value).toFixed(1)}% (${item.payload.recovered_orders}/${item.payload.failed_orders} orders)`,
                        "Recovered",
                      ]}
                    />
                    <Bar dataKey="recovery_rate_percent" fill="#10F5A0" radius={[0, 6, 6, 0]} maxBarSize={14} />
                  </BarChart>
                </ResponsiveContainer>
              )}
            </ChartCard>

            <ChartCard
              title="Recovery Time Distribution"
              subtitle="Time from first failure to verified recovery"
            >
              <ResponsiveContainer width="100%" height={232}>
                <BarChart data={data.recovery_time_distribution} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
                  <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="4 4" vertical={false} />
                  <XAxis
                    dataKey="bucket"
                    tick={axisTick}
                    tickLine={false}
                    axisLine={false}
                    interval={0}
                    tickMargin={8}
                  />
                  <YAxis tick={axisTick} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                  <Tooltip
                    contentStyle={tooltipStyle}
                    itemStyle={{ color: "#FFFFFF" }}
                    cursor={{ fill: "rgba(255,255,255,0.03)" }}
                    formatter={(value) => [`${Number(value)} orders`, "Recovered"]}
                  />
                  <Bar dataKey="count" fill="#22E6A0" radius={[6, 6, 0, 0]} maxBarSize={36} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          {/* Batch Holdout Comparison, Scenario Risk & Safety Status */}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
            <section className="card p-5">
              <div className="flex items-center justify-between">
                <h3 className="section-title">Recovered vs Holdout</h3>
                <Link to="/app/batch" className="text-[12px] font-medium text-[#10F5A0] hover:underline">
                  Batch Run →
                </Link>
              </div>
              {data.latest_batch ? (
                <div className="mt-4 space-y-3">
                  <div>
                    <div className="text-[11px] text-white/55">Incremental Recovery ({data.latest_batch.batch_size} cases)</div>
                    <div className="tabular-num mt-0.5 text-[24px] font-semibold text-[#10F5A0]">
                      {formatPaise(data.latest_batch.incremental_recovered_paise)}
                    </div>
                    <div className="text-[11.5px] text-[#22E6A0]">
                      +{data.latest_batch.incremental_lift_percent.toFixed(1)}% lift vs 10% holdout
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-2.5 border-t border-white/[0.06] pt-3 text-[12px]">
                    <div className="card-subtle p-2.5">
                      <div className="text-white/50">Treated Rate</div>
                      <div className="tabular-num mt-0.5 font-semibold text-white">
                        {formatPercent(data.latest_batch.treated_rate_percent, 1)}
                      </div>
                    </div>
                    <div className="card-subtle p-2.5">
                      <div className="text-white/50">Holdout Rate</div>
                      <div className="tabular-num mt-0.5 font-semibold text-white/80">
                        {formatPercent(data.latest_batch.holdout_rate_percent, 1)}
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="mt-4 space-y-3">
                  <p className="text-[12px] text-white/55">
                    No batch simulation run yet. Run a 500-case batch to measure treated vs 10% holdout lift.
                  </p>
                  <Link to="/app/batch" className="btn-primary h-8 px-4 text-[12px]">
                    Run batch
                  </Link>
                </div>
              )}
            </section>

            <section className="card p-5">
              <h3 className="section-title">Revenue at Risk by Scenario</h3>
              <p className="section-subtitle">Unpaid order exposure grouped by scenario</p>
              <div className="mt-3 space-y-2">
                {(data.revenue_at_risk_by_scenario ?? []).slice(0, 5).map((item) => (
                  <div key={item.scenario} className="card-subtle flex items-center justify-between px-3 py-2 text-[12px]">
                    <span className="text-white/85">{prettifyLabel(item.scenario)}</span>
                    <span className="tabular-num font-medium text-[#F59E0B]">
                      {formatPaise(item.amount_paise)} · {formatNumber(item.orders)}
                    </span>
                  </div>
                ))}
              </div>
            </section>

            <section className="card p-5">
              <div className="flex items-center justify-between">
                <h3 className="section-title">Safety Status</h3>
                <Badge tone={data.safety_status?.agent_paused ? "warning" : "success"} dot>
                  {data.safety_status?.agent_paused ? "Kill Switch On" : "Agent Active"}
                </Badge>
              </div>
              {data.safety_status && (
                <dl className="mt-4 space-y-2.5 text-[12px]">
                  <div className="flex items-center justify-between">
                    <dt className="text-white/55">Contacts used (24h)</dt>
                    <dd className="tabular-num font-medium text-white">
                      {formatNumber(data.safety_status.contacts_used_today)} / {formatNumber(data.safety_status.daily_contact_cap)}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/55">Budget used (24h)</dt>
                    <dd className="tabular-num font-medium text-white">
                      {formatPaise(data.safety_status.budget_used_today_paise)} / {formatPaise(data.safety_status.daily_budget_cap_paise)}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/55">Audit hash chain</dt>
                    <dd>
                      <Badge tone={data.safety_status.audit_chain_verified ? "success" : "danger"}>
                        {data.safety_status.audit_chain_verified
                          ? `Verified (${formatNumber(data.safety_status.audit_checked_entries)})`
                          : "Mismatch"}
                      </Badge>
                    </dd>
                  </div>
                </dl>
              )}
            </section>
          </div>

          {/* Operational activity + Data sources */}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
            <section className="card overflow-hidden xl:col-span-2">
              <div className="flex items-center justify-between border-b border-white/[0.06] px-5 py-4">
                <div>
                  <h3 className="section-title">Recent operational activity</h3>
                  <p className="section-subtitle">
                    Latest audit events across agent analysis, policy gates, and recovery
                  </p>
                </div>
                <Link
                  to="/app/audit"
                  className="inline-flex items-center gap-1 text-[12px] font-medium text-[#10F5A0] hover:underline"
                >
                  View audit log <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {recentActivity.length === 0 ? (
                <div className="px-5 py-10 text-center text-[12px] text-white/45">
                  No operational events recorded yet. Run an AI diagnosis or recovery action to populate activity.
                </div>
              ) : (
                <ul className="divide-y divide-white/[0.05]">
                  {recentActivity.map((event) => (
                    <li
                      key={event.id}
                      className="flex flex-col gap-1.5 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge tone={EVENT_TONE[event.event_type] ?? "neutral"}>
                            {prettifyLabel(event.event_type)}
                          </Badge>
                          {event.transaction_id !== null && (
                            <span className="font-mono text-[11px] text-white/65">
                              Txn #{event.transaction_id}
                            </span>
                          )}
                          <span className="text-[11px] text-white/45">{prettifyLabel(event.actor_type)}</span>
                        </div>
                        {event.decision_reason && (
                          <p className="mt-1 truncate text-[12px] text-white/60">{event.decision_reason}</p>
                        )}
                      </div>
                      <span className="tabular-num shrink-0 text-[11px] text-white/45">
                        {formatDateTime(event.created_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="card p-5">
              <div className="flex items-center gap-2">
                <Wallet className="h-4 w-4 text-white/60" />
                <h3 className="section-title">Data sources</h3>
              </div>
              <p className="section-subtitle">
                Every transaction records its origin. Simulated and test-mode streams remain separated.
              </p>
              <div className="mt-4 space-y-2.5">
                {data.source_mix.length === 0 && (
                  <div className="text-[12px] text-white/45">No transactions yet.</div>
                )}
                {data.source_mix.map((item) => (
                  <div
                    key={`${item.source}-${String(item.is_synthetic)}`}
                    className="card-subtle flex items-center justify-between px-3.5 py-2.5"
                  >
                    <div className="flex items-center gap-2 text-[12px]">
                      <Badge tone={item.is_synthetic ? "warning" : "success"}>
                        {item.is_synthetic ? "Synthetic" : "Provider"}
                      </Badge>
                      <span className="text-white/90">{prettifyLabel(item.source)}</span>
                    </div>
                    <div className="text-right text-[12px]">
                      <div className="tabular-num font-medium text-white">
                        {formatNumber(item.transactions)} attempts
                      </div>
                      <div className="tabular-num text-[11px] text-white/45">
                        {formatPaiseCompact(item.amount_paise)}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>

          <section className="card p-5">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-[#10F5A0]" />
              <h3 className="section-title">Metric definitions</h3>
            </div>
            <div className="mt-3 grid grid-cols-1 gap-4 text-[12px] leading-relaxed text-white/60 sm:grid-cols-2 xl:grid-cols-4">
              <div>
                <div className="font-medium text-white">Revenue at risk</div>
                Sum of unique unpaid orders whose latest attempt is failed, pending, or created. Retries on one order
                count once.
              </div>
              <div>
                <div className="font-medium text-white">Verified recovered revenue</div>
                Sum of orders with a failed attempt followed by a verified successful attempt. Reminders alone never
                count.
              </div>
              <div>
                <div className="font-medium text-white">Recovery rate</div>
                Recovered orders within {metrics.observation_window_days} days divided by completed windows. Unresolved
                cases ({formatNumber(metrics.unresolved_failed_orders)}) are excluded.
              </div>
              <div>
                <div className="font-medium text-white">Active workflows</div>
                Recovery actions currently pending approval or approved and awaiting execution.
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
