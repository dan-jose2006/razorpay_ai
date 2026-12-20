import { useEffect, useRef, useState } from "react";
import {
  ArrowLeftRight,
  BarChart3,
  Bot,
  BrainCircuit,
  ChevronsUpDown,
  Layers,
  LayoutDashboard,
  LifeBuoy,
  PanelLeftClose,
  PanelLeftOpen,
  ScrollText,
  Search,
  Settings,
  ShieldCheck,
  X,
  type LucideIcon,
} from "lucide-react";
import { Link, NavLink, useNavigate } from "react-router-dom";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

const OVERVIEW: NavItem = { label: "Overview", to: "/app", icon: LayoutDashboard };
const TRANSACTIONS: NavItem = { label: "Transactions", to: "/app/transactions", icon: ArrowLeftRight };
const DIAGNOSIS: NavItem = { label: "AI Diagnosis", to: "/app/diagnosis", icon: BrainCircuit };
const RECOVERY: NavItem = { label: "Recovery Centre", to: "/app/recovery", icon: LifeBuoy };
const BATCH: NavItem = { label: "Batch Run", to: "/app/batch", icon: Layers };
const AGENT: NavItem = { label: "Agent Control", to: "/app/agent", icon: Bot };
const ANALYTICS: NavItem = { label: "Analytics", to: "/app/analytics", icon: BarChart3 };
const AUDIT: NavItem = { label: "Audit Centre", to: "/app/audit", icon: ScrollText };
const SETTINGS: NavItem = { label: "Settings", to: "/app/settings", icon: Settings };

export const NAV_GROUPS: NavGroup[] = [
  { label: "General", items: [OVERVIEW, TRANSACTIONS, DIAGNOSIS, RECOVERY, BATCH, AGENT, ANALYTICS] },
  { label: "Other Menu", items: [AUDIT, SETTINGS] },
];

export const NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((group) => group.items);

