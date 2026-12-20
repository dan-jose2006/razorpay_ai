import { useEffect, useRef } from "react";

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  alpha: number;
  phase: number;
  mint: boolean;
  spray: boolean;
}

export default function Particles({ beamPercent = 0.66 }: { beamPercent?: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const isMobile = window.innerWidth < 768;
    if (reduced || isMobile) return;

    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    let width = 0;
    let height = 0;

    const resize = () => {
      const parent = canvas.parentElement;
      if (!parent) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = parent.clientWidth;
      height = parent.clientHeight;
      canvas.width = width * dpr;
      canvas.height = height * dpr;
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    resize();
    window.addEventListener("resize", resize);

    const beamX = () => width * beamPercent;
    // Impact point sits near bottom of this overlay container (where frame top meets beam)
    const impactY = () => height - 80;

    // Sparse, small drifting particles along the beam + a few spraying upward from impact
    const particles: Particle[] = Array.from({ length: 42 }, (_, i) => {
      const spray = i < 14;
      const bx = beamX();
      const iy = impactY();
      return {
        x: spray ? bx + (Math.random() - 0.5) * 140 : bx + (Math.random() - 0.5) * 70,
        y: spray ? iy - Math.random() * 55 : Math.random() * iy,
        vx: spray ? (Math.random() - 0.5) * 0.35 : (Math.random() - 0.5) * 0.14,
        vy: spray ? -(0.2 + Math.random() * 0.35) : 0.15 + Math.random() * 0.25,
        r: Math.random() < 0.2 ? 1.2 : 0.8,
        alpha: 0.2 + Math.random() * 0.5,
        phase: Math.random() * Math.PI * 2,
        mint: i % 3 !== 0,
        spray,
      };
    });

    const tick = (t: number) => {
      ctx.clearRect(0, 0, width, height);
      const bx = beamX();
      const iy = impactY();

      for (const p of particles) {
        p.x += p.vx;
        p.y += p.vy;

        const outOfCorridor = Math.abs(p.x - bx) > (p.spray ? 150 : 75);
        const outOfVertical = p.spray ? p.y < iy - 120 || p.y > iy + 15 : p.y > iy;

        if (outOfCorridor || outOfVertical) {
          p.x = bx + (Math.random() - 0.5) * (p.spray ? 110 : 60);
          p.y = p.spray ? iy - Math.random() * 16 : Math.random() * (iy * 0.5);
        }

        const twinkle = 0.6 + 0.4 * Math.sin(t * 0.0025 + p.phase);
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fillStyle = p.mint
          ? `rgba(16, 245, 160, ${p.alpha * twinkle})`
          : `rgba(255, 255, 255, ${p.alpha * twinkle * 0.85})`;
        ctx.fill();
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener("resize", resize);
    };
  }, [beamPercent]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="pointer-events-none absolute -top-[480px] inset-x-0 bottom-[-80px] hidden md:block"
    />
  );
}
