import { Link } from "react-router-dom";
import { motion } from "framer-motion";
import {
  ArrowUpRight,
  BarChart3,
  Bot,
  BrainCircuit,
  LifeBuoy,
  ScrollText,
} from "lucide-react";

import GlassCard from "./GlassCard";

const FEATURES = [
  {
    title: "AI Diagnosis",
    to: "/app/diagnosis",
    icon: BrainCircuit,
    span: "lg:col-span-2",
    description:
      "Combines gateway error telemetry, customer attempt history, and ML probability scoring to pinpoint why a payment failed.",
    visual: (
      <div className="mt-5 flex items-center justify-between gap-3 rounded-[12px] border border-white/[0.06] bg-[#050807]/80 px-4 py-3">
        <div className="space-y-1">
          <div className="font-mono text-[11px] text-[#10F5A0]">GATEWAY_TIMEOUT · 84% confidence</div>
          <div className="text-[12px] text-white/70">Recommended: Smart Payment Link Retry</div>
        </div>
        <span className="relative flex h-2.5 w-2.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#10F5A0] opacity-60" />
          <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[#10F5A0]" />
        </span>
      </div>
    ),
  },
  {
    title: "Recovery Centre",
    to: "/app/recovery",
    icon: LifeBuoy,
    span: "",
    description:
      "Human-in-the-loop approval queues, policy-gated execution, and verified payment link tracking.",
    visual: (
      <div className="mt-5 flex items-center gap-2">
        <span className="pill border-[#10F5A0]/30 bg-[#10F5A0]/10 text-[#10F5A0]">Approved</span>
        <span className="h-px flex-1 bg-gradient-to-r from-[#10F5A0]/60 to-white/10" />
        <span className="pill border-white/10 bg-white/[0.04] text-white/80">Executed</span>
      </div>
    ),
  },
  {
    title: "Agent Control",
    to: "/app/agent",
    icon: Bot,
    span: "",
    description:
      "Pause or resume autonomous workflows anytime while preserving deterministic policy guardrails.",
    visual: (
      <div className="mt-5 flex items-center justify-between rounded-[12px] border border-white/[0.06] bg-[#050807]/80 px-3.5 py-2.5">
        <span className="text-[12px] text-white/75">Agent Engine</span>
        <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[#10F5A0]">
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#10F5A0]" />
          Active
        </span>
      </div>
    ),
  },
  {
    title: "Audit Centre",
    to: "/app/audit",
    icon: ScrollText,
    span: "",
    description:
      "Immutable chronological ledger of every AI recommendation, policy check, approval, and execution.",
    visual: (
      <div className="mt-5 space-y-1.5 font-mono text-[10.5px] text-white/55">
        <div className="flex justify-between">
          <span className="text-[#10F5A0]">recovery_approved</span>
          <span>#412</span>
        </div>
        <div className="flex justify-between">
          <span className="text-white/70">policy_evaluated</span>
          <span>allowed</span>
        </div>
      </div>
    ),
  },
  {
    title: "Analytics",
    to: "/app/analytics",
    icon: BarChart3,
    span: "",
    description:
      "Cohort recovery curves, failure category breakdowns, and held-out ML model evaluation metrics.",
    visual: (
      <div className="mt-5 flex h-9 items-end gap-1.5">
        {[35, 52, 44, 68, 60, 84, 96].map((h, i) => (
          <div
            key={i}
            className="flex-1 rounded-t-[3px] bg-gradient-to-t from-[#0FBF7F]/30 to-[#10F5A0]"
            style={{ height: `${h}%`, opacity: 0.45 + i * 0.08 }}
          />
        ))}
      </div>
    ),
  },
];

export default function BentoGrid() {
  return (
    <section id="features" className="relative z-10 py-20 sm:py-28">
      <div className="mx-auto max-w-[1240px] px-4 sm:px-6 lg:px-8">
        <div className="max-w-2xl">
          <div className="overline-tag">Platform Capabilities</div>
          <h2 className="section-h2 mt-2.5">
            Built for deterministic, auditable revenue recovery.
          </h2>
          <p className="mt-3 text-[1rem] leading-[1.65] text-white/70">
            Every failed transaction moves through ML scoring, evidence-grounded diagnosis, and
            policy-verified execution.
          </p>
        </div>

        <div className="mt-10 grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((feat, idx) => (
            <motion.div
              key={feat.title}
              initial={{ opacity: 0, y: 16 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, margin: "-40px" }}
              transition={{ duration: 0.45, delay: idx * 0.06 }}
              className={feat.span}
            >
              <GlassCard className="flex h-full flex-col justify-between p-6">
                <div>
                  <div className="flex items-center justify-between">
                    <span className="grid h-9 w-9 place-items-center rounded-[10px] border border-[#10F5A0]/25 bg-[#10F5A0]/10 text-[#10F5A0]">
                      <feat.icon className="h-4 w-4" />
                    </span>
                    <Link
                      to={feat.to}
                      className="inline-flex items-center gap-1 text-[12px] font-medium text-white/55 transition-colors hover:text-[#10F5A0]"
                    >
                      Explore <ArrowUpRight className="h-3.5 w-3.5" />
                    </Link>
                  </div>
                  <h3 className="card-h3 mt-4">{feat.title}</h3>
                  <p className="mt-2 text-[0.9375rem] leading-[1.6] text-white/70">
                    {feat.description}
                  </p>
                </div>
                {feat.visual}
              </GlassCard>
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}
