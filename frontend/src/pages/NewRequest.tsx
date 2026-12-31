import { useMemo, useState } from "react";
import { api } from "../api";
import type { AppConfig, NewRequest as Body } from "../types";
import { usd } from "../utils";

const EXAMPLES: { label: string; body: Body }[] = [
  { label: "Small purchase", body: { requester: "Dana", item: "Ergonomic keyboards", vendor: "Globex Hardware", department: "operations", amount_usd: 320, justification: "Replace worn keyboards for the support floor." } },
  { label: "Needs a manager", body: { requester: "Sam", item: "Standing desks (10)", vendor: "Globex Hardware", department: "operations", amount_usd: 2400, justification: "New office layout." } },
  { label: "Vendor rejected before", body: { requester: "Priya", item: "Customer data feed", vendor: "Umbrella Data", department: "engineering", amount_usd: 800, justification: "Enrich leads." } },
  { label: "Director level", body: { requester: "Lee", item: "Annual observability platform", vendor: "Acme Cloud", department: "engineering", amount_usd: 9000, justification: "Consolidate monitoring." } },
];

export function NewRequest({ config }: { config: AppConfig | null }) {
  const [b, setB] = useState<Body>(EXAMPLES[1].body);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const key = useMemo(() => crypto.randomUUID(), []);
  const set = <K extends keyof Body>(k: K, v: Body[K]) => setB((x) => ({ ...x, [k]: v }));
  const route = !config ? null : b.amount_usd <= config.auto_approve_limit ? "auto-approved if the vendor is approved" : b.amount_usd <= config.manager_limit ? "manager" : "director";

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try { const r = await api.create(b, key); window.location.hash = `#/requests/${r.id}`; }
    catch (x) { setErr(x instanceof Error ? x.message : String(x)); setBusy(false); }
  }
  return (
    <div className="stack narrow">
      <h1>New purchase request</h1>
      <div className="row wrap">{EXAMPLES.map((x) => <button key={x.label} type="button" className="chip" onClick={() => setB(x.body)}>{x.label}</button>)}</div>
      <form className="card stack" onSubmit={(e) => void submit(e)}>
        <div className="row wrap">
          <label className="field grow">Requester<input required value={b.requester} onChange={(e) => set("requester", e.target.value)} /></label>
          <label className="field grow">Department<input required value={b.department} onChange={(e) => set("department", e.target.value)} /></label>
        </div>
        <label className="field">Item<input required minLength={2} value={b.item} onChange={(e) => set("item", e.target.value)} /></label>
        <div className="row wrap">
          <label className="field grow">Vendor<input required value={b.vendor} onChange={(e) => set("vendor", e.target.value)} /></label>
          <label className="field">Amount (USD)<input required type="number" min={1} step="any" value={b.amount_usd} onChange={(e) => set("amount_usd", Number(e.target.value))} /></label>
        </div>
        <label className="field">Justification<textarea rows={3} value={b.justification} onChange={(e) => set("justification", e.target.value)} /></label>
        {route && <p className="muted small">{usd(b.amount_usd)} → likely route: <strong>{route}</strong>. The agent may raise this (never lower it) after checking the vendor, budget and history.</p>}
        {err && <p className="error" role="alert">{err}</p>}
        <div><button className="btn primary" disabled={busy || !(b.amount_usd > 0)}>{busy ? "Submitting…" : "Submit request"}</button></div>
      </form>
    </div>
  );
}
