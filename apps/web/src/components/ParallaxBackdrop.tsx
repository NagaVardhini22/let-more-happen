import React, { useEffect, useRef } from "react";

/**
 * Ultra-smooth, zero-jank pointer + scroll parallax studio backdrop.
 * On-demand requestAnimationFrame: runs at 60fps while pointer/scroll settles,
 * then sleeps at 0% CPU/GPU when idle so tab switches never drop a frame.
 */
export function ParallaxBackdrop() {
  const layerSlowRef = useRef<HTMLDivElement>(null);
  const layerMidRef = useRef<HTMLDivElement>(null);
  const layerFastRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (mq.matches) return;

    let targetX = 0;
    let targetY = 0;
    let currentX = 0;
    let currentY = 0;
    let targetScroll = window.scrollY || 0;
    let currentScroll = targetScroll;
    let rafId = 0;
    let running = false;

    const renderFrame = () => {
      currentX += (targetX - currentX) * 0.09;
      currentY += (targetY - currentY) * 0.09;
      currentScroll += (targetScroll - currentScroll) * 0.14;

      if (gridRef.current) {
        gridRef.current.style.transform = `translate3d(${(-currentX * 5).toFixed(2)}px, ${(-currentScroll * 0.03 - currentY * 5).toFixed(2)}px, 0)`;
      }
      if (layerSlowRef.current) {
        layerSlowRef.current.style.transform = `translate3d(${(currentX * 16).toFixed(2)}px, ${(currentY * 12 - currentScroll * 0.06).toFixed(2)}px, 0)`;
      }
      if (layerMidRef.current) {
        layerMidRef.current.style.transform = `translate3d(${(-currentX * 24).toFixed(2)}px, ${(-currentY * 18 - currentScroll * 0.1).toFixed(2)}px, 0)`;
      }
      if (layerFastRef.current) {
        layerFastRef.current.style.transform = `translate3d(${(currentX * 32).toFixed(2)}px, ${(currentY * 22 - currentScroll * 0.15).toFixed(2)}px, 0)`;
      }

      const settled =
        Math.abs(targetX - currentX) < 0.002 &&
        Math.abs(targetY - currentY) < 0.002 &&
        Math.abs(targetScroll - currentScroll) < 0.25;

      if (!settled) {
        rafId = window.requestAnimationFrame(renderFrame);
      } else {
        running = false;
      }
    };

    const wake = () => {
      if (!running) {
        running = true;
        rafId = window.requestAnimationFrame(renderFrame);
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      targetX = (e.clientX / window.innerWidth - 0.5) * 2;
      targetY = (e.clientY / window.innerHeight - 0.5) * 2;
      wake();
    };

    const onScroll = () => {
      targetScroll = window.scrollY || 0;
      wake();
    };

    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });

    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("scroll", onScroll);
      if (rafId) window.cancelAnimationFrame(rafId);
    };
  }, []);

  return (
    <div className="parallax-stage" aria-hidden="true">
      <div ref={gridRef} className="parallax-dot-grid" />

      {/* GPU-friendly smooth radial watercolor washes (zero filter:blur overhead) */}
      <div ref={layerSlowRef} className="parallax-layer">
        <div className="parallax-orb parallax-orb-amber" />
        <div className="parallax-orb parallax-orb-indigo" />
        <div className="parallax-orb parallax-orb-sage" />
      </div>

      {/* Mid-depth architectural ink arcs */}
      <div ref={layerMidRef} className="parallax-layer">
        <svg className="parallax-doodle doodle-arc-1" width="180" height="180" viewBox="0 0 180 180" fill="none">
          <path d="M22 140C42 68 98 32 162 24" stroke="currentColor" strokeWidth="1.5" strokeDasharray="5 7" strokeLinecap="round" />
        </svg>
        <svg className="parallax-doodle doodle-ring-1" width="90" height="90" viewBox="0 0 90 90" fill="none">
          <circle cx="45" cy="45" r="34" stroke="currentColor" strokeWidth="1.4" strokeDasharray="4 8" />
        </svg>
      </div>

      {/* Foreground playful ink sparks */}
      <div ref={layerFastRef} className="parallax-layer">
        <svg className="parallax-doodle doodle-spark-1" width="28" height="28" viewBox="0 0 28 28" fill="none">
          <path d="M14 2L16.5 11.5L26 14L16.5 16.5L14 26L11.5 16.5L2 14L11.5 11.5L14 2Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
        </svg>
        <svg className="parallax-doodle doodle-spark-2" width="22" height="22" viewBox="0 0 22 22" fill="none">
          <path d="M11 2V20M2 11H20" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
        <svg className="parallax-doodle doodle-wave" width="64" height="18" viewBox="0 0 64 18" fill="none">
          <path d="M2 9C10 2 18 16 26 9C34 2 42 16 50 9C56 4 60 6 62 9" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      </div>
    </div>
  );
}
