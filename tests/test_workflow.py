from __future__ import annotations

import pytest
from conftest import DAY, FAST, wait_status
from temporalio.client import WorkflowFailureError, WorkflowUpdateFailedError
from temporalio.exceptions import CancelledError
from temporalio.worker import Replayer

from durable.models import Decision, RequestIn
from durable.workflow import PurchaseRequestWorkflow


def approve(level="manager", ok=True, who="morgan", comment="ok"):
    return Decision(approver=who, level=level, approved=ok, comment=comment)


async def test_small_request_is_auto_approved_and_fulfilled(h, rid):
    out = await (await h.start(rid, amount_usd=200)).result()
    assert out.status == "completed" and out.po_number and out.decided_by == "auto-policy"
    row = await h.db.get_request(rid)
    assert row["status"] == "completed" and row["po_number"] == out.po_number
    assert await h.db.fetchone("SELECT 1 AS x FROM purchase_orders WHERE request_id=%s", rid)
    assert await h.db.fetchone(
        "SELECT 1 AS x FROM episodes WHERE request_id=%s", rid
    )  # the episode was remembered


async def test_manager_approves_after_days_idle(h, rid):
    handle = await h.start(
        rid,
        cfg=FAST.model_copy(
            update={
                "reminder_after_s": 86400,
                "escalate_after_s": 10 * 86400,
                "expire_after_s": 20 * 86400,
            }
        ),
    )
    await wait_status(handle, "awaiting_approval")
    await h.env.sleep(2.5 * DAY)  # the workflow has been idle for days
    state = await handle.query(PurchaseRequestWorkflow.state)
    assert state.reminders_sent == 2 and state.level == "manager"
    await handle.execute_update(PurchaseRequestWorkflow.decide, approve())
    out = await handle.result()
    assert out.status == "completed" and out.decided_by == "morgan"
    assert await h.db.count_events(rid, "reminder") == 2


async def test_escalates_to_director_then_director_decides(h, rid):
    handle = await h.start(rid)
    await wait_status(handle, "awaiting_approval")
    await h.env.sleep(8000)  # past the 7200s escalation
    state = await handle.query(PurchaseRequestWorkflow.state)
    assert state.escalated and state.level == "director"
    with pytest.raises(
        WorkflowUpdateFailedError
    ):  # a manager can no longer decide: it is a director's call now
        await handle.execute_update(PurchaseRequestWorkflow.decide, approve("manager"))
    await handle.execute_update(PurchaseRequestWorkflow.decide, approve("director", who="riley"))
    assert (await handle.result()).decided_by == "riley"
    assert (await h.db.get_request(rid))["level"] == "director"


async def test_expires_without_decision(h, rid):
    out = await (await h.start(rid)).result()  # time-skipping fast-forwards to the deadline
    assert out.status == "expired"
    assert (await h.db.get_request(rid))["status"] == "expired"
    assert (await h.db.fetchone("SELECT outcome FROM episodes WHERE request_id=%s", rid))[
        "outcome"
    ] == "expired"


async def test_rejection(h, rid):
    handle = await h.start(rid)
    await wait_status(handle, "awaiting_approval")
    await handle.execute_update(
        PurchaseRequestWorkflow.decide, approve(ok=False, comment="too expensive")
    )
    out = await handle.result()
    assert out.status == "rejected" and out.reason == "too expensive"
    assert not await h.db.fetchone("SELECT 1 AS x FROM purchase_orders WHERE request_id=%s", rid)


async def test_decision_validator_rejects_bad_decisions(h, rid):
    handle = await h.start(rid, amount_usd=9000)  # director level
    await wait_status(handle, "awaiting_approval")
    with pytest.raises(
        WorkflowUpdateFailedError,
    ) as ei:
        await handle.execute_update(PurchaseRequestWorkflow.decide, approve("manager"))
    assert "director-level" in str(ei.value.cause)
    await handle.execute_update(PurchaseRequestWorkflow.decide, approve("director"))
    with pytest.raises(WorkflowUpdateFailedError):  # second decision on the same request
        await handle.execute_update(PurchaseRequestWorkflow.decide, approve("director"))
    assert (await handle.result()).status == "completed"


async def test_flaky_erp_is_retried_until_it_works(h, rid):
    h.settings.chaos_po_failures = 3
    out = await (await h.start(rid, amount_usd=100)).result()
    assert out.status == "completed"
    ev = await h.db.fetchone(
        "SELECT data FROM events WHERE request_id=%s AND kind='po.created'", rid
    )
    assert ev["data"]["attempt"] == 4
    assert (
        await h.db.fetchone("SELECT count(*)::int n FROM purchase_orders WHERE request_id=%s", rid)
    )["n"] == 1


async def test_failing_notification_does_not_undo_the_order(h, rid):
    h.settings.chaos_notify_failures = 100
    out = await (await h.start(rid, amount_usd=100)).result()
    assert out.status == "completed" and out.po_number


async def test_budget_shortfall_fails_without_retrying(h, rid):
    h.settings.chaos_po_failures = 0
    handle = await h.start(rid, department="support", amount_usd=400)  # support has $200 left
    await wait_status(handle, "awaiting_approval")
    await handle.execute_update(PurchaseRequestWorkflow.decide, approve())
    out = await handle.result()
    assert out.status == "failed" and "budget" in out.reason
    assert (await h.db.fetchone("SELECT spent FROM budgets WHERE department='support'"))[
        "spent"
    ] == 9800


async def test_po_outage_releases_the_reserved_budget(h, rid):
    h.settings.chaos_po_failures = 100  # ERP never comes back
    before = (await h.db.fetchone("SELECT spent FROM budgets WHERE department='operations'"))[
        "spent"
    ]
    out = await (await h.start(rid, amount_usd=300)).result()
    assert out.status == "failed"
    after = (await h.db.fetchone("SELECT spent FROM budgets WHERE department='operations'"))[
        "spent"
    ]
    assert after == before  # compensation ran
    assert (await h.db.fetchone("SELECT released FROM reservations WHERE request_id=%s", rid))[
        "released"
    ]


async def test_amendment_triggers_reassessment(h, rid):
    handle = await h.start(rid, amount_usd=2000)
    await wait_status(handle, "awaiting_approval")
    await handle.signal(
        PurchaseRequestWorkflow.amend,
        RequestIn(
            requester="dana",
            item="Standing desks",
            vendor="Globex Hardware",
            department="operations",
            amount_usd=9500,
        ),
    )
    for _ in range(100):
        s = await handle.query(PurchaseRequestWorkflow.state)
        if s.level == "director":
            break
        import asyncio

        await asyncio.sleep(0.05)
    assert s.level == "director"
    assert await h.db.count_events(rid, "request.amended") == 1
    await handle.execute_update(PurchaseRequestWorkflow.decide, approve("director"))
    assert (await handle.result()).status == "completed"


async def test_cancel_cleans_up(h, rid):
    handle = await h.start(rid)
    await wait_status(handle, "awaiting_approval")
    await handle.cancel()
    with pytest.raises(WorkflowFailureError) as e:
        await handle.result()
    assert isinstance(e.value.cause, CancelledError)
    assert (await h.db.get_request(rid))["status"] == "cancelled"


async def test_history_replays_deterministically(h, rid):
    handle = await h.start(rid)
    await wait_status(handle, "awaiting_approval")
    await h.env.sleep(8000)
    await handle.execute_update(PurchaseRequestWorkflow.decide, approve("director"))
    await handle.result()
    await Replayer(workflows=[PurchaseRequestWorkflow]).replay_workflow(
        await handle.fetch_history()
    )
