import type {
  AppConfig, DecisionIn, Episode, EventRow, NewRequest, Policy, RequestRow, Stats,
} from "./types";

const KEY = "durable.apiKey";
export const getApiKey = (): string => localStorage.getItem(KEY) ?? "";
export const setApiKey = (v: string): void => {
  if (v) localStorage.setItem(KEY, v);
  else localStorage.removeItem(KEY);
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const key = getApiKey();
  if (key) headers["X-API-Key"] = key;
  const res = await fetch(`/api${path}`, { ...init, headers: { ...headers, ...init.headers } });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}
const post = <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body), headers });

/** EventSource cannot set headers, so the key travels as a query parameter. */
export const streamUrl = (id: string, after = 0): string => {
  const key = getApiKey();
  return `/api/requests/${id}/stream?after=${after}${key ? `&api_key=${encodeURIComponent(key)}` : ""}`;
};

export const api = {
  config: () => request<AppConfig>("/config"),
  stats: () => request<Stats>("/stats"),
  list: () => request<RequestRow[]>("/requests"),
  get: (id: string) => request<RequestRow>(`/requests/${id}`),
  timeline: (id: string) => request<EventRow[]>(`/requests/${id}/timeline`),
  create: (b: NewRequest, idempotencyKey?: string) =>
    post<{ id: string; deduplicated: boolean }>("/requests", b, idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined),
  decide: (id: string, d: DecisionIn) => post<unknown>(`/requests/${id}/decision`, d),
  amend: (id: string, b: NewRequest) => post<unknown>(`/requests/${id}/amend`, b),
  cancel: (id: string) => post<unknown>(`/requests/${id}/cancel`),
  inbox: (level: string) => request<RequestRow[]>(`/inbox?level=${level}`),
  episodes: () => request<Episode[]>("/memory/episodes"),
  policies: (q?: string) => request<Policy[]>(`/memory/policies${q ? `?q=${encodeURIComponent(q)}` : ""}`),
};
