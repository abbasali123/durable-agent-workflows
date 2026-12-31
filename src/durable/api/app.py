"""HTTP API. It never does the work itself: it starts workflows, sends them decisions and reads their
state. The workflow, not this process, owns the request's lifecycle, so the API can restart freely."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from temporalio.client import Client, WorkflowUpdateFailedError
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from durable import __version__
from durable.config import Settings, get_settings
from durable.db import Database
from durable.embeddings import make_embedder
from durable.memory import EpisodicMemory, SemanticMemory
from durable.models import TERMINAL, Decision, RequestIn, RunInput, WorkflowConfig
from durable.seed import seed
from durable.worker import connect
from durable.workflow import PurchaseRequestWorkflow

log = logging.getLogger("durable.api")
QUERY_TIMEOUT = timedelta(seconds=4)


def create_app(
    settings: Settings | None = None, client: Client | None = None, db: Database | None = None
) -> FastAPI:
    s = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = db or await Database(s.database_url).open()
        await app.state.db.migrate()
        if not await app.state.db.fetchone("SELECT 1 AS x FROM policy_docs LIMIT 1"):
            await seed(app.state.db, make_embedder(s))
        app.state.client = client or await connect(s)
        yield
        if not db:
            await app.state.db.close()

    app = FastAPI(title="Durable Agent Workflows", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in s.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def auth(
        x_api_key: str | None = Header(default=None), api_key: str | None = Query(default=None)
    ) -> None:
        if s.api_key and (x_api_key or api_key) != s.api_key.get_secret_value():
            raise HTTPException(401, "invalid or missing API key")

    def D(request: Request) -> Database:
        return request.app.state.db

    def C(request: Request) -> Client:
        return request.app.state.client

    def workflow_config() -> WorkflowConfig:
        return WorkflowConfig(
            auto_approve_limit=s.auto_approve_limit, manager_limit=s.manager_limit, reminder_after_s=s.reminder_after_s,
            escalate_after_s=s.escalate_after_s, expire_after_s=s.expire_after_s,
        )  # fmt: skip

    async def live_state(client: Client, rid: str) -> dict[str, Any] | None:
        """Ask the running workflow itself. None if there is no worker to answer."""
        try:
            st = await client.get_workflow_handle(rid).query(
                PurchaseRequestWorkflow.state, rpc_timeout=QUERY_TIMEOUT
            )
            return jsonable_encoder(st)
        except Exception:
            return None

    # ------------------------------------------------------------------ meta
    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        ok_db = await D(request).ping()
        return {"status": "ok" if ok_db else "degraded", "database": ok_db, "version": __version__}

    @app.get("/api/config", dependencies=[Depends(auth)])
    async def config() -> dict[str, Any]:
        return {
            "auto_approve_limit": s.auto_approve_limit, "manager_limit": s.manager_limit, "reminder_after_s": s.reminder_after_s,
            "escalate_after_s": s.escalate_after_s, "expire_after_s": s.expire_after_s, "task_queue": s.task_queue,
            "model": s.llm_model if s.use_real_llm else "rule-based", "temporal_namespace": s.temporal_namespace,
        }  # fmt: skip

    # ------------------------------------------------------------------ requests
    @app.post("/api/requests", status_code=201, dependencies=[Depends(auth)])
    async def create_request(
        body: RequestIn, request: Request, idempotency_key: str | None = Header(default=None)
    ) -> dict[str, Any]:
        """Start a workflow. A retried POST with the same Idempotency-Key returns the same request instead of a second one."""
        rid = "req-" + (
            hashlib.sha1(idempotency_key.encode()).hexdigest()[:12]
            if idempotency_key
            else uuid.uuid4().hex[:12]
        )
        if idempotency_key and await D(request).get_request(rid):
            return {"id": rid, "deduplicated": True}
        try:
            await C(request).start_workflow(
                PurchaseRequestWorkflow.run, RunInput(request_id=rid, request=body, config=workflow_config()), id=rid,
                task_queue=s.task_queue, id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )  # fmt: skip
        except Exception as e:
            if type(e).__name__ == "WorkflowAlreadyStartedError":
                return {"id": rid, "deduplicated": True}
            raise HTTPException(503, f"could not start workflow: {e}") from e
        # Show it in lists straight away; the workflow's first activity will confirm the same row.
        await D(request).insert_request(rid, body.model_dump())
        return {"id": rid, "deduplicated": False}

    @app.get("/api/requests", dependencies=[Depends(auth)])
    async def list_requests(
        request: Request, status: str | None = None, limit: int = Query(100, le=500)
    ) -> list[dict[str, Any]]:
        return jsonable_encoder(await D(request).list_requests(status=status, limit=limit))

    @app.get("/api/requests/{rid}", dependencies=[Depends(auth)])
    async def get_request(rid: str, request: Request) -> dict[str, Any]:
        row = await D(request).get_request(rid)
        if not row:
            raise HTTPException(404, "request not found")
        out = jsonable_encoder(row)
        out["live"] = None if row["status"] in TERMINAL else await live_state(C(request), rid)
        return out

    @app.get("/api/requests/{rid}/timeline", dependencies=[Depends(auth)])
    async def timeline(rid: str, request: Request, after: int = 0) -> list[dict[str, Any]]:
        return jsonable_encoder(await D(request).list_events(rid, after))

    @app.post("/api/requests/{rid}/decision", dependencies=[Depends(auth)])
    async def decide(rid: str, body: Decision, request: Request) -> dict[str, Any]:
        """Send the human decision into the running workflow as an Update; its validator can refuse it."""
        try:
            st = (
                await C(request)
                .get_workflow_handle(rid)
                .execute_update(
                    PurchaseRequestWorkflow.decide, body, rpc_timeout=timedelta(seconds=15)
                )
            )
        except WorkflowUpdateFailedError as e:
            cause = e.cause
            raise HTTPException(
                409, cause.message if isinstance(cause, ApplicationError) else str(cause)
            ) from e
        except RPCError as e:
            raise HTTPException(
                404 if e.status == RPCStatusCode.NOT_FOUND else 409,
                "request is not accepting decisions",
            ) from e
        return jsonable_encoder(st)

    @app.post("/api/requests/{rid}/amend", status_code=202, dependencies=[Depends(auth)])
    async def amend(rid: str, body: RequestIn, request: Request) -> dict[str, Any]:
        row = await D(request).get_request(rid)
        if not row:
            raise HTTPException(404, "request not found")
        if row["status"] not in ("assessing", "awaiting_approval"):
            raise HTTPException(409, f"request is {row['status']} and can no longer be amended")
        await C(request).get_workflow_handle(rid).signal(PurchaseRequestWorkflow.amend, body)
        return {"accepted": True}

    @app.post("/api/requests/{rid}/cancel", status_code=202, dependencies=[Depends(auth)])
    async def cancel(rid: str, request: Request) -> dict[str, Any]:
        row = await D(request).get_request(rid)
        if not row:
            raise HTTPException(404, "request not found")
        if row["status"] in TERMINAL:
            raise HTTPException(409, f"request is already {row['status']}")
        await C(request).get_workflow_handle(rid).cancel()
        return {"accepted": True}

    @app.get("/api/requests/{rid}/stream", dependencies=[Depends(auth)])
    async def stream(rid: str, request: Request, after: int = 0) -> StreamingResponse:
        """Server-sent events: every new log line, state changes, and a final `done`."""
        db_ = D(request)
        if not await db_.get_request(rid):
            raise HTTPException(404, "request not found")

        async def gen() -> AsyncIterator[str]:
            last_id, last_sig, idle = after, None, 0
            while True:
                if await request.is_disconnected():
                    return
                for ev in await db_.list_events(rid, last_id):
                    last_id = ev["id"]
                    yield f"id: {ev['id']}\nevent: event\ndata: {json.dumps(jsonable_encoder(ev))}\n\n"
                    idle = 0
                row = await db_.get_request(rid)
                if row:
                    sig = (row["status"], row["level"], row["updated_at"])
                    if sig != last_sig:
                        last_sig = sig
                        yield f"event: state\ndata: {json.dumps(jsonable_encoder(row))}\n\n"
                        idle = 0
                    if row["status"] in TERMINAL and not await db_.list_events(rid, last_id):
                        yield f"event: done\ndata: {json.dumps({'status': row['status']})}\n\n"
                        return
                idle += 1
                if idle % 30 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.4)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------ inbox & memory
    @app.get("/api/inbox", dependencies=[Depends(auth)])
    async def inbox(
        request: Request, level: str = Query("manager", pattern="^(manager|director)$")
    ) -> list[dict[str, Any]]:
        """Requests a person at this level can decide. Directors see manager-level ones too."""
        rows = await D(request).list_requests(
            status="awaiting_approval", level=None if level == "director" else "manager"
        )
        return jsonable_encoder(rows)

    @app.get("/api/memory/episodes", dependencies=[Depends(auth)])
    async def episodes(request: Request) -> list[dict[str, Any]]:
        return jsonable_encoder(await EpisodicMemory(D(request), make_embedder(s)).recent(100))

    @app.get("/api/memory/policies", dependencies=[Depends(auth)])
    async def policies(request: Request, q: str | None = None) -> list[dict[str, Any]]:
        mem = SemanticMemory(D(request), make_embedder(s))
        return await mem.search(q, k=5) if q else await mem.all()

    @app.get("/api/stats", dependencies=[Depends(auth)])
    async def stats(request: Request) -> dict[str, Any]:
        rows = await D(request).fetch(
            "SELECT status, count(*)::int AS n FROM requests GROUP BY status"
        )
        return {
            "by_status": {r["status"]: r["n"] for r in rows},
            "total": sum(r["n"] for r in rows),
        }

    return app
