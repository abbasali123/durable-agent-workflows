"""The assessment agent as a LangGraph state machine.

    plan -> investigate <-> tools -> draft -> reflect -> (draft again, max 2x) -> finalize

Planner-executor (plan), ReAct (investigate/tools), reflection (reflect), then a deterministic guardrail
(finalize). Every superstep is checkpointed to Postgres, so if the worker dies mid-run the retried
activity resumes from the last completed node instead of starting over (and paying for the LLM again).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel

from durable.agent.llm import ask_json
from durable.agent.tools import parse_result
from durable.models import Assessment

MAX_REVISIONS = 2
MAX_TOOL_ROUNDS = 6
RANK = {"auto": 0, "manager": 1, "director": 2}
Hook = Callable[[str, str, dict[str, Any]], Awaitable[None]]

PLAN_SYS = (
    '[task:plan] You plan how to assess a purchase request. Return JSON {"plan": [short steps]}.'
)
INVESTIGATE_SYS = (
    "[task:investigate] You assess purchase requests. Use the tools to check the vendor, the budget, earlier similar "
    "requests and company policy. Call each tool you need, then reply with a short note when you have enough."
)
DRAFT_SYS = (
    "[task:draft] Write a risk assessment of the purchase request from the evidence. Return JSON "
    '{"summary": str, "risk": "low|medium|high", "risk_reasons": [str], "policy_findings": [str], '
    '"recommended_route": "auto|manager|director"}. Take any CRITIQUE into account.'
)
REFLECT_SYS = (
    "[task:reflect] You are a strict reviewer. Check the DRAFT against the EVIDENCE (vendor standing, budget, earlier "
    'cases, policy). Return JSON {"ok": bool, "critique": str}. ok=false only if something material is ignored.'
)


class PlanOut(BaseModel):
    plan: list[str]


class DraftOut(BaseModel):
    summary: str
    risk: Literal["low", "medium", "high"]
    risk_reasons: list[str] = []
    policy_findings: list[str] = []
    recommended_route: Literal["auto", "manager", "director"] = "manager"


class ReflectOut(BaseModel):
    ok: bool
    critique: str = ""


class AgentState(TypedDict, total=False):
    request: dict[str, Any]
    config: dict[str, Any]
    plan: list[str]
    messages: Annotated[list[AnyMessage], add_messages]
    evidence: list[dict[str, Any]]
    tool_rounds: int
    draft: dict[str, Any]
    critique: str
    reviewed_ok: bool
    revisions: int
    result: dict[str, Any]


def required_route(
    request: dict[str, Any], config: dict[str, Any], evidence: list[dict[str, Any]]
) -> tuple[str, list[str]]:
    """What policy demands, whatever the model says."""
    route, why = "auto", []
    amount = float(request["amount_usd"])
    if amount > config["manager_limit"]:
        route = "director"
        why.append(f"${amount:,.0f} is above the ${config['manager_limit']:,.0f} manager limit")
    elif amount > config["auto_approve_limit"]:
        route = "manager"
        why.append(
            f"${amount:,.0f} is above the ${config['auto_approve_limit']:,.0f} auto-approve limit"
        )
    by_tool = {e["tool"]: e["result"] for e in evidence}
    vendor = by_tool.get("check_vendor") or {}
    if vendor.get("status") == "blocked":
        route = "director"
        why.append("vendor is blocked")
    elif vendor.get("status") != "approved" and RANK[route] < 1:
        route = "manager"
        why.append("vendor is not approved")
    if (by_tool.get("check_budget") or {}).get("would_exceed") and RANK[route] < 1:
        route = "manager"
        why.append("request exceeds the remaining department budget")
    return route, why


def build_graph(llm: BaseChatModel, tools: list[BaseTool], hook: Hook | None = None) -> StateGraph:
    llm_tools = llm.bind_tools(tools)
    by_name = {t.name: t for t in tools}

    async def emit(node: str, message: str, data: dict[str, Any] | None = None) -> None:
        if hook:
            await hook(node, message, data or {})

    def ctx(state: AgentState, *extra: str) -> str:
        lines = [
            f"REQUEST: {json.dumps(state['request'])}",
            f"CONFIG: {json.dumps(state['config'])}",
        ]
        lines.append(f"EVIDENCE: {json.dumps(state.get('evidence', []), default=str)}")
        lines += list(extra)
        return "\n".join(lines)

    async def plan(state: AgentState) -> dict[str, Any]:
        out = await ask_json(
            llm,
            [
                SystemMessage(content=PLAN_SYS),
                HumanMessage(content=f"REQUEST: {json.dumps(state['request'])}"),
            ],
            PlanOut,
        )
        await emit("plan", f"Planned {len(out.plan)} steps", {"plan": out.plan})
        brief = f"REQUEST: {json.dumps(state['request'])}\nPLAN: {json.dumps(out.plan)}"
        return {
            "plan": out.plan,
            "messages": [HumanMessage(content=brief)],
            "evidence": [],
            "tool_rounds": 0,
            "revisions": 0,
        }

    async def investigate(state: AgentState) -> dict[str, Any]:
        reply = await llm_tools.ainvoke(
            [SystemMessage(content=INVESTIGATE_SYS), *state["messages"]]
        )
        return {"messages": [reply]}

    def after_investigate(state: AgentState) -> str:
        last = state["messages"][-1]
        return (
            "tools"
            if getattr(last, "tool_calls", None) and state.get("tool_rounds", 0) < MAX_TOOL_ROUNDS
            else "draft"
        )

    async def run_tools(state: AgentState) -> dict[str, Any]:
        msgs, evidence = [], list(state.get("evidence", []))
        for call in state["messages"][-1].tool_calls:
            tool = by_name.get(call["name"])
            try:
                raw = (
                    await tool.ainvoke(call["args"])
                    if tool
                    else json.dumps({"error": f"unknown tool {call['name']}"})
                )
            except Exception as e:  # a failing tool is evidence too, not a crash
                raw = json.dumps({"error": str(e)[:200]})
            result = parse_result(raw)
            msgs.append(
                ToolMessage(
                    content=raw if isinstance(raw, str) else json.dumps(raw),
                    tool_call_id=call["id"],
                    name=call["name"],
                )
            )
            evidence.append({"tool": call["name"], "args": call["args"], "result": result})
            await emit(
                "tools", f"Called {call['name']}", {"tool": call["name"], "args": call["args"]}
            )
        return {
            "messages": msgs,
            "evidence": evidence,
            "tool_rounds": state.get("tool_rounds", 0) + 1,
        }

    async def draft(state: AgentState) -> dict[str, Any]:
        extra = [f"CRITIQUE: {json.dumps(state['critique'])}"] if state.get("critique") else []
        out = await ask_json(
            llm,
            [SystemMessage(content=DRAFT_SYS), HumanMessage(content=ctx(state, *extra))],
            DraftOut,
        )
        await emit(
            "draft",
            f"Drafted assessment (risk {out.risk})",
            {"revision": state.get("revisions", 0)},
        )
        return {"draft": out.model_dump()}

    async def reflect(state: AgentState) -> dict[str, Any]:
        out = await ask_json(
            llm, [SystemMessage(content=REFLECT_SYS), HumanMessage(content=ctx(state, f"DRAFT: {json.dumps(state['draft'])}"))], ReflectOut
        )  # fmt: skip
        revise = not out.ok and state.get("revisions", 0) < MAX_REVISIONS
        await emit(
            "reflect",
            "Critique: " + (out.critique if len(out.critique) <= 150 else out.critique[:147] + "…")
            if out.critique
            else "Critique: draft accepted",
            {"ok": out.ok, "revising": revise},
        )
        if revise:
            return {
                "critique": out.critique,
                "reviewed_ok": False,
                "revisions": state.get("revisions", 0) + 1,
            }
        return {"reviewed_ok": True}

    def after_reflect(state: AgentState) -> str:
        return "finalize" if state.get("reviewed_ok") else "draft"

    async def finalize(state: AgentState) -> dict[str, Any]:
        d = state["draft"]
        need, why = required_route(state["request"], state["config"], state.get("evidence", []))
        route = max(d["recommended_route"], need, key=lambda r: RANK[r])
        if route != d["recommended_route"]:
            why = [*why, f"raised from the model's '{d['recommended_route']}' by policy"]
        result = Assessment(
            summary=d["summary"], risk=d["risk"], risk_reasons=d["risk_reasons"], policy_findings=d["policy_findings"],
            plan=state.get("plan", []), evidence=state.get("evidence", []), critique=state.get("critique", ""),
            revisions=state.get("revisions", 0), llm_route=d["recommended_route"], route=route, route_reasons=why,
        ).model_dump()  # fmt: skip
        await emit("finalize", f"Route: {route}", {"route": route})
        return {"result": result}

    g = StateGraph(AgentState)
    for name, fn in [
        ("plan", plan),
        ("investigate", investigate),
        ("tools", run_tools),
        ("draft", draft),
        ("reflect", reflect),
        ("finalize", finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_edge("plan", "investigate")
    g.add_conditional_edges("investigate", after_investigate, {"tools": "tools", "draft": "draft"})
    g.add_edge("tools", "investigate")
    g.add_edge("draft", "reflect")
    g.add_conditional_edges("reflect", after_reflect, {"finalize": "finalize", "draft": "draft"})
    g.add_edge("finalize", END)
    return g


async def run_assessment(
    llm: BaseChatModel, tools: list[BaseTool], checkpointer: Any, thread_id: str, request: dict[str, Any], config: dict[str, Any], hook: Hook | None = None
) -> Assessment:  # fmt: skip
    """Run the graph, or resume it if a checkpoint for this thread exists (activity retry after a crash)."""
    graph = build_graph(llm, tools, hook).compile(checkpointer=checkpointer)
    cfg = {"configurable": {"thread_id": thread_id}, "recursion_limit": 60}
    snap = await graph.aget_state(cfg)
    if snap.values.get("result") and not snap.next:
        return Assessment.model_validate(snap.values["result"])
    if snap.next:
        if hook:
            await hook(
                "resume",
                f"Resuming from checkpoint before '{snap.next[0]}'",
                {"next": list(snap.next)},
            )
        await graph.ainvoke(None, cfg)
    else:
        await graph.ainvoke({"request": request, "config": config}, cfg)
    final = await graph.aget_state(cfg)
    return Assessment.model_validate(final.values["result"])
