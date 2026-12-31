from __future__ import annotations

import asyncio

import httpx
import pytest_asyncio
from conftest import FAST, wait_status

from durable.api.app import create_app
from durable.config import Settings
from durable.workflow import PurchaseRequestWorkflow

BODY = {
    "requester": "dana",
    "item": "Standing desks",
    "vendor": "Globex Hardware",
    "department": "operations",
    "amount_usd": 2000,
}


@pytest_asyncio.fixture
async def api(h):
    s = Settings(database_url=h.settings.database_url, task_queue=h.queue, openai_api_key=None,
                 reminder_after_s=FAST.reminder_after_s, escalate_after_s=FAST.escalate_after_s, expire_after_s=FAST.expire_after_s)  # fmt: skip
    app = create_app(s, client=h.env.client, db=h.db)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c,
    ):
        c.settings = s  # type: ignore[attr-defined]
        yield c


async def test_health_and_config(api):
    assert (await api.get("/api/health")).json()["status"] == "ok"
    cfg = (await api.get("/api/config")).json()
    assert cfg["manager_limit"] == 5000 and cfg["model"] == "rule-based"


async def test_full_flow_through_the_api(api, h):
    r = await api.post("/api/requests", json=BODY)
    assert r.status_code == 201
    rid = r.json()["id"]
    await wait_status(h.env.client.get_workflow_handle(rid), "awaiting_approval")

    got = (await api.get(f"/api/requests/{rid}")).json()
    assert got["status"] == "awaiting_approval" and got["live"]["level"] == "manager"
    assert [i["id"] for i in (await api.get("/api/inbox?level=manager")).json()] == [rid]
    assert (await api.get("/api/inbox?level=director")).json()[0]["id"] == rid

    bad = await api.post(
        f"/api/requests/{rid}/decision",
        json={"approver": "x", "level": "manager", "approved": True},
    )
    assert bad.status_code == 200
    again = await api.post(
        f"/api/requests/{rid}/decision",
        json={"approver": "x", "level": "manager", "approved": True},
    )
    assert again.status_code == 409

    out = await h.env.client.get_workflow_handle(rid).result()
    assert out["status"] == "completed"
    done = (await api.get(f"/api/requests/{rid}")).json()
    assert done["status"] == "completed" and done["po_number"].startswith("PO-")
    kinds = [e["kind"] for e in (await api.get(f"/api/requests/{rid}/timeline")).json()]
    assert "agent.step" in kinds and "po.created" in kinds and "completed" in kinds
    assert (await api.get("/api/stats")).json()["by_status"]["completed"] == 1


async def test_decision_below_required_level_is_409(api, h):
    rid = (await api.post("/api/requests", json={**BODY, "amount_usd": 9000})).json()["id"]
    await wait_status(h.env.client.get_workflow_handle(rid), "awaiting_approval")
    r = await api.post(
        f"/api/requests/{rid}/decision",
        json={"approver": "m", "level": "manager", "approved": True},
    )
    assert r.status_code == 409 and "director" in r.json()["detail"]


async def test_idempotency_key_prevents_duplicates(api, h):
    k = {"Idempotency-Key": "abc-123"}
    first = (await api.post("/api/requests", json=BODY, headers=k)).json()
    second = (await api.post("/api/requests", json=BODY, headers=k)).json()
    assert first["id"] == second["id"] and second["deduplicated"] is True
    # Let the workflow settle before the test ends: terminating one mid-activity stalls the
    # time-skipping test server for the tests that follow.
    await wait_status(h.env.client.get_workflow_handle(first["id"]), "awaiting_approval")
    assert len(await h.db.fetch("SELECT 1 FROM requests")) == 1


async def test_validation_and_not_found(api):
    assert (await api.post("/api/requests", json={**BODY, "amount_usd": -5})).status_code == 422
    assert (await api.get("/api/requests/nope")).status_code == 404
    assert (await api.post("/api/requests/nope/cancel")).status_code == 404


async def test_amend_and_cancel(api, h):
    rid = (await api.post("/api/requests", json=BODY)).json()["id"]
    handle = h.env.client.get_workflow_handle(rid)
    await wait_status(handle, "awaiting_approval")
    assert (
        await api.post(f"/api/requests/{rid}/amend", json={**BODY, "amount_usd": 9900})
    ).status_code == 202
    for _ in range(100):
        if (await handle.query(PurchaseRequestWorkflow.state)).level == "director":
            break
        await asyncio.sleep(0.05)
    assert (await api.post(f"/api/requests/{rid}/cancel")).status_code == 202
    for _ in range(100):
        if (await h.db.get_request(rid))["status"] == "cancelled":
            break
        await asyncio.sleep(0.05)
    assert (await api.post(f"/api/requests/{rid}/cancel")).status_code == 409
    assert (await api.post(f"/api/requests/{rid}/amend", json=BODY)).status_code == 409


async def test_sse_stream_ends_with_done(api, h):
    rid = (await api.post("/api/requests", json={**BODY, "amount_usd": 100})).json()["id"]
    events = []
    async with api.stream("GET", f"/api/requests/{rid}/stream") as r:
        async for line in r.aiter_lines():
            if line.startswith("event:"):
                events.append(line.split(": ", 1)[1])
            if line.startswith("event: done"):
                break
    assert events[0] in ("event", "state") and events[-1] == "done" and "state" in events


async def test_memory_endpoints(api):
    eps = (await api.get("/api/memory/episodes")).json()
    assert {e["vendor"] for e in eps} >= {"Initech Consulting", "Acme Cloud"}
    pol = (await api.get("/api/memory/policies", params={"q": "blocked vendor payment"})).json()
    assert pol and pol[0]["id"] == "pol-vendors"
    assert len((await api.get("/api/memory/policies")).json()) >= 6


async def test_api_key_is_enforced_when_set(h, db):
    s = Settings(database_url=h.settings.database_url, task_queue=h.queue, api_key="s3cret")
    app = create_app(s, client=h.env.client, db=db)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c,
    ):
        assert (await c.get("/api/requests")).status_code == 401
        assert (await c.get("/api/requests", headers={"X-API-Key": "s3cret"})).status_code == 200
        assert (await c.get("/api/health")).status_code == 200
