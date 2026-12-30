import React, { useEffect, useState } from "react";
import {
  ShieldCheck,
  Users,
  Search,
  PlusCircle,
  RotateCcw,
  UserX,
  UserCheck,
  History,
  Save,
  RefreshCw,
} from "lucide-react";
import { apiFetch, getCached, stateBadgeClass } from "../api/client";

type Overview = {
  total_registered_users: number;
  total_public_users: number;
  active_users: number;
  active_public_users: number;
  exhausted_users: number;
  total_credits_consumed: number;
  default_free_credits: number;
};

type AdminUserRow = {
  id: string;
  email: string;
  full_name: string;
  app_role: string;
  is_owner: boolean;
  is_active: boolean;
  credits_allocated: number | null;
  credits_consumed: number;
  credits_remaining: number | null;
  created_at: string | null;
};

type CreditTx = {
  id: string;
  tx_type: string;
  operation_type: string;
  credits_delta: number;
  balance_after: number;
  status: string;
  request_id: string | null;
  metadata: Record<string, any> | null;
  created_at: string | null;
};

export function AdminDashboardPage() {
  const cachedOv = getCached<Overview>("/admin/overview");
  const cachedUsers = getCached<AdminUserRow[]>("/admin/users");
  const [overview, setOverview] = useState<Overview | null>(() => cachedOv ?? null);
  const [users, setUsers] = useState<AdminUserRow[]>(() => cachedUsers ?? []);
  const [query, setQuery] = useState("");
  const [defaultCreditsInput, setDefaultCreditsInput] = useState(() => String(cachedOv?.default_free_credits ?? 5));
  const [loading, setLoading] = useState<boolean>(() => !cachedUsers);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const [addAmountMap, setAddAmountMap] = useState<Record<string, string>>({});
  const [historyUser, setHistoryUser] = useState<AdminUserRow | null>(null);
  const [historyRows, setHistoryRows] = useState<CreditTx[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  async function loadAll(searchTerm = query) {
    setLoading(true);
    setErr("");
    try {
      const qs = searchTerm.trim() ? `?q=${encodeURIComponent(searchTerm.trim())}` : "";
      const [ov, usr] = await Promise.all([
        apiFetch<Overview>("/admin/overview"),
        apiFetch<AdminUserRow[]>(`/admin/users${qs}`),
      ]);
      setOverview(ov);
      setDefaultCreditsInput(String(ov.default_free_credits));
      setUsers(Array.isArray(usr) ? usr : []);
    } catch (e: any) {
      setErr(e.message || "Failed to load admin dashboard.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll("");
  }, []);

  async function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    await loadAll(query);
  }

  async function handleUpdateDefaultCredits(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    setMsg("");
    const parsed = Number(defaultCreditsInput);
    if (!Number.isInteger(parsed) || parsed < 0 || parsed > 10000) {
      setErr("Default free credits must be a whole number between 0 and 10000.");
      return;
    }
    try {
      const res = await apiFetch<{ default_free_credits: number }>("/admin/settings/default-credits", {
        method: "PUT",
        body: JSON.stringify({ default_free_credits: parsed }),
      });
      setMsg(`Default free-credit allowance for new registrations updated to ${res.default_free_credits}.`);
      await loadAll(query);
    } catch (e: any) {
      setErr(e.message);
    }
  }

  async function handleAddCredits(user: AdminUserRow) {
    const raw = addAmountMap[user.id] ?? "5";
    const amount = Number(raw);
    if (!Number.isInteger(amount) || amount <= 0) {
      setErr("Enter a positive whole number of credits to add.");
      return;
    }
    setBusyId(user.id);
    setErr("");
    setMsg("");
    try {
      await apiFetch(`/admin/users/${user.id}/credits`, {
        method: "POST",
        body: JSON.stringify({ mode: "add", amount, note: `Admin grant (+${amount})` }),
      });
      setMsg(`Added ${amount} credits to ${user.email}.`);
      await loadAll(query);
      if (historyUser?.id === user.id) await openHistory(user);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyId(null);
    }
  }

  async function handleResetCredits(user: AdminUserRow) {
    setBusyId(user.id);
    setErr("");
    setMsg("");
    try {
      const target = overview?.default_free_credits ?? 5;
      await apiFetch(`/admin/users/${user.id}/credits`, {
        method: "POST",
        body: JSON.stringify({ mode: "reset", amount: target, note: `Admin reset to ${target}` }),
      });
      setMsg(`Reset ${user.email} to ${target} remaining credits.`);
      await loadAll(query);
      if (historyUser?.id === user.id) await openHistory(user);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyId(null);
    }
  }

  async function handleToggleStatus(user: AdminUserRow) {
    setBusyId(user.id);
    setErr("");
    setMsg("");
    try {
      const nextActive = !user.is_active;
      await apiFetch(`/admin/users/${user.id}/status`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: nextActive }),
      });
      setMsg(`${user.email} has been ${nextActive ? "reactivated" : "disabled"}.`);
      await loadAll(query);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyId(null);
    }
  }

  async function openHistory(user: AdminUserRow) {
    setHistoryUser(user);
    setHistoryLoading(true);
    try {
      const res = await apiFetch<{ transactions: CreditTx[] }>(`/admin/users/${user.id}/history`);
      setHistoryRows(res.transactions || []);
    } catch (e: any) {
      setErr(e.message);
      setHistoryRows([]);
    } finally {
      setHistoryLoading(false);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <ShieldCheck size={24} color="var(--indigo)" /> Owner Admin Dashboard
          </h1>
          <div className="subtitle">
            Exclusive Super Admin controls for public user access, trial credits, and usage auditing.
          </div>
        </div>
        <button className="btn" onClick={() => loadAll(query)} disabled={loading}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {err && <div className="banner banner-warn">{err}</div>}
      {msg && <div className="banner">{msg}</div>}

      {overview && (
        <div className="metric-strip">
          <div className="metric-tile">
            <div className="subtitle">Total Users</div>
            <div className="stat-value">{overview.total_registered_users}</div>
            <div className="subtitle" style={{ fontSize: "0.78rem" }}>
              {overview.total_public_users} public · {overview.active_users} active
            </div>
          </div>
          <div className="metric-tile">
            <div className="subtitle">Exhausted Public Users</div>
            <div className="stat-value" style={{ color: overview.exhausted_users > 0 ? "var(--danger)" : "var(--success)" }}>
              {overview.exhausted_users}
            </div>
            <div className="subtitle" style={{ fontSize: "0.78rem" }}>0 remaining trial credits</div>
          </div>
          <div className="metric-tile">
            <div className="subtitle">Total AI Credits Used</div>
            <div className="stat-value text-indigo">{overview.total_credits_consumed}</div>
            <div className="subtitle" style={{ fontSize: "0.78rem" }}>Across all public users</div>
          </div>
          <div className="metric-tile">
            <div className="subtitle">Default Free Allowance</div>
            <div className="stat-value text-success">{overview.default_free_credits}</div>
            <div className="subtitle" style={{ fontSize: "0.78rem" }}>Credits per new signup</div>
          </div>
        </div>
      )}

      <div className="grid-2" style={{ marginBottom: 18 }}>
        <form className="card" style={{ marginBottom: 0 }} onSubmit={handleSearch}>
          <h3 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 8 }}>
            <Users size={16} /> Search Registered Users
          </h3>
          <div className="row">
            <input
              className="input"
              style={{ flex: 1 }}
              placeholder="Filter by email address..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button className="btn btn-primary" type="submit">
              <Search size={14} /> Search
            </button>
            {query && (
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setQuery("");
                  loadAll("");
                }}
              >
                Clear
              </button>
            )}
          </div>
        </form>

        <form className="card" style={{ marginBottom: 0 }} onSubmit={handleUpdateDefaultCredits}>
          <h3 style={{ marginTop: 0 }}>Default Free Credits for New Signups</h3>
          <div className="row">
            <input
              type="number"
              min={0}
              max={10000}
              className="input"
              style={{ maxWidth: 140 }}
              value={defaultCreditsInput}
              onChange={(e) => setDefaultCreditsInput(e.target.value)}
            />
            <button className="btn btn-primary" type="submit">
              <Save size={14} /> Update Default
            </button>
          </div>
          <div className="subtitle" style={{ fontSize: "0.78rem", marginTop: 6 }}>
            Applies automatically to all future public registrations. Existing balances are unchanged.
          </div>
        </form>
      </div>

      <div className="card" style={{ overflowX: "auto" }}>
        <h3 style={{ marginTop: 0 }}>Registered Accounts ({users.length})</h3>
        {loading ? (
          <div className="subtitle">Loading users...</div>
        ) : users.length === 0 ? (
          <div className="subtitle">No users match your search.</div>
        ) : (
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.86rem" }}>
            <thead>
              <tr style={{ borderBottom: "1px solid var(--border)", textAlign: "left", color: "var(--muted)" }}>
                <th style={{ padding: "8px 10px" }}>Email / Name</th>
                <th style={{ padding: "8px 10px" }}>Role</th>
                <th style={{ padding: "8px 10px" }}>Registered</th>
                <th style={{ padding: "8px 10px" }}>Credits (Alloc / Used / Rem)</th>
                <th style={{ padding: "8px 10px" }}>Status</th>
                <th style={{ padding: "8px 10px" }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id} style={{ borderBottom: "1px solid var(--border)" }}>
                  <td style={{ padding: "10px" }}>
                    <div style={{ fontWeight: 600, color: "var(--text-strong)" }}>{u.email}</div>
                    <div className="subtitle" style={{ fontSize: "0.78rem" }}>{u.full_name}</div>
                  </td>
                  <td style={{ padding: "10px" }}>
                    <span className={u.is_owner ? "badge badge-gold" : "badge"}>
                      {u.is_owner ? "OWNER" : "USER"}
                    </span>
                  </td>
                  <td style={{ padding: "10px", whiteSpace: "nowrap" }}>
                    {u.created_at ? new Date(u.created_at).toLocaleDateString() : "—"}
                  </td>
                  <td style={{ padding: "10px", whiteSpace: "nowrap" }}>
                    {u.is_owner ? (
                      <span className="badge badge-active">Unlimited</span>
                    ) : (
                      <span className="mono">
                        {u.credits_allocated} / {u.credits_consumed} /{" "}
                        <strong style={{ color: (u.credits_remaining ?? 0) === 0 ? "var(--danger)" : "var(--success)" }}>
                          {u.credits_remaining}
                        </strong>
                      </span>
                    )}
                  </td>
                  <td style={{ padding: "10px" }}>
                    <span className={u.is_active ? "badge badge-active" : "badge badge-danger"}>
                      {u.is_active ? "Active" : "Disabled"}
                    </span>
                  </td>
                  <td style={{ padding: "10px" }}>
                    <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                      <button className="btn" style={{ padding: "4px 8px", fontSize: "0.78rem" }} onClick={() => openHistory(u)}>
                        <History size={13} /> History
                      </button>
                      {!u.is_owner && (
                        <>
                          <input
                            type="number"
                            min={1}
                            max={1000}
                            className="input"
                            style={{ width: 62, padding: "4px 6px", fontSize: "0.78rem" }}
                            value={addAmountMap[u.id] ?? "5"}
                            onChange={(e) => setAddAmountMap((m) => ({ ...m, [u.id]: e.target.value }))}
                          />
                          <button
                            className="btn btn-primary"
                            style={{ padding: "4px 8px", fontSize: "0.78rem" }}
                            disabled={busyId === u.id}
                            onClick={() => handleAddCredits(u)}
                          >
                            <PlusCircle size={13} /> Add
                          </button>
                          <button
                            className="btn"
                            style={{ padding: "4px 8px", fontSize: "0.78rem" }}
                            disabled={busyId === u.id}
                            onClick={() => handleResetCredits(u)}
                          >
                            <RotateCcw size={13} /> Reset
                          </button>
                          <button
                            className={`btn ${u.is_active ? "btn-danger" : ""}`}
                            style={{ padding: "4px 8px", fontSize: "0.78rem" }}
                            disabled={busyId === u.id}
                            onClick={() => handleToggleStatus(u)}
                          >
                            {u.is_active ? (
                              <>
                                <UserX size={13} /> Disable
                              </>
                            ) : (
                              <>
                                <UserCheck size={13} /> Reactivate
                              </>
                            )}
                          </button>
                        </>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {historyUser && (
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <div>
              <h3 style={{ margin: 0 }}>Usage &amp; Credit History — {historyUser.email}</h3>
              <div className="subtitle">
                {historyUser.is_owner
                  ? "Owner account (unlimited, 0 credits deducted)"
                  : `Allocated: ${historyUser.credits_allocated} · Consumed: ${historyUser.credits_consumed} · Remaining: ${historyUser.credits_remaining}`}
              </div>
            </div>
            <button className="btn" onClick={() => setHistoryUser(null)}>
              Close
            </button>
          </div>
          {historyLoading ? (
            <div className="subtitle">Loading transactions...</div>
          ) : historyRows.length === 0 ? (
            <div className="subtitle">No credit transactions recorded yet.</div>
          ) : (
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
              <thead>
                <tr style={{ borderBottom: "1px solid var(--border)", textAlign: "left", color: "var(--muted)" }}>
                  <th style={{ padding: "6px 8px" }}>Timestamp</th>
                  <th style={{ padding: "6px 8px" }}>Operation</th>
                  <th style={{ padding: "6px 8px" }}>Delta</th>
                  <th style={{ padding: "6px 8px" }}>Balance After</th>
                  <th style={{ padding: "6px 8px" }}>Status</th>
                  <th style={{ padding: "6px 8px" }}>Details / Request ID</th>
                </tr>
              </thead>
              <tbody>
                {historyRows.map((tx) => (
                  <tr key={tx.id} style={{ borderBottom: "1px solid var(--border)" }}>
                    <td style={{ padding: "8px", whiteSpace: "nowrap" }}>
                      {tx.created_at ? new Date(tx.created_at).toLocaleString() : "—"}
                    </td>
                    <td style={{ padding: "8px" }} className="mono">{tx.operation_type || tx.tx_type}</td>
                    <td style={{ padding: "8px" }} className="mono">
                      {tx.credits_delta > 0 ? `+${tx.credits_delta}` : tx.credits_delta}
                    </td>
                    <td style={{ padding: "8px" }} className="mono">{tx.balance_after}</td>
                    <td style={{ padding: "8px" }}>
                      <span className={stateBadgeClass(tx.status)}>{tx.status}</span>
                    </td>
                    <td style={{ padding: "8px" }} className="subtitle">
                      {tx.metadata?.note || tx.metadata?.reason || tx.request_id || tx.tx_type || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}
