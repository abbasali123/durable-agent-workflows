import { api } from "../api";
import { RiskBadge, StatusBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";
import { usd } from "../utils";

export function Requests() {
  const list = usePolling(api.list, 2500, []);
  const stats = usePolling(api.stats, 4000, []);
  const rows = list.data ?? [];
  const by = stats.data?.by_status ?? {};
  const open = (by.assessing ?? 0) + (by.awaiting_approval ?? 0) + (by.fulfilling ?? 0) + (by.submitted ?? 0);
  return (
    <div className="stack">
      <header className="row between"><h1>Purchase requests</h1><a className="btn primary" href="#/new">New request</a></header>
      <div className="kpis">
        <div className="kpi"><small className="muted">total</small><strong>{stats.data?.total ?? "–"}</strong></div>
        <div className="kpi"><small className="muted">in flight</small><strong>{open}</strong></div>
        <div className="kpi"><small className="muted">waiting for a human</small><strong>{by.awaiting_approval ?? 0}</strong></div>
        <div className="kpi"><small className="muted">completed</small><strong>{by.completed ?? 0}</strong></div>
      </div>
      {list.error && <p className="error">{list.error}</p>}
      {list.data && rows.length === 0 ? (
        <div className="card empty"><h3>No requests yet</h3><p className="muted">Submit one and watch the workflow run.</p><a className="btn primary" href="#/new">New request</a></div>
      ) : (
        <div className="card scroll">
          <table className="table">
            <thead><tr><th>Request</th><th>Vendor</th><th>Department</th><th className="num">Amount</th><th>Status</th><th>Risk</th><th>Needs</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td><a href={`#/requests/${r.id}`}>{r.item}</a><br /><small className="muted">{r.requester} · {r.id}</small></td>
                  <td>{r.vendor}</td><td>{r.department}</td><td className="num">{usd(r.amount_usd)}</td>
                  <td><StatusBadge status={r.status} /></td><td><RiskBadge risk={r.risk} /></td>
                  <td>{r.status === "awaiting_approval" ? r.level : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
