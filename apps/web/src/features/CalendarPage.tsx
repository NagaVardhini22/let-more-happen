import React, { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, Calendar as CalIcon, List, Plus, Clock } from "lucide-react";
import { apiFetch, getCached, stateBadgeClass } from "../api/client";

interface CalendarEvent {
  date: string;
  type: "production" | "deliverable" | "rights_expiry" | "invoice_due";
  title: string;
  state: string;
  id: string;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function toIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function CalendarPage({ workspaceId, profileId }: { workspaceId: string; profileId: string }) {
  const todayIso = toIsoDate(new Date());
  const [cursor, setCursor] = useState(() => {
    const d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), 1);
  });
  const calUrl = `/workspaces/${workspaceId}/calendar`;
  const [events, setEvents] = useState<CalendarEvent[]>(() => getCached<CalendarEvent[]>(calUrl) ?? []);
  const [viewMode, setViewMode] = useState<"month" | "list">("month");
  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [selectedDate, setSelectedDate] = useState<string>(todayIso);
  const [newTitle, setNewTitle] = useState("");
  const [newState, setNewState] = useState("scheduled");
  const [msg, setMsg] = useState("");

  async function load() {
    const evs = await apiFetch<CalendarEvent[]>(calUrl);
    setEvents(evs);
  }

  useEffect(() => {
    load();
  }, [workspaceId]);

  const filtered = useMemo(
    () => (typeFilter === "all" ? events : events.filter((e) => e.type === typeFilter)),
    [events, typeFilter]
  );

  const byDate = useMemo(() => {
    const map: Record<string, CalendarEvent[]> = {};
    for (const ev of filtered) {
      (map[ev.date] ||= []).push(ev);
    }
    return map;
  }, [filtered]);

  const monthCells = useMemo(() => {
    const year = cursor.getFullYear();
    const month = cursor.getMonth();
    const firstDayOfWeek = new Date(year, month, 1).getDay();
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    const cells: { iso: string; day: number; inMonth: boolean }[] = [];

    const prevMonthLast = new Date(year, month, 0).getDate();
    for (let i = firstDayOfWeek - 1; i >= 0; i--) {
      const d = new Date(year, month - 1, prevMonthLast - i);
      cells.push({ iso: toIsoDate(d), day: d.getDate(), inMonth: false });
    }
    for (let day = 1; day <= daysInMonth; day++) {
      const d = new Date(year, month, day);
      cells.push({ iso: toIsoDate(d), day, inMonth: true });
    }
    while (cells.length % 7 !== 0) {
      const nextDay = cells.length - firstDayOfWeek - daysInMonth + 1;
      const d = new Date(year, month + 1, nextDay);
      cells.push({ iso: toIsoDate(d), day: d.getDate(), inMonth: false });
    }
    return cells;
  }, [cursor]);

  async function addContentOnDate(e: React.FormEvent) {
    e.preventDefault();
    if (!newTitle.trim() || !selectedDate) return;
    await apiFetch(`/workspaces/${workspaceId}/profiles/${profileId}/production`, {
      method: "POST",
      body: JSON.stringify({
        title: newTitle.trim(),
        state: newState,
        planned_date: selectedDate,
      }),
    });
    setNewTitle("");
    setMsg(`Scheduled "${newTitle.trim()}" for ${selectedDate}.`);
    await load();
  }

  async function rescheduleContent(itemId: string, newDate: string) {
    await apiFetch(`/workspaces/${workspaceId}/production/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ planned_date: newDate }),
    });
    setMsg(`Moved content item to ${newDate}.`);
    await load();
  }

  async function updateContentState(itemId: string, state: string) {
    await apiFetch(`/workspaces/${workspaceId}/production/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ state }),
    });
    await load();
  }

  const monthLabel = cursor.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const selectedEvents = byDate[selectedDate] || [];

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Content &amp; Revenue Calendar</h1>
          <div className="subtitle">
            Plan your month of content, track brand deliverables, rights expiries, and invoice due dates in one view.
          </div>
        </div>
        <div className="row">
          <button className={`btn ${viewMode === "month" ? "btn-primary" : ""}`} onClick={() => setViewMode("month")}>
            <CalIcon size={14} /> Month Grid
          </button>
          <button className={`btn ${viewMode === "list" ? "btn-primary" : ""}`} onClick={() => setViewMode("list")}>
            <List size={14} /> Agenda List
          </button>
        </div>
      </div>

      {msg && <div className="banner">{msg}</div>}

      <div className="card row" style={{ justifyContent: "space-between", padding: "12px 16px" }}>
        <div className="row">
          <button className="btn" onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() - 1, 1))}>
            <ChevronLeft size={15} />
          </button>
          <strong style={{ minWidth: 150, textAlign: "center" }}>{monthLabel}</strong>
          <button className="btn" onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1))}>
            <ChevronRight size={15} />
          </button>
          <button
            className="btn"
            onClick={() => {
              const now = new Date();
              setCursor(new Date(now.getFullYear(), now.getMonth(), 1));
              setSelectedDate(todayIso);
            }}
          >
            Today
          </button>
        </div>

        <div className="row">
          {[
            { id: "all", label: "All" },
            { id: "production", label: "Content" },
            { id: "deliverable", label: "Deliverables" },
            { id: "invoice_due", label: "Invoices" },
            { id: "rights_expiry", label: "Rights" },
          ].map((f) => (
            <button
              key={f.id}
              className={`btn ${typeFilter === f.id ? "btn-primary" : ""}`}
              style={{ padding: "5px 10px", fontSize: "0.8rem" }}
              onClick={() => setTypeFilter(f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {viewMode === "month" ? (
        <div className="calendar-layout">
          <div className="card" style={{ padding: 12, marginBottom: 0 }}>
            <div className="cal-weekdays">
              {WEEKDAYS.map((w) => (
                <div key={w} className="cal-weekday">
                  {w}
                </div>
              ))}
            </div>
            <div className="cal-grid">
              {monthCells.map((cell) => {
                const dayEvs = byDate[cell.iso] || [];
                const isToday = cell.iso === todayIso;
                const isSelected = cell.iso === selectedDate;
                return (
                  <button
                    type="button"
                    key={cell.iso}
                    onClick={() => setSelectedDate(cell.iso)}
                    className={`cal-cell ${cell.inMonth ? "" : "cal-cell-muted"} ${isToday ? "cal-cell-today" : ""} ${
                      isSelected ? "cal-cell-selected" : ""
                    }`}
                  >
                    <div className="cal-day-num">{cell.day}</div>
                    <div className="cal-pills">
                      {dayEvs.slice(0, 3).map((ev) => (
                        <div key={`${ev.type}-${ev.id}`} className={`cal-pill cal-pill-${ev.type}`} title={ev.title}>
                          {ev.title}
                        </div>
                      ))}
                      {dayEvs.length > 3 && <div className="cal-more">+{dayEvs.length - 3} more</div>}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="card" style={{ marginBottom: 0 }}>
            <h3 style={{ marginTop: 0, display: "flex", alignItems: "center", gap: 6 }}>
              <Clock size={16} /> {selectedDate}
            </h3>
            {selectedEvents.length === 0 ? (
              <p className="subtitle">Nothing scheduled on this date yet. Add a content post below or schedule a topic from Today.</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10, marginBottom: 16 }}>
                {selectedEvents.map((ev) => (
                  <div key={`${ev.type}-${ev.id}`} className="card" style={{ padding: 12, marginBottom: 0, background: "var(--bg)" }}>
                    <div className="row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
                      <span className={`cal-pill cal-pill-${ev.type}`}>{ev.type}</span>
                      <span className={stateBadgeClass(ev.state)}>{ev.state}</span>
                    </div>
                    <div style={{ fontWeight: 600, fontSize: "0.9rem", marginBottom: 8 }}>{ev.title}</div>
                    {ev.type === "production" ? (
                      <div className="row">
                        <input
                          type="date"
                          className="input"
                          style={{ width: 145, padding: "4px 6px", fontSize: "0.8rem" }}
                          value={ev.date}
                          onChange={(e) => e.target.value && rescheduleContent(ev.id, e.target.value)}
                        />
                        <select
                          className="input"
                          style={{ width: 135, padding: "4px 6px", fontSize: "0.8rem" }}
                          value={ev.state}
                          onChange={(e) => updateContentState(ev.id, e.target.value)}
                        >
                          {["selected", "scripting", "ready_to_record", "editing", "scheduled", "published"].map((s) => (
                            <option key={s} value={s}>
                              {s}
                            </option>
                          ))}
                        </select>
                      </div>
                    ) : (
                      <div className="subtitle" style={{ fontSize: "0.78rem" }}>
                        Financial/contract dates are edited from Deals or Invoices for audit safety.
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            <form onSubmit={addContentOnDate} style={{ borderTop: "1px solid var(--border)", paddingTop: 12 }}>
              <label>Quick-Add Content Post on {selectedDate}</label>
              <div className="field">
                <input
                  className="input"
                  placeholder="Topic or video title..."
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                />
              </div>
              <div className="row">
                <select className="input" style={{ flex: 1 }} value={newState} onChange={(e) => setNewState(e.target.value)}>
                  <option value="scheduled">scheduled</option>
                  <option value="scripting">scripting</option>
                  <option value="ready_to_record">ready_to_record</option>
                </select>
                <button className="btn btn-primary" type="submit">
                  <Plus size={14} /> Add
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : (
        <div className="card">
          <table className="table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Type</th>
                <th>Item</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((ev) => (
                <tr key={`${ev.type}-${ev.id}-${ev.date}`}>
                  <td>{ev.date}</td>
                  <td>
                    <span className={`cal-pill cal-pill-${ev.type}`}>{ev.type}</span>
                  </td>
                  <td>{ev.title}</td>
                  <td>
                    <span className={stateBadgeClass(ev.state)}>{ev.state}</span>
                  </td>
                </tr>
              ))}
              {!filtered.length && (
                <tr>
                  <td colSpan={4} className="subtitle">
                    No scheduled items yet. Schedule topics from Today or add a post directly in Month Grid.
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
