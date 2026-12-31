import type { EventRow } from "../types";
import { clock } from "../utils";

const ICON: Record<string, string> = {
  "workflow.started": "▶", "agent.step": "🧠", "agent.resume": "↻", reminder: "⏰", escalated: "⬆", "decision.approved": "✔",
  "decision.rejected": "✖", "decision.auto": "⚙", completed: "✔", expired: "⌛", cancelled: "■", "fulfilment.failed": "!",
  "po.created": "🧾", "budget.reserved": "$", "budget.released": "↩", notified: "✉", "request.amended": "✎",
};
const tone = (k: string): string =>
  k === "agent.resume" || k === "reminder" || k === "escalated" ? "warn" : k.includes("failed") || k.includes("rejected") ? "bad" : k === "completed" || k.includes("approved") ? "good" : "";

export function Timeline({ events, live }: { events: EventRow[]; live: boolean }) {
  return (
    <section className="card">
      <header className="row between"><h3>Timeline</h3>{live && <span className="badge info">● live</span>}</header>
      {events.length === 0 ? <p className="muted">Nothing yet.</p> : (
        <ol className="timeline">
          {events.map((e) => (
            <li key={e.id} className={`tl ${tone(e.kind)}`}>
              <span className="tl-icon" aria-hidden>{ICON[e.kind] ?? "•"}</span>
              <div><div>{e.message}</div><small className="muted">{clock(e.at)} · {e.source}</small></div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
