import React, { useRef } from "react";

/**
 * Smooth hardware-accelerated section transition wrapper.
 * Prevents abrupt flashing or scroll fighting when switching nav items.
 */
export function PageTransition({
  pageKey,
  children,
}: {
  pageKey: string;
  children: React.ReactNode;
}) {
  return (
    <div key={pageKey} className="page-transition-enter">
      {children}
    </div>
  );
}

/**
 * Interactive editorial hero card with subtle pointer spotlight & parallax art shift.
 */
export function InteractiveHero({
  variant = "butter",
  className = "",
  children,
}: {
  variant?: "butter" | "lilac" | "sage";
  className?: string;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);

  function handleMove(e: React.PointerEvent<HTMLDivElement>) {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * 100;
    const y = ((e.clientY - rect.top) / rect.height) * 100;
    el.style.setProperty("--mx", `${x.toFixed(1)}%`);
    el.style.setProperty("--my", `${y.toFixed(1)}%`);
    const dx = (e.clientX - rect.left) / rect.width - 0.5;
    const dy = (e.clientY - rect.top) / rect.height - 0.5;
    el.style.setProperty("--art-x", `${(dx * 12).toFixed(1)}px`);
    el.style.setProperty("--art-y", `${(dy * 9).toFixed(1)}px`);
  }

  function handleLeave() {
    const el = ref.current;
    if (!el) return;
    el.style.setProperty("--art-x", "0px");
    el.style.setProperty("--art-y", "0px");
  }

  return (
    <div
      ref={ref}
      onPointerMove={handleMove}
      onPointerLeave={handleLeave}
      className={`editorial-hero editorial-hero-${variant} ${className}`}
    >
      {children}
    </div>
  );
}

/**
 * Clean shimmer skeleton shown ONLY on initial uncached fetch so pages never flash empty states.
 */
export function SkeletonFeed({ count = 2 }: { count?: number }) {
  return (
    <div aria-busy="true" aria-label="Loading section">
      {Array.from({ length: count }).map((_, idx) => (
        <div className="card skeleton-card" key={idx}>
          <div className="skeleton-row">
            <div className="skeleton-pill" style={{ width: 112 }} />
            <div className="skeleton-pill" style={{ width: 72 }} />
            <div className="skeleton-pill" style={{ width: 92 }} />
          </div>
          <div className="skeleton-line" style={{ width: "74%", height: 22, marginTop: 14 }} />
          <div className="skeleton-line" style={{ width: "92%", height: 14, marginTop: 10 }} />
          <div className="skeleton-line" style={{ width: "66%", height: 14, marginTop: 8 }} />
          <div className="skeleton-row" style={{ marginTop: 18 }}>
            <div className="skeleton-pill" style={{ width: 145, height: 34 }} />
            <div className="skeleton-pill" style={{ width: 130, height: 34 }} />
            <div className="skeleton-pill" style={{ width: 96, height: 34 }} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function SkeletonTableRows({ rows = 4 }: { rows?: number }) {
  return (
    <div className="card" aria-busy="true" aria-label="Loading table">
      <div className="skeleton-line" style={{ width: 180, height: 18, marginBottom: 16 }} />
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="skeleton-table-row">
          <div className="skeleton-line" style={{ width: "16%", height: 14 }} />
          <div className="skeleton-line" style={{ width: "44%", height: 14 }} />
          <div className="skeleton-line" style={{ width: "18%", height: 14 }} />
          <div className="skeleton-line" style={{ width: "14%", height: 14 }} />
        </div>
      ))}
    </div>
  );
}
