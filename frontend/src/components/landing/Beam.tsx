import { motion, useReducedMotion } from "framer-motion";

export default function Beam() {
  const prefersReduced = useReducedMotion();

  return (
    <div
      aria-hidden="true"
      className="hero-beam-x pointer-events-none absolute bottom-full z-0 w-0 overflow-visible"
      style={{ height: "100vh" }}
    >
      {/* Animated inner container that ignites from top without touching translateX(-50%) on children */}
      <motion.div
        initial={prefersReduced ? false : { opacity: 0, scaleY: 0 }}
        animate={{ opacity: 1, scaleY: 1 }}
        transition={{ duration: 1.2, ease: [0.22, 1, 0.36, 1] }}
        style={{ transformOrigin: "top center" }}
        className="relative h-full w-0"
      >
        {/* 1. HAZE: 420px wide, radial-gradient, blur(50px), opacity 0.7, NO clip-path */}
        <div
          className="animate-beam-pulse absolute inset-y-0 left-1/2 w-[320px] -translate-x-1/2 md:w-[420px]"
          style={{
            background:
              "radial-gradient(ellipse 50% 100% at 50% 100%, rgba(16,245,160,0.28) 0%, rgba(16,245,160,0.12) 45%, transparent 78%)",
            filter: "blur(50px)",
            opacity: 0.7,
            mixBlendMode: "screen",
          }}
        />

        {/* 2. MID GLOW: 70px wide, continuous from top to bottom, blur(18px), opacity 0.8 */}
        <div
          className="animate-beam-pulse absolute inset-y-0 left-1/2 w-[50px] -translate-x-1/2 md:w-[70px]"
          style={{
            background:
              "linear-gradient(to bottom, rgba(16,245,160,0.35) 0%, rgba(16,245,160,0.55) 65%, #10F5A0 100%)",
            filter: "blur(18px)",
            opacity: 0.8,
            mixBlendMode: "screen",
          }}
        />

        {/* 3. CORE: 2px wide, exact centerline, continuous from very top */}
        <div
          className="absolute inset-y-0 left-1/2 w-[2px] -translate-x-1/2"
          style={{
            background:
              "linear-gradient(to bottom, rgba(124,255,208,0.65) 0%, rgba(255,255,255,0.95) 60%, #7CFFD0 100%)",
            boxShadow: "0 0 12px rgba(16,245,160,0.8)",
          }}
        />
      </motion.div>

      {/* IMPACT POINT BLOOM: centered on exact same centerline at bottom (y = top border of frame) */}
      <div
        className="absolute bottom-[-50px] left-1/2 h-[100px] w-[100px] -translate-x-1/2"
        style={{
          background:
            "radial-gradient(circle, rgba(255,255,255,0.95) 0%, rgba(16,245,160,0.6) 35%, transparent 72%)",
          filter: "blur(10px)",
          mixBlendMode: "screen",
        }}
      />

      {/* Horizontal elliptical glow along the frame's top border (800px x 90px, blur 40px, opacity 0.5) */}
      <div
        className="absolute bottom-[-45px] left-1/2 h-[90px] w-[340px] -translate-x-1/2 sm:w-[800px]"
        style={{
          background:
            "radial-gradient(ellipse 50% 50% at 50% 50%, rgba(16,245,160,0.85) 0%, rgba(16,245,160,0.25) 45%, transparent 75%)",
          filter: "blur(40px)",
          opacity: 0.5,
          mixBlendMode: "screen",
        }}
      />

      {/* Thin crisp crest along frame top border */}
      <div
        className="absolute bottom-[-1px] left-1/2 h-[2px] w-[240px] -translate-x-1/2 sm:w-[560px]"
        style={{
          background:
            "linear-gradient(90deg, transparent 0%, rgba(16,245,160,0.55) 28%, #FFFFFF 50%, rgba(16,245,160,0.55) 72%, transparent 100%)",
        }}
      />
    </div>
  );
}
