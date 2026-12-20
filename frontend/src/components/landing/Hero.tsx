import { Link } from "react-router-dom";
import { motion, useReducedMotion } from "framer-motion";
import { ArrowRight, Play } from "lucide-react";

import type { DashboardOverview } from "../../types";
import DashboardPreview from "./DashboardPreview";

interface HeroProps {
  overview: DashboardOverview | null;
}

const HEADLINE_LINES = ["Lost Revenue,", "Automatically Recovered."];

export default function Hero({ overview }: HeroProps) {
  const prefersReduced = useReducedMotion();

  return (
    <section id="top" className="relative overflow-hidden pt-28 pb-16 sm:pt-36 sm:pb-24">
      {/* Corner pixel-grid texture fading toward center */}
      <div aria-hidden="true" className="pixel-grid-corners pointer-events-none absolute inset-0" />

      <div className="relative z-10 mx-auto max-w-[1240px] px-4 sm:px-6 lg:px-8">
        <div className="max-w-4xl">
          <motion.div
            initial={prefersReduced ? false : { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
            className="mb-5 inline-flex items-center gap-2 rounded-full border border-[#10F5A0]/25 bg-[#10F5A0]/[0.07] px-3.5 py-1"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-[#10F5A0] shadow-[0_0_8px_#10F5A0]" />
            <span className="overline-tag">AI Payment Recovery &amp; Revenue Intelligence</span>
          </motion.div>

          <h1 className="hero-h1">
            {HEADLINE_LINES.map((line, idx) => (
              <motion.span
                key={line}
                initial={prefersReduced ? false : { opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{
                  duration: 0.52,
                  delay: 0.08 + idx * 0.12,
                  ease: [0.22, 1, 0.36, 1],
                }}
                className="block"
                style={{
                  background: "linear-gradient(180deg, #FFFFFF 0%, #D4DBD8 68%, #98A39E 100%)",
                  WebkitBackgroundClip: "text",
                  WebkitTextFillColor: "transparent",
                }}
              >
                {line}
              </motion.span>
            ))}
          </h1>

          <motion.p
            initial={prefersReduced ? false : { opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.28, ease: [0.22, 1, 0.36, 1] }}
            className="lead-p mt-6"
          >
            RecoverAI diagnoses failed payments, triggers smart recovery workflows, and shows you
            exactly how much revenue you won back.
          </motion.p>

          <motion.div
            initial={prefersReduced ? false : { opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.45, delay: 0.36, ease: [0.22, 1, 0.36, 1] }}
            className="mt-8 flex flex-wrap items-center gap-3.5"
          >
            <Link to="/app" className="btn-primary h-11 px-6 text-[0.875rem]">
              Start Recovering
              <ArrowRight className="h-4 w-4" />
            </Link>
            <a href="#features" className="btn-ghost h-11 px-6 text-[0.875rem]">
              <Play className="h-3.5 w-3.5 text-[#10F5A0]" />
              Watch Demo
            </a>
          </motion.div>
        </div>

        {/* Tilted Glowing Dashboard Preview (contains the anchored Beam + Impact Bloom) */}
        <DashboardPreview overview={overview} />
      </div>
    </section>
  );
}
