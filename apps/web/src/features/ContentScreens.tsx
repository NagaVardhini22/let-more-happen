import React, { useEffect, useState } from "react";
import { RefreshCw, Bookmark, XCircle, Clapperboard, Upload, Sparkles, ExternalLink, CalendarPlus, Copy, Check, ArrowRight } from "lucide-react";
import { apiFetch, getCached, stateBadgeClass } from "../api/client";
import {
  EmptyStateCard,
  IdeaSparkPeep,
  PersonaStudioPeep,
  ProductionDirectorPeep,
  ResearchProgressBanner,
  ResearchScoutPeep,
  TrialExhaustedPeep,
} from "../components/Illustrations";
import { InteractiveHero, SkeletonFeed, SkeletonTableRows } from "../components/MotionPrimitives";
import { playUiSound } from "../lib/sound";

function isoDateOffset(daysOffset: number): string {
  const d = new Date();
  d.setDate(d.getDate() + daysOffset);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function makeIdempotencyKey(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function TodayPage({
  workspaceId,
  profileId,
  onOpenCalendar,
  onOpenPersona,
  credits,
  isOwner,
  onCreditsChange,
  refreshing,
  refreshStage,
  refreshMsg,
  setRefreshMsg,
  exhaustedMsg,
  setExhaustedMsg,
  refreshTick,
  onTriggerRefresh,
}: {
  workspaceId: string;
  profileId: string;
  onOpenCalendar?: () => void;
  onOpenPersona?: () => void;
  credits?: any;
  isOwner?: boolean;
  onCreditsChange?: (credits: any) => void;
  refreshing: boolean;
  refreshStage: 1 | 2 | 3;
  refreshMsg: string;
  setRefreshMsg: (msg: string) => void;
  exhaustedMsg: string;
  setExhaustedMsg: (msg: string) => void;
  refreshTick: number;
  onTriggerRefresh: () => void;
}) {
  const todayUrl = `/workspaces/${workspaceId}/profiles/${profileId}/today`;
  const prodUrl = `/workspaces/${workspaceId}/profiles/${profileId}/production`;
  const cachedToday = getCached<any>(todayUrl);
  const cachedProd = getCached<any[]>(prodUrl);

  const [data, setData] = useState<any>(() => cachedToday ?? null);
  const [initialLoading, setInitialLoading] = useState<boolean>(() => !cachedToday);
  const [demoLoading, setDemoLoading] = useState(false);
  const loading = refreshing || demoLoading;
  const [activeBrief, setActiveBrief] = useState<any>(null);
  const [activeBriefCandidateId, setActiveBriefCandidateId] = useState<string | null>(null);
  const [copiedBrief, setCopiedBrief] = useState(false);
  const [generatingScript, setGeneratingScript] = useState(false);
  const [schedulingId, setSchedulingId] = useState<string | null>(null);
  const [scheduleDate, setScheduleDate] = useState<string>(() => isoDateOffset(0));
  const [scheduledMap, setScheduledMap] = useState<Record<string, string>>(() => {
    const sm: Record<string, string> = {};
    for (const p of cachedProd || []) {
      if (p.candidate_id && p.planned_date) sm[p.candidate_id] = p.planned_date;
    }
    return sm;
  });

  const isExhausted = !isOwner && credits && !credits.unlimited && (credits.credits_remaining ?? 0) <= 0;
  const exhaustedBannerText =
    exhaustedMsg ||
    `You've used all ${credits?.credits_allocated ?? 5} of your free trial credits. Thank you for exploring our platform! Contact us to request additional access.`;

  async function load() {
    try {
      const [res, prod] = await Promise.all([apiFetch(todayUrl), apiFetch<any[]>(prodUrl)]);
      setData(res);
      const sm: Record<string, string> = {};
      for (const p of prod || []) {
        if (p.candidate_id && p.planned_date) sm[p.candidate_id] = p.planned_date;
      }
      setScheduledMap(sm);
    } finally {
      setInitialLoading(false);
    }
  }

  useEffect(() => {
    const hit = getCached<any>(todayUrl);
    if (hit) {
      setData(hit);
      setInitialLoading(false);
    } else {
      setInitialLoading(true);
    }
    load();
  }, [workspaceId, profileId, refreshTick]);

  function handleRefresh() {
    onTriggerRefresh();
  }

  async function handleDemoSeed() {
    setDemoLoading(true);
    try {
      await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/demo-seed`, { method: "POST" });
      await load();
    } finally {
      setDemoLoading(false);
    }
  }

  async function sendFeedback(candidateId: string, action: string) {
    await apiFetch(`/workspaces/${workspaceId}/candidates/${candidateId}/feedback`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
    await load();
  }

  async function moveToProduction(item: any) {
    await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/production`, {
      method: "POST",
      body: JSON.stringify({
        candidate_id: item.candidate_id,
        brief_id: item.brief_id,
        title: item.title,
        state: "scripting",
      }),
    });
    setRefreshMsg(`Moved "${item.title}" to Production board.`);
  }

  async function scheduleTopicToDate(item: any, targetDate: string) {
    await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/production`, {
      method: "POST",
      body: JSON.stringify({
        candidate_id: item.candidate_id,
        brief_id: item.brief_id,
        title: item.title,
        state: "scheduled",
        planned_date: targetDate,
      }),
    });
    setScheduledMap((prev) => ({ ...prev, [item.candidate_id]: targetDate }));
    setSchedulingId(null);
    playUiSound("success");
    setRefreshMsg(`Scheduled "${item.title}" onto your Content Calendar for ${targetDate}.`);
  }

  async function openBrief(candidateId: string, briefId: string | null) {
    if (activeBriefCandidateId === candidateId) {
      setActiveBriefCandidateId(null);
      setActiveBrief(null);
      return;
    }
    setActiveBriefCandidateId(candidateId);
    if (briefId) {
      const b = await apiFetch(`/workspaces/${workspaceId}/briefs/${briefId}`);
      setActiveBrief(b);
    } else {
      await regenerateScript(candidateId, "60 seconds", "Instagram Reel");
    }
  }

  async function regenerateScript(candidateId: string, durationLabel: string, platform: string) {
    setGeneratingScript(true);
    setActiveBriefCandidateId(candidateId);
    setExhaustedMsg("");
    try {
      const b = await apiFetch(`/workspaces/${workspaceId}/candidates/${candidateId}/briefs`, {
        method: "POST",
        headers: { "X-Idempotency-Key": makeIdempotencyKey("brief") },
        body: JSON.stringify({ duration_label: durationLabel, platform }),
      });
      if (b.credits && onCreditsChange) onCreditsChange(b.credits);
      setActiveBrief(b);
      setRefreshMsg(`Generated fresh ${durationLabel} (${platform}) deep summary & spoken script!`);
    } catch (e: any) {
      if (e?.status === 402) {
        setExhaustedMsg(e.message);
        if (onCreditsChange && credits) {
          onCreditsChange({ ...credits, credits_remaining: 0 });
        }
      } else {
        setRefreshMsg(`Script generation error: ${e.message}`);
      }
    } finally {
      setGeneratingScript(false);
    }
  }

  function copySpokenScript(text: string) {
    navigator.clipboard.writeText(text);
    setCopiedBrief(true);
    setTimeout(() => setCopiedBrief(false), 2000);
  }

  const needsPersonaSetup = data?.state === "interview_incomplete";

  return (
    <div>
      <InteractiveHero variant="butter">
        <div>
          <span className="editorial-eyebrow">Today · Content Intelligence</span>
          <h1>What’s actually worth talking about today</h1>
          <div className="subtitle" style={{ maxWidth: 600 }}>
            Fresh topics from the last 6 days · Only high-signal stories scoring above 5.0/10 make the cut.
          </div>
          <div className="row" style={{ marginTop: 14 }}>
            {needsPersonaSetup && onOpenPersona ? (
              <button className="btn btn-primary" onClick={onOpenPersona}>
                Step 1: Set Up Persona <ArrowRight size={15} />
              </button>
            ) : (
              <button className="btn btn-primary" disabled={loading || isExhausted} onClick={handleRefresh}>
                <RefreshCw size={15} /> {loading ? "Collecting & Validating..." : "Refresh Now"}
              </button>
            )}
            <button className="btn" disabled={loading} onClick={handleDemoSeed}>
              <Sparkles size={15} /> Preview Sample Topics
            </button>
          </div>
        </div>
        <div className="editorial-hero-art">
          <IdeaSparkPeep size={154} className="peep-float" />
        </div>
      </InteractiveHero>

      {loading && <ResearchProgressBanner stage={refreshStage} />}

      {(isExhausted || exhaustedMsg) && (
        <div className="card exhausted-card">
          <TrialExhaustedPeep size={112} />
          <div>
            <h3 style={{ margin: "0 0 6px", color: "var(--danger)" }}>Free Trial Credits Exhausted</h3>
            <p style={{ margin: "0 0 6px", fontSize: "0.92rem" }}>{exhaustedBannerText}</p>
            <div className="subtitle">
              All of your previously generated topics, spoken scripts, calendar plans, and saved records remain fully accessible.
            </div>
          </div>
        </div>
      )}

      {refreshMsg && <div className="banner">{refreshMsg}</div>}

      {data?.is_synthetic && (
        <div className="banner banner-warn">
          <strong>Isolated Demo Fixture Mode:</strong> These cards are synthetic examples.{" "}
          {isOwner ? (
            <>
              Connect your provider keys in <strong>Settings → API Keys</strong> and click <strong>Refresh Now</strong> for live recommendations.
            </>
          ) : (
            <>
              Click <strong>Refresh Now</strong> to generate live recommendations using your free trial credits.
            </>
          )}
        </div>
      )}

      {data?.coverage && (
        <div className="metric-strip">
          <div className="metric-tile">
            <div className="subtitle">Validated Picks Today</div>
            <div className="stat-value">{data.qualifying_count ?? 0} / 10</div>
          </div>
          <div className="metric-tile">
            <div className="subtitle">Scheduled on Calendar</div>
            <div className="stat-value text-indigo">{Object.keys(scheduledMap).length}</div>
          </div>
          <div className="metric-tile">
            <div className="subtitle">Active Live Sources</div>
            <div className="stat-value text-success">{(data.coverage.active || []).length}</div>
          </div>
          <div className="metric-tile">
            <div className="subtitle">Discovery Window</div>
            <div className="stat-value text-warning">144h</div>
          </div>
        </div>
      )}

      {data?.shortage_note && (
        <div className="section-status-bar">
          <span>{data.shortage_note}</span>
          <span className="mono" style={{ fontSize: "0.75rem" }}>Editorial score · not viral probability</span>
        </div>
      )}

      {initialLoading ? (
        <SkeletonFeed count={2} />
      ) : !data?.items?.length ? (
        data?.state === "interview_incomplete" ? (
          <div className="card" style={{ padding: "24px 20px" }}>
            <div style={{ textAlign: "center", maxWidth: 520, margin: "0 auto" }}>
              <PersonaStudioPeep size={124} />
              <h2 style={{ margin: "12px 0 6px", fontSize: "1.24rem" }}>Welcome! Get your first topics in 3 quick steps</h2>
              <p className="subtitle" style={{ margin: "0 0 16px" }}>
                Takes under 30 seconds. Smart defaults are already filled in — just review your niche and language.
              </p>
              <div className="row" style={{ justifyContent: "center" }}>
                {onOpenPersona && (
                  <button className="btn btn-primary" onClick={onOpenPersona}>
                    Step 1: Set Up Persona <ArrowRight size={15} />
                  </button>
                )}
                <button className="btn" disabled={loading} onClick={handleDemoSeed}>
                  <Sparkles size={15} /> Preview Sample Topics
                </button>
              </div>
            </div>
            <div className="quick-start-grid">
              <div className="quick-start-step">
                <div className="topic-insight-label" style={{ color: "var(--indigo)" }}>Step 1</div>
                <div style={{ fontWeight: 700, fontSize: "0.9rem", marginBottom: 3 }}>Approve Your Persona</div>
                <div className="subtitle" style={{ fontSize: "0.8rem", marginTop: 0 }}>
                  Pick your niche, spoken language (English, Tinglish, Hinglish, etc.) &amp; pillars.
                </div>
              </div>
              <div className="quick-start-step">
                <div className="topic-insight-label" style={{ color: "var(--indigo)" }}>Step 2</div>
                <div style={{ fontWeight: 700, fontSize: "0.9rem", marginBottom: 3 }}>Click Refresh Now</div>
                <div className="subtitle" style={{ fontSize: "0.8rem", marginTop: 0 }}>
                  We scan fresh 6-day news, papers &amp; discussions and score every story.
                </div>
              </div>
              <div className="quick-start-step">
                <div className="topic-insight-label" style={{ color: "var(--indigo)" }}>Step 3</div>
                <div style={{ fontWeight: 700, fontSize: "0.9rem", marginBottom: 3 }}>Open Scripts &amp; Schedule</div>
                <div className="subtitle" style={{ fontSize: "0.8rem", marginTop: 0 }}>
                  Read teleprompter-ready scripts in your voice and schedule onto your calendar.
                </div>
              </div>
            </div>
          </div>
        ) : (
          <EmptyStateCard
            illustration={<IdeaSparkPeep size={144} />}
            title="No validated picks on the board yet"
            description={data?.message || "Click Refresh Now to scan fresh 144-hour signals and surface high-scoring stories worth filming."}
            action={
              <button className="btn btn-primary" disabled={loading || isExhausted} onClick={handleRefresh}>
                <RefreshCw size={15} /> Run Live Research Now
              </button>
            }
          />
        )
      ) : (
        data.items.map((item: any, idx: number) => {
          const isExpanded = activeBriefCandidateId === item.candidate_id;
          return (
            <div
              className={`card topic-card card-stagger ${item.rank <= 3 ? "topic-card-top3" : ""}`}
              style={{ animationDelay: `${Math.min(idx, 5) * 55}ms` }}
              key={item.candidate_id}
            >
              <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
                <div className="row" style={{ gap: 7 }}>
                  <span className={item.rank <= 3 ? "badge badge-gold" : "badge badge-active"}>
                    {item.rank <= 3 ? `★ Top ${item.rank} Pick Today` : `#${item.rank}`}
                  </span>
                  <span className="badge">{item.pillar_id.replace(/_/g, " ")}</span>
                  {item.lane === "early_signal" && <span className="badge badge-warn">Early Signal</span>}
                </div>
                <div className="row" style={{ gap: 7 }}>
                  <span className="badge">Reliability {item.reliability}/10</span>
                  <span className="score-pill">{item.score_display} / 10</span>
                </div>
              </div>

              <h3 style={{ margin: "2px 0 10px", fontSize: "1.24rem", lineHeight: 1.32 }}>{item.title}</h3>

              <div className="topic-insights-grid">
                <div className="topic-insight-box">
                  <div className="topic-insight-label">Why Now</div>
                  <div style={{ color: "var(--text)" }}>{item.why_now}</div>
                </div>
                <div className="topic-insight-box">
                  <div className="topic-insight-label">Recommended Angle</div>
                  <div style={{ color: "var(--text-strong)" }}>{item.recommended_angle}</div>
                </div>
              </div>

              {item.hook_preview && (
                <div className="hook-quote-box">
                  <div className="topic-insight-label" style={{ color: "var(--indigo)" }}>Hook Preview</div>
                  <div>“{item.hook_preview}”</div>
                </div>
              )}

              <div className="subtitle" style={{ marginBottom: 14, fontSize: "0.82rem" }}>
                <strong>Primary Evidence ({item.evidence_count}):</strong>{" "}
                {(item.evidence || []).map((ev: any) => (
                  <a key={ev.id} href={ev.canonical_url} target="_blank" rel="noreferrer" style={{ marginRight: 12 }}>
                    [{ev.provider}] {ev.author} <ExternalLink size={12} />
                  </a>
                ))}
              </div>
              <div className="topic-actions">
                <button className="btn btn-primary" onClick={() => openBrief(item.candidate_id, item.brief_id)}>
                  {isExpanded ? "Hide Brief & Script" : "Open Deep Brief & Script"}
                </button>
                <button
                  className="btn btn-gold"
                  onClick={() => {
                    setSchedulingId(schedulingId === item.candidate_id ? null : item.candidate_id);
                    setScheduleDate(scheduledMap[item.candidate_id] || isoDateOffset(0));
                  }}
                >
                  <CalendarPlus size={14} />{" "}
                  {scheduledMap[item.candidate_id] ? `Scheduled: ${scheduledMap[item.candidate_id]}` : "Schedule to Calendar"}
                </button>
                <button className="btn" onClick={() => moveToProduction(item)}>
                  <Clapperboard size={14} /> Production
                </button>
                <button className="btn" onClick={() => sendFeedback(item.candidate_id, item.is_saved ? "unsave" : "save")}>
                  <Bookmark size={14} /> {item.is_saved ? "Saved" : "Save"}
                </button>
                <button className="btn btn-danger" onClick={() => sendFeedback(item.candidate_id, "dismiss")}>
                  <XCircle size={14} /> Dismiss
                </button>
              </div>

              {schedulingId === item.candidate_id && (
                <div className="schedule-popover">
                  <div style={{ fontWeight: 600, fontSize: "0.86rem", marginBottom: 8 }}>
                    Attach this topic to your Content Calendar:
                  </div>
                  <div className="row" style={{ marginBottom: 8 }}>
                    <button className="btn" onClick={() => scheduleTopicToDate(item, isoDateOffset(0))}>
                      Today ({isoDateOffset(0)})
                    </button>
                    <button className="btn" onClick={() => scheduleTopicToDate(item, isoDateOffset(1))}>
                      Tomorrow ({isoDateOffset(1)})
                    </button>
                    <button className="btn" onClick={() => scheduleTopicToDate(item, isoDateOffset(2))}>
                      +2 Days ({isoDateOffset(2)})
                    </button>
                    <button className="btn" onClick={() => scheduleTopicToDate(item, isoDateOffset(7))}>
                      Next Week ({isoDateOffset(7)})
                    </button>
                  </div>
                  <div className="row">
                    <input
                      type="date"
                      className="input"
                      style={{ maxWidth: 180 }}
                      value={scheduleDate}
                      onChange={(e) => setScheduleDate(e.target.value)}
                    />
                    <button className="btn btn-primary" onClick={() => scheduleTopicToDate(item, scheduleDate)}>
                      Confirm Date
                    </button>
                    {onOpenCalendar && (
                      <button className="btn" onClick={onOpenCalendar}>
                        View Calendar
                      </button>
                    )}
                    <button className="btn" onClick={() => setSchedulingId(null)}>
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {isExpanded && (
                <div className="inline-brief-drawer">
                  {generatingScript && !activeBrief ? (
                    <div className="subtitle">Generating deep summary, misconception check, and spoken script...</div>
                  ) : activeBrief ? (
                    <>
                      <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
                        <div>
                          <h3 style={{ margin: 0 }}>
                            Deep Brief &amp; Teleprompter Script ({activeBrief.duration_label || "60 seconds"} · {activeBrief.platform || "Instagram Reel"})
                          </h3>
                          <div className="subtitle">
                            {activeBrief.spoken_language} / {activeBrief.written_script} · Revision v{activeBrief.revision}
                          </div>
                        </div>
                        <button className="btn" onClick={() => { setActiveBriefCandidateId(null); setActiveBrief(null); }}>
                          Close
                        </button>
                      </div>

                      <div className="banner" style={{ marginBottom: 12 }}>
                        <div style={{ fontWeight: 600, marginBottom: 6 }}>Switch Format / Duration (Regenerate in Your Persona Style):</div>
                        <div className="row">
                          {[
                            { dur: "30 seconds", plat: "Instagram Reel / Short" },
                            { dur: "60 seconds", plat: "Instagram Reel" },
                            { dur: "3 minutes", plat: "LinkedIn / YouTube Video" },
                            { dur: "10 minutes", plat: "YouTube Deep Dive" },
                          ].map((opt) => (
                            <button
                              key={opt.dur}
                              className="btn"
                              disabled={generatingScript || isExhausted}
                              onClick={() => regenerateScript(item.candidate_id, opt.dur, opt.plat)}
                            >
                              {generatingScript ? "Writing..." : `${opt.dur} (${opt.plat})`}
                            </button>
                          ))}
                        </div>
                      </div>

                      {activeBrief.deep_summary?.length > 0 && (
                        <div style={{ marginBottom: 14 }}>
                          <strong>Deep Research Summary (Below the Surface):</strong>
                          <ul>
                            {activeBrief.deep_summary.map((pt: string, i: number) => <li key={i}>{pt}</li>)}
                          </ul>
                        </div>
                      )}

                      {activeBrief.misconceptions_to_avoid?.length > 0 && (
                        <div className="banner banner-warn" style={{ marginBottom: 14 }}>
                          <strong>Misconceptions &amp; Surface-Level Fluff to Avoid:</strong>
                          <ul style={{ margin: "6px 0 0" }}>
                            {activeBrief.misconceptions_to_avoid.map((m: string, i: number) => <li key={i}>{m}</li>)}
                          </ul>
                        </div>
                      )}

                      <p><strong>Selected Hook:</strong> {activeBrief.selected_hook}</p>

                      {activeBrief.spoken_script && (
                        <div style={{ marginBottom: 14 }}>
                          <div className="row" style={{ justifyContent: "space-between" }}>
                            <strong>Ready-to-Speak Teleprompter Script ({activeBrief.duration_label || "60 seconds"}):</strong>
                            <button className="btn" onClick={() => copySpokenScript(activeBrief.spoken_script)}>
                              {copiedBrief ? <><Check size={14} /> Copied!</> : <><Copy size={14} /> Copy Script</>}
                            </button>
                          </div>
                          <div className="teleprompter-box">{activeBrief.spoken_script}</div>
                        </div>
                      )}

                      <strong>Beat-by-Beat Outline:</strong>
                      <ul>
                        {(activeBrief.outline || []).map((line: string, i: number) => <li key={i}>{line}</li>)}
                      </ul>
                      <strong>Visual / B-Roll Ideas:</strong>
                      <ul>
                        {(activeBrief.visual_ideas || []).map((v: string, i: number) => <li key={i}>{v}</li>)}
                      </ul>
                      <p><strong>CTA:</strong> {activeBrief.cta}</p>
                      <p className="subtitle"><strong>Fact-Check Before Recording:</strong> {(activeBrief.claims_to_verify || []).join(" · ")}</p>
                    </>
                  ) : null}
                </div>
              )}
            </div>
          );
        })
      )}
    </div>
  );
}

