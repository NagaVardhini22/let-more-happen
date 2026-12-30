import React, { useEffect, useState } from "react";
import {
  Sparkles,
  Search,
  UserCheck,
  Clapperboard,
  DollarSign,
  Briefcase,
  Settings,
  ShieldCheck,
  LogOut,
  Calendar,
  Menu,
  X,
  Sun,
  Moon,
  Zap,
  Volume2,
  VolumeX,
  RefreshCw,
} from "lucide-react";
import { apiFetch, invalidateCache } from "./api/client";
import { SettingsProvidersPage } from "./features/SettingsProvidersPage";
import { AdminDashboardPage } from "./features/AdminDashboardPage";
import { PersonaAndImportPage, ProductionAndPerformancePage, ResearchEvidencePage, TodayPage } from "./features/ContentScreens";
import { DealsAndInvoicesPage, RevenueOverviewPage } from "./features/RevenueScreens";
import { CalendarPage } from "./features/CalendarPage";
import { CreatorWelcomePeep } from "./components/Illustrations";
import { ParallaxBackdrop } from "./components/ParallaxBackdrop";
import { PageTransition } from "./components/MotionPrimitives";
import { installGlobalButtonSound, isSoundEnabled, playUiSound, setSoundEnabled } from "./lib/sound";

type PageKey = "today" | "research" | "production" | "persona" | "revenue" | "deals" | "calendar" | "settings" | "admin";

