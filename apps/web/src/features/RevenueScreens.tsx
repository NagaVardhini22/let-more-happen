import React, { useEffect, useState } from "react";
import { apiFetch, formatMinor, getCached, stateBadgeClass } from "../api/client";
import { EmptyStateCard, RevenueLedgerPeep } from "../components/Illustrations";
import { SkeletonTableRows } from "../components/MotionPrimitives";

export function RevenueOverviewPage({ workspaceId }: { workspaceId: string }) {
  const repUrl = `/workspaces/${workspaceId}/reports/revenue`;
  const colUrl = `/workspaces/${workspaceId}/collections`;
  const [report, setReport] = useState<any>(() => getCached(repUrl) ?? null);
  const [collections, setCollections] = useState<any>(() => getCached(colUrl) ?? null);

  useEffect(() => {
    apiFetch(repUrl).then(setReport);
    apiFetch(colUrl).then(setCollections);
  }, [workspaceId]);

  const primary = report?.by_currency?.[0] || {
    currency: "INR",
    contracted_value_minor: 0,
    invoiced_taxable_minor: 0,
    tax_billed_minor: 0,
    cash_received_minor: 0,
    open_receivables_minor: 0,
    overdue_minor: 0,
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Brand Revenue Overview &amp; Forecast</h1>
          <div className="subtitle">{report?.basis_disclaimer || "Contracted, invoiced service value, tax, and cash are strictly separated."}</div>
        </div>
      </div>

      <div className="metric-strip">
        <div className="metric-tile">
          <div className="subtitle">Contracted Value</div>
          <div className="stat-value">{formatMinor(primary.contracted_value_minor, primary.currency)}</div>
        </div>
        <div className="metric-tile">
          <div className="subtitle">Invoiced (Excl. Tax)</div>
          <div className="stat-value">{formatMinor(primary.invoiced_taxable_minor, primary.currency)}</div>
        </div>
        <div className="metric-tile">
          <div className="subtitle">Cash Received</div>
          <div className="stat-value text-success">{formatMinor(primary.cash_received_minor, primary.currency)}</div>
        </div>
        <div className="metric-tile">
          <div className="subtitle">Open Receivables</div>
          <div className="stat-value text-warning">{formatMinor(primary.open_receivables_minor, primary.currency)}</div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>Collections Aging ({primary.currency})</h2>
          <table className="table">
            <thead>
              <tr><th>Aging Band</th><th>Open Balance</th></tr>
            </thead>
            <tbody>
              {Object.entries(collections?.aging_summary_minor || {}).map(([band, val]) => (
                <tr key={band}>
                  <td>{band}</td>
                  <td>{formatMinor(Number(val), primary.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="card">
          <h2>Weighted Pipeline Forecast</h2>
          {(report?.forecast?.by_currency || []).map((f: any) => (
            <div key={f.currency} style={{ marginBottom: 8 }}>
              <strong>{f.currency}:</strong> {formatMinor(f.weighted_pipeline_minor, f.currency)} ({f.active_deals} active deals)
            </div>
          ))}
          {!report?.forecast?.by_currency?.length && <p className="subtitle">Add deals to see weighted pipeline forecast.</p>}
          <p className="subtitle">{report?.forecast?.seasonality_note}</p>
        </div>
      </div>
    </div>
  );
}

export function DealsAndInvoicesPage({ workspaceId, profileId }: { workspaceId: string; profileId: string }) {
  const relUrl = `/workspaces/${workspaceId}/relationships`;
  const dealsUrl = `/workspaces/${workspaceId}/deals`;
  const invUrl = `/workspaces/${workspaceId}/invoices`;
  const cachedDeals = getCached<any[]>(dealsUrl);

  const [rels, setRels] = useState<any>(() => getCached(relUrl) ?? { brands: [], agencies: [], contacts: [] });
  const [deals, setDeals] = useState<any[]>(() => cachedDeals ?? []);
  const [invoices, setInvoices] = useState<any[]>(() => getCached(invUrl) ?? []);
  const [initialLoading, setInitialLoading] = useState<boolean>(() => !cachedDeals);
  const [brandName, setBrandName] = useState("");
  const [dealName, setDealName] = useState("");
  const [dealBrandId, setDealBrandId] = useState("");
  const [dealFeeMajor, setDealFeeMajor] = useState("100000");
  const [taxPct, setTaxPct] = useState("18");
  const [msg, setMsg] = useState("");

  async function load() {
    try {
      const [r, d, inv] = await Promise.all([
        apiFetch<any>(relUrl),
        apiFetch<any[]>(dealsUrl),
        apiFetch<any[]>(invUrl),
      ]);
      setRels(r);
      if (!dealBrandId && r.brands?.length) setDealBrandId(r.brands[0].id);
      setDeals(d);
      setInvoices(inv);
    } finally {
      setInitialLoading(false);
    }
  }

  useEffect(() => {
    const hit = getCached<any[]>(dealsUrl);
    if (hit) {
      setDeals(hit);
      setInitialLoading(false);
    } else {
      setInitialLoading(true);
    }
    load();
  }, [workspaceId]);

  async function addBrand(e: React.FormEvent) {
    e.preventDefault();
    if (!brandName.trim()) return;
    await apiFetch(`/workspaces/${workspaceId}/brands`, {
      method: "POST",
      body: JSON.stringify({ name: brandName.trim() }),
    });
    setBrandName("");
    await load();
  }

  async function addDeal(e: React.FormEvent) {
    e.preventDefault();
    if (!dealName.trim() || !dealBrandId) return;
    const minor = Math.round(Number(dealFeeMajor) * 100);
    await apiFetch(`/workspaces/${workspaceId}/deals`, {
      method: "POST",
      body: JSON.stringify({
        creator_profile_id: profileId,
        brand_id: dealBrandId,
        name: dealName.trim(),
        currency: "INR",
        base_fee_minor: minor,
        pipeline_state: "agreed",
        terms_anchor_type: "invoice_issue",
        terms_days: 30,
      }),
    });
    setDealName("");
    setMsg("Deal created.");
    await load();
  }

  async function createAndIssueInvoice(deal: any) {
    const num = `CB-${Date.now().toString().slice(-5)}`;
    const draft = await apiFetch<any>(`/workspaces/${workspaceId}/invoices`, {
      method: "POST",
      body: JSON.stringify({
        deal_id: deal.id,
        invoice_number: num,
        currency: deal.currency,
        default_tax_rate_pct: taxPct,
        lines: [{ description: deal.name, quantity: 1, unit_rate_minor: deal.base_fee_minor }],
        terms_anchor_type: deal.terms_anchor_type,
        terms_days: deal.terms_days,
      }),
    });
    await apiFetch(`/workspaces/${workspaceId}/invoices/${draft.id}/issue`, { method: "POST" });
    setMsg(`Invoice ${num} issued (Net ${deal.terms_days} days).`);
    await load();
  }

  async function recordFullReceipt(inv: any) {
    await apiFetch(`/workspaces/${workspaceId}/payments`, {
      method: "POST",
      body: JSON.stringify({
        payer_name: "Brand Payer",
        currency: inv.currency,
        amount_minor: inv.open_receivable_minor,
        receipt_date: new Date().toISOString().slice(0, 10),
        bank_reference: `UTR-${Date.now().toString().slice(-6)}`,
        allocations: [{ invoice_id: inv.id, amount_minor: inv.open_receivable_minor }],
      }),
    });
    setMsg(`Receipt recorded and allocated to ${inv.invoice_number}.`);
    await load();
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Deals, Brands &amp; Invoices</h1>
          <div className="subtitle">Integer minor-unit ledger with Decimal tax math, anchored Net-day terms, and append-only receipts.</div>
        </div>
      </div>

      {msg && <div className="banner">{msg}</div>}

      <div className="grid-2">
        <form className="card" onSubmit={addBrand}>
          <h3>1. Add Brand</h3>
          <div className="row">
            <input className="input" placeholder="Brand name (e.g. Nothing India)" value={brandName} onChange={(e) => setBrandName(e.target.value)} />
            <button className="btn btn-primary" type="submit">Add Brand</button>
          </div>
          <div className="subtitle" style={{ marginTop: 8 }}>Brands: {(rels.brands || []).map((b: any) => b.name).join(", ") || "None"}</div>
        </form>

        <form className="card" onSubmit={addDeal}>
          <h3>2. Add Brand Deal</h3>
          <div className="field">
            <label>Brand</label>
            <select className="input" value={dealBrandId} onChange={(e) => setDealBrandId(e.target.value)}>
              <option value="">Select brand...</option>
              {(rels.brands || []).map((b: any) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
          </div>
          <div className="grid-2">
            <div className="field">
              <label>Deal Name</label>
              <input className="input" placeholder="Q1 Reel Integration" value={dealName} onChange={(e) => setDealName(e.target.value)} />
            </div>
            <div className="field">
              <label>Base Fee (INR)</label>
              <input className="input" type="number" value={dealFeeMajor} onChange={(e) => setDealFeeMajor(e.target.value)} />
            </div>
          </div>
          <button className="btn btn-primary" type="submit">Create Deal</button>
        </form>
      </div>

      <div className="card" style={{ overflowX: "auto" }}>
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
          <h2 style={{ margin: 0 }}>Deals Pipeline</h2>
          <div className="row">
            <label style={{ margin: 0 }}>Invoice Tax %:</label>
            <input className="input" style={{ width: 80 }} value={taxPct} onChange={(e) => setTaxPct(e.target.value)} />
          </div>
        </div>
        {initialLoading ? (
          <SkeletonTableRows rows={3} />
        ) : !deals.length ? (
          <EmptyStateCard
            illustration={<RevenueLedgerPeep size={128} />}
            title="No brand deals tracked yet"
            description="Add a brand above and log your first sponsorship deal to issue Net-30 invoices and track receivables."
          />
        ) : (
          <table className="table">
            <thead>
              <tr><th>Deal</th><th>Brand</th><th>Stage</th><th>Base Fee</th><th>Terms</th><th>Action</th></tr>
            </thead>
            <tbody>
              {deals.map((d) => (
                <tr key={d.id}>
                  <td style={{ fontWeight: 600 }}>{d.name}</td>
                  <td>{d.brand_name}</td>
                  <td><span className={stateBadgeClass(d.pipeline_state)}>{d.pipeline_state}</span></td>
                  <td className="mono">{formatMinor(d.base_fee_minor, d.currency)}</td>
                  <td>Net {d.terms_days} ({d.terms_anchor_type})</td>
                  <td>
                    <button className="btn" onClick={() => createAndIssueInvoice(d)}>Issue Invoice</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card" style={{ overflowX: "auto" }}>
        <h2 style={{ marginTop: 0 }}>Invoices &amp; Receivables</h2>
        <table className="table">
          <thead>
            <tr><th>Invoice #</th><th>Status</th><th>Gross</th><th>Cash Paid</th><th>Open Receivable</th><th>Due Date</th><th>Action</th></tr>
          </thead>
          <tbody>
            {invoices.map((inv) => (
              <tr key={inv.id}>
                <td className="mono" style={{ fontWeight: 600 }}>{inv.invoice_number}</td>
                <td><span className={stateBadgeClass(inv.financial_status)}>{inv.financial_status}</span></td>
                <td className="mono">{formatMinor(inv.gross_minor, inv.currency)}</td>
                <td className="mono">{formatMinor(inv.allocated_cash_minor, inv.currency)}</td>
                <td className="mono">{formatMinor(inv.open_receivable_minor, inv.currency)}</td>
                <td>{inv.due_date || "Awaiting anchor"}</td>
                <td>
                  {inv.open_receivable_minor > 0 && (
                    <button className="btn btn-primary" onClick={() => recordFullReceipt(inv)}>Record Receipt</button>
                  )}
                </td>
              </tr>
            ))}
            {!invoices.length && <tr><td colSpan={7} className="subtitle">No invoices issued yet. Issue an invoice directly from any deal above.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}