const REGION_OPTIONS = [
  { code: "IN", label: "India (IN)" },
  { code: "US", label: "USA (US)" },
  { code: "GB", label: "UK (GB)" },
  { code: "AE", label: "UAE (AE)" },
  { code: "SG", label: "Singapore (SG)" },
  { code: "CA", label: "Canada (CA)" },
  { code: "AU", label: "Australia (AU)" },
  { code: "GLOBAL", label: "Global" },
];

const LANGUAGE_OPTIONS = [
  { code: "te-IN", label: "Telugu (te-IN)" },
  { code: "en", label: "English (en)" },
  { code: "hi-IN", label: "Hindi (hi-IN)" },
  { code: "ta-IN", label: "Tamil (ta-IN)" },
  { code: "kn-IN", label: "Kannada (kn-IN)" },
  { code: "ml-IN", label: "Malayalam (ml-IN)" },
  { code: "mr-IN", label: "Marathi (mr-IN)" },
];

const PILLAR_OPTIONS = [
  "ai_hardware",
  "ai_tools",
  "ai_business",
  "tech_news",
  "coding_builders",
  "startups",
  "creator_economy",
  "productivity",
  "gadgets_reviews",
];

export function PersonaAndImportPage({
  workspaceId,
  profileId,
  onGoToToday,
}: {
  workspaceId: string;
  profileId: string;
  onGoToToday?: () => void;
}) {
  const verUrl = `/workspaces/${workspaceId}/profiles/${profileId}/persona/versions`;
  const obUrl = `/workspaces/${workspaceId}/profiles/${profileId}/onboarding`;
  const cachedVers = getCached<any[]>(verUrl) || [];
  const cachedCfg = cachedVers[0]?.config;

  const [versions, setVersions] = useState<any[]>(() => cachedVers);
  const [positioning, setPositioning] = useState<string>(() => cachedCfg?.desired_positioning || "Explain AI and hardware through accessible stories");
  const [selectedRegions, setSelectedRegions] = useState<string[]>(() => (Array.isArray(cachedCfg?.audience?.regions) && cachedCfg.audience.regions.length ? cachedCfg.audience.regions : ["IN"]));
  const [customRegion, setCustomRegion] = useState("");
  const [selectedLanguages, setSelectedLanguages] = useState<string[]>(() => (Array.isArray(cachedCfg?.audience?.languages) && cachedCfg.audience.languages.length ? cachedCfg.audience.languages : ["te-IN", "en"]));
  const [customLanguage, setCustomLanguage] = useState("");
  const [writtenStyle, setWrittenStyle] = useState<string>(() => cachedCfg?.output?.written_style || "Tinglish");
  const [selectedPillars, setSelectedPillars] = useState<string[]>(() => (Array.isArray(cachedCfg?.pillars) && cachedCfg.pillars.length ? cachedCfg.pillars.map((p: any) => p.id) : ["ai_hardware", "ai_tools", "ai_business"]));
  const [customPillar, setCustomPillar] = useState("");
  const [exclusionsText, setExclusionsText] = useState<string>(() => (Array.isArray(cachedCfg?.exclusions) ? cachedCfg.exclusions.join(", ") : "unverified leaks presented as facts"));
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<any>(null);
  const [analysis, setAnalysis] = useState<any>(() => getCached<any>(obUrl)?.observed_account_findings ?? null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  function toggleItem(list: string[], value: string, setter: React.Dispatch<React.SetStateAction<string[]>>) {
    setter(list.includes(value) ? list.filter((x) => x !== value) : [...list, value]);
  }

  async function load() {
    const [v, ob] = await Promise.all([apiFetch<any[]>(verUrl), apiFetch<any>(obUrl)]);
    setVersions(v);
    if (v.length && v[0].config) {
      const c = v[0].config;
      if (c.desired_positioning) setPositioning(c.desired_positioning);
      if (Array.isArray(c.audience?.regions) && c.audience.regions.length) setSelectedRegions(c.audience.regions);
      if (Array.isArray(c.audience?.languages) && c.audience.languages.length) setSelectedLanguages(c.audience.languages);
      if (c.output?.written_style) setWrittenStyle(c.output.written_style);
      if (Array.isArray(c.pillars) && c.pillars.length) setSelectedPillars(c.pillars.map((p: any) => p.id));
      if (Array.isArray(c.exclusions)) setExclusionsText(c.exclusions.join(", "));
    }
    setAnalysis(ob.observed_account_findings);
  }

  useEffect(() => {
    load();
  }, [workspaceId, profileId]);

  async function approvePersona(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setErr("");
    setMsg("");
    try {
      const regions = selectedRegions.length ? selectedRegions : ["IN"];
      const langs = selectedLanguages.length ? selectedLanguages : ["en"];
      const pList = selectedPillars.length ? selectedPillars : ["ai_tools"];
      const weight = Number((1 / pList.length).toFixed(2));
      const res = await apiFetch<any>(`/workspaces/${workspaceId}/profiles/${profileId}/persona/approve`, {
        method: "POST",
        body: JSON.stringify({
          config: {
            desired_positioning: positioning.trim(),
            audience: { regions, languages: langs, level: "curious_beginner" },
            output: {
              spoken_language: langs[0],
              written_style: writtenStyle,
              script: writtenStyle.toLowerCase().includes("script") || writtenStyle.toLowerCase().includes("devanagari") ? "Native" : "Latin",
              duration_seconds: [45, 75],
            },
            pillars: pList.map((id) => ({ id, weight })),
            voice: { tone: ["curious", "direct", "story_driven"], avoid: ["generic hype"] },
            exclusions: exclusionsText.split(",").map((s) => s.trim()).filter(Boolean),
          },
        }),
      });
      playUiSound("success");
      setMsg(`Persona v${res.version} approved and saved! Your search queries are ready for live research.`);
      await load();
    } catch (error: any) {
      setErr(`Could not approve persona: ${error.message}`);
    } finally {
      setSaving(false);
    }
  }

  async function handleFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setErr("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/imports/instagram/preview`, {
        method: "POST",
        body: fd,
      });
      setPreview(res);
    } catch (error: any) {
      setErr(`Upload error: ${error.message}`);
    }
  }

  async function commitImport() {
    if (!preview?.preview?.length) return;
    const res = await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/imports/instagram/commit`, {
      method: "POST",
      body: JSON.stringify({ rows: preview.preview }),
    });
    setAnalysis(res.analysis);
    setPreview(null);
    setMsg(`Imported ${res.inserted} Instagram posts! Observed baselines & forecast updated.`);
  }

  return (
    <div>
      <InteractiveHero variant="lilac">
        <div>
          <span className="editorial-eyebrow">Guided Creator Setup</span>
          <h1>Persona &amp; Instagram Data Import</h1>
          <div className="subtitle" style={{ maxWidth: 600 }}>
            Shape your voice, audience regions, spoken language, and pillars so research and scripts match your exact style. Instagram CSV import is optional and can be added anytime.
          </div>
        </div>
        <div className="editorial-hero-art">
          <PersonaStudioPeep size={150} className="peep-float" />
        </div>
      </InteractiveHero>

      <div className="stepper-bar">
        <div className={`stepper-step ${positioning.trim() ? "active" : ""}`}>
          <span className="stepper-num">1</span>
          <div>
            <div style={{ fontWeight: 700, fontSize: "0.84rem" }}>Positioning &amp; Audience</div>
            <div className="subtitle" style={{ fontSize: "0.75rem", marginTop: 0 }}>{selectedRegions.join(", ")} · {selectedLanguages.join(", ")}</div>
          </div>
        </div>
        <div className={`stepper-step ${selectedPillars.length >= 2 ? "active" : ""}`}>
          <span className="stepper-num">2</span>
          <div>
            <div style={{ fontWeight: 700, fontSize: "0.84rem" }}>Voice &amp; Pillars</div>
            <div className="subtitle" style={{ fontSize: "0.75rem", marginTop: 0 }}>{writtenStyle} · {selectedPillars.length} pillars</div>
          </div>
        </div>
        <div className={`stepper-step ${versions.length > 0 ? "active" : ""}`}>
          <span className="stepper-num">3</span>
          <div>
            <div style={{ fontWeight: 700, fontSize: "0.84rem" }}>Approved &amp; Ready</div>
            <div className="subtitle" style={{ fontSize: "0.75rem", marginTop: 0 }}>
              {versions.length > 0 ? `Active Persona v${versions[0].version}` : "Click Approve below"}
            </div>
          </div>
        </div>
      </div>

      {err && <div className="banner banner-warn">{err}</div>}
      {msg && (
        <div className="banner row" style={{ justifyContent: "space-between" }}>
          <span>{msg}</span>
          {onGoToToday && (
            <button className="btn btn-primary" onClick={onGoToToday}>
              Go to Today &amp; Run Refresh →
            </button>
          )}
        </div>
      )}

      <div className="grid-2">
        <form className="card" onSubmit={approvePersona}>
          <h2>Creator Persona Configuration</h2>
          <div className="field">
            <label>Desired Positioning</label>
            <input className="input" value={positioning} onChange={(e) => setPositioning(e.target.value)} required />
          </div>

          <div className="field">
            <label>Audience Regions (select one or more)</label>
            <div className="row" style={{ marginBottom: 8 }}>
              {Array.from(new Set([...REGION_OPTIONS.map((r) => r.code), ...selectedRegions])).map((code) => {
                const label = REGION_OPTIONS.find((r) => r.code === code)?.label || code;
                const active = selectedRegions.includes(code);
                return (
                  <button
                    type="button"
                    key={code}
                    className={`btn ${active ? "btn-primary" : ""}`}
                    style={{ padding: "5px 10px", fontSize: "0.8rem" }}
                    onClick={() => toggleItem(selectedRegions, code, setSelectedRegions)}
                  >
                    {active ? "✓ " : "+ "}
                    {label}
                  </button>
                );
              })}
            </div>
            <div className="row">
              <input
                className="input"
                style={{ maxWidth: 200 }}
                placeholder="Add custom region (e.g. DE)"
                value={customRegion}
                onChange={(e) => setCustomRegion(e.target.value)}
              />
              <button
                type="button"
                className="btn"
                onClick={() => {
                  const val = customRegion.trim().toUpperCase();
                  if (val && !selectedRegions.includes(val)) setSelectedRegions([...selectedRegions, val]);
                  setCustomRegion("");
                }}
              >
                Add Region
              </button>
            </div>
          </div>

          <div className="field">
            <label>Spoken Languages (select one or more — first selected is primary)</label>
            <div className="row" style={{ marginBottom: 8 }}>
              {Array.from(new Set([...LANGUAGE_OPTIONS.map((l) => l.code), ...selectedLanguages])).map((code) => {
                const label = LANGUAGE_OPTIONS.find((l) => l.code === code)?.label || code;
                const active = selectedLanguages.includes(code);
                return (
                  <button
                    type="button"
                    key={code}
                    className={`btn ${active ? "btn-primary" : ""}`}
                    style={{ padding: "5px 10px", fontSize: "0.8rem" }}
                    onClick={() => toggleItem(selectedLanguages, code, setSelectedLanguages)}
                  >
                    {active ? "✓ " : "+ "}
                    {label}
                  </button>
                );
              })}
            </div>
            <div className="row">
              <input
                className="input"
                style={{ maxWidth: 220 }}
                placeholder="Add custom language (e.g. es)"
                value={customLanguage}
                onChange={(e) => setCustomLanguage(e.target.value)}
              />
              <button
                type="button"
                className="btn"
                onClick={() => {
                  const val = customLanguage.trim();
                  if (val && !selectedLanguages.includes(val)) setSelectedLanguages([...selectedLanguages, val]);
                  setCustomLanguage("");
                }}
              >
                Add Language
              </button>
            </div>
          </div>

          <div className="field">
            <label>Written Script / Style</label>
            <select className="input" value={writtenStyle} onChange={(e) => setWrittenStyle(e.target.value)}>
              <option value="Tinglish">Tinglish (Telugu spoken, written in Latin/English letters)</option>
              <option value="English">English (Latin letters)</option>
              <option value="Hinglish">Hinglish (Hindi spoken, written in Latin/English letters)</option>
              <option value="Tanglish">Tanglish (Tamil spoken, written in Latin/English letters)</option>
              <option value="Telugu Script">Telugu Script (Native Unicode)</option>
              <option value="Hindi Devanagari">Hindi (Devanagari)</option>
            </select>
          </div>

          <div className="field">
            <label>Content Pillars (select 2–5 pillars)</label>
            <div className="row" style={{ marginBottom: 8 }}>
              {Array.from(new Set([...PILLAR_OPTIONS, ...selectedPillars])).map((pid) => {
                const active = selectedPillars.includes(pid);
                return (
                  <button
                    type="button"
                    key={pid}
                    className={`btn ${active ? "btn-primary" : ""}`}
                    style={{ padding: "5px 10px", fontSize: "0.8rem" }}
                    onClick={() => toggleItem(selectedPillars, pid, setSelectedPillars)}
                  >
                    {active ? "✓ " : "+ "}
                    {pid.replace(/_/g, " ")}
                  </button>
                );
              })}
            </div>
            <div className="row">
              <input
                className="input"
                style={{ maxWidth: 220 }}
                placeholder="Add custom pillar..."
                value={customPillar}
                onChange={(e) => setCustomPillar(e.target.value)}
              />
              <button
                type="button"
                className="btn"
                onClick={() => {
                  const val = customPillar.trim().toLowerCase().replace(/\s+/g, "_");
                  if (val && !selectedPillars.includes(val)) setSelectedPillars([...selectedPillars, val]);
                  setCustomPillar("");
                }}
              >
                Add Pillar
              </button>
            </div>
          </div>

          <div className="field">
            <label>Exclusions / Boundaries (comma-separated)</label>
            <input className="input" value={exclusionsText} onChange={(e) => setExclusionsText(e.target.value)} />
          </div>

          <button className="btn btn-primary" type="submit" disabled={saving}>
            {saving ? "Saving & Approving..." : "Approve Persona & Save New Version"}
          </button>
          {versions.length > 0 && (
            <div className="subtitle" style={{ marginTop: 10 }}>
              Active version: <strong>v{versions[0].version}</strong> ({versions.length} total versions)
            </div>
          )}
        </form>

        <div className="card">
          <h2>Manual Instagram Export Upload (Optional)</h2>
          <p className="subtitle">
            Waiting for Instagram to prepare your export? No problem—you can approve your Persona and run live research right now, then upload your CSV/JSON here whenever Instagram sends it.
          </p>
          <div className="row" style={{ marginBottom: 12 }}>
            <a className="btn" href="/api/v1/imports/instagram-template" download>
              Download CSV Template
            </a>
            <label className="btn btn-primary" style={{ margin: 0, cursor: "pointer" }}>
              <Upload size={14} /> Upload CSV / JSON
              <input type="file" accept=".csv,.json" style={{ display: "none" }} onChange={handleFileUpload} />
            </label>
          </div>

          {preview && (
            <div className="banner">
              <strong>Preview ready:</strong> {preview.valid_count} valid rows found in {preview.filename}.{" "}
              <button className="btn btn-primary" style={{ marginLeft: 8 }} onClick={commitImport}>
                Commit Import
              </button>
            </div>
          )}

          {analysis && (
            <div style={{ marginTop: 12 }}>
              <div className="grid-2">
                <div className="card" style={{ marginBottom: 0 }}>
                  <div className="subtitle">Imported Posts</div>
                  <div className="stat-value">{analysis.post_count}</div>
                </div>
                <div className="card" style={{ marginBottom: 0 }}>
                  <div className="subtitle">Median Views</div>
                  <div className="stat-value">{analysis.median_views ?? "N/A"}</div>
                </div>
              </div>
              <p className="subtitle" style={{ marginTop: 10 }}>{analysis.uncertainty}</p>
              <p style={{ fontSize: "0.88rem" }}><strong>Forecast:</strong> {analysis.forecast_note}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function ResearchEvidencePage({
  workspaceId,
  profileId,
  onGoToToday,
}: {
  workspaceId: string;
  profileId: string;
  onGoToToday?: () => void;
}) {
  const evUrl = `/workspaces/${workspaceId}/profiles/${profileId}/evidence`;
  const landUrl = `/workspaces/${workspaceId}/profiles/${profileId}/landscape`;
  const cachedEv = getCached<any[]>(evUrl);

  const [items, setItems] = useState<any[]>(() => cachedEv ?? []);
  const [landscape, setLandscape] = useState<any>(() => getCached(landUrl) ?? null);
  const [initialLoading, setInitialLoading] = useState<boolean>(() => !cachedEv);

  useEffect(() => {
    const hit = getCached<any[]>(evUrl);
    if (hit) {
      setItems(hit);
      setInitialLoading(false);
    } else {
      setInitialLoading(true);
    }
    Promise.all([apiFetch<any[]>(evUrl), apiFetch(landUrl)])
      .then(([ev, land]) => {
        setItems(ev);
        setLandscape(land);
      })
      .finally(() => setInitialLoading(false));
  }, [workspaceId, profileId]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Research Evidence &amp; Creator Landscape</h1>
          <div className="subtitle">
            {landscape?.scope_disclaimer || "Live collected 144-hour evidence from connected sources."}
          </div>
        </div>
      </div>
      {initialLoading ? (
        <SkeletonTableRows rows={6} />
      ) : !items.length ? (
        <EmptyStateCard
          illustration={<ResearchScoutPeep size={140} />}
          title="No live evidence collected yet"
          description="Run a live refresh from Today to gather fresh 144-hour articles, discussions, and primary sources for your pillars."
          action={
            onGoToToday ? (
              <button className="btn btn-primary" onClick={onGoToToday}>
                Go to Today &amp; Refresh <ArrowRight size={15} />
              </button>
            ) : undefined
          }
        />
      ) : (
        <div className="card" style={{ overflowX: "auto" }}>
          <table className="table">
            <thead>
              <tr>
                <th>Source</th>
                <th>Author</th>
                <th>Title</th>
                <th>Policy</th>
                <th>144h Status</th>
                <th>Published</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => (
                <tr key={it.id}>
                  <td><span className="badge">{it.provider}</span></td>
                  <td>{it.author}</td>
                  <td>
                    <a href={it.canonical_url} target="_blank" rel="noreferrer">{it.title}</a>
                  </td>
                  <td><span className="badge">{it.use_policy}</span></td>
                  <td><span className={stateBadgeClass(it.eligible_144h ? "active" : "expired")}>{it.eligible_144h ? "Fresh" : "Expired"}</span></td>
                  <td>{it.published_at ? new Date(it.published_at).toLocaleString() : "Unknown"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function ProductionAndPerformancePage({ workspaceId, profileId }: { workspaceId: string; profileId: string }) {
  const prodUrl = `/workspaces/${workspaceId}/profiles/${profileId}/production`;
  const perfUrl = `/workspaces/${workspaceId}/profiles/${profileId}/performance`;
  const cachedProd = getCached<any[]>(prodUrl);

  const [prod, setProd] = useState<any[]>(() => cachedProd ?? []);
  const [perf, setPerf] = useState<any>(() => getCached(perfUrl) ?? null);
  const [initialLoading, setInitialLoading] = useState<boolean>(() => !cachedProd);
  const [newTitle, setNewTitle] = useState("");

  async function load() {
    try {
      const [pr, pf] = await Promise.all([apiFetch(prodUrl), apiFetch(perfUrl)]);
      setProd(pr);
      setPerf(pf);
    } finally {
      setInitialLoading(false);
    }
  }

  useEffect(() => {
    const hit = getCached<any[]>(prodUrl);
    if (hit) {
      setProd(hit);
      setInitialLoading(false);
    } else {
      setInitialLoading(true);
    }
    load();
  }, [workspaceId, profileId]);

  async function addItem(e: React.FormEvent) {
    e.preventDefault();
    if (!newTitle.trim()) return;
    await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/production`, {
      method: "POST",
      body: JSON.stringify({ title: newTitle.trim(), state: "scripting" }),
    });
    setNewTitle("");
    await load();
  }

  async function changeState(id: string, state: string) {
    await apiFetch(`/workspaces/${workspaceId}/production/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ state }),
    });
    await load();
  }

  const stageCounts = {
    scripting: prod.filter((p) => ["selected", "researching", "scripting"].includes(p.state)).length,
    recording: prod.filter((p) => ["ready_to_record", "editing"].includes(p.state)).length,
    scheduled: prod.filter((p) => p.state === "scheduled").length,
    published: prod.filter((p) => p.state === "published").length,
  };

  return (
    <div>
      <InteractiveHero variant="sage">
        <div>
          <span className="editorial-eyebrow">Studio Workflow</span>
          <h1>Production &amp; Performance Learning</h1>
          <div className="subtitle" style={{ maxWidth: 600 }}>
            Move stories smoothly from script to published video and track age-matched baselines against your real audience results.
          </div>
        </div>
        <div className="editorial-hero-art">
          <ProductionDirectorPeep size={150} className="peep-float" />
        </div>
      </InteractiveHero>

      <div className="metric-strip">
        <div className="metric-tile">
          <div className="subtitle">Scripting &amp; Prep</div>
          <div className="stat-value">{stageCounts.scripting}</div>
        </div>
        <div className="metric-tile">
          <div className="subtitle">Recording &amp; Editing</div>
          <div className="stat-value text-warning">{stageCounts.recording}</div>
        </div>
        <div className="metric-tile">
          <div className="subtitle">Scheduled</div>
          <div className="stat-value text-indigo">{stageCounts.scheduled}</div>
        </div>
        <div className="metric-tile">
          <div className="subtitle">Published</div>
          <div className="stat-value text-success">{stageCounts.published}</div>
        </div>
      </div>

      <div className="card">
        <h2 style={{ marginTop: 0 }}>Production Board</h2>
        <form className="row" onSubmit={addItem} style={{ marginBottom: 14 }}>
          <input
            className="input"
            style={{ maxWidth: 420 }}
            placeholder="Add new video/post to production..."
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
          />
          <button className="btn btn-primary" type="submit">Add Item</button>
        </form>
        {initialLoading ? (
          <SkeletonTableRows rows={3} />
        ) : !prod.length ? (
          <EmptyStateCard
            illustration={<ProductionDirectorPeep size={136} />}
            title="Your production board is clear"
            description="Move a validated pick from Today or add a new video idea above to start tracking your shoot pipeline."
          />
        ) : (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>State</th>
                  <th>Update Stage</th>
                </tr>
              </thead>
              <tbody>
                {prod.map((p) => (
                  <tr key={p.id}>
                    <td style={{ fontWeight: 600 }}>{p.title}</td>
                    <td><span className={stateBadgeClass(p.state)}>{p.state.replace(/_/g, " ")}</span></td>
                    <td>
                      <select className="input" style={{ minWidth: 150, maxWidth: 200 }} value={p.state} onChange={(e) => changeState(p.id, e.target.value)}>
                        {["selected", "researching", "scripting", "ready_to_record", "editing", "scheduled", "published", "paused"].map((s) => (
                          <option key={s} value={s}>{s.replace(/_/g, " ")}</option>
                        ))}
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {perf && (
        <div className="card">
          <h2>Published Posts &amp; Observed Baselines</h2>
          <p className="subtitle">{perf.analysis?.uncertainty}</p>
          <p>{perf.analysis?.forecast_note}</p>
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Title / Hook</th>
                  <th>Pillar</th>
                  <th>Format</th>
                  <th>Views</th>
                  <th>Saves</th>
                </tr>
              </thead>
              <tbody>
                {(perf.posts || []).map((p: any) => (
                  <tr key={p.id}>
                    <td>{new Date(p.published_at).toLocaleDateString()}</td>
                    <td>{p.title_or_hook}</td>
                    <td><span className="badge">{p.pillar_id}</span></td>
                    <td>{p.content_format}</td>
                    <td>{p.metrics?.views ?? "—"}</td>
                    <td>{p.metrics?.saves ?? "—"}</td>
                  </tr>
                ))}
                {!perf.posts?.length && <tr><td colSpan={6} className="subtitle">No published posts imported yet.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
