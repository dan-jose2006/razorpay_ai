import { lazy, Suspense, useRef } from "react";
import { motion, useReducedMotion, useScroll, useTransform } from "framer-motion";
import {
  Activity,
  Bot,
  ChevronLeft,
  ChevronRight,
  FlaskConical,
  IndianRupee,
  Search,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { formatDayLabel, formatNumber, formatPaise, formatPaiseCompact, formatPercent } from "../../lib/format";
import type { DashboardOverview } from "../../types";
import Beam from "./Beam";

const Particles = lazy(() => import("./Particles"));

const FALLBACK_OVERVIEW: DashboardOverview = {
  metrics: {
    total_transactions: 640,
    total_orders: 520,
    successful_payments: 398,
    failed_payments: 196,
    pending_payments: 46,
    revenue_at_risk_paise: 15434900,
    at_risk_orders: 101,
    verified_recovered_revenue_paise: 10518500,
    recovered_orders: 65,
    recovery_rate_percent: 56.5,
    active_workflows: 4,
    observation_window_days: 7,
    recovered_in_window_orders: 65,
    completed_failed_orders: 115,
    unresolved_failed_orders: 21,
  },
  daily_trend: [
    { date: "2026-11-24", at_risk_paise: 420000, recovered_paise: 240000, recovered_count: 3, successful: 12, failed: 5 },
    { date: "2026-11-28", at_risk_paise: 610000, recovered_paise: 380000, recovered_count: 4, successful: 15, failed: 6 },
    { date: "2026-12-02", at_risk_paise: 510000, recovered_paise: 490000, recovered_count: 5, successful: 18, failed: 5 },
    { date: "2026-12-06", at_risk_paise: 780000, recovered_paise: 620000, recovered_count: 7, successful: 20, failed: 8 },
    { date: "2026-12-10", at_risk_paise: 540000, recovered_paise: 710000, recovered_count: 8, successful: 22, failed: 6 },
    { date: "2026-12-14", at_risk_paise: 490000, recovered_paise: 840000, recovered_count: 9, successful: 24, failed: 4 },
    { date: "2026-12-18", at_risk_paise: 360000, recovered_paise: 960000, recovered_count: 10, successful: 26, failed: 3 },
  ],
  payment_method_distribution: [],
  recovery_by_category: [],
  recovery_time_distribution: [],
  source_mix: [{ source: "synthetic_demo", is_synthetic: true, transactions: 640, amount_paise: 87900000 }],
  generated_at: new Date().toISOString(),
};

export default function DashboardPreview({ overview }: { overview: DashboardOverview | null }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const prefersReduced = useReducedMotion();
  const { scrollYProgress } = useScroll({
    target: containerRef,
    offset: ["start end", "center center"],
  });

  const rotateX = useTransform(scrollYProgress, [0, 1], prefersReduced ? [0, 0] : [8, 0]);
  const scale = useTransform(scrollYProgress, [0, 1], prefersReduced ? [1, 1] : [0.97, 1]);

  const data = overview && overview.metrics.total_transactions > 0 ? overview : FALLBACK_OVERVIEW;
  const m = data.metrics;
  const hasSynthetic = data.source_mix.some((s) => s.is_synthetic);

  const kpis = [
    {
      label: "Verified Recovered",
      value: formatPaise(m.verified_recovered_revenue_paise),
      sub: `${formatNumber(m.recovered_orders)} verified orders`,
      icon: IndianRupee,
      tone: "emerald" as const,
    },
    {
      label: "Revenue at Risk",
      value: formatPaise(m.revenue_at_risk_paise),
      sub: `${formatNumber(m.at_risk_orders)} unpaid orders`,
      icon: ShieldAlert,
      tone: "amber" as const,
    },
    {
      label: "Recovery Rate",
      value: formatPercent(m.recovery_rate_percent, 1),
      sub: `${m.recovered_in_window_orders}/${m.completed_failed_orders} · ${m.observation_window_days}d window`,
      icon: TrendingUp,
      tone: "emerald" as const,
    },
    {
      label: "Total Transactions",
      value: formatNumber(m.total_transactions),
      sub: `${formatNumber(m.total_orders)} unique orders`,
      icon: Activity,
      tone: "emerald" as const,
    },
    {
      label: "Active Workflows",
      value: formatNumber(m.active_workflows),
      sub: `${formatNumber(m.unresolved_failed_orders)} unresolved`,
      icon: Bot,
      tone: "emerald" as const,
    },
  ];

  return (
    <div
      ref={containerRef}
      className="relative mx-auto mt-12 w-full max-w-[1160px]"
      style={{ perspective: "1400px" }}
    >
      {/* Continuous volumetric vertical beam anchored directly to top of frame */}
      <Beam />

      {/* Constrained drifting particles along the beam & spraying upward from impact */}
      <Suspense fallback={null}>
        <Particles beamPercent={0.74} />
      </Suspense>

      <motion.div
        style={{ rotateX, scale, transformOrigin: "top center" }}
        className="relative z-10 overflow-hidden rounded-[20px] border border-[#10F5A0]/30 bg-[#070A09]/95 shadow-[0_-12px_70px_-14px_rgba(16,245,160,0.35),0_30px_90px_-20px_rgba(0,0,0,0.95)]"
      >
        {/* Mockup Frame Shell */}
        <div className="flex min-h-[470px] sm:min-h-[540px]">
          {/* Slim Preview Sidebar */}
          <aside className="hidden w-[210px] shrink-0 flex-col border-r border-white/[0.06] bg-[#060908] p-3.5 md:flex">
            <div className="flex items-center gap-2 px-1.5 py-1">
              <span className="grid h-6 w-6 place-items-center rounded-[6px] bg-[#10F5A0]/15 text-[#10F5A0]">
                <ShieldCheck className="h-3.5 w-3.5" />
              </span>
              <span className="text-[13px] font-semibold text-white">RecoverAI</span>
            </div>
            <div className="mt-3 flex h-8 items-center justify-between rounded-[8px] border border-white/[0.06] bg-white/[0.03] px-2.5 text-[11.5px] text-white/40">
              <span className="flex items-center gap-1.5">
                <Search className="h-3 w-3" /> Search
              </span>
              <span className="font-mono text-[10px]">⌘K</span>
            </div>
            <div className="mt-4 space-y-1 text-[12px]">
              <div className="px-2 pb-1 text-[10.5px] text-white/35">General</div>
              {[
                { name: "Overview", active: true },
                { name: "Transactions", active: false },
                { name: "AI Diagnosis", active: false },
                { name: "Recovery Centre", active: false },
                { name: "Agent Control", active: false },
                { name: "Analytics", active: false },
              ].map((item) => (
                <div
                  key={item.name}
                  className={`relative flex items-center rounded-[8px] px-2.5 py-1.5 font-medium ${
                    item.active
                      ? "border border-white/[0.08] bg-white/[0.06] text-white shadow-[0_0_16px_rgba(16,245,160,0.08)]"
                      : "text-white/45"
                  }`}
                >
                  {item.active && (
                    <span className="absolute left-0 top-1/2 h-3.5 w-[2px] -translate-y-1/2 rounded-full bg-[#10F5A0] shadow-[0_0_8px_#10F5A0]" />
                  )}
                  {item.name}
                </div>
              ))}
            </div>
          </aside>

          {/* Main Preview Content */}
          <div className="flex-1 p-4 sm:p-6">
            {/* Top Bar */}
            <div className="flex items-center justify-between border-b border-white/[0.06] pb-3.5">
              <div className="flex items-center gap-2 text-[12.5px] text-white/80">
                <ChevronLeft className="h-3.5 w-3.5 text-white/35" />
                <ChevronRight className="h-3.5 w-3.5 text-white/35" />
                <span className="font-medium">Overview</span>
              </div>
              <div className="flex items-center gap-2">
                {hasSynthetic && (
                  <span className="pill border-[#F59E0B]/25 bg-[#F59E0B]/10 text-[10.5px] text-[#F59E0B]">
                    <FlaskConical className="h-2.5 w-2.5" /> Synthetic demo data
                  </span>
                )}
                <span className="pill hidden border-white/[0.08] bg-white/[0.03] text-[10.5px] text-white/65 sm:inline-flex">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#10F5A0]" /> API Online
                </span>
                <span className="btn-primary h-7 px-3 text-[11px]">Recovery Queue</span>
              </div>
            </div>

            <div className="mt-4">
              <div className="text-[17px] font-semibold tracking-tight text-white">
                Revenue Intelligence
              </div>
              <div className="mt-0.5 text-[12px] text-white/45">
                Here&apos;s your payment recovery and revenue summary for today.
              </div>
            </div>

            {/* 5 KPI Cards */}
            <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
              {kpis.map((kpi) => {
                const isAmber = kpi.tone === "amber";
                return (
                  <div
                    key={kpi.label}
                    className="rounded-[12px] border border-white/[0.06] bg-white/[0.03] p-3.5 text-left"
                  >
                    <div
                      className={`mb-2.5 grid h-6 w-6 place-items-center rounded-[7px] ${
                        isAmber
                          ? "bg-[#F59E0B]/15 text-[#F59E0B]"
                          : "bg-[#10F5A0]/15 text-[#10F5A0]"
                      }`}
                    >
                      <kpi.icon className="h-3.5 w-3.5" />
                    </div>
                    <div className="text-[11px] text-white/50">{kpi.label}</div>
                    <div className="tabular-num mt-0.5 text-[18px] font-semibold tracking-tight text-white">
                      {kpi.value}
                    </div>
                    <div
                      className={`mt-1 text-[10.5px] font-medium ${
                        isAmber ? "text-[#F59E0B]/90" : "text-[#22E6A0]/90"
                      }`}
                    >
                      {kpi.sub}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Trend Chart Preview */}
            <div className="mt-4 rounded-[14px] border border-white/[0.06] bg-white/[0.02] p-4">
              <div className="mb-3 flex items-center justify-between">
                <div>
                  <div className="text-[13px] font-semibold text-white">Recovery &amp; Cash Flow Trends</div>
                  <div className="text-[11px] text-white/45">Verified recovered vs revenue at risk</div>
                </div>
                <div className="flex items-center gap-3 text-[11px] text-white/60">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-[#10F5A0]" /> Recovered
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-[#F59E0B]" /> At risk
                  </span>
                </div>
              </div>
              <div className="h-[190px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={data.daily_trend} margin={{ top: 6, right: 6, left: -12, bottom: 0 }}>
                    <defs>
                      <linearGradient id="previewRecovered" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#10F5A0" stopOpacity={0.25} />
                        <stop offset="100%" stopColor="#10F5A0" stopOpacity={0} />
                      </linearGradient>
                      <linearGradient id="previewRisk" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#F59E0B" stopOpacity={0.14} />
                        <stop offset="100%" stopColor="#F59E0B" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid stroke="rgba(255,255,255,0.05)" strokeDasharray="3 3" vertical={false} />
                    <XAxis
                      dataKey="date"
                      tick={{ fill: "rgba(255,255,255,0.4)", fontSize: 10 }}
                      tickLine={false}
                      axisLine={false}
                      tickFormatter={(v) => formatDayLabel(String(v))}
                      minTickGap={24}
                    />
                    <YAxis
                      tick={{ fill: "rgba(255,255,255,0.4)", fontSize: 10 }}
                      tickLine={false}
                      axisLine={false}
                      tickFormatter={(v) => formatPaiseCompact(Number(v))}
                      width={52}
                    />
                    <Tooltip
                      contentStyle={{
                        background: "rgba(5, 8, 7, 0.92)",
                        border: "1px solid rgba(255,255,255,0.08)",
                        borderRadius: "10px",
                        fontSize: "11px",
                        color: "#fff",
                      }}
                      formatter={(val, name) => [formatPaise(Number(val)), String(name)]}
                      labelFormatter={(lbl) => formatDayLabel(String(lbl))}
                    />
                    <Area
                      type="monotone"
                      dataKey="at_risk_paise"
                      name="At risk"
                      stroke="#F59E0B"
                      strokeWidth={1.75}
                      fill="url(#previewRisk)"
                    />
                    <Area
                      type="monotone"
                      dataKey="recovered_paise"
                      name="Recovered"
                      stroke="#10F5A0"
                      strokeWidth={2}
                      fill="url(#previewRecovered)"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        </div>

        {/* Bottom fade into #030504 */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 bottom-0 h-36 bg-gradient-to-t from-[#030504] via-[#030504]/80 to-transparent"
        />
      </motion.div>
    </div>
  );
}
