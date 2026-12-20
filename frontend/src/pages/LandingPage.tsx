import { useEffect, useState } from "react";

import BentoGrid from "../components/landing/BentoGrid";
import FinalCta from "../components/landing/FinalCta";
import Hero from "../components/landing/Hero";
import HowItWorks from "../components/landing/HowItWorks";
import Navbar from "../components/landing/Navbar";
import StatStrip from "../components/landing/StatStrip";
import { fetchOverview } from "../lib/api";
import type { DashboardOverview } from "../types";

export default function LandingPage() {
  const [overview, setOverview] = useState<DashboardOverview | null>(null);

  useEffect(() => {
    let active = true;
    fetchOverview()
      .then((data) => {
        if (active) setOverview(data);
      })
      .catch(() => {
        // Preview gracefully uses synthetic demo fallback if backend is offline
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="min-h-screen bg-[#030504] text-white">
      <Navbar />
      <main>
        <Hero overview={overview} />
        <StatStrip overview={overview} />
        <BentoGrid />
        <HowItWorks />
        <FinalCta />
      </main>
    </div>
  );
}
