"""Kill the worker in the middle of the agent's run and watch the workflow carry on.

Needs the stack from `docker compose up -d` (set COMPOSE_PROJECT_NAME if you used another project name).
What you should see: the worker dies after a few agent steps; nothing progresses; when a worker comes back
Temporal retries the activity, LangGraph finds its Postgres checkpoint and resumes ("agent.resume"), and the
plan and tool calls that had already run are not repeated.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import httpx

API = os.environ.get("API_URL", "http://localhost:8000")
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "durable-agent-workflows")


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", "-p", PROJECT, *args], check=True, capture_output=True)


def events(c: httpx.Client, rid: str) -> list[dict]:
    return c.get(f"/api/requests/{rid}/timeline").json()


def main() -> int:
    c = httpx.Client(base_url=API, timeout=15)
    body = {
        "requester": "Sam",
        "item": "Standing desks (10)",
        "vendor": "Globex Hardware",
        "department": "operations",
        "amount_usd": 2400,
        "justification": "New office layout.",
    }
    rid = c.post("/api/requests", json=body).json()["id"]
    print(f"started {rid}")

    while sum(e["kind"] == "agent.step" for e in events(c, rid)) < 3:
        time.sleep(0.3)
    compose("kill", "worker")
    done = [e["message"] for e in events(c, rid) if e["kind"] == "agent.step"]
    print(f"\n*** worker killed after {len(done)} agent steps: {done}")

    time.sleep(8)
    status = c.get(f"/api/requests/{rid}").json()["status"]
    print(f"8s later the request is still '{status}': nobody is working on it, but nothing is lost")

    compose("up", "-d", "worker")
    print(
        "*** worker restarted; Temporal will retry the activity once the dead attempt's heartbeat times out (<= 60s)"
    )
    deadline = time.time() + 240
    while time.time() < deadline:
        if c.get(f"/api/requests/{rid}").json()["status"] == "awaiting_approval":
            break
        time.sleep(2)
    else:
        print("did not finish in time")
        return 1

    evs = events(c, rid)
    print("\ntimeline:")
    for e in evs:
        print(f"  {e['kind']:<18} {e['message'][:95]}")
    planned = sum(e["message"].startswith("Planned") for e in evs)
    resumed = sum(e["kind"] == "agent.resume" for e in evs)
    print(f"\nplan step ran {planned}x, resumed from checkpoint {resumed}x")
    return 0 if planned == 1 and resumed >= 1 else 1


if __name__ == "__main__":
    sys.exit(main())
