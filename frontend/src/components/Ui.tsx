import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

export type BadgeTone = "success" | "danger" | "warning" | "info" | "neutral" | "cyan";

const TONES: Record<BadgeTone, string> = {
  success: "border-[#00F08C]/30 bg-[#00F08C]/10 text-[#00F08C]",
  danger: "border-[#EF4444]/25 bg-[#EF4444]/10 text-[#EF4444]",
  warning: "border-[#F59E0B]/25 bg-[#F59E0B]/10 text-[#F59E0B]",
  info: "border-[#3B82F6]/25 bg-[#3B82F6]/10 text-[#60A5FA]",
  neutral: "border-white/[0.08] bg-white/[0.04] text-white/60",
  cyan: "border-[#3B82F6]/25 bg-[#3B82F6]/10 text-[#93C5FD]",
};

export function Badge({
  children,
  tone = "neutral",
  dot = false,
}: {
  children: ReactNode;
  tone?: BadgeTone;
  dot?: boolean;
}) {
  const dotColor: Record<BadgeTone, string> = {
    success: "bg-[#10B981]",
    danger: "bg-[#EF4444]",
    warning: "bg-[#F59E0B]",
    info: "bg-[#3B82F6]",
    neutral: "bg-[#707987]",
    cyan: "bg-[#60A5FA]",
  };
  return (
    <span className={`pill ${TONES[tone]}`}>
      {dot && <span className={`h-1.5 w-1.5 rounded-full ${dotColor[tone]}`} />}
      {children}
    </span>
  );
}

export function SkeletonRows({ count = 5 }: { count?: number }) {
  return (
    <div className="space-y-3 p-4" aria-label="Loading">
      {Array.from({ length: count }).map((_, index) => (
        <div key={index} className="flex items-center gap-4">
          <div className="skeleton h-4 w-28" />
          <div className="skeleton h-4 flex-1" />
          <div className="skeleton h-4 w-20" />
          <div className="skeleton h-5 w-24 rounded-md" />
        </div>
      ))}
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  message,
  action,
}: {
  icon: LucideIcon;
  title: string;
  message: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-12 text-center">
      <div className="grid h-10 w-10 place-items-center rounded-[10px] border border-[#252A32] bg-[#111419] text-[#707987]">
        <Icon className="h-5 w-5" />
      </div>
      <div>
        <h3 className="text-[14px] font-medium text-[#E8EAED]">{title}</h3>
        <p className="mx-auto mt-1 max-w-sm text-[12px] leading-relaxed text-[#707987]">{message}</p>
      </div>
      {action && <div className="mt-1">{action}</div>}
    </div>
  );
}

export const inputClass = "input";
