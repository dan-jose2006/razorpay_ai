import { motion } from "framer-motion";
import { CheckCircle2, Cpu, Send } from "lucide-react";

const STEPS = [
  {
    step: "01",
    title: "Diagnose Failure Evidence",
    description:
      "Ingests failed attempts via webhook or API, classifies gateway codes deterministically, and scores recovery likelihood.",
    icon: Cpu,
  },
  {
    step: "02",
    title: "Policy-Gated Recommendation",
    description:
      "Selects the optimal recovery strategy and enforces retry limits, consent checks, and human approval rules.",
    icon: Send,
  },
  {
    step: "03",
    title: "Verify Real Recovery",
    description:
      "Tracks payment links and subsequent attempts, counting revenue as recovered only upon verified payment capture.",
    icon: CheckCircle2,
  },
];

export default function HowItWorks() {
  return (
    <section id="how-it-works" className="relative z-10 border-t border-white/[0.06] py-20 sm:py-28">
      <div className="mx-auto max-w-[1240px] px-4 sm:px-6 lg:px-8">
        <div className="text-center">
          <div className="overline-tag">Workflow Architecture</div>
          <h2 className="section-h2 mt-2.5">
            How RecoverAI wins back failed payments
          </h2>
        </div>

        <div className="relative mt-14 grid grid-cols-1 gap-6 md:grid-cols-3">
          {/* Glowing connecting line (desktop) */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute top-11 right-[16%] left-[16%] hidden h-[2px] md:block"
            style={{
              background:
                "linear-gradient(90deg, rgba(16,245,160,0.15) 0%, #10F5A0 50%, rgba(16,245,160,0.15) 100%)",
              boxShadow: "0 0 18px rgba(16,245,160,0.45)",
            }}
          />

          {STEPS.map((item, idx) => (
            <motion.div
              key={item.step}
              initial={{ opacity: 0, y: 16 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, margin: "-40px" }}
              transition={{ duration: 0.45, delay: idx * 0.1 }}
              className="card relative p-6 text-center md:text-left"
            >
              <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-[12px] border border-[#10F5A0]/35 bg-[#050807] text-[#10F5A0] shadow-[0_0_24px_rgba(16,245,160,0.2)] md:mx-0">
                <item.icon className="h-5 w-5" />
              </div>
              <div className="overline-tag mt-4">
                STEP {item.step}
              </div>
              <h3 className="card-h3 mt-1.5">{item.title}</h3>
              <p className="mt-2 text-[0.9375rem] leading-[1.6] text-white/70">
                {item.description}
              </p>
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}
