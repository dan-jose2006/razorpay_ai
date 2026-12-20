import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, Clock3, ExternalLink, RefreshCw, ShieldCheck, X } from "lucide-react";

import { fetchOrderTimeline, getApiError } from "../lib/api";
import { formatDateTime, formatPaise } from "../lib/format";
import type { OrderTimelineResponse } from "../types";
import { Badge } from "./Ui";

export default function OrderTimelineDrawer({
  orderId,
  onClose,
}: {
  orderId: string;
  onClose: () => void;
}) {
  const [data, setData] = useState<OrderTimelineResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let first = true;
    const load = () => {
      if (first) {
        setLoading(true);
        setError(null);
      }
      fetchOrderTimeline(orderId)
        .then((res) => {
          if (active) {
            setData(res);
            setError(null);
          }
        })
        .catch((err) => {
          if (active) setError(getApiError(err, "Order timeline could not be loaded."));
        })
        .finally(() => {
          if (active && first) setLoading(false);
          first = false;
        });
    };
    void load();
    // Live polling and focus refresh keep the timeline current when a webhook marks the order paid.
    const timer = window.setInterval(load, 5000);
    const onFocus = () => {
      if (active) load();
    };
    window.addEventListener("focus", onFocus);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [orderId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="Order recovery timeline">
      <button
        type="button"
        aria-label="Close timeline"
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-black/70"
      />
      <aside className="card-elevated relative z-10 flex h-full w-full max-w-lg animate-slide-in flex-col rounded-none border-l border-white/[0.08]">
        <div className="flex items-start justify-between gap-3 border-b border-white/[0.06] px-6 py-4">
          <div className="min-w-0">
            <div className="overline-tag">Verified Recovery Proof</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-[14px] font-semibold text-white">{orderId}</span>
              {data?.is_holdout && <Badge tone="warning">Holdout Control</Badge>}
              {data?.verified_recovered && (
                <Badge tone="success" dot>
                  Verified Paid
                </Badge>
              )}
              {data?.reconciliation && <Badge tone="info">Reconciliation</Badge>}
            </div>
          </div>
          <button type="button" onClick={onClose} className="btn-icon" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-5">
          {loading && (
            <div className="flex items-center gap-2 text-[13px] text-white/60">
              <RefreshCw className="h-4 w-4 animate-spin text-[#10F5A0]" />
              Loading order lifecycle…
            </div>
          )}

          {error && (
            <div className="rounded-[10px] border border-[#EF4444]/30 bg-[#EF4444]/10 p-4 text-[13px] text-[#F87171]">
              {error}
            </div>
          )}

          {data && !loading && !error && (
            <div className="space-y-4">
              <div className="card-subtle flex items-center justify-between px-4 py-3 text-[13px]">
                <span className="text-white/60">Order Amount</span>
                <span className="tabular-num font-semibold text-white">
                  {formatPaise(data.amount_paise)}
                </span>
              </div>

              <div className="flex items-center gap-2 text-[11px] text-white/45">
                <RefreshCw className="h-3 w-3 animate-spin text-[#10F5A0]" />
                Live timeline · refreshes every 5 seconds
              </div>

              {data.payment_link && (
                <div className="card-subtle px-4 py-3 text-[12.5px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-white">Payment link</span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={data.payment_link.status === "paid" ? "success" : "info"}>
                        {data.payment_link.status}
                      </Badge>
                      <Badge tone={data.payment_link.is_simulated ? "warning" : "neutral"}>
                        {data.payment_link.is_simulated ? "Simulated mock link" : "Razorpay Test Mode"}
                      </Badge>
                    </div>
                  </div>
                  <a
                    href={data.payment_link.short_url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="mt-1.5 inline-flex items-center gap-1 break-all font-mono text-[11.5px] text-[#10F5A0] hover:underline"
                  >
                    {data.payment_link.short_url}
                    <ExternalLink className="h-3 w-3 shrink-0" />
                  </a>
                  <div className="mt-1 font-mono text-[11px] text-white/45">
                    {data.payment_link.provider} · {data.payment_link.provider_link_id}
                  </div>
                </div>
              )}

              {data.checkout_session && (
                <div className="card-subtle px-4 py-3 text-[12.5px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-white">Abandoned checkout session</span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={data.checkout_session.holdout_group ? "neutral" : "info"}>
                        {data.checkout_session.holdout_group ? "Holdout" : data.checkout_session.recovery_status}
                      </Badge>
                      {data.checkout_session.is_synthetic && <Badge tone="warning">Simulated</Badge>}
                    </div>
                  </div>
                  <p className="mt-1 text-[12px] text-white/65">
                    Session <span className="font-mono">{data.checkout_session.session_id}</span> · dropped at{" "}
                    <span className="font-mono">{data.checkout_session.drop_stage ?? "checkout"}</span>
                  </p>
                </div>
              )}

              <ol className="space-y-0">
                {data.steps.map((step, idx) => (
                  <li key={step.stage} className="relative flex gap-3.5 pb-5 last:pb-0">
                    <div className="flex flex-col items-center">
                      <span
                        className={`mt-1 grid h-6 w-6 shrink-0 place-items-center rounded-full border ${
                          step.completed
                            ? "border-[#10F5A0]/40 bg-[#10F5A0]/15 text-[#10F5A0]"
                            : "border-white/10 bg-white/[0.03] text-white/35"
                        }`}
                      >
                        {step.completed ? (
                          <CheckCircle2 className="h-3.5 w-3.5" />
                        ) : (
                          <Clock3 className="h-3.5 w-3.5" />
                        )}
                      </span>
                      {idx < data.steps.length - 1 && (
                        <span
                          className={`mt-1 w-px flex-1 ${
                            step.completed ? "bg-[#10F5A0]/35" : "bg-white/[0.08]"
                          }`}
                        />
                      )}
                    </div>

                    <div className="card-subtle min-w-0 flex-1 px-4 py-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[13px] font-semibold text-white">{step.label}</span>
                        <span className="tabular-num text-[11px] text-white/55">
                          {step.timestamp ? formatDateTime(step.timestamp) : "Pending"}
                        </span>
                      </div>
                      <p className="mt-1 text-[12px] text-white/70">{step.detail}</p>
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                        <span className="tabular-num text-white/55">
                          Amount: {formatPaise(step.amount_paise)}
                        </span>
                        {step.audit_log_id !== null ? (
                          <Link
                            to="/app/audit"
                            className="inline-flex items-center gap-1 font-mono text-[#10F5A0] hover:underline"
                          >
                            <ShieldCheck className="h-3 w-3" />
                            Audit #{step.audit_log_id}
                            <ExternalLink className="h-2.5 w-2.5" />
                          </Link>
                        ) : (
                          <span className="font-mono text-white/35">No audit ID</span>
                        )}
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
