import { useEffect, useState } from "react";
import { useReducedMotion } from "framer-motion";
import type { LucideIcon } from "lucide-react";

type Tone = "neutral" | "success" | "danger" | "warning" | "info";

const toneStyles: Record<Tone, { icon: string; chip: string; stroke: string }> = {
  neutral: {
    icon: "border-[#10F5A0]/25 bg-[#10F5A0]/10 text-[#10F5A0]",
    chip: "border-[#10F5A0]/20 bg-[#10F5A0]/10 text-[#22E6A0]",
    stroke: "#22E6A0",
  },
  success: {
    icon: "border-[#10F5A0]/25 bg-[#10F5A0]/12 text-[#10F5A0]",
    chip: "border-[#10F5A0]/25 bg-[#10F5A0]/10 text-[#10F5A0]",
    stroke: "#10F5A0",
  },
  danger: {
    icon: "border-[#EF4444]/25 bg-[#EF4444]/12 text-[#F87171]",
    chip: "border-[#EF4444]/25 bg-[#EF4444]/10 text-[#F87171]",
    stroke: "#F87171",
  },
  warning: {
    icon: "border-[#F59E0B]/25 bg-[#F59E0B]/12 text-[#F59E0B]",
    chip: "border-[#F59E0B]/25 bg-[#F59E0B]/10 text-[#F59E0B]",
    stroke: "#F59E0B",
  },
  info: {
    icon: "border-[#10F5A0]/25 bg-[#10F5A0]/10 text-[#22E6A0]",
    chip: "border-white/10 bg-white/[0.04] text-white/70",
    stroke: "#22E6A0",
  },
};

interface StatCardProps {
  label: string;
  value: string;
  sub?: string;
  icon: LucideIcon;
  tone?: Tone;
  lit?: boolean;
  sparkline?: number[];
  className?: string;
}

function useAnimatedValue(targetText: string): string {
  const prefersReduced = useReducedMotion();
  const [display, setDisplay] = useState(targetText);

  useEffect(() => {
    if (prefersReduced) {
      setDisplay(targetText);
      return;
    }
    const match = targetText.match(/^([^\d]*)([\d,]+(?:\.\d+)?)(.*)$/);
    if (!match) {
      setDisplay(targetText);
      return;
    }
    const [, prefix, numStr, suffix] = match;
    const numeric = Number(numStr.replace(/,/g, ""));
    if (!Number.isFinite(numeric) || numeric === 0) {
      setDisplay(targetText);
      return;
    }
    const decimals = numStr.includes(".") ? numStr.split(".")[1].length : 0;
    const start = performance.now();
    const duration = 520;
    let raf = 0;

    const step = (now: number) => {
      const p = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      const current = numeric * eased;
      const formatted =
        decimals > 0
          ? current.toFixed(decimals)
          : new Intl.NumberFormat("en-IN").format(Math.round(current));
      setDisplay(`${prefix}${formatted}${suffix}`);
      if (p < 1) {
        raf = window.requestAnimationFrame(step);
      } else {
        setDisplay(targetText);
      }
    };

    raf = window.requestAnimationFrame(step);
    return () => window.cancelAnimationFrame(raf);
  }, [targetText, prefersReduced]);

  return display;
}

function MiniSparkline({ points, color }: { points: number[]; color: string }) {
  if (points.length < 2) return null;
  const max = Math.max(...points);
  const min = Math.min(...points);
  const range = max - min || 1;
  const w = 52;
  const h = 20;
  const coords = points
    .map((val, i) => {
      const x = (i / (points.length - 1)) * w;
      const y = h - ((val - min) / range) * (h - 4) - 2;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className="shrink-0 opacity-80" aria-hidden="true">
      <polyline
        fill="none"
        stroke={color}
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        points={coords}
      />
    </svg>
  );
}

export default function StatCard({
  label,
  value,
  sub,
  icon: Icon,
  tone = "neutral",
  lit = false,
  sparkline,
  className = "",
}: StatCardProps) {
  const styles = toneStyles[tone];
  const animatedValue = useAnimatedValue(value);

  return (
    <div
      className={`card card-hover px-5 py-4.5 p-5 ${
        lit ? "border-[#10F5A0]/25" : ""
      } ${className}`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className={`grid h-8 w-8 place-items-center rounded-[10px] border ${styles.icon}`}>
          <Icon className="h-4 w-4" />
        </div>
        {sparkline && <MiniSparkline points={sparkline} color={styles.stroke} />}
      </div>
      <div className="mt-3.5 text-[0.8125rem] font-medium tracking-[0.01em] text-white/60">
        {label}
      </div>
      <div className="kpi-number tabular-num mt-1">
        {animatedValue}
      </div>
      {sub && (
        <div className="mt-2">
          <span className={`pill text-[11px] ${styles.chip}`}>{sub}</span>
        </div>
      )}
    </div>
  );
}
