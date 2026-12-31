import { useState } from "react";
import { api } from "../api";
import type { Level, Live, RequestRow } from "../types";
import { span, until } from "../utils";
import { useNow } from "../hooks/useNow";

export function ApprovalPanel({ req, live, onDone }: { req: RequestRow; live: Live | null; onDone: () => void }) {
  const [approver, setApprover] = useState("");
  const [level, setLevel] = useState<Level>(req.level ?? "manager");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const now = useNow();
  const next = until(live?.next_deadline, now);
  const exp = until(live?.expires_at, now);
  const needed = live?.level ?? req.level;

  async function send(approved: boolean) {
    setBusy(true); setErr(null);
    try { await api.decide(req.id, { approver: approver.trim(), level, approved, comment }); onDone(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  return (
    <section className="card stack">
      <header className="row between"><h3>Waiting for {needed} approval</h3>{live?.escalated && <span className="badge warn">escalated</span>}</header>
      <div className="countdowns">
        <div><small className="muted">next timer</small><strong>{next == null ? "–" : span(next)}</strong></div>
        <div><small className="muted">expires in</small><strong>{exp == null ? "–" : span(exp)}</strong></div>
        <div><small className="muted">reminders sent</small><strong>{live?.reminders_sent ?? 0}</strong></div>
      </div>
      <p className="muted small">This request is a Temporal workflow. It keeps waiting through restarts, sends reminders, escalates a manager request to a director, and expires if nobody decides.</p>
      <div className="row wrap">
        <label className="field">Your name<input value={approver} onChange={(e) => setApprover(e.target.value)} placeholder="e.g. Morgan" /></label>
        <label className="field">Acting as
          <select value={level} onChange={(e) => setLevel(e.target.value as Level)}><option value="manager">manager</option><option value="director">director</option></select>
        </label>
      </div>
      <label className="field">Comment<input value={comment} onChange={(e) => setComment(e.target.value)} /></label>
      {err && <p className="error" role="alert">{err}</p>}
      <div className="row">
        <button className="btn primary" disabled={busy || !approver.trim()} onClick={() => void send(true)}>Approve</button>
        <button className="btn danger" disabled={busy || !approver.trim()} onClick={() => void send(false)}>Reject</button>
      </div>
    </section>
  );
}
