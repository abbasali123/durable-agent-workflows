import type { Status } from "./types";

export type Route = { name: "requests" | "new" | "inbox" | "memory" | "request"; id?: string };
export function parseRoute(hash: string): Route {
  const n = hash.replace(/^#\/?/, "");
  const m = /^requests\/([\w-]+)$/.exec(n);
  if (m) return { name: "request", id: m[1] };
  return { name: (["new", "inbox", "memory"].includes(n) ? n : "requests") as Route["name"] };
}
export const TERMINAL: Status[] = ["completed", "rejected", "expired", "failed", "cancelled"];
export const isTerminal = (s: Status): boolean => TERMINAL.includes(s);
export const usd = (x: number): string => x.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });

/** "2d 4h", "3h 10m", "45s" */
export function span(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s % 60}s`;
  return `${s}s`;
}
export const until = (iso: string | null | undefined, now = Date.now()): number | null =>
  iso ? (new Date(iso).getTime() - now) / 1000 : null;
export const clock = (iso: string): string => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export const STATUS_TONE: Record<Status, string> = {
  submitted: "muted", assessing: "info", awaiting_approval: "warn", approved: "good", fulfilling: "info",
  completed: "good", rejected: "bad", expired: "muted", failed: "bad", cancelled: "muted",
};
export const STATUS_LABEL = (s: Status): string => s.replace("_", " ");
