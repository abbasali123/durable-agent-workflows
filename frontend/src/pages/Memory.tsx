import { useState } from "react";
import { api } from "../api";
import { usePolling } from "../hooks/usePolling";
import { usd } from "../utils";

export function Memory() {
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const eps = usePolling(api.episodes, 5000, []);
  const pol = usePolling(() => api.policies(term || undefined), 60000, [term]);
  return (
    <div className="stack">
      <h1>Agent memory</h1>
      <div className="two">
        <section className="card stack">
          <header><h3>Episodic memory</h3><p className="muted small">What happened to earlier requests. Recalled when a similar request comes in.</p></header>
          <table className="table"><thead><tr><th>Vendor / item</th><th className="num">Amount</th><th>Outcome</th></tr></thead>
            <tbody>{(eps.data ?? []).map((e) => (
              <tr key={e.request_id}><td><strong>{e.vendor}</strong><br /><small className="muted">{e.item}</small><br /><small>{e.reason}</small></td>
                <td className="num">{usd(e.amount_usd)}</td><td><span className={`badge ${e.outcome === "completed" ? "good" : e.outcome === "rejected" ? "bad" : "muted"}`}>{e.outcome}</span></td></tr>))}</tbody></table>
        </section>
        <section className="card stack">
          <header><h3>Semantic memory: policy</h3><p className="muted small">Searched by meaning, not by keyword.</p></header>
          <form className="row" onSubmit={(e) => { e.preventDefault(); setTerm(q); }}>
            <input aria-label="Search policy" placeholder="e.g. paying a blocked vendor" value={q} onChange={(e) => setQ(e.target.value)} style={{ flex: 1 }} />
            <button className="btn">Search</button>
          </form>
          <ul className="plain">{(pol.data ?? []).map((p) => (
            <li key={p.id}><strong>{p.title}</strong>{p.score != null && <span className="badge info" style={{ marginLeft: 8 }}>{p.score.toFixed(2)}</span>}<br /><span className="muted small">{p.body}</span></li>))}</ul>
        </section>
      </div>
    </div>
  );
}
