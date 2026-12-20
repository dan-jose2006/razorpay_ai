import { ArrowRight, Clock3 } from "lucide-react";

interface PlaceholderPageProps {
  title: string;
  phase: string;
  description: string;
  features: string[];
}

export default function PlaceholderPage({ title, phase, description, features }: PlaceholderPageProps) {
  return (
    <div className="card animate-fade-up mx-auto max-w-2xl p-8">
      <span className="pill border-amber-500/25 bg-amber-500/10 text-amber-300">
        <Clock3 className="h-3 w-3" />
        Planned for {phase}
      </span>
      <h1 className="mt-4 text-2xl font-bold tracking-tight text-white">{title}</h1>
      <p className="mt-2 text-sm leading-relaxed text-slate-400">{description}</p>
      <div className="mt-6 space-y-2.5">
        {features.map((feature) => (
          <div key={feature} className="flex items-start gap-2.5 text-sm text-slate-300">
            <ArrowRight className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <span>{feature}</span>
          </div>
        ))}
      </div>
      <p className="mt-6 rounded-xl border border-line-soft bg-ink-850/70 px-4 py-3 text-xs leading-relaxed text-slate-500">
        Phase 1 delivers the foundation: payment data model, migrations, synthetic demo data,
        and the live revenue overview. This page is intentionally a placeholder until its phase
        is implemented.
      </p>
    </div>
  );
}
