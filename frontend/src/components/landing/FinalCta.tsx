import { Link } from "react-router-dom";
import { ArrowRight, ShieldCheck } from "lucide-react";

export default function FinalCta() {
  return (
    <>
      <section className="relative overflow-hidden py-24 sm:py-32">
        {/* Thin glowing green horizontal line at top border fading at both ends */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-px"
          style={{
            background:
              "linear-gradient(90deg, transparent 0%, rgba(16,245,160,0.45) 50%, transparent 100%)",
          }}
        />

        {/* Large soft green radial gradient centered behind headline */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute left-1/2 top-1/2 h-[320px] w-[360px] -translate-x-1/2 -translate-y-1/2 sm:w-[900px]"
          style={{
            background:
              "radial-gradient(ellipse 50% 50% at 50% 50%, #10F5A0 0%, rgba(15,191,127,0.3) 55%, transparent 100%)",
            opacity: 0.18,
            filter: "blur(80px)",
          }}
        />

        {/* Subtle radial dark vignette behind text for crisp contrast */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute left-1/2 top-1/2 h-[280px] w-[340px] -translate-x-1/2 -translate-y-1/2 sm:w-[680px]"
          style={{
            background:
              "radial-gradient(ellipse 60% 55% at 50% 50%, rgba(3,5,4,0.85) 0%, rgba(3,5,4,0.4) 60%, transparent 100%)",
          }}
        />

        {/* Faint green glow along bottom border fading at both ends */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 bottom-0 h-px"
          style={{
            background:
              "linear-gradient(90deg, transparent 0%, rgba(16,245,160,0.35) 50%, transparent 100%)",
          }}
        />

        <div className="relative z-10 mx-auto max-w-[820px] px-4 text-center sm:px-6">
          <h2
            className="section-h2 mx-auto max-w-[15ch]"
            style={{
              background: "linear-gradient(180deg, #FFFFFF 0%, #B8C2BD 100%)",
              WebkitBackgroundClip: "text",
              WebkitTextFillColor: "transparent",
            }}
          >
            Ready to recover what you earned?
          </h2>
          <p className="lead-p mx-auto mt-4 max-w-[46ch]">
            Launch the RecoverAI console to inspect failed transactions, run AI diagnostics, and
            approve policy-checked recovery actions.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3.5">
            <Link to="/app" className="btn-primary h-11 px-7 text-[14px]">
              Start Recovering
              <ArrowRight className="h-4 w-4" />
            </Link>
            <Link to="/app/analytics" className="btn-ghost h-11 px-6 text-[13.5px]">
              View Live Analytics
            </Link>
          </div>
        </div>
      </section>

      <footer className="bg-[#030504] py-8">
        <div className="mx-auto flex max-w-[1240px] flex-col items-center justify-between gap-4 px-4 text-[0.8125rem] text-white/55 sm:flex-row sm:px-6 lg:px-8">
          <div className="flex items-center gap-2 text-white/75">
            <ShieldCheck className="h-4 w-4 text-[#10F5A0]" />
            <span className="font-semibold">RecoverAI</span>
            <span className="text-white/30">·</span>
            <span>Payment Recovery &amp; Revenue Intelligence</span>
          </div>
          <div className="flex items-center gap-5">
            <Link to="/app" className="hover:text-white">
              Dashboard
            </Link>
            <Link to="/app/transactions" className="hover:text-white">
              Transactions
            </Link>
            <Link to="/app/diagnosis" className="hover:text-white">
              AI Diagnosis
            </Link>
            <Link to="/app/recovery" className="hover:text-white">
              Recovery Centre
            </Link>
          </div>
        </div>
      </footer>
    </>
  );
}
