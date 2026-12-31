CREATE TABLE requests (
  id            text PRIMARY KEY,
  requester     text NOT NULL,
  item          text NOT NULL,
  vendor        text NOT NULL,
  department    text NOT NULL,
  amount_usd    double precision NOT NULL,
  justification text NOT NULL DEFAULT '',
  status        text NOT NULL,
  level         text,
  risk          text,
  route         text,
  assessment    jsonb,
  decided_by    text,
  po_number     text,
  detail        text NOT NULL DEFAULT '',
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX requests_status_idx ON requests (status, created_at DESC);

-- What happened, in order. Written by activities (and by the agent as it works), read by the UI.
CREATE TABLE events (
  id         bigserial PRIMARY KEY,
  request_id text NOT NULL,
  at         timestamptz NOT NULL DEFAULT now(),
  source     text NOT NULL,
  kind       text NOT NULL,
  message    text NOT NULL,
  data       jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX events_request_idx ON events (request_id, id);

-- Semantic memory: policy and guidance documents the agent can search.
CREATE TABLE policy_docs (
  id        text PRIMARY KEY,
  title     text NOT NULL,
  body      text NOT NULL,
  embedding real[] NOT NULL
);

-- Episodic memory: what happened to earlier requests.
CREATE TABLE episodes (
  id         bigserial PRIMARY KEY,
  request_id text NOT NULL UNIQUE,
  vendor     text NOT NULL,
  item       text NOT NULL,
  department text NOT NULL,
  amount_usd double precision NOT NULL,
  outcome    text NOT NULL,
  reason     text NOT NULL DEFAULT '',
  embedding  real[] NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE vendors (
  name   text PRIMARY KEY,
  status text NOT NULL CHECK (status IN ('approved', 'blocked', 'unknown')),
  notes  text NOT NULL DEFAULT ''
);

CREATE TABLE budgets (
  department    text PRIMARY KEY,
  monthly_limit double precision NOT NULL,
  spent         double precision NOT NULL DEFAULT 0
);

-- Side effects, each idempotent on request_id so a retried activity cannot do them twice.
CREATE TABLE reservations (
  request_id text PRIMARY KEY,
  department text NOT NULL,
  amount_usd double precision NOT NULL,
  released   boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE purchase_orders (
  po_number  text PRIMARY KEY,
  request_id text NOT NULL UNIQUE,
  vendor     text NOT NULL,
  amount_usd double precision NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE notifications (
  id         bigserial PRIMARY KEY,
  request_id text NOT NULL,
  kind       text NOT NULL,
  recipient  text NOT NULL,
  body       text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (request_id, kind, recipient)
);
