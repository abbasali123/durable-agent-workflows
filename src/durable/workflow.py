"""The purchase-request workflow. It can run for weeks: it survives worker restarts and deploys because
Temporal replays its history. So this file is deterministic: no I/O, no clocks, no randomness. Everything
with a side effect is an activity."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from durable.activities import (
        Activities,
        AssessArgs,
        EpisodeArgs,
        NotifyArgs,
        PoArgs,
        ReserveArgs,
        Transition,
    )
    from durable.models import (
        LEVEL_RANK,
        Assessment,
        Decision,
        Outcome,
        RequestIn,
        RunInput,
        StateView,
        TimelineEntry,
    )

QUICK = RetryPolicy(initial_interval=timedelta(seconds=1), maximum_attempts=5)
AGENT = RetryPolicy(
    initial_interval=timedelta(seconds=2), backoff_coefficient=2.0, maximum_attempts=5
)
ERP = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=6,
)
MAIL = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=60),
    maximum_attempts=8,
)
SHORT = timedelta(seconds=30)


@workflow.defn
class PurchaseRequestWorkflow:
    def __init__(self) -> None:
        self.status = "submitted"
        self.request: RequestIn | None = None
        self.round = 1
        self.level: str | None = None
        self.assessment: Assessment | None = None
        self.decision: Decision | None = None
        self.reminders = 0
        self.escalated = False
        self.next_deadline: str | None = None
        self.expires_at: str | None = None
        self.po: str | None = None
        self.detail = ""
        self.timeline: list[TimelineEntry] = []
        self._decision: Decision | None = None
        self._amended: RequestIn | None = None
        self._reserved = False

    # ------------------------------------------------------------------ messages from outside
    @workflow.update
    async def decide(self, d: Decision) -> StateView:
        self._decision = d
        return self._state()

    @decide.validator
    def _validate_decide(self, d: Decision) -> None:
        if self.status != "awaiting_approval" or self.level is None:
            raise ValueError(f"request is {self.status}, not awaiting approval")
        if self._decision is not None:
            raise ValueError("a decision has already been recorded")
        if LEVEL_RANK[d.level] < LEVEL_RANK[self.level]:
            raise ValueError(f"this request needs {self.level}-level approval")

    @workflow.signal
    def amend(self, request: RequestIn) -> None:
        if self.status in ("assessing", "awaiting_approval"):
            self._amended = request

    @workflow.query
    def state(self) -> StateView:
        return self._state()

    @workflow.query
    def timeline_entries(self) -> list[TimelineEntry]:
        return self.timeline

    # ------------------------------------------------------------------ helpers
    def _state(self) -> StateView:
        return StateView(
            request_id=workflow.info().workflow_id, status=self.status, level=self.level, reminders_sent=self.reminders,  # type: ignore[arg-type]
            escalated=self.escalated, next_deadline=self.next_deadline, expires_at=self.expires_at, assessment=self.assessment,
            decision=self.decision, po_number=self.po, detail=self.detail,
        )  # fmt: skip

    def _mark(self, kind: str, message: str, **data: object) -> None:
        self.timeline.append(
            TimelineEntry(
                at=workflow.now().isoformat(), kind=kind, message=message, data=dict(data)
            )
        )

    async def _transition(
        self,
        rid: str,
        status: str | None = None,
        kind: str = "status",
        message: str = "",
        **kw: object,
    ) -> None:
        level = kw.pop("level", self.level if status == "awaiting_approval" else None)
        if status:
            self.status = status
        if message:
            self._mark(kind, message)
        await workflow.execute_activity_method(
            Activities.log_transition,
            Transition(request_id=rid, status=status, kind=kind, message=message, level=level, **kw),  # type: ignore[arg-type]
            start_to_close_timeout=SHORT, retry_policy=QUICK,
        )  # fmt: skip

    async def _notify(
        self, rid: str, kind: str, recipient: str, body: str, *, best_effort: bool = False
    ) -> None:
        try:
            await workflow.execute_activity_method(
                Activities.notify, NotifyArgs(request_id=rid, kind=kind, recipient=recipient, body=body),
                start_to_close_timeout=SHORT, retry_policy=MAIL,
            )  # fmt: skip
        except ActivityError:
            if not best_effort:
                raise
            self._mark("notify.failed", f"{kind} to {recipient} could not be delivered")

    # ------------------------------------------------------------------ run
    @workflow.run
    async def run(self, inp: RunInput) -> Outcome:
        rid, cfg = inp.request_id, inp.config
        self.request = inp.request
        try:
            await workflow.execute_activity_method(
                Activities.record_request, inp, start_to_close_timeout=SHORT, retry_policy=QUICK
            )
            self._mark("workflow.started", "Request received")
            outcome = await self._process(rid, cfg)
        except asyncio.CancelledError:
            await self._cleanup_after_cancel(rid)
            raise
        await self._record_episode(rid, outcome)
        return outcome

    async def _process(self, rid: str, cfg) -> Outcome:  # noqa: ANN001
        while True:
            assert self.request is not None
            self.level, self.decision, self._decision = None, None, None
            await self._transition(
                rid,
                "assessing",
                "assessing",
                f"Agent is assessing the request (round {self.round})",
            )
            self.assessment = await workflow.execute_activity_method(
                Activities.assess_request, AssessArgs(request_id=rid, round=self.round, request=self.request, config=cfg),
                start_to_close_timeout=timedelta(minutes=10), heartbeat_timeout=timedelta(seconds=60), retry_policy=AGENT,
            )  # fmt: skip
            if self._amended:
                await self._apply_amendment(rid)
                continue
            if self.assessment.route == "auto":
                self.decision = Decision(
                    approver="auto-policy",
                    level="manager",
                    approved=True,
                    comment="Within the auto-approve limit",
                )
                await self._transition(
                    rid, None, "decision.auto", "Auto-approved by policy", decided_by="auto-policy"
                )
                break
            self.level = self.assessment.route
            self.next_deadline = None
            await self._transition(
                rid,
                "awaiting_approval",
                "awaiting_approval",
                f"Waiting for {self.level} approval ({'; '.join(self.assessment.route_reasons)})",
            )
            await self._notify(
                rid, "approval-request", f"{self.level}-approvers", self.assessment.summary
            )
            how = await self._wait_for_human(rid, cfg)
            if how == "amended":
                await self._apply_amendment(rid)
                continue
            if how == "expired":
                await self._transition(
                    rid,
                    "expired",
                    "expired",
                    f"No decision within {cfg.expire_after_s}s; the request expired",
                    detail="Expired without a decision",
                )
                await self._notify(
                    rid,
                    "expired",
                    self.request.requester,
                    "Your purchase request expired without a decision.",
                    best_effort=True,
                )
                return Outcome(
                    request_id=rid, status="expired", reason="No decision before the deadline"
                )
            break

        d = self.decision or self._decision
        assert d is not None
        self.decision = d
        if not d.approved:
            await self._transition(
                rid,
                "rejected",
                "decision.rejected",
                f"Rejected by {d.approver} ({d.level})",
                decided_by=d.approver,
                detail=d.comment,
            )
            await self._notify(
                rid, "decision", self.request.requester, f"Rejected: {d.comment}", best_effort=True
            )
            return Outcome(
                request_id=rid,
                status="rejected",
                decided_by=d.approver,
                reason=d.comment or "Rejected",
            )
        return await self._fulfil(rid, d)

    async def _apply_amendment(self, rid: str) -> None:
        self.request, self._amended = self._amended, None
        self.round += 1
        await workflow.execute_activity_method(
            Activities.record_request, RunInput(request_id=rid, request=self.request), start_to_close_timeout=SHORT, retry_policy=QUICK  # type: ignore[arg-type]
        )  # fmt: skip
        self._mark("amended", f"Request amended; reassessing (round {self.round})")

    async def _wait_for_human(self, rid: str, cfg) -> str:  # noqa: ANN001
        """Wait for a decision, sending reminders, escalating manager -> director, and finally expiring."""
        start = workflow.now()
        self.expires_at = (start + timedelta(seconds=cfg.expire_after_s)).isoformat()
        while True:
            if self._decision:
                self.decision = self._decision
                return "decided"
            if self._amended:
                return "amended"
            elapsed = (workflow.now() - start).total_seconds()
            candidates = [(cfg.expire_after_s, "expire")]
            nxt = (self.reminders + 1) * cfg.reminder_after_s
            if cfg.reminder_after_s > 0 and nxt < cfg.expire_after_s:
                candidates.append((nxt, "remind"))
            if (
                self.level == "manager"
                and not self.escalated
                and cfg.escalate_after_s < cfg.expire_after_s
            ):
                candidates.append((cfg.escalate_after_s, "escalate"))
            at, kind = min(
                candidates, key=lambda c: (c[0], ("escalate", "remind", "expire").index(c[1]))
            )
            self.next_deadline = (start + timedelta(seconds=at)).isoformat()
            wait = max(at - elapsed, 0.0)
            try:
                await workflow.wait_condition(
                    lambda: self._decision is not None or self._amended is not None,
                    timeout=timedelta(seconds=wait),
                )
                continue  # woken by a decision or amendment
            except TimeoutError:
                pass
            if kind == "expire":
                return "expired"
            if kind == "escalate":
                self.escalated, self.level = True, "director"
                await self._transition(
                    rid,
                    None,
                    "escalated",
                    "No manager decision in time; escalated to a director",
                    level="director",
                )
                await self._notify(
                    rid,
                    "escalation",
                    "director-approvers",
                    f"Escalated from manager: {self.assessment.summary if self.assessment else ''}",
                )
            else:
                self.reminders += 1
                await self._transition(
                    rid,
                    None,
                    "reminder",
                    f"Reminder {self.reminders} sent to {self.level} approvers",
                )
                await self._notify(
                    rid,
                    f"reminder-{self.reminders}",
                    f"{self.level}-approvers",
                    "Still waiting for your decision.",
                )

    async def _fulfil(self, rid: str, d: Decision) -> Outcome:
        """Saga: reserve budget, then raise the PO. If the PO cannot be created the budget is given back."""
        assert self.request is not None
        self.next_deadline = None
        await self._transition(
            rid,
            "fulfilling",
            "decision.approved",
            f"Approved by {d.approver} ({d.level})",
            decided_by=d.approver,
        )
        try:
            await workflow.execute_activity_method(
                Activities.reserve_budget, ReserveArgs(request_id=rid, department=self.request.department, amount_usd=self.request.amount_usd),
                start_to_close_timeout=SHORT, retry_policy=QUICK,
            )  # fmt: skip
            self._reserved = True
            self.po = await workflow.execute_activity_method(
                Activities.create_purchase_order, PoArgs(request_id=rid, vendor=self.request.vendor, amount_usd=self.request.amount_usd),
                start_to_close_timeout=SHORT, retry_policy=ERP,
            )  # fmt: skip
        except ActivityError as e:
            reason = e.cause.message if isinstance(e.cause, ApplicationError) else str(e.cause or e)
            if self._reserved:
                await workflow.execute_activity_method(
                    Activities.release_budget, rid, start_to_close_timeout=SHORT, retry_policy=QUICK
                )
                self._reserved = False
            await self._transition(
                rid, "failed", "fulfilment.failed", f"Fulfilment failed: {reason}", detail=reason
            )
            await self._notify(
                rid,
                "failure",
                self.request.requester,
                f"Approved but could not be fulfilled: {reason}",
                best_effort=True,
            )
            return Outcome(request_id=rid, status="failed", decided_by=d.approver, reason=reason)
        await self._transition(
            rid, "completed", "completed", f"Purchase order {self.po} created", po_number=self.po
        )
        # The order exists; failing to send the email must not undo it.
        await self._notify(
            rid,
            "decision",
            self.request.requester,
            f"Approved. Purchase order {self.po}.",
            best_effort=True,
        )
        return Outcome(
            request_id=rid,
            status="completed",
            po_number=self.po,
            decided_by=d.approver,
            reason=d.comment or "Approved",
        )

    async def _record_episode(self, rid: str, o: Outcome) -> None:
        assert self.request is not None
        await workflow.execute_activity_method(
            Activities.record_episode, EpisodeArgs(request_id=rid, request=self.request, outcome=o.status, reason=o.reason),
            start_to_close_timeout=SHORT, retry_policy=QUICK,
        )  # fmt: skip

    async def _cleanup_after_cancel(self, rid: str) -> None:
        if self._reserved:
            await workflow.execute_activity_method(
                Activities.release_budget, rid, start_to_close_timeout=SHORT, retry_policy=QUICK
            )
        await self._transition(
            rid, "cancelled", "cancelled", "Request cancelled", detail="Cancelled"
        )
