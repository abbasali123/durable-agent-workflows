from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from durable.agent.graph import run_assessment
from durable.agent.llm import RuleBasedChatModel
from durable.agent.tools import build_tools
from durable.embeddings import HashEmbedder
from durable.memory import EpisodicMemory, SemanticMemory

CFG = {"auto_approve_limit": 500, "manager_limit": 5000}


def req(**kw):
    base = {
        "requester": "dana",
        "item": "Team keyboards",
        "vendor": "Globex Hardware",
        "department": "operations",
        "amount_usd": 300.0,
        "justification": "",
    }
    return {**base, **kw}


async def run(db, rid, request, cp=None, hook=None, llm=None, thread=None):
    emb = HashEmbedder()
    tools = build_tools(db, SemanticMemory(db, emb), EpisodicMemory(db, emb), rid)
    return await run_assessment(
        llm or RuleBasedChatModel(), tools, cp or InMemorySaver(), thread or rid, request, CFG, hook
    )


async def test_small_approved_purchase_is_auto(db, rid):
    a = await run(db, rid, req())
    assert a.route == "auto" and a.risk == "low"
    assert {e.tool for e in a.evidence} == {
        "check_vendor",
        "check_budget",
        "recall_similar_requests",
        "lookup_policy",
    }
    assert len(a.plan) >= 3


async def test_amount_sets_route(db, rid):
    assert (await run(db, rid, req(amount_usd=2500))).route == "manager"
    assert (await run(db, rid, req(amount_usd=9000))).route == "director"


async def test_blocked_vendor_goes_to_director(db, rid):
    a = await run(db, rid, req(vendor="Initech Consulting", amount_usd=100))
    assert a.route == "director" and a.risk == "high"
    assert any("blocked" in r for r in a.risk_reasons)


async def test_reflection_revises_to_use_episodic_memory(db, rid):
    # "Umbrella Data" was rejected before (seed-3). The first draft ignores that; the critic catches it.
    a = await run(
        db,
        rid,
        req(
            vendor="Umbrella Data",
            item="Customer data feed",
            amount_usd=800,
            department="engineering",
        ),
    )
    assert a.revisions == 1
    assert "seed-3" in a.critique
    assert any("seed-3" in r for r in a.risk_reasons)
    assert a.risk == "high"


async def test_guardrail_never_lowers_the_route(db, rid):
    class Lenient(RuleBasedChatModel):
        def _draft(self, messages, human):
            m = super()._draft(messages, human)
            import json

            d = json.loads(m.content)
            d["recommended_route"], d["risk"] = "auto", "low"
            m.content = json.dumps(d)
            return m

    a = await run(db, rid, req(amount_usd=9000), llm=Lenient())
    assert a.llm_route == "auto" and a.route == "director"
    assert any("raised" in r for r in a.route_reasons)


async def test_over_budget_needs_a_human(db, rid):
    a = await run(db, rid, req(department="support", amount_usd=400))  # support has $200 left
    assert a.route == "manager"
    assert any("budget" in r for r in a.risk_reasons)


async def test_resumes_from_checkpoint_after_crash(db, rid):
    cp, calls, boom = InMemorySaver(), [], {"armed": True}

    class Crashy(RuleBasedChatModel):
        def _draft(self, messages, human):
            if boom["armed"]:
                boom["armed"] = False
                raise RuntimeError("worker died")
            return super()._draft(messages, human)

    async def hook(node, msg, data):
        calls.append(node)

    with pytest.raises(RuntimeError):
        await run(db, rid, req(), cp=cp, hook=hook, llm=Crashy())
    first = list(calls)
    assert "plan" in first and "tools" in first and "draft" not in first

    calls.clear()
    a = await run(db, rid, req(), cp=cp, hook=hook, llm=Crashy())
    assert calls[0] == "resume"
    assert "plan" not in calls and "tools" not in calls  # earlier work was not repeated
    assert a.route == "auto"


async def test_finished_thread_returns_cached_result(db, rid):
    cp, calls = InMemorySaver(), []

    async def hook(node, msg, data):
        calls.append(node)

    a1 = await run(db, rid, req(), cp=cp, hook=hook)
    n = len(calls)
    a2 = await run(db, rid, req(), cp=cp, hook=hook)
    assert a1 == a2 and len(calls) == n
