import type { Assessment } from "../types";
import { RiskBadge } from "./StatusBadge";

const TOOL_LABEL: Record<string, string> = {
  check_vendor: "Vendor check", check_budget: "Budget check", recall_similar_requests: "Earlier requests (episodic memory)", lookup_policy: "Policy search (semantic memory)",
};

function summarise(tool: string, r: unknown): string {
  const x = r as Record<string, unknown> & unknown[];
  if (tool === "check_vendor") return `${x.name}: ${x.status}${x.notes ? ` — ${x.notes}` : ""}`;
  if (tool === "check_budget") return x.known ? `${x.department}: $${Number(x.remaining).toLocaleString()} left${x.would_exceed ? " (would exceed)" : ""}` : "no budget on file";
  if (Array.isArray(r)) return tool === "lookup_policy" ? (r as { title: string }[]).map((p) => p.title).join(", ") || "nothing relevant"
    : (r as { request_id: string; vendor: string; outcome: string }[]).map((e) => `${e.vendor} → ${e.outcome}`).join("; ") || "no similar requests";
  return JSON.stringify(r);
}

export function AssessmentCard({ a }: { a: Assessment }) {
  return (
    <section className="card stack">
      <header className="row between">
        <h3>Agent assessment</h3>
        <div className="row"><RiskBadge risk={a.risk} /><span className="badge info">route: {a.route}</span></div>
      </header>
      <p>{a.summary}</p>
      {a.risk_reasons.length > 0 && <ul className="reasons">{a.risk_reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
      {a.route !== a.llm_route && <p className="small warnline">The model suggested “{a.llm_route}”; policy raised it to “{a.route}”.</p>}
      {a.revisions > 0 && <p className="small"><strong>Reflection:</strong> revised {a.revisions}×. <span className="muted">{a.critique}</span></p>}
      <details>
        <summary>Plan and evidence ({a.evidence.length} tool calls)</summary>
        <ol className="plan">{a.plan.map((p) => <li key={p}>{p}</li>)}</ol>
        <ul className="plain">
          {a.evidence.map((e, i) => <li key={i}><strong>{TOOL_LABEL[e.tool] ?? e.tool}</strong><br /><span className="muted small">{summarise(e.tool, e.result)}</span></li>)}
        </ul>
      </details>
    </section>
  );
}
