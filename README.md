# Durable Agent Workflows

A purchase-request approval process run by an AI agent and a human, built to **survive crashes, deploys and week-long waits**. Each request is a [Temporal](https://temporal.io) workflow. An agent built with LangGraph assesses it, a person approves it (possibly days later), and a saga fulfils it. The service can be killed at any point and the request carries on where it was.

![Requests](docs/screenshots/01-requests.png)

## What it shows

| Concern | How it is handled |
|---|---|
| **Outlives processes** | The workflow's state lives in Temporal's history. Restart the API, the worker or the whole host and nothing is lost. |
| **Human waits of days** | `wait_condition` with timers: a reminder every `REMINDER_AFTER_S`, escalation manager → director after `ESCALATE_AFTER_S`, expiry after `EXPIRE_AFTER_S`. Costs nothing while idle. |
| **Crash recovery mid-agent** | The LangGraph agent checkpoints every step to Postgres. A retried activity resumes from the last checkpoint instead of re-running (and re-paying for) the earlier LLM calls. |
| **Retries and compensation** | Retry policies per activity, non-retryable business errors (`InsufficientBudget`), and a saga that releases the budget reservation if the purchase order cannot be created. |
| **Validated human input** | The decision is a Temporal **Update** with a validator, so a manager cannot approve a director-level request and a request cannot be decided twice. The API returns the reason as a `409`. |
| **Idempotent side effects** | Budget, purchase order and notifications are keyed by request id; a retry never double-spends. `Idempotency-Key` on `POST /api/requests` prevents duplicate workflows. |
| **Live UI** | The API streams the event log over server-sent events. |
| **Memory** | *Semantic*: policy documents searched by embedding. *Episodic*: what happened to earlier requests, recalled for similar vendors and items. |
| **Agent patterns** | Planner-executor (plan), ReAct (tool loop), reflection (critic, up to 2 revisions), and a deterministic guardrail. |

**The model cannot lower the approval route.** `finalize` takes the stricter of the model's recommendation and what policy requires (amount, vendor standing, budget). The UI shows when policy overrode the model.

## Architecture

```mermaid
flowchart LR
  UI[React UI] -->|REST + SSE| API[FastAPI]
  API -->|start / update / signal / query| T[(Temporal server)]
  T <-->|tasks| W[Worker]
  W --> A1[assess_request activity]
  A1 --> G[LangGraph agent]
  G <-->|checkpoints| PG[(Postgres)]
  W --> A2[budget, PO, notify, episode activities]
  A2 --> PG
  API --> PG
  G -->|tool calls| PG
  G -.->|LLM + embeddings| OAI[OpenAI]
```

The agent graph:

```mermaid
flowchart LR
  plan --> investigate
  investigate -->|tool calls| tools --> investigate
  investigate --> draft --> reflect
  reflect -->|material gap, max 2x| draft
  reflect --> finalize
```

The workflow:

```mermaid
stateDiagram-v2
  [*] --> assessing
  assessing --> awaiting_approval: route manager or director
  assessing --> fulfilling: route auto
  awaiting_approval --> awaiting_approval: reminder / escalate to director
  awaiting_approval --> assessing: amended
  awaiting_approval --> fulfilling: approved
  awaiting_approval --> rejected
  awaiting_approval --> expired
  fulfilling --> completed: budget reserved, PO created
  fulfilling --> failed: compensate (release budget)
  awaiting_approval --> cancelled
```

## Screenshots

| | |
|---|---|
| ![Waiting](docs/screenshots/02-waiting-escalated.png) **Escalated request** with reminders, countdowns and the live timeline | ![Completed](docs/screenshots/03-completed.png) **Completed**: agent assessment, approval, saga, purchase order |
| ![Blocked](docs/screenshots/04-blocked-vendor.png) **Blocked vendor** goes to a director | ![Inbox](docs/screenshots/06-inbox.png) **Approver inbox** |
| ![Memory](docs/screenshots/07-memory.png) **Episodic and semantic memory** | ![New](docs/screenshots/05-new-request.png) **New request** |

## Run it

```bash
cp .env.example .env            # add OPENAI_API_KEY to use gpt-4o-mini; leave empty for the built-in rule-based model
docker compose up -d --build
```

| | |
|---|---|
| App | http://localhost:3000 |
| API docs | http://localhost:8000/docs |
| Temporal UI | http://localhost:8233 (inspect histories, timers and retries) |

To see reminders and escalation within a minute, start with short timers:

```bash
REMINDER_AFTER_S=25 ESCALATE_AFTER_S=70 EXPIRE_AFTER_S=3000 docker compose up -d
```

### Kill the worker mid-run

```bash
python scripts/crash_demo.py
```

It starts a request, kills the worker after three agent steps, restarts it, and prints the timeline: the plan step ran once and the agent logs `Resuming from checkpoint before 'tools'`.

### Without Docker

```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"
temporal server start-dev                  # or any Temporal server
export DATABASE_URL=postgresql://...       # a Postgres you can use
durable migrate && durable seed
durable worker &  durable serve            # API on :8000
npm --prefix frontend ci && npm --prefix frontend run dev    # UI on :5173
```

## API

| | |
|---|---|
| `POST /api/requests` | Start a workflow. Honours `Idempotency-Key`. |
| `GET /api/requests`, `/{id}` | Read model, plus the live workflow state for open requests. |
| `GET /api/requests/{id}/timeline` | Event log (agent steps, timers, side effects). |
| `GET /api/requests/{id}/stream` | Server-sent events: `event`, `state`, `done`. |
| `POST /api/requests/{id}/decision` | Temporal Update; `409` with the validator's reason if refused. |
| `POST /api/requests/{id}/amend` | Signal: the agent assesses the amended request again. |
| `POST /api/requests/{id}/cancel` | Cancels the workflow; cleanup releases any reserved budget. |
| `GET /api/inbox?level=` | Requests a manager or director can decide. |
| `GET /api/memory/episodes`, `/policies?q=` | Episodic memory and semantic policy search. |
| `GET /api/config`, `/stats`, `/health` | |

Set `API_KEY` to require an `X-API-Key` header (or `?api_key=` for SSE).

## Configuration

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `postgresql://durable:durable@localhost:5432/durable` | Read model, memory, events and LangGraph checkpoints |
| `TEMPORAL_ADDRESS` / `TEMPORAL_NAMESPACE` / `TASK_QUEUE` | `localhost:7233` / `default` / `purchase-requests` | |
| `OPENAI_API_KEY` | empty | With a key: `gpt-4o-mini` and `text-embedding-3-small`. Empty: deterministic rule-based model and hashing embedder |
| `AUTO_APPROVE_LIMIT` / `MANAGER_LIMIT` | `500` / `5000` | USD thresholds |
| `REMINDER_AFTER_S` / `ESCALATE_AFTER_S` / `EXPIRE_AFTER_S` | 1 day / 3 days / 14 days | Frozen into each workflow when it starts |
| `CHAOS_PO_FAILURES` / `CHAOS_NOTIFY_FAILURES` | `0` | Fail the first N attempts of an activity, to watch retries |
| `DEMO_MODE` | `false` | Force the rule-based model even if a key is set |
| `API_KEY` | empty | Protect the API |

## Tests

```bash
export TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/some_test_db   # tables are truncated
pytest -q                       # 31 tests
npm --prefix frontend test      # 9 tests
```

- **Workflow tests** run on Temporal's **time-skipping test server**: a three-day wait, reminders, escalation, expiry, rejection, update validation, flaky-ERP retries, a notification that never works (the order stands), a budget shortfall, a PO outage that triggers compensation, amendment, cancellation, and a replay-determinism check against recorded history.
- **Agent tests** cover routing, the policy guardrail (a lenient model cannot lower the route), reflection using episodic memory, and **checkpoint-restart**: the graph is killed mid-run, then resumed with a new Postgres connection pool, and earlier nodes are not re-run.
- **API tests** drive the real FastAPI app against the Temporal test server: the full flow, `409` on a refused decision, idempotency, SSE ending in `done`, memory endpoints and API-key enforcement.

CI (`.github/workflows/ci.yml`) runs lint, the backend suite with a Postgres service, the frontend typecheck, tests and build, and both Docker builds.

## Layout

```
src/durable/
  workflow.py     deterministic workflow: timers, update, saga
  activities.py   side effects, idempotent on request_id
  agent/          LangGraph graph, tools, LLM layer (OpenAI or rule-based)
  memory.py       semantic and episodic memory
  api/app.py      FastAPI
  worker.py       Temporal worker + Postgres checkpointer
  db.py, migrations/
frontend/         React + Vite + TypeScript
scripts/          crash_demo.py, capture_screenshots.py
```

## License

MIT