function Brand({ compact = false }: { compact?: boolean }) {
  return (
    <Link to="/" className="flex w-full items-center justify-between gap-2 overflow-hidden">
      <div className="flex items-center gap-2.5 overflow-hidden">
        <div
          className="grid h-7 w-7 shrink-0 place-items-center rounded-[8px] text-[#10F5A0]"
          style={{
            background: "rgba(16, 245, 160, 0.14)",
            border: "1px solid rgba(16, 245, 160, 0.28)",
            boxShadow: "inset 0 0 8px rgba(16, 245, 160, 0.2)",
          }}
        >
          <ShieldCheck className="h-4 w-4" />
        </div>
        {!compact && (
          <span className="truncate text-[14px] font-semibold tracking-tight text-white">
            RecoverAI
          </span>
        )}
      </div>
      {!compact && <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 text-white/35" />}
    </Link>
  );
}

function SidebarSearch({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  if (collapsed) {
    return (
      <div className="px-3 pt-3">
        <button
          type="button"
          onClick={() => {
            navigate("/app/transactions");
            onNavigate?.();
          }}
          title="Search transactions"
          className="grid h-[34px] w-full place-items-center rounded-[10px] border border-white/[0.06] bg-white/[0.03] text-white/45 transition-colors hover:border-[#10F5A0]/30 hover:text-white"
        >
          <Search className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const trimmed = query.trim();
        navigate(
          trimmed
            ? `/app/transactions?search=${encodeURIComponent(trimmed)}`
            : "/app/transactions",
        );
        onNavigate?.();
      }}
      className="px-3 pt-3"
    >
      <div className="relative flex items-center">
        <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-white/40" />
        <input
          ref={inputRef}
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search"
          aria-label="Quick search transactions"
          className="h-[34px] w-full rounded-[10px] border border-white/[0.06] bg-white/[0.03] pl-8 pr-10 text-[0.8125rem] text-white outline-none transition-colors placeholder:text-white/55 focus:border-[#10F5A0]/45"
        />
        <span className="pointer-events-none absolute right-2.5 flex items-center gap-0.5 font-mono text-[11px] font-medium text-white/55">
          <span>⌘</span>
          <span>K</span>
        </span>
      </div>
    </form>
  );
}

function NavItems({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  return (
    <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
      {NAV_GROUPS.map((group) => (
        <div key={group.label}>
          {!collapsed ? (
            <div className="mb-1.5 px-2.5 text-[0.75rem] font-medium tracking-[0.01em] text-white/55">
              {group.label}
            </div>
          ) : (
            <div className="mx-auto mb-2 h-px w-6 bg-white/[0.05]" />
          )}
          <div className="space-y-0.5">
            {group.items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/app"}
                onClick={onNavigate}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  `group relative flex items-center gap-2.5 rounded-[10px] border px-2.5 py-2 text-[13px] font-medium transition-all duration-150 ${
                    collapsed ? "justify-center" : ""
                  } ${
                    isActive
                      ? "border-[#10F5A0]/20 bg-white/[0.05] text-white shadow-[0_0_20px_rgba(16,245,160,0.08)]"
                      : "border-transparent text-white/55 hover:bg-white/[0.03] hover:text-white/90"
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    {isActive && !collapsed && (
                      <span className="absolute left-0 top-1/2 h-4 w-[2.5px] -translate-y-1/2 rounded-r-full bg-[#10F5A0] shadow-[0_0_10px_#10F5A0]" />
                    )}
                    <item.icon
                      className={`h-4 w-4 shrink-0 transition-colors ${
                        isActive ? "text-[#10F5A0]" : "text-white/45 group-hover:text-white/80"
                      }`}
                    />
                    {!collapsed && <span className="truncate">{item.label}</span>}
                  </>
                )}
              </NavLink>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );
}

interface SidebarProps {
  collapsed: boolean;
  onToggle: () => void;
  mobileOpen?: boolean;
  onMobileClose?: () => void;
}

export default function Sidebar({
  collapsed,
  onToggle,
  mobileOpen = false,
  onMobileClose,
}: SidebarProps) {
  return (
    <>
      <aside
        className={`sticky top-0 z-20 hidden h-screen shrink-0 flex-col border-r border-white/[0.06] bg-[#050807] transition-[width] duration-300 ease-out md:flex ${
          collapsed ? "w-[68px]" : "w-[224px]"
        }`}
      >
        <div
          className={`flex h-14 items-center border-b border-white/[0.06] ${
            collapsed ? "justify-center px-2" : "px-4"
          }`}
        >
          <Brand compact={collapsed} />
        </div>

        <SidebarSearch collapsed={collapsed} />

        <NavItems collapsed={collapsed} />

        <div className="border-t border-white/[0.06] p-3">
          <button
            type="button"
            onClick={onToggle}
            className={`flex w-full items-center gap-2 rounded-[10px] px-2.5 py-2 text-[0.8125rem] font-medium text-white/60 transition-colors hover:bg-white/[0.04] hover:text-white ${
              collapsed ? "justify-center" : ""
            }`}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <>
                <PanelLeftClose className="h-4 w-4" />
                <span>Collapse</span>
              </>
            )}
          </button>
        </div>
      </aside>

      {/* Mobile slide-over navigation */}
      <div
        className={`fixed inset-0 z-50 md:hidden ${mobileOpen ? "" : "pointer-events-none"}`}
        aria-hidden={!mobileOpen}
      >
        <div
          onClick={onMobileClose}
          className={`absolute inset-0 bg-black/75 transition-opacity duration-200 ${
            mobileOpen ? "opacity-100" : "opacity-0"
          }`}
        />
        <aside
          role="dialog"
          aria-label="Navigation"
          className={`absolute inset-y-0 left-0 flex w-[264px] max-w-[82vw] flex-col border-r border-white/[0.08] bg-[#050807] shadow-2xl transition-transform duration-200 ease-out ${
            mobileOpen ? "translate-x-0" : "-translate-x-full"
          }`}
        >
          <div className="flex h-14 items-center justify-between border-b border-white/[0.06] px-4">
            <Brand />
            <button type="button" onClick={onMobileClose} className="btn-icon" aria-label="Close navigation">
              <X className="h-4 w-4" />
            </button>
          </div>
          <SidebarSearch collapsed={false} onNavigate={onMobileClose} />
          <NavItems collapsed={false} onNavigate={onMobileClose} />
        </aside>
      </div>
    </>
  );
}
