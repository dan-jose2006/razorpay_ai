import { AlertTriangle, RefreshCw } from "lucide-react";

export function OverviewSkeleton() {
  return (
    <div className="space-y-5" aria-label="Loading dashboard">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="card p-6 lg:col-span-2">
          <div className="skeleton h-3.5 w-40" />
          <div className="skeleton mt-3 h-9 w-52" />
          <div className="skeleton mt-5 h-2 w-full rounded-full" />
          <div className="mt-5 grid grid-cols-3 gap-4 border-t border-[#1D2229] pt-4">
            {Array.from({ length: 3 }).map((_, index) => (
              <div key={index} className="space-y-2">
                <div className="skeleton h-3 w-20" />
                <div className="skeleton h-5 w-24" />
              </div>
            ))}
          </div>
        </div>
        <div className="card p-6">
          <div className="skeleton h-3.5 w-32" />
          <div className="skeleton mt-3 h-9 w-40" />
          <div className="skeleton mt-4 h-3 w-full" />
          <div className="mt-6 grid grid-cols-2 gap-4 border-t border-[#1D2229] pt-4">
            <div className="skeleton h-8 w-full" />
            <div className="skeleton h-8 w-full" />
          </div>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }).map((_, index) => (
          <div key={index} className="card p-4">
            <div className="skeleton h-3.5 w-24" />
            <div className="skeleton mt-3 h-7 w-20" />
            <div className="skeleton mt-2 h-3 w-32" />
          </div>
        ))}
      </div>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="card h-[320px] p-5 xl:col-span-2">
          <div className="skeleton h-4 w-48" />
          <div className="skeleton mt-5 h-[230px]" />
        </div>
        <div className="card h-[320px] p-5">
          <div className="skeleton h-4 w-40" />
          <div className="skeleton mt-5 h-[230px]" />
        </div>
      </div>
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="card flex flex-col items-center justify-center gap-3 px-6 py-12 text-center">
      <div className="grid h-10 w-10 place-items-center rounded-[10px] border border-[#EF4444]/25 bg-[#EF4444]/10 text-[#EF4444]">
        <AlertTriangle className="h-5 w-5" />
      </div>
      <div>
        <h3 className="text-[14px] font-medium text-[#E8EAED]">Could not load data</h3>
        <p className="mx-auto mt-1 max-w-md text-[12px] leading-relaxed text-[#707987]">{message}</p>
      </div>
      <button type="button" onClick={onRetry} className="btn-secondary mt-1">
        <RefreshCw className="h-3.5 w-3.5" />
        Retry
      </button>
    </div>
  );
}
