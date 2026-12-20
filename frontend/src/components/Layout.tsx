import { useEffect, useState } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import { ChevronLeft, ChevronRight, Database, Menu, ShieldCheck } from "lucide-react";

import { fetchHealth } from "../lib/api";
import type { HealthResponse } from "../types";
import { useAuth } from "./AuthGate";
import Sidebar, { NAV_ITEMS } from "./Sidebar";

function titleForPath(pathname: string): string {
  const exact = NAV_ITEMS.find((item) => item.to === pathname);
  if (exact) return exact.label;
  const nested = NAV_ITEMS.find((item) => item.to !== "/app" && pathname.startsWith(item.to));
  return nested ? nested.label : "Overview";
}

export default function Layout() {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthFailed, setHealthFailed] = useState(false);
  const { actor, requiresAuth, signOut } = useAuth();

  useEffect(() => {
    let active = true;
    fetchHealth()
      .then((data) => {
        if (active) {
          setHealth(data);
          setHealthFailed(false);
        }
      })
      .catch(() => {
        if (active) setHealthFailed(true);
      });
    return () => {
      active = false;
    };
  }, [location.pathname]);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileOpen]);

  const apiOnline = health !== null && !healthFailed;

  return (
    <div className="relative flex min-h-screen bg-[#030504] text-[#F3F5F8]">
      <Sidebar
        collapsed={collapsed}
        onToggle={() => setCollapsed((value) => !value)}
        mobileOpen={mobileOpen}
        onMobileClose={() => setMobileOpen(false)}
      />

      <div className="relative flex min-w-0 flex-1 flex-col">
        {/* Subtle top beam glow at the header matching reference */}
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-x-0 top-0 z-0 h-44"
          style={{
            background:
              "radial-gradient(500px 120px at 68% 0%, rgba(16, 245, 160, 0.12) 0%, rgba(15, 191, 127, 0.03) 55%, transparent 100%)",
          }}
        />

        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-white/[0.06] bg-[#030504]/75 px-4 backdrop-blur-xl sm:px-6 lg:px-8">
          {/* Subtle glowing crest on top header border */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -top-px h-px w-64"
            style={{
              left: "68%",
              transform: "translateX(-50%)",
              background:
                "linear-gradient(90deg, transparent 0%, rgba(16,245,160,0.65) 50%, transparent 100%)",
            }}
          />

          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="btn-icon md:hidden"
              aria-label="Open navigation"
              aria-expanded={mobileOpen}
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="grid h-7 w-7 shrink-0 place-items-center rounded-[8px] bg-[#10F5A0]/15 text-[#10F5A0] md:hidden">
              <ShieldCheck className="h-3.5 w-3.5" />
            </div>
            <div className="hidden items-center gap-1 md:flex">
              <button
                type="button"
                onClick={() => navigate(-1)}
                className="grid h-6 w-6 place-items-center rounded text-white/40 transition-colors hover:bg-white/[0.05] hover:text-white"
                aria-label="Go back"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => navigate(1)}
                className="grid h-6 w-6 place-items-center rounded text-white/40 transition-colors hover:bg-white/[0.05] hover:text-white"
                aria-label="Go forward"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
            <span className="truncate text-[0.8125rem] font-medium tracking-[0.01em] text-white/90">
              {titleForPath(location.pathname)}
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {health && (
              <span className="pill hidden border-white/[0.08] bg-white/[0.04] text-white/70 sm:inline-flex">
                <Database className="h-3 w-3 text-white/45" />
                <span className="capitalize">{health.database.dialect}</span>
              </span>
            )}
            {health && (
              <span
                className={`pill hidden md:inline-flex ${
                  health.payments.mode === "razorpay_test"
                    ? "border-[#3B82F6]/30 bg-[#3B82F6]/10 text-[#93C5FD]"
                    : health.payments.mode === "razorpay_live"
                      ? "border-[#10F5A0]/30 bg-[#10F5A0]/10 text-[#10F5A0]"
                      : "border-white/[0.08] bg-white/[0.04] text-white/65"
                }`}
                title="Payment provider mode from /api/health (no secrets)"
              >
                Mode:{" "}
                {health.payments.mode === "razorpay_test"
                  ? "Razorpay Test"
                  : health.payments.mode === "razorpay_live"
                    ? "Razorpay Live"
                    : "Mock"}
              </span>
            )}
            <span
              className={`pill ${
                apiOnline
                  ? "border-white/[0.08] bg-white/[0.04] text-white/75"
                  : "border-[#EF4444]/30 bg-[#EF4444]/10 text-[#F87171]"
              }`}
            >
              <span className="relative flex h-2 w-2">
                {apiOnline && (
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#10F5A0] opacity-75" />
                )}
                <span
                  className={`relative inline-flex h-2 w-2 rounded-full ${
                    apiOnline ? "bg-[#10F5A0]" : "bg-[#EF4444]"
                  }`}
                />
              </span>
              {apiOnline ? "API Online" : "API Offline"}
            </span>
            {requiresAuth && actor && (
              <span className="pill hidden border-white/[0.08] bg-white/[0.04] text-white/70 lg:inline-flex">
                {actor.actor_id} · {actor.role}
              </span>
            )}
            {requiresAuth && (
              <button type="button" onClick={signOut} className="btn-ghost h-7 px-2.5 text-[11px]">
                Switch user
              </button>
            )}
            <Link to="/app/recovery" className="btn-primary hidden h-7 px-4 text-[12px] sm:inline-flex">
              Recovery Queue
            </Link>
          </div>
        </header>

        <main className="relative z-10 flex-1">
          <div className="mx-auto w-full max-w-[1440px] px-4 py-7 sm:px-6 lg:px-8">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
