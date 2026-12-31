import { useState } from "react";
import { api } from "../api";
import { RiskBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";
import { usd } from "../utils";

export function Inbox() {
  const [level, setLevel] = useState<"manager" | "director">("manager");
  const q = usePolling(() => api.inbox(level), 2500, [level]);
  const rows = q.data ?? [];
  return (
    <div className="stack">
      <header className="row between"><h1>Approver inbox</h1>
        <div className="row">{(["manager", "director"] as const).map((l) => <button key={l} className={`chip ${level === l ? "on" : ""}`} onClick={() => setLevel(l)}>{l}</button>)}</div>
      </header>
      <p className="muted">{level === "director" ? "Directors can decide everything, including requests escalated from managers." : "Managers see requests up to the manager limit."}</p>
      {q.data && rows.length === 0 ? <div className="card empty"><h3>Nothing waiting</h3><p className="muted">Requests that need a person will appear here.</p></div> : (
        <ul className="plain">
          {rows.map((r) => (
            <li key={r.id} className="card row between">
              <div><a href={`#/requests/${r.id}`}><strong>{r.item}</strong></a><br /><small className="muted">{r.requester} · {r.vendor} · {usd(r.amount_usd)}</small></div>
              <div className="row"><RiskBadge risk={r.risk} /><span className="badge warn">{r.level}</span><a className="btn small" href={`#/requests/${r.id}`}>Review</a></div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
