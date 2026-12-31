import { api } from "../api";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { AssessmentCard } from "../components/AssessmentCard";
import { RiskBadge, StatusBadge } from "../components/StatusBadge";
import { Timeline } from "../components/Timeline";
import { useEvents } from "../hooks/useEvents";
import { usePolling } from "../hooks/usePolling";
import { isTerminal, usd } from "../utils";

export function RequestDetail({ id }: { id: string }) {
  const req = usePolling(() => api.get(id), 2000, [id]);
  const { events, live } = useEvents(id);
  const r = req.data;
  if (req.error && !r) return <p className="error">{req.error}</p>;
  if (!r) return <p className="muted">Loading…</p>;
  const active = !isTerminal(r.status);
  return (
    <div className="stack">
      <header className="row between">
        <div><a href="#/" className="small">← all requests</a><h1>{r.item}</h1>
          <p className="muted">{r.requester} · {r.department} · {r.vendor} · {usd(r.amount_usd)}</p></div>
        <div className="row"><RiskBadge risk={r.risk} /><StatusBadge status={r.status} />
          {active && <button className="btn small danger" onClick={() => void api.cancel(id).then(req.refresh)}>Cancel</button>}</div>
      </header>
      {r.justification && <p className="card muted">“{r.justification}”</p>}
      {r.status === "awaiting_approval" && <ApprovalPanel req={r} live={r.live ?? null} onDone={req.refresh} />}
      {r.status === "completed" && <div className="card result good-card"><strong>Purchase order {r.po_number}</strong> created. Approved by {r.decided_by}.</div>}
      {(r.status === "rejected" || r.status === "failed" || r.status === "expired") && <div className="card result bad-card"><strong>{r.status}</strong>{r.decided_by ? ` by ${r.decided_by}` : ""}{r.detail ? ` — ${r.detail}` : ""}</div>}
      <div className="two">
        {r.assessment ? <AssessmentCard a={r.assessment} /> : <section className="card muted">{r.status === "assessing" ? "The agent is working on an assessment…" : "No assessment yet."}</section>}
        <Timeline events={events} live={live} />
      </div>
    </div>
  );
}