export function App() {
  const [session, setSession] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [authMode, setAuthMode] = useState<"login" | "register">("register");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [workspaceName, setWorkspaceName] = useState("Let More Happen Studio");
  const [authErr, setAuthErr] = useState("");

  const [workspaceId, setWorkspaceId] = useState("");
  const [profiles, setProfiles] = useState<any[]>([]);
  const [profileId, setProfileId] = useState("");
  const [page, setPage] = useState<PageKey>("today");
  const [menuOpen, setMenuOpen] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem("cb_theme");
    return saved === "dark" ? "dark" : "light";
  });
  const [soundOn, setSoundOn] = useState<boolean>(() => isSoundEnabled());

  // Persisted global refresh state so switching tabs NEVER stops or loses an in-progress refresh
  const [refreshing, setRefreshing] = useState(false);
  const [refreshStage, setRefreshStage] = useState<1 | 2 | 3>(1);
  const [refreshMsg, setRefreshMsg] = useState("");
  const [exhaustedMsg, setExhaustedMsg] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    // Preload editorial illustrations silently so switching sections renders art on frame 0
    [
      "/illustrations/hero-creator-spark.jpg",
      "/illustrations/persona-headphones.jpg",
      "/illustrations/production-director.jpg",
      "/illustrations/research-scout.jpg",
      "/illustrations/trial-coffee-break.jpg",
    ].forEach((src) => {
      const img = new Image();
      img.src = src;
    });
    return installGlobalButtonSound();
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("cb_theme", theme);
  }, [theme]);

  function toggleTheme() {
    setTheme((t) => (t === "light" ? "dark" : "light"));
  }

  function toggleSound() {
    const next = !soundOn;
    setSoundOn(next);
    setSoundEnabled(next);
  }

  function go(next: PageKey) {
    if (next === page) {
      setMenuOpen(false);
      return;
    }
    setPage(next);
    setMenuOpen(false);
    // Instant scroll avoids vertical stutter fighting the newly mounted section height
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  async function loadSession() {
    setLoading(true);
    try {
      const s = await apiFetch<any>("/auth/session");
      setSession(s);
      if (s.workspaces?.length) {
        const wsId = s.workspaces[0].id;
        setWorkspaceId(wsId);
        const profs = await apiFetch<any[]>(`/workspaces/${wsId}/profiles`);
        setProfiles(profs);
        if (profs.length) setProfileId(profs[0].id);
      }
    } catch {
      setSession(null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadSession();
  }, []);

  async function handleAuth(e: React.FormEvent) {
    e.preventDefault();
    setAuthErr("");
    try {
      if (authMode === "register") {
        await apiFetch("/auth/register", {
          method: "POST",
          body: JSON.stringify({ email, password, full_name: fullName, workspace_name: workspaceName }),
        });
      } else {
        await apiFetch("/auth/login", {
          method: "POST",
          body: JSON.stringify({ email, password }),
        });
      }
      await loadSession();
    } catch (err: any) {
      setAuthErr(err.message);
    }
  }

  async function handleLogout() {
    await apiFetch("/auth/logout", { method: "POST" });
    invalidateCache();
    setSession(null);
  }

  async function toggleDemoMode(val: boolean) {
    await apiFetch(`/workspaces/${workspaceId}/settings/demo-mode`, {
      method: "PATCH",
      body: JSON.stringify({ demo_mode: val }),
    });
    await loadSession();
  }

  if (loading) {
    return (
      <>
        <ParallaxBackdrop />
        <div className="auth-wrap">
          <div style={{ textAlign: "center" }}>
            <CreatorWelcomePeep size={136} className="peep-float" />
            <div className="brand-title" style={{ justifyContent: "center", marginTop: 12 }}>
              Opening Let More Happen...
            </div>
            <div className="subtitle">Preparing your workspace &amp; creator studio</div>
          </div>
        </div>
      </>
    );
  }

  if (!session) {
    return (
      <>
        <ParallaxBackdrop />
        <div className="auth-wrap">
          <div className="auth-split page-transition-enter">
            <div className="auth-story-panel">
              <div>
                <div className="sidebar-header" style={{ marginBottom: 16 }}>
                  <div className="brand-title">
                    <span className="brand-dot"><Sparkles size={14} /></span> Let More Happen
                  </div>
                  <div className="sidebar-controls">
                    <button
                      type="button"
                      className="icon-btn"
                      data-sound="none"
                      onClick={toggleSound}
                      title={soundOn ? "Mute UI sounds" : "Enable UI sounds"}
                      aria-label="Toggle UI sounds"
                    >
                      {soundOn ? <Volume2 size={14} /> : <VolumeX size={14} />}
                    </button>
                    <button
                      type="button"
                      className="icon-btn"
                      data-sound="toggle"
                      onClick={toggleTheme}
                      title={theme === "light" ? "Switch to Dark Mode" : "Switch to Light Mode"}
                      aria-label="Toggle theme"
                    >
                      {theme === "light" ? <Moon size={14} /> : <Sun size={14} />}
                    </button>
                  </div>
                </div>
                <span className="editorial-eyebrow">Creator Intelligence &amp; Brand Revenue OS</span>
                <h1>Turn real-time signals into original stories &amp; predictable brand revenue.</h1>
                <p className="subtitle" style={{ color: "var(--ink-soft)", fontSize: "0.93rem", marginTop: 10 }}>
                  Fresh 144-hour research, independent scoring above 5.0/10, ready-to-speak scripts in your voice, and an audit-clean brand deal ledger — built for working creators.
                </p>
              </div>
              <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                <div className="row" style={{ gap: 6 }}>
                  <span className="badge" style={{ background: "var(--surface-solid)" }}>144h Fresh Research</span>
                  <span className="badge" style={{ background: "var(--surface-solid)" }}>5 Free AI Credits</span>
                </div>
                <CreatorWelcomePeep size={172} className="peep-float" />
              </div>
            </div>

            <form className="card auth-card" onSubmit={handleAuth}>
              <h2 style={{ margin: "0 0 4px", fontSize: "1.42rem" }}>
                {authMode === "register" ? "Start your studio" : "Welcome back"}
              </h2>
              <p className="subtitle" style={{ marginBottom: 18 }}>
                {authMode === "register"
                  ? "Create your workspace in seconds — includes 5 free AI trial credits."
                  : "Sign in to your Let More Happen workspace."}
              </p>
              {authErr && <div className="banner banner-warn">{authErr}</div>}

              {authMode === "register" && (
                <>
                  <div className="field">
                    <label>Your Name</label>
                    <input className="input" placeholder="e.g. Alex Rivera" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
                  </div>
                  <div className="field">
                    <label>Workspace Name</label>
                    <input className="input" value={workspaceName} onChange={(e) => setWorkspaceName(e.target.value)} required />
                  </div>
                </>
              )}
              <div className="field">
                <label>Email</label>
                <input className="input" type="email" placeholder="you@domain.com" value={email} onChange={(e) => setEmail(e.target.value)} required />
              </div>
              <div className="field">
                <label>Password (min 8 characters)</label>
                <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} />
              </div>
              <button
                className="btn btn-primary"
                style={{ width: "100%", justifyContent: "center", padding: "11px 16px" }}
                type="submit"
                onClick={() => playUiSound("click")}
              >
                {authMode === "register" ? "Create Workspace & Sign In" : "Sign In"}
              </button>
              <div style={{ marginTop: 14, textAlign: "center" }}>
                <button
                  type="button"
                  className="btn"
                  style={{ width: "100%", justifyContent: "center" }}
                  onClick={() => setAuthMode(authMode === "register" ? "login" : "register")}
                >
                  {authMode === "register" ? "Already have an account? Sign In" : "New here? Create a free workspace"}
                </button>
              </div>
            </form>
          </div>
        </div>
      </>
    );
  }

  const currentWs = (session.workspaces || []).find((w: any) => w.id === workspaceId);
  const isOwner = Boolean(session?.user?.is_owner);
  const credits = session?.credits || null;
  const effectivePage: PageKey = !isOwner && (page === "settings" || page === "admin") ? "today" : page;

  function handleCreditsChange(nextCredits: any) {
    if (!nextCredits) return;
    setSession((prev: any) => (prev ? { ...prev, credits: nextCredits } : prev));
  }

  async function handleGlobalRefresh() {
    if (!workspaceId || !profileId || refreshing) return;
    setRefreshing(true);
    setRefreshStage(1);
    setRefreshMsg("");
    setExhaustedMsg("");
    const key =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? `refresh-${crypto.randomUUID()}`
        : `refresh-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    const t1 = window.setTimeout(() => setRefreshStage(2), 5000);
    const t2 = window.setTimeout(() => setRefreshStage(3), 16000);
    try {
      const res = await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/refresh`, {
        method: "POST",
        headers: { "X-Idempotency-Key": key },
      });
      if (res.credits) handleCreditsChange(res.credits);
      playUiSound("success");
      setRefreshMsg(
        res.status === "completed"
          ? `Refresh complete: ${res.collected_items} fresh 144h items collected, ${res.qualified_count} topics passed >5.0 validation.`
          : res.status === "blocked"
          ? "Please approve your Persona first before running live research."
          : `Collected ${res.collected_items || 0} fresh 144h items. ${(res.degraded_reasons || []).join(" | ")}`
      );
      invalidateCache();
      setRefreshTick((n) => n + 1);
    } catch (e: any) {
      if (e?.status === 402) {
        setExhaustedMsg(e.message);
        if (credits) handleCreditsChange({ ...credits, credits_remaining: 0 });
      } else {
        setRefreshMsg(`Refresh error: ${e.message}`);
      }
    } finally {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
      setRefreshing(false);
    }
  }

  const remaining = credits?.credits_remaining ?? 0;
  const creditBadgeStyle: React.CSSProperties = isOwner
    ? {
        background: "var(--indigo-tint)",
        color: "var(--indigo)",
        border: "1px solid var(--border)",
      }
    : remaining <= 0
    ? {
        background: "rgba(166, 82, 82, 0.09)",
        color: "var(--danger)",
        border: "1px solid rgba(166, 82, 82, 0.28)",
      }
    : remaining === 1
    ? {
        background: "rgba(156, 122, 60, 0.09)",
        color: "var(--warning)",
        border: "1px solid rgba(156, 122, 60, 0.28)",
      }
    : {
        background: "var(--indigo-tint)",
        color: "var(--indigo)",
        border: "1px solid var(--border)",
      };

  return (
    <>
      <ParallaxBackdrop />
      <div className="layout">
        <header className="mobile-topbar">
          <div className="brand-title">
            <span className="brand-dot"><Sparkles size={14} /></span> Let More Happen
          </div>
          <div className="row" style={{ gap: 7, flexWrap: "nowrap" }}>
            <span
              style={{
                ...creditBadgeStyle,
                padding: "4px 9px",
                borderRadius: 999,
                fontSize: "0.71rem",
                fontWeight: 700,
                whiteSpace: "nowrap",
              }}
            >
              {isOwner ? "Owner" : `${remaining} credits`}
            </span>
            <button
              className="btn"
              style={{ padding: "6px 11px", minHeight: 34 }}
              onClick={() => setMenuOpen((o) => !o)}
              aria-label="Toggle Menu"
            >
              {menuOpen ? <X size={15} /> : <Menu size={15} />}
            </button>
          </div>
        </header>
        {menuOpen && <div className="sidebar-backdrop" onClick={() => setMenuOpen(false)} />}

        <aside className={`sidebar ${menuOpen ? "sidebar-open" : ""}`}>
          <div className="sidebar-header">
            <div className="brand-title">
              <span className="brand-dot"><Sparkles size={14} /></span> Let More Happen
            </div>
            <div className="sidebar-controls">
              <button
                className="icon-btn"
                data-sound="none"
                onClick={toggleSound}
                title={soundOn ? "Mute subtle UI clicks" : "Enable subtle UI clicks"}
                aria-label="Toggle UI sounds"
              >
                {soundOn ? <Volume2 size={14} /> : <VolumeX size={14} />}
              </button>
              <button
                className="icon-btn"
                data-sound="toggle"
                onClick={toggleTheme}
                title={theme === "light" ? "Switch to Dark Mode" : "Switch to Light Mode"}
                aria-label="Toggle theme"
              >
                {theme === "light" ? <Moon size={14} /> : <Sun size={14} />}
              </button>
            </div>
          </div>

          <div
            style={{
              ...creditBadgeStyle,
              borderRadius: 11,
              padding: "7px 10px",
              fontSize: "0.75rem",
              fontWeight: 700,
              display: "flex",
              alignItems: "center",
              gap: 7,
            }}
          >
            {isOwner ? (
              <>
                <ShieldCheck size={14} style={{ flexShrink: 0 }} /> Owner Account · Unlimited Access
              </>
            ) : (
              <>
                <Zap size={14} style={{ flexShrink: 0 }} /> Free Trial: {remaining} {remaining === 1 ? "Credit" : "Credits"} Remaining
              </>
            )}
          </div>

          {refreshing && (
            <button
              type="button"
              onClick={() => go("today")}
              style={{
                background: "var(--indigo-tint)",
                color: "var(--indigo)",
                border: "1px solid var(--border)",
                borderRadius: 10,
                padding: "7px 10px",
                fontSize: "0.74rem",
                fontWeight: 700,
                display: "flex",
                alignItems: "center",
                gap: 7,
                cursor: "pointer",
                width: "100%",
              }}
            >
              <RefreshCw size={13} className="spin-icon" /> Refreshing topics (runs in background)...
            </button>
          )}

          <div>
            <label style={{ marginBottom: 4 }}>Creator Profile</label>
            <select
              className="input"
              style={{ padding: "7.5px 10px", fontSize: "0.84rem" }}
              value={profileId}
              onChange={(e) => setProfileId(e.target.value)}
            >
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </select>
          </div>

          <nav aria-label="Primary navigation">
            <div className="nav-group-label">Content Intelligence</div>
            <button className={`nav-item ${effectivePage === "today" ? "active" : ""}`} onClick={() => go("today")}>
              <Sparkles size={15} /> Today
            </button>
            <button className={`nav-item ${effectivePage === "research" ? "active" : ""}`} onClick={() => go("research")}>
              <Search size={15} /> Research &amp; Landscape
            </button>
            <button className={`nav-item ${effectivePage === "production" ? "active" : ""}`} onClick={() => go("production")}>
              <Clapperboard size={15} /> Production &amp; Performance
            </button>
            <button className={`nav-item ${effectivePage === "persona" ? "active" : ""}`} onClick={() => go("persona")}>
              <UserCheck size={15} /> Persona &amp; IG Import
            </button>

            <div className="nav-group-label">Brand Revenue</div>
            <button className={`nav-item ${effectivePage === "revenue" ? "active" : ""}`} onClick={() => go("revenue")}>
              <DollarSign size={15} /> Revenue &amp; Forecast
            </button>
            <button className={`nav-item ${effectivePage === "deals" ? "active" : ""}`} onClick={() => go("deals")}>
              <Briefcase size={15} /> Deals &amp; Invoices
            </button>

            <div className="nav-group-label">Shared</div>
            <button className={`nav-item ${effectivePage === "calendar" ? "active" : ""}`} onClick={() => go("calendar")}>
              <Calendar size={15} /> Calendar
            </button>

            {isOwner && (
              <>
                <div className="nav-group-label">Owner Admin</div>
                <button className={`nav-item ${effectivePage === "admin" ? "active" : ""}`} onClick={() => go("admin")}>
                  <ShieldCheck size={15} /> Admin Dashboard
                </button>
                <button className={`nav-item ${effectivePage === "settings" ? "active" : ""}`} onClick={() => go("settings")}>
                  <Settings size={15} /> Settings &amp; API Keys
                </button>
              </>
            )}
          </nav>

          <div className="sidebar-footer">
            <div className="subtitle" style={{ margin: "0 0 8px", fontSize: "0.78rem", overflow: "hidden", textOverflow: "ellipsis" }}>
              {session.user.email}
            </div>
            <button className="btn" style={{ width: "100%", padding: "7.5px 12px" }} onClick={handleLogout}>
              <LogOut size={14} /> Sign Out
            </button>
          </div>
        </aside>

        <main className="main">
          <PageTransition pageKey={effectivePage}>
            {effectivePage === "today" && workspaceId && profileId && (
              <TodayPage
                workspaceId={workspaceId}
                profileId={profileId}
                onOpenCalendar={() => go("calendar")}
                onOpenPersona={() => go("persona")}
                credits={credits}
                isOwner={isOwner}
                onCreditsChange={handleCreditsChange}
                refreshing={refreshing}
                refreshStage={refreshStage}
                refreshMsg={refreshMsg}
                setRefreshMsg={setRefreshMsg}
                exhaustedMsg={exhaustedMsg}
                setExhaustedMsg={setExhaustedMsg}
                refreshTick={refreshTick}
                onTriggerRefresh={handleGlobalRefresh}
              />
            )}
            {effectivePage === "research" && workspaceId && profileId && (
              <ResearchEvidencePage workspaceId={workspaceId} profileId={profileId} onGoToToday={() => go("today")} />
            )}
            {effectivePage === "production" && workspaceId && profileId && (
              <ProductionAndPerformancePage workspaceId={workspaceId} profileId={profileId} />
            )}
            {effectivePage === "persona" && workspaceId && profileId && (
              <PersonaAndImportPage workspaceId={workspaceId} profileId={profileId} onGoToToday={() => go("today")} />
            )}
            {effectivePage === "revenue" && workspaceId && <RevenueOverviewPage workspaceId={workspaceId} />}
            {effectivePage === "deals" && workspaceId && profileId && (
              <DealsAndInvoicesPage workspaceId={workspaceId} profileId={profileId} />
            )}
            {effectivePage === "calendar" && workspaceId && profileId && (
              <CalendarPage workspaceId={workspaceId} profileId={profileId} />
            )}
            {effectivePage === "admin" && isOwner && <AdminDashboardPage />}
            {effectivePage === "settings" && isOwner && workspaceId && (
              <SettingsProvidersPage
                workspaceId={workspaceId}
                demoMode={Boolean(currentWs?.demo_mode)}
                onToggleDemo={toggleDemoMode}
              />
            )}
          </PageTransition>
        </main>

        <nav className="mobile-bottom-nav" aria-label="Mobile quick navigation">
          <button
            type="button"
            className={`mobile-bottom-item ${effectivePage === "today" ? "active" : ""}`}
            onClick={() => go("today")}
          >
            <Sparkles size={18} />
            <span>Today</span>
          </button>
          <button
            type="button"
            className={`mobile-bottom-item ${effectivePage === "persona" ? "active" : ""}`}
            onClick={() => go("persona")}
          >
            <UserCheck size={18} />
            <span>Persona</span>
          </button>
          <button
            type="button"
            className={`mobile-bottom-item ${effectivePage === "production" ? "active" : ""}`}
            onClick={() => go("production")}
          >
            <Clapperboard size={18} />
            <span>Studio</span>
          </button>
          <button
            type="button"
            className={`mobile-bottom-item ${effectivePage === "calendar" ? "active" : ""}`}
            onClick={() => go("calendar")}
          >
            <Calendar size={18} />
            <span>Calendar</span>
          </button>
          <button
            type="button"
            className={`mobile-bottom-item ${menuOpen || ["research", "revenue", "deals", "admin", "settings"].includes(effectivePage) ? "active" : ""}`}
            onClick={() => setMenuOpen((o) => !o)}
          >
            {menuOpen ? <X size={18} /> : <Menu size={18} />}
            <span>More</span>
          </button>
        </nav>
      </div>
    </>
  );
}
