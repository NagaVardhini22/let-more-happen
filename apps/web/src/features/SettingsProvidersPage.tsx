import React, { useEffect, useState } from "react";
import { KeyRound, RefreshCw, ShieldCheck, ExternalLink, CheckCircle2, AlertTriangle } from "lucide-react";
import { apiFetch, getCached, stateBadgeClass } from "../api/client";

interface ProviderRow {
  provider: string;
  label: string;
  category: string;
  description: string;
  docs_url: string;
  requires_key: boolean;
  key_env_name: string;
  state: string;
  has_key: boolean;
  masked_secret: string;
  config: Record<string, any>;
  capabilities: Record<string, boolean>;
  last_success_at: string | null;
  last_error: string | null;
  daily_budget_limit: number;
  daily_used: number;
}

export function SettingsProvidersPage({
  workspaceId,
  demoMode,
  onToggleDemo,
}: {
  workspaceId: string;
  demoMode: boolean;
  onToggleDemo: (val: boolean) => void;
}) {
  const provUrl = `/workspaces/${workspaceId}/settings/providers`;
  const auditUrl = `/workspaces/${workspaceId}/settings/audit`;
  const cachedProvs = getCached<ProviderRow[]>(provUrl) || [];

  const [providers, setProviders] = useState<ProviderRow[]>(() => cachedProvs);
  const [audit, setAudit] = useState<any[]>(() => getCached<any[]>(auditUrl) || []);
  const [tab, setTab] = useState<"keys" | "guide" | "audit">("keys");
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [draftConfigs, setDraftConfigs] = useState<Record<string, Record<string, any>>>(() => {
    const cfgMap: Record<string, Record<string, any>> = {};
    cachedProvs.forEach((p) => {
      cfgMap[p.provider] = { ...(p.config || {}) };
    });
    return cfgMap;
  });
  const [testResults, setTestResults] = useState<Record<string, { ok: boolean; detail: string }>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [msg, setMsg] = useState("");

  async function load() {
    const data = await apiFetch<ProviderRow[]>(`/workspaces/${workspaceId}/settings/providers`);
    setProviders(data);
    const cfgMap: Record<string, Record<string, any>> = {};
    data.forEach((p) => {
      cfgMap[p.provider] = { ...(p.config || {}) };
    });
    setDraftConfigs(cfgMap);
    try {
      const a = await apiFetch<any[]>(`/workspaces/${workspaceId}/settings/audit`);
      setAudit(a);
    } catch {
      // ignore if viewer
    }
  }

  useEffect(() => {
    load();
  }, [workspaceId]);

  async function saveProvider(provider: string, clearKey = false) {
    setSaving(provider);
    setMsg("");
    try {
      await apiFetch(`/workspaces/${workspaceId}/settings/providers/${provider}`, {
        method: "PUT",
        body: JSON.stringify({
          api_key: clearKey ? undefined : draftKeys[provider] || undefined,
          clear_api_key: clearKey,
          config: draftConfigs[provider],
        }),
      });
      setDraftKeys((prev) => ({ ...prev, [provider]: "" }));
      setMsg(`Saved encrypted configuration for ${provider}.`);
      await load();
    } catch (e: any) {
      setMsg(`Error saving ${provider}: ${e.message}`);
    } finally {
      setSaving(null);
    }
  }

  async function testProvider(provider: string) {
    setTesting(provider);
    try {
      const res = await apiFetch<{ ok: boolean; detail: string }>(
        `/workspaces/${workspaceId}/settings/providers/${provider}/test`,
        { method: "POST" }
      );
      setTestResults((prev) => ({ ...prev, [provider]: res }));
      await load();
    } catch (e: any) {
      setTestResults((prev) => ({ ...prev, [provider]: { ok: false, detail: e.message } }));
    } finally {
      setTesting(null);
    }
  }

  const categories = [
    { id: "ai", title: "AI Decision & Generative Models (Jev + Gemini)" },
    { id: "owned", title: "Your Owned Accounts (Instagram Manual CSV / Meta Graph)" },
    { id: "discovery", title: "Global Discovery Sources (Zero-Key + Optional APIs)" },
    { id: "email", title: "Transactional Email (Brand Payment Reminders)" },
    { id: "storage", title: "Private Object Storage (Contracts, Invoices & Backups)" },
  ];

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Settings — API Keys & Platform Configuration</h1>
          <div className="subtitle">
            All API keys are envelope-encrypted at rest in PostgreSQL and never exposed back to the browser after saving.
          </div>
        </div>
        <div className="row">
          <button className={`btn ${tab === "keys" ? "btn-primary" : ""}`} onClick={() => setTab("keys")}>
            <KeyRound size={15} /> API Keys & Platforms
          </button>
          <button className={`btn ${tab === "guide" ? "btn-primary" : ""}`} onClick={() => setTab("guide")}>
            Setup Guide
          </button>
          <button className={`btn ${tab === "audit" ? "btn-primary" : ""}`} onClick={() => setTab("audit")}>
            Audit Log
          </button>
        </div>
      </div>

      {msg && <div className="banner">{msg}</div>}

      <div className="card row" style={{ justifyContent: "space-between" }}>
        <div>
          <strong>Isolated Demo / Fixture Mode</strong>
          <div className="subtitle">
            Preview synthetic recommendation cards without mixing them into live validated snapshots.
          </div>
        </div>
        <button className="btn" onClick={() => onToggleDemo(!demoMode)}>
          {demoMode ? "Demo Mode: ON (Click to Turn Off)" : "Demo Mode: OFF (Click to Enable)"}
        </button>
      </div>

      {tab === "keys" &&
        categories.map((cat) => {
          const items = providers.filter((p) => p.category === cat.id);
          if (!items.length) return null;
          return (
            <div key={cat.id} style={{ marginBottom: 24 }}>
              <h2 style={{ fontSize: "1.05rem", marginBottom: 10 }}>{cat.title}</h2>
              <div className="grid-2">
                {items.map((p) => {
                  const cfg = draftConfigs[p.provider] || {};
                  const tr = testResults[p.provider];
                  return (
                    <div className="card" key={p.provider}>
                      <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
                        <strong>{p.label}</strong>
                        <span className={stateBadgeClass(p.state)}>{p.state}</span>
                      </div>
                      <p className="subtitle" style={{ marginTop: 0, marginBottom: 12 }}>
                        {p.description}
                      </p>

                      {p.key_env_name && (
                        <div className="field">
                          <label>
                            {p.key_env_name}{" "}
                            {p.has_key ? (
                              <span className="text-success"> (Saved: {p.masked_secret})</span>
                            ) : (
                              <span> ({p.requires_key ? "Required for live mode" : "Optional"})</span>
                            )}
                          </label>
                          <input
                            type="password"
                            className="input"
                            placeholder={p.has_key ? "Paste new key to rotate..." : `Paste ${p.key_env_name}...`}
                            value={draftKeys[p.provider] || ""}
                            onChange={(e) => setDraftKeys((prev) => ({ ...prev, [p.provider]: e.target.value }))}
                          />
                        </div>
                      )}

                      {p.provider === "jev" && (
                        <div className="grid-2">
                          <div className="field">
                            <label>Decision Endpoint (Laya or TypeSafe/Vercel)</label>
                            <input
                              className="input"
                              value={cfg.base_url ?? "http://laya:8000/v1/systemone"}
                              onChange={(e) =>
                                setDraftConfigs((prev) => ({
                                  ...prev,
                                  jev: { ...cfg, base_url: e.target.value },
                                }))
                              }
                            />
                          </div>
                          <div className="field">
                            <label>Pinned Model Version (Optional)</label>
                            <input
                              className="input"
                              placeholder="multilingual or typesafe-ai/jev"
                              value={cfg.model_version ?? ""}
                              onChange={(e) =>
                                setDraftConfigs((prev) => ({
                                  ...prev,
                                  jev: { ...cfg, model_version: e.target.value },
                                }))
                              }
                            />
                          </div>
                        </div>
                      )}

                      {p.provider === "gemini" && (
                        <div className="grid-2">
                          <div className="field">
                            <label>Writer / Extractor Model</label>
                            <input
                              className="input"
                              value={cfg.writer_model ?? "gemini-2.5-flash"}
                              onChange={(e) =>
                                setDraftConfigs((prev) => ({
                                  ...prev,
                                  gemini: { ...cfg, writer_model: e.target.value },
                                }))
                              }
                            />
                          </div>
                          <div className="field">
                            <label>Independent Validator Model</label>
                            <input
                              className="input"
                              value={cfg.validator_model ?? "gemini-2.5-flash"}
                              onChange={(e) =>
                                setDraftConfigs((prev) => ({
                                  ...prev,
                                  gemini: { ...cfg, validator_model: e.target.value },
                                }))
                              }
                            />
                          </div>
                        </div>
                      )}

                      {p.provider === "s3" && (
                        <div className="grid-2">
                          <div className="field">
                            <label>S3 / R2 Endpoint</label>
                            <input
                              className="input"
                              placeholder="https://<account>.r2.cloudflarestorage.com"
                              value={cfg.endpoint || ""}
                              onChange={(e) =>
                                setDraftConfigs((prev) => ({ ...prev, s3: { ...cfg, endpoint: e.target.value } }))
                              }
                            />
                          </div>
                          <div className="field">
                            <label>Bucket Name</label>
                            <input
                              className="input"
                              value={cfg.bucket || ""}
                              onChange={(e) =>
                                setDraftConfigs((prev) => ({ ...prev, s3: { ...cfg, bucket: e.target.value } }))
                              }
                            />
                          </div>
                        </div>
                      )}

                      {tr && (
                        <div className={`banner ${tr.ok ? "" : "banner-warn"}`} style={{ marginTop: 8 }}>
                          {tr.ok ? <CheckCircle2 size={14} /> : <AlertTriangle size={14} />} {tr.detail}
                        </div>
                      )}
                      {p.last_error && !tr && (
                        <div className="subtitle text-danger" style={{ marginBottom: 8 }}>
                          Last error: {p.last_error}
                        </div>
                      )}

                      <div className="row" style={{ marginTop: 10 }}>
                        <button
                          className="btn btn-primary"
                          disabled={saving === p.provider}
                          onClick={() => saveProvider(p.provider, false)}
                        >
                          <ShieldCheck size={14} /> {saving === p.provider ? "Saving..." : "Save Encrypted"}
                        </button>
                        <button
                          className="btn"
                          disabled={testing === p.provider}
                          onClick={() => testProvider(p.provider)}
                        >
                          <RefreshCw size={14} /> {testing === p.provider ? "Testing..." : "Test Connection"}
                        </button>
                        {p.has_key && (
                          <button className="btn btn-danger" onClick={() => saveProvider(p.provider, true)}>
                            Clear Key
                          </button>
                        )}
                        {p.docs_url && (
                          <a href={p.docs_url} target="_blank" rel="noreferrer" className="btn">
                            Get Key <ExternalLink size={13} />
                          </a>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}

      {tab === "guide" && (
        <div className="card">
          <h2>Step-by-Step API Key & Data Setup Guide</h2>
          <ol style={{ lineHeight: 1.8 }}>
            <li>
              <strong>Zero-Key Live Sources (Active right now):</strong> Official AI/Tech RSS feeds, Hacker News API,
              arXiv API, and public GitHub Releases work immediately without any API key.
            </li>
            <li>
              <strong>Instagram Manual Export (Zero Keys Required):</strong> Go to <strong>Persona & Interview</strong>{" "}
              or <strong>Performance</strong>, download the CSV template (or upload your Instagram export), preview the
              columns, and click <strong>Commit Import</strong>. Creator Brahma analyzes your pillars, formats,
              age-matched baselines, and forecasts automatically.
            </li>
            <li>
              <strong>Jev API Key (Required for Live Shortlisting):</strong> Sign in at{" "}
              <a href="https://docs.typesafe.ai/introduction" target="_blank" rel="noreferrer">
                docs.typesafe.ai
              </a>
              , create a key, paste it under <code>TYPESAFE_API_KEY</code> above, and click <strong>Test Connection</strong>.
            </li>
            <li>
              <strong>Google Gemini API Key (Required for Independent Validation & Briefs):</strong> Go to{" "}
              <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">
                aistudio.google.com/apikey
              </a>
              , click Create API Key, paste it under <code>GEMINI_API_KEY</code>, and click <strong>Test Connection</strong>.
            </li>
            <li>
              <strong>YouTube Data API v3 (Optional, Free):</strong> Enable YouTube Data API v3 in{" "}
              <a href="https://console.cloud.google.com/" target="_blank" rel="noreferrer">
                Google Cloud Console
              </a>{" "}
              and paste your key. Policy-enforced raw reference mode is enabled automatically.
            </li>
            <li>
              <strong>Resend Email & Cloudflare R2 Storage (Optional):</strong> Only needed when you want automated
              outbound brand payment emails or external S3 contract/backup storage.
            </li>
          </ol>
        </div>
      )}

      {tab === "audit" && (
        <div className="card">
          <h2>Workspace Audit Trail</h2>
          <table className="table">
            <thead>
              <tr>
                <th>Time (UTC)</th>
                <th>Action</th>
                <th>Entity</th>
                <th>Redacted Details</th>
              </tr>
            </thead>
            <tbody>
              {audit.map((a) => (
                <tr key={a.id}>
                  <td>{new Date(a.created_at).toLocaleString()}</td>
                  <td>{a.action}</td>
                  <td>{a.entity_type}</td>
                  <td>
                    <code>{JSON.stringify(a.diff)}</code>
                  </td>
                </tr>
              ))}
              {!audit.length && (
                <tr>
                  <td colSpan={4} className="subtitle">
                    No audit events yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
