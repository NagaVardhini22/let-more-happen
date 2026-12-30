import React from "react";

/**
 * Hand-drawn Open Peeps / Notion-inspired editorial character illustrations
 * for Let More Happen. Uses mix-blend-mode: multiply in light mode so pure white
 * melts seamlessly onto warm paper & pastel studio washes, and renders inside a
 * crisp ivory editorial print medallion in dark mode.
 */

type PeepProps = {
  size?: number;
  className?: string;
};

function EditorialArt({
  src,
  alt,
  size = 148,
  className = "",
}: {
  src: string;
  alt: string;
  size?: number;
  className?: string;
}) {
  return (
    <div
      className={`editorial-art-frame ${className}`}
      style={{ width: size, height: size }}
    >
      <img
        src={src}
        alt={alt}
        width={size}
        height={size}
        loading="eager"
        decoding="async"
        className="editorial-art-img"
      />
    </div>
  );
}

/** 1. Welcome / Auth character */
export function CreatorWelcomePeep({ size = 188, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/welcome-studio.jpg"
      alt="Friendly creator waving with studio notebook and mic"
      size={size}
      className={className}
    />
  );
}

/** 2. Research Scout — curious character peering through magnifying glass */
export function ResearchScoutPeep({ size = 132, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/research-scout.jpg"
      alt="Creator researching live trends"
      size={size}
      className={className}
    />
  );
}

/** 3. Idea Spark — thoughtful creator discovering fresh angles */
export function IdeaSparkPeep({ size = 146, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/hero-creator-spark.jpg"
      alt="Creator exploring fresh story ideas"
      size={size}
      className={className}
    />
  );
}

/** 4. Persona Studio — creator with headphones shaping voice & pillars */
export function PersonaStudioPeep({ size = 146, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/persona-headphones.jpg"
      alt="Creator configuring persona and voice"
      size={size}
      className={className}
    />
  );
}

/** 5. Production Director — creator holding a clapperboard */
export function ProductionDirectorPeep({ size = 146, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/production-director.jpg"
      alt="Creator ready to record with clapperboard"
      size={size}
      className={className}
    />
  );
}

/** 6. Trial Exhausted — friendly creator taking a coffee break */
export function TrialExhaustedPeep({ size = 120, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/trial-coffee-break.jpg"
      alt="Creator taking a friendly coffee break"
      size={size}
      className={className}
    />
  );
}

/** 7. Revenue Ledger — friendly creator reviewing studio business */
export function RevenueLedgerPeep({ size = 128, className = "" }: PeepProps) {
  return (
    <EditorialArt
      src="/illustrations/trial-coffee-break.jpg"
      alt="Creator reviewing brand deals"
      size={size}
      className={className}
    />
  );
}

/** Reusable Empty State Card */
export function EmptyStateCard({
  illustration,
  title,
  description,
  action,
}: {
  illustration: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="empty-state-card">
      <div className="peep-float">{illustration}</div>
      <h3>{title}</h3>
      <p>{description}</p>
      {action && <div>{action}</div>}
    </div>
  );
}

/** Context-aware Multi-Stage Research Loading Banner */
export function ResearchProgressBanner({ stage }: { stage: 1 | 2 | 3 }) {
  const pct = stage === 1 ? 34 : stage === 2 ? 68 : 92;
  const heading =
    stage === 1
      ? "Collecting fresh 144-hour signals across live sources..."
      : stage === 2
      ? "Scoring & validating candidates above 5.0/10..."
      : "Drafting deep briefs & spoken teleprompter scripts...";

  return (
    <div className="progress-card" role="status" aria-live="polite">
      <ResearchScoutPeep size={112} className="peep-float" />
      <div>
        <div
          style={{
            fontFamily: '"Plus Jakarta Sans", sans-serif',
            fontWeight: 800,
            fontSize: "1.02rem",
            color: "var(--text-strong)",
          }}
        >
          {heading}
        </div>
        <div className="progress-track">
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
        <div className="progress-steps">
          <span className={stage >= 1 ? "progress-step-active" : ""}>1. Gathering live evidence</span>
          <span>·</span>
          <span className={stage >= 2 ? "progress-step-active" : ""}>2. Independent validation</span>
          <span>·</span>
          <span className={stage >= 3 ? "progress-step-active" : ""}>3. Writing creator scripts</span>
        </div>
      </div>
    </div>
  );
}
