import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Menu, ShieldCheck, X } from "lucide-react";

const NAV_LINKS = [
  { label: "Home", href: "#top" },
  { label: "About us", href: "#stats" },
  { label: "Features", href: "#features" },
  { label: "How it works", href: "#how-it-works" },
  { label: "Dashboard", href: "/app", isRoute: true },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <header
      className={`fixed inset-x-0 top-0 z-50 transition-all duration-300 ${
        scrolled
          ? "border-b border-white/[0.06] bg-[#030504]/80 backdrop-blur-xl"
          : "bg-transparent"
      }`}
    >
      <div className="mx-auto flex max-w-[1240px] items-center justify-between px-4 py-4 sm:px-6 sm:py-5 lg:px-8">
        {/* Left: Logo */}
        <Link to="/" className="flex shrink-0 items-center gap-2.5 focus-visible:outline-none">
          <span
            className="grid h-8 w-8 place-items-center rounded-[9px] text-[#10F5A0]"
            style={{
              background: "rgba(16, 245, 160, 0.14)",
              border: "1px solid rgba(16, 245, 160, 0.3)",
              boxShadow: "inset 0 0 10px rgba(16, 245, 160, 0.2)",
            }}
          >
            <ShieldCheck className="h-4 w-4" />
          </span>
          <span className="text-[15px] font-semibold tracking-tight text-white">
            RecoverAI
          </span>
        </Link>

        {/* Center: Navigation Links */}
        <nav className="hidden items-center gap-7 md:flex" aria-label="Primary">
          {NAV_LINKS.map((item) =>
            item.isRoute ? (
              <Link
                key={item.label}
                to={item.href}
                className="text-[13px] font-medium text-white/65 transition-colors hover:text-white"
              >
                {item.label}
              </Link>
            ) : (
              <a
                key={item.label}
                href={item.href}
                className="text-[13px] font-medium text-white/65 transition-colors hover:text-white"
              >
                {item.label}
              </a>
            ),
          )}
        </nav>

        {/* Right: Glowing Pill CTA */}
        <div className="flex shrink-0 items-center gap-2.5">
          <Link to="/app" className="btn-primary h-9 px-4 text-[12.5px]">
            Open App
          </Link>
          <button
            type="button"
            onClick={() => setMobileOpen((v) => !v)}
            className="btn-icon md:hidden"
            aria-label={mobileOpen ? "Close menu" : "Open menu"}
            aria-expanded={mobileOpen}
          >
            {mobileOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {/* Mobile Dropdown */}
      {mobileOpen && (
        <div className="border-b border-white/[0.08] bg-[#050807]/95 px-4 py-4 backdrop-blur-xl md:hidden">
          <nav className="flex flex-col gap-3" aria-label="Mobile navigation">
            {NAV_LINKS.map((item) =>
              item.isRoute ? (
                <Link
                  key={item.label}
                  to={item.href}
                  onClick={() => setMobileOpen(false)}
                  className="text-[14px] font-medium text-white/80 hover:text-white"
                >
                  {item.label}
                </Link>
              ) : (
                <a
                  key={item.label}
                  href={item.href}
                  onClick={() => setMobileOpen(false)}
                  className="text-[14px] font-medium text-white/80 hover:text-white"
                >
                  {item.label}
                </a>
              ),
            )}
          </nav>
        </div>
      )}
    </header>
  );
}
