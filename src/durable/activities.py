"""Activities: everything with a side effect. The workflow itself stays deterministic and only decides
what to run and when. Each activity is safe to retry: writes are idempotent on request_id."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel
from temporalio import activity
from temporalio.exceptions import ApplicationError

from durable.agent.graph import run_assessment
from durable.agent.llm import get_chat_model
from durable.agent.tools import build_tools
from durable.config import Settings
from durable.db import Database
from durable.embeddings import Embedder, make_embedder
from durable.memory import EpisodicMemory, SemanticMemory
from durable.models import Assessment, RequestIn, RunInput, WorkflowConfig


class Transition(BaseModel):
    """Move the read model to a new status and leave a line in the event log."""

    request_id: str
    status: str | None = None
    level: str | None = None
    detail: str | None = None
    decided_by: str | None = None
    po_number: str | None = None
    kind: str = "status"
    message: str = ""
    source: str = "workflow"
    data: dict[str, Any] = {}


class AssessArgs(BaseModel):
    request_id: str
    round: int
    request: RequestIn
    config: WorkflowConfig


class ReserveArgs(BaseModel):
    request_id: str
    department: str
    amount_usd: float


class PoArgs(BaseModel):
    request_id: str
    vendor: str
    amount_usd: float


class NotifyArgs(BaseModel):
    request_id: str
    kind: str
    recipient: str
    body: str


class EpisodeArgs(BaseModel):
    request_id: str
    request: RequestIn
    outcome: str
    reason: str


@dataclass
class Deps:
    db: Database
    settings: Settings
    embedder: Embedder
    llm: BaseChatModel
    checkpointer: Any  # AsyncPostgresSaver in production, InMemorySaver in tests


def make_deps(
    db: Database, settings: Settings, checkpointer: Any, llm: BaseChatModel | None = None
) -> Deps:
    return Deps(
        db, settings, make_embedder(settings), llm or get_chat_model(settings), checkpointer
    )


class Activities:
    def __init__(self, deps: Deps):
        self.d = deps

    @activity.defn
    async def record_request(self, run: RunInput) -> None:
        existed = await self.d.db.count_events(run.request_id, "workflow.started") > 0
        await self.d.db.insert_request(run.request_id, run.request.model_dump())
        if existed:
            await self.d.db.add_event(
                run.request_id,
                "workflow",
                "request.amended",
                "Request amended; the agent will assess it again",
            )
        else:
            await self.d.db.add_event(
                run.request_id,
                "workflow",
                "workflow.started",
                f"Request submitted by {run.request.requester}",
            )

    @activity.defn
    async def log_transition(self, t: Transition) -> None:
        fields = {k: v for k, v in {"status": t.status, "level": t.level, "detail": t.detail,
                                    "decided_by": t.decided_by, "po_number": t.po_number}.items() if v is not None}  # fmt: skip
        await self.d.db.update_request(t.request_id, **fields)
        if t.message:
            await self.d.db.add_event(t.request_id, t.source, t.kind, t.message, t.data)

    @activity.defn
    async def assess_request(self, a: AssessArgs) -> Assessment:
        """Run the LangGraph agent. It heartbeats at every node and resumes from its Postgres checkpoint
        if this activity is retried after a crash, a timeout or a worker restart."""
        d = self.d
        emb = d.embedder
        tools = build_tools(
            d.db, SemanticMemory(d.db, emb), EpisodicMemory(d.db, emb), a.request_id
        )

        async def hook(node: str, message: str, data: dict[str, Any]) -> None:
            activity.heartbeat(node)
            await d.db.add_event(
                a.request_id,
                "agent",
                "agent.resume" if node == "resume" else "agent.step",
                message,
                {"node": node, **data},
            )

        result = await run_assessment(
            d.llm, tools, d.checkpointer, f"{a.request_id}:r{a.round}", a.request.model_dump(), a.config.model_dump(), hook
        )  # fmt: skip
        await d.db.update_request(
            a.request_id, risk=result.risk, route=result.route, assessment=result.model_dump()
        )
        return result

    @activity.defn
    async def reserve_budget(self, a: ReserveArgs) -> None:
        """Hold the money. Idempotent: a retry after a crash finds its own reservation and returns."""
        async with self.d.db.pool.connection() as c, c.transaction():
            cur = await c.execute(
                "SELECT released FROM reservations WHERE request_id=%s FOR UPDATE", (a.request_id,)
            )
            row = await cur.fetchone()
            if row and not row["released"]:
                return
            cur = await c.execute(
                "UPDATE budgets SET spent = spent + %s WHERE lower(department)=lower(%s) AND spent + %s <= monthly_limit",
                (a.amount_usd, a.department, a.amount_usd),
            )  # fmt: skip
            if cur.rowcount == 0:
                raise ApplicationError(
                    f"{a.department} budget cannot cover ${a.amount_usd:,.0f}",
                    type="InsufficientBudget",
                    non_retryable=True,
                )
            await c.execute(
                """INSERT INTO reservations (request_id, department, amount_usd) VALUES (%s,%s,%s)
                   ON CONFLICT (request_id) DO UPDATE SET released=false, department=EXCLUDED.department, amount_usd=EXCLUDED.amount_usd""",
                (a.request_id, a.department, a.amount_usd),
            )  # fmt: skip
        await self.d.db.add_event(
            a.request_id,
            "activity",
            "budget.reserved",
            f"Reserved ${a.amount_usd:,.0f} from {a.department}",
        )

    @activity.defn
    async def release_budget(self, request_id: str) -> None:
        """Compensation for reserve_budget."""
        async with self.d.db.pool.connection() as c, c.transaction():
            cur = await c.execute(
                "UPDATE reservations SET released=true WHERE request_id=%s AND NOT released RETURNING department, amount_usd",
                (request_id,),
            )
            row = await cur.fetchone()
            if row:
                await c.execute(
                    "UPDATE budgets SET spent = spent - %s WHERE lower(department)=lower(%s)",
                    (row["amount_usd"], row["department"]),
                )
        await self.d.db.add_event(
            request_id, "activity", "budget.released", "Released the reserved budget"
        )

    @activity.defn
    async def create_purchase_order(self, a: PoArgs) -> str:
        attempt = activity.info().attempt
        if attempt <= self.d.settings.chaos_po_failures:
            raise RuntimeError(f"simulated ERP outage (attempt {attempt})")
        po = "PO-" + hashlib.sha1(a.request_id.encode()).hexdigest()[:8].upper()
        await self.d.db.execute(
            "INSERT INTO purchase_orders (po_number, request_id, vendor, amount_usd) VALUES (%s,%s,%s,%s) ON CONFLICT (request_id) DO NOTHING",
            po, a.request_id, a.vendor, a.amount_usd,
        )  # fmt: skip
        await self.d.db.add_event(
            a.request_id,
            "activity",
            "po.created",
            f"Purchase order {po} created",
            {"po_number": po, "attempt": attempt},
        )
        return po

    @activity.defn
    async def notify(self, a: NotifyArgs) -> None:
        attempt = activity.info().attempt
        if attempt <= self.d.settings.chaos_notify_failures:
            raise RuntimeError(f"simulated mail outage (attempt {attempt})")
        n = await self.d.db.execute(
            "INSERT INTO notifications (request_id, kind, recipient, body) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            a.request_id, a.kind, a.recipient, a.body,
        )  # fmt: skip
        if n:
            await self.d.db.add_event(
                a.request_id,
                "activity",
                "notified",
                f"{a.kind} sent to {a.recipient}",
                {"attempt": attempt},
            )

    @activity.defn
    async def record_episode(self, a: EpisodeArgs) -> None:
        r = a.request
        await EpisodicMemory(self.d.db, self.d.embedder).record(
            a.request_id, r.vendor, r.item, r.department, r.amount_usd, a.outcome, a.reason
        )

    def all(self) -> list:
        return [self.record_request, self.log_transition, self.assess_request, self.reserve_budget, self.release_budget,
                self.create_purchase_order, self.notify, self.record_episode]  # fmt: skip
