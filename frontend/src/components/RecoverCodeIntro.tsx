import { useEffect, useState } from "react";

export default function RecoverCodeIntro() {
  const [fading, setFading] = useState(false);
  const [unmounted, setUnmounted] = useState(false);

  useEffect(() => {
    const fadeTimer = window.setTimeout(() => setFading(true), 1800);
    const unmountTimer = window.setTimeout(() => setUnmounted(true), 2400);

    return () => {
      window.clearTimeout(fadeTimer);
      window.clearTimeout(unmountTimer);
    };
  }, []);

  if (unmounted) return null;

  return (
    <div
      aria-hidden="true"
      className={`fixed inset-0 z-[9999] flex flex-col items-center justify-center overflow-hidden select-none ${
        fading ? "recover-intro-fadeout pointer-events-none" : ""
      }`}
      style={{
        backgroundColor: "#050709",
        backgroundImage:
          "radial-gradient(circle at 50% 0%, rgba(60, 240, 175, 0.14), transparent 65%)",
      }}
    >
      {/* Subtle ambient core glow behind emblem */}
      <div
        className="pointer-events-none absolute h-56 w-56 rounded-full"
        style={{
          background: "radial-gradient(circle, rgba(60, 240, 175, 0.12) 0%, transparent 70%)",
          filter: "blur(32px)",
        }}
      />

      <div className="relative flex flex-col items-center gap-5">
        {/* Phase 1: Liquid-glass squircle with laser-drawn R + upward recovery arrow */}
        <div
          className="recover-intro-squircle relative flex items-center justify-center"
          style={{
            width: "76px",
            height: "76px",
            borderRadius: "20px",
            background: "rgba(16, 19, 24, 0.85)",
            border: "1px solid rgba(60, 240, 175, 0.3)",
            boxShadow:
              "inset 0 1px 0 rgba(255, 255, 255, 0.12), 0 0 32px rgba(60, 240, 175, 0.16)",
            backdropFilter: "blur(20px)",
            WebkitBackdropFilter: "blur(20px)",
          }}
        >
          <svg
            width="44"
            height="44"
            viewBox="0 0 44 44"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
          >
            <defs>
              <filter id="recover-laser-glow" x="-40%" y="-40%" width="180%" height="180%">
                <feGaussianBlur stdDeviation="2.2" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            {/* Geometric "R" stem & bowl */}
            <path
              className="recover-intro-emblem-path"
              d="M12 34V11H22.5C26.4 11 29 13.4 29 17C29 20.6 26.4 23 22.5 23H12"
              stroke="#3CF0AF"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              filter="url(#recover-laser-glow)"
            />

            {/* Upward recovery arrow leg integrated into the R */}
            <path
              className="recover-intro-emblem-arrow"
              d="M21 23L32 34M32 34V26.5M32 34H24.5"
              stroke="#3CF0AF"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              filter="url(#recover-laser-glow)"
            />

            {/* Upward recovery spark trajectory */}
            <path
              className="recover-intro-emblem-arrow"
              d="M26 16L34 8M34 8H28.5M34 8V13.5"
              stroke="#FFFFFF"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              filter="url(#recover-laser-glow)"
            />
          </svg>
        </div>

        {/* Phase 2: SVG Wordmark "RecoverAI" stroke-draw + fill + metallic sweep */}
        <div className="relative overflow-hidden px-3 py-1">
          <svg
            width="230"
            height="48"
            viewBox="0 0 230 48"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
            className="block"
          >
            <defs>
              <filter id="wordmark-mint-glow" x="-20%" y="-20%" width="140%" height="140%">
                <feGaussianBlur stdDeviation="1.6" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>
            <text
              x="50%"
              y="35"
              textAnchor="middle"
              style={{
                fontFamily: "var(--font-display)",
                fontSize: "38px",
                fontWeight: 700,
                letterSpacing: "-0.035em",
              }}
            >
              <tspan
                className="recover-intro-wordmark-text"
                fill="#FFFFFF"
                stroke="#FFFFFF"
                strokeWidth="0.9"
              >
                Recover
              </tspan>
              <tspan
                className="recover-intro-wordmark-text"
                fill="#3CF0AF"
                stroke="#3CF0AF"
                strokeWidth="0.9"
                filter="url(#wordmark-mint-glow)"
              >
                AI
              </tspan>
            </text>
          </svg>

          {/* Subtle horizontal metallic light sweep */}
          <div
            className="recover-intro-sweep pointer-events-none absolute inset-y-0 left-0 w-16 opacity-0"
            style={{
              background:
                "linear-gradient(90deg, transparent 0%, rgba(255, 255, 255, 0.22) 50%, transparent 100%)",
              filter: "blur(4px)",
            }}
          />
        </div>
      </div>
    </div>
  );
}
