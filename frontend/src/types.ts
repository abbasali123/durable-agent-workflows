export type Status =
  | "submitted" | "assessing" | "awaiting_approval" | "approved" | "fulfilling"
  | "completed" | "rejected" | "expired" | "failed" | "cancelled";
export type Route = "auto" | "manager" | "director";
export type Level = "manager" | "director";

export interface Evidence { tool: string; args: Record<string, unknown>; result: unknown }
export interface Assessment {
  summary: string; risk: "low" | "medium" | "high"; risk_reasons: string[]; policy_findings: string[];
  plan: string[]; evidence: Evidence[]; critique: string; revisions: number;
  llm_route: Route; route: Route; route_reasons: string[];
}
export interface Live {
  status: Status; level: Level | null; reminders_sent: number; escalated: boolean;
  next_deadline: string | null; expires_at: string | null; po_number: string | null;
}
export interface RequestRow {
  id: string; requester: string; item: string; vendor: string; department: string; amount_usd: number;
  justification: string; status: Status; level: Level | null; risk: string | null; route: string | null;
  assessment: Assessment | null; decided_by: string | null; po_number: string | null; detail: string;
  created_at: string; updated_at: string; live?: Live | null;
}
export interface EventRow { id: number; at: string; source: string; kind: string; message: string; data: Record<string, unknown> }
export interface NewRequest { requester: string; item: string; vendor: string; department: string; amount_usd: number; justification: string }
export interface DecisionIn { approver: string; level: Level; approved: boolean; comment: string }
export interface AppConfig {
  auto_approve_limit: number; manager_limit: number; reminder_after_s: number; escalate_after_s: number;
  expire_after_s: number; model: string; task_queue: string;
}
export interface Episode { request_id: string; vendor: string; item: string; department: string; amount_usd: number; outcome: string; reason: string; created_at: string }
export interface Policy { id: string; title: string; body: string; score?: number }
export interface Stats { by_status: Record<string, number>; total: number }
