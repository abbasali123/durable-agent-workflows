import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import type { RequestRow } from "./types";

const CONFIG = { auto_approve_limit: 500, manager_limit: 5000, reminder_after_s: 86400, escalate_after_s: 259200, expire_after_s: 1209600, model: "rule-based", task_queue: "q" };
const row = (o: Partial<RequestRow> = {}): RequestRow => ({
  id: "req-1", requester: "Dana", item: "Standing desks", vendor: "Globex Hardware", department: "operations", amount_usd: 2400, justification: "",
  status: "awaiting_approval", level: "manager", risk: "medium", route: "manager", assessment: null, decided_by: null, po_number: null, detail: "",
  created_at: "2030-01-01T00:00:00Z", updated_at: "2030-01-01T00:00:00Z", ...o,
});

type Handler = (url: string, init?: RequestInit) => unknown | Response;
function mockApi(h: Handler) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const out = url === "/api/config" ? CONFIG : h(url, init);
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out ?? {}), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}
beforeEach(() => { window.location.hash = ""; });
afterEach(() => vi.unstubAllGlobals());

test("lists requests with status and stats", async () => {
  mockApi((u) => u === "/api/requests" ? [row(), row({ id: "req-2", item: "Keyboards", status: "completed", level: null })] : u === "/api/stats" ? { total: 2, by_status: { awaiting_approval: 1, completed: 1 } } : []);
  render(<App />);
  expect(await screen.findByText("Standing desks")).toBeInTheDocument();
  expect(screen.getByText("Keyboards")).toBeInTheDocument();
  expect(screen.getByText("awaiting approval")).toBeInTheDocument();
  expect(await screen.findByText(/manager ≤ \$5,000/)).toBeInTheDocument();
});

test("approver can decide, and a refused decision shows the server's reason", async () => {
  const calls = mockApi((u) => {
    if (u === "/api/requests/req-1") return row({ live: { status: "awaiting_approval", level: "manager", reminders_sent: 2, escalated: false, next_deadline: "2030-01-02T00:00:00Z", expires_at: "2030-01-15T00:00:00Z", po_number: null } });
    if (u.endsWith("/decision")) return new Response(JSON.stringify({ detail: "this request needs director-level approval" }), { status: 409, headers: { "Content-Type": "application/json" } });
    return [];
  });
  window.location.hash = "#/requests/req-1";
  render(<App />);
  expect(await screen.findByText("Waiting for manager approval")).toBeInTheDocument();
  expect(screen.getByText("reminders sent").nextSibling).toHaveTextContent("2");
  const approve = screen.getByRole("button", { name: "Approve" });
  expect(approve).toBeDisabled(); // needs a name
  await userEvent.type(screen.getByLabelText("Your name"), "Morgan");
  await userEvent.click(approve);
  expect(await screen.findByRole("alert")).toHaveTextContent("director-level");
  const post = calls.find((c) => c.url.endsWith("/decision"))!;
  expect(JSON.parse(post.init!.body as string)).toMatchObject({ approver: "Morgan", level: "manager", approved: true });
});

test("shows the agent assessment, including when policy overrode the model", async () => {
  mockApi((u) => u === "/api/requests/req-1" ? row({ status: "completed", po_number: "PO-1", decided_by: "morgan", assessment: {
    summary: "Dana asks for desks.", risk: "high", risk_reasons: ["Vendor is blocked"], policy_findings: [], plan: ["Check vendor"], evidence: [{ tool: "check_vendor", args: {}, result: { name: "X", status: "blocked", notes: "bad" } }],
    critique: "ignored a rejection", revisions: 1, llm_route: "manager", route: "director", route_reasons: ["vendor is blocked"] } }) : []);
  window.location.hash = "#/requests/req-1";
  render(<App />);
  expect(await screen.findByText("Dana asks for desks.")).toBeInTheDocument();
  expect(screen.getByText(/policy raised it to “director”/)).toBeInTheDocument();
  expect(screen.getByText(/Purchase order PO-1/)).toBeInTheDocument();
});

test("new request posts an idempotency key and opens the request", async () => {
  const calls = mockApi((u, i) => i?.method === "POST" ? { id: "req-9", deduplicated: false } : u === "/api/requests/req-9" ? row({ id: "req-9" }) : []);
  window.location.hash = "#/new";
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Submit request" }));
  await waitFor(() => expect(window.location.hash).toBe("#/requests/req-9"));
  const post = calls.find((c) => c.init?.method === "POST")!;
  expect((post.init!.headers as Record<string, string>)["Idempotency-Key"]).toBeTruthy();
  expect(JSON.parse(post.init!.body as string)).toMatchObject({ vendor: "Globex Hardware", amount_usd: 2400 });
});

test("inbox switches between manager and director views", async () => {
  const calls = mockApi((u) => u.startsWith("/api/inbox") ? [row()] : []);
  window.location.hash = "#/inbox";
  render(<App />);
  expect(await screen.findByText("Standing desks")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "director" }));
  await waitFor(() => expect(calls.some((c) => c.url === "/api/inbox?level=director")).toBe(true));
});

test("asks for an API key when the server requires one", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "no" }), { status: 401, headers: { "Content-Type": "application/json" } })));
  render(<App />);
  expect(await screen.findByText(/requires an API key/)).toBeInTheDocument();
});
