"""Data passed between the API, the workflow and the activities. All pydantic, so Temporal's pydantic
data converter can serialise them and they stay validated at every boundary."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Route = Literal["auto", "manager", "director"]
Risk = Literal["low", "medium", "high"]
Status = Literal[
    "submitted",
    "assessing",
    "awaiting_approval",
    "approved",
    "fulfilling",
    "completed",
    "rejected",
    "expired",
    "failed",
    "cancelled",
]
TERMINAL: set[str] = {"completed", "rejected", "expired", "failed", "cancelled"}
LEVEL_RANK = {"manager": 1, "director": 2}


class RequestIn(BaseModel):
    requester: str = Field(min_length=1, max_length=120)
    item: str = Field(min_length=2, max_length=240)
    vendor: str = Field(min_length=1, max_length=160)
    department: str = Field(default="engineering", min_length=1, max_length=80)
    amount_usd: float = Field(gt=0, le=10_000_000)
    justification: str = Field(default="", max_length=4000)


class WorkflowConfig(BaseModel):
    """Policy and timers, frozen when the workflow starts so a config change never alters a running one."""

    auto_approve_limit: float = 500.0
    manager_limit: float = 5000.0
    reminder_after_s: int = 86_400
    escalate_after_s: int = 259_200
    expire_after_s: int = 1_209_600


class RunInput(BaseModel):
    request_id: str
    request: RequestIn
    config: WorkflowConfig = WorkflowConfig()


class Evidence(BaseModel):
    tool: str
    args: dict[str, Any] = {}
    result: Any = None


class Assessment(BaseModel):
    summary: str
    risk: Risk
    risk_reasons: list[str] = []
    policy_findings: list[str] = []
    plan: list[str] = []
    evidence: list[Evidence] = []
    critique: str = ""
    revisions: int = 0
    llm_route: Route = "manager"
    route: Route = "manager"  # never lower than what policy requires, whatever the model said
    route_reasons: list[str] = []


class Decision(BaseModel):
    approver: str = Field(min_length=1, max_length=120)
    level: Literal["manager", "director"]
    approved: bool
    comment: str = Field(default="", max_length=2000)


class TimelineEntry(BaseModel):
    at: str
    kind: str
    message: str
    data: dict[str, Any] = {}


class StateView(BaseModel):
    request_id: str
    status: Status
    level: str | None = None
    reminders_sent: int = 0
    escalated: bool = False
    next_deadline: str | None = None  # when the next reminder, escalation or expiry happens
    expires_at: str | None = None
    assessment: Assessment | None = None
    decision: Decision | None = None
    po_number: str | None = None
    detail: str = ""


class Outcome(BaseModel):
    request_id: str
    status: Status
    po_number: str | None = None
    decided_by: str | None = None
    reason: str = ""
