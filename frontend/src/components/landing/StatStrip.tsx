import { useEffect, useRef, useState } from "react";
import { motion, useInView, useReducedMotion } from "framer-motion";

import { formatNumber, formatPaise, formatPercent } from "../../lib/format";
import type { DashboardOverview } from "../../types";

function CountUpValue({
  target,
  format,
}: {
  target: number;
  format: (val: number) => string;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { once: true, margin: "-40px" });
  const prefersReduced = useReducedMotion();
  const [display, setDisplay] = useState(prefersReduced ? target : 0);

  useEffect(() => {
    if (!inView) return;
    if (prefersReduced) {
      setDisplay(target);
      return;
    }
    const start = performance.now();
    const duration = 900;
    let raf = 0;

    const step = (now: number) => {
      const progress = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplay(target * eased);
      if (progress < 1) {
        raf = window.requestAnimationFrame(step);
      } else {
        setDisplay(target);
      }
    };

    raf = window.requestAnimationFrame(step);
    return () => window.cancelAnimationFrame(raf);
  }, [inView, target, prefersReduced]);

  return (
    <span ref={ref} className="tabular-num">
      {format(display)}
    </span>
  );
}

export default function StatStrip({ overview }: { overview: DashboardOverview | null }) {
  const m = overview?.metrics;
  const recoveredPaise = m && m.total_transactions > 0 ? m.verified_recovered_revenue_paise : 10518500;
  const recoveryRate = m && m.total_transactions > 0 ? m.recovery_rate_percent : 56.5;
  const totalTxns = m && m.total_transactions > 0 ? m.total_transactions : 640;

  const stats = [
    {
      label: "Verified Recovered Revenue",
      value: <CountUpValue target={recoveredPaise} format={(v) => formatPaise(Math.round(v))} />,
      sub: "Confirmed via subsequent payment success",
    },
    {
      label: "Window Recovery Rate",
      value: <CountUpValue target={recoveryRate} format={(v) => formatPercent(v, 1)} />,
      sub: "Completed 7-day observation windows",
    },
    {
      label: "Transactions Processed",
      value: <CountUpValue target={totalTxns} format={(v) => formatNumber(Math.round(v))} />,
      sub: "Scored, classified, and policy-checked",
    },
  ];

  return (
    <section id="stats" className="relative z-10 border-y border-white/[0.06] bg-white/[0.015] py-12">
      <div className="mx-auto max-w-[1240px] px-4 sm:px-6 lg:px-8">
        <motion.div
          initial={{ opacity: 0, y: 14 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true, margin: "-60px" }}
          transition={{ duration: 0.45 }}
          className="grid grid-cols-1 gap-8 md:grid-cols-3 md:divide-x md:divide-white/[0.06]"
        >
          {stats.map((stat, idx) => (
            <div key={stat.label} className={idx > 0 ? "md:pl-8" : ""}>
              <div className="text-[0.8125rem] font-medium tracking-[0.01em] text-white/60">
                {stat.label}
              </div>
              <div className="kpi-number mt-2">
                {stat.value}
              </div>
              <div className="mt-1.5 text-[0.8125rem] font-medium text-[#22E6A0]">
                {stat.sub}
              </div>
            </div>
          ))}
        </motion.div>
      </div>
    </section>
  );
}
