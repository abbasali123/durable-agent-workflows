"""Chat models. With an OpenAI key the agent uses gpt-4o-mini. Without one (CI, offline demos) a
deterministic rule-based model stands in. It follows the same prompts and returns the same JSON, so the
whole graph, checkpointing and tool loop run identically."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import BaseModel, ValidationError

from durable.config import Settings

TOOL_ORDER = ["check_vendor", "check_budget", "recall_similar_requests", "lookup_policy"]


def _section(text: str, name: str) -> Any:
    m = re.search(rf"^{name}: (.*)$", text, re.M)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return m.group(1)


class RuleBasedChatModel(BaseChatModel):
    """Deterministic stand-in driven by a `[task:...]` tag in the system prompt."""

    @property
    def _llm_type(self) -> str:
        return "rule-based"

    def bind_tools(self, tools: Any, **kwargs: Any) -> RuleBasedChatModel:  # noqa: ARG002
        return self

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None,
                  run_manager: CallbackManagerForLLMRun | None = None, **kwargs: Any) -> ChatResult:  # fmt: skip
        system = next((str(m.content) for m in messages if isinstance(m, SystemMessage)), "")
        human = "\n".join(str(m.content) for m in messages if isinstance(m, HumanMessage))
        task = (re.search(r"\[task:(\w+)\]", system) or [None, "draft"])[1]
        msg = getattr(self, f"_{task}")(messages, human)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    # --- tasks -------------------------------------------------------------------------------
    def _plan(self, messages: list[BaseMessage], human: str) -> AIMessage:
        req = _section(human, "REQUEST") or {}
        steps = [
            f"Check the standing of vendor {req.get('vendor', '?')}",
            f"Check the {req.get('department', '?')} budget covers ${req.get('amount_usd', 0):,.0f}",
            "Recall earlier requests for this vendor or item",
            "Look up the policy that applies",
            "Draft a risk assessment and approval route, then critique it",
        ]
        return AIMessage(content=json.dumps({"plan": steps}))

    def _investigate(self, messages: list[BaseMessage], human: str) -> AIMessage:
        req = _section(human, "REQUEST") or {}
        called = [tc["name"] for m in messages if isinstance(m, AIMessage) for tc in m.tool_calls]
        for name in TOOL_ORDER:
            if name in called:
                continue
            args = {
                "check_vendor": {"vendor": req.get("vendor", "")},
                "check_budget": {
                    "department": req.get("department", ""),
                    "amount_usd": req.get("amount_usd", 0),
                },
                "recall_similar_requests": {
                    "vendor": req.get("vendor", ""),
                    "item": req.get("item", ""),
                },
                "lookup_policy": {
                    "query": f"{req.get('item', '')} {req.get('vendor', '')} approval"
                },
            }[name]
            return AIMessage(
                content="",
                tool_calls=[{"name": name, "args": args, "id": f"call_{len(called)}_{name}"}],
            )
        return AIMessage(content="Investigation complete.")

    def _draft(self, messages: list[BaseMessage], human: str) -> AIMessage:
        req = _section(human, "REQUEST") or {}
        cfg = _section(human, "CONFIG") or {}
        evidence = {
            e["tool"]: e["result"]
            for e in (_section(human, "EVIDENCE") or [])
            if isinstance(e, dict)
        }
        critique = _section(human, "CRITIQUE") or ""
        amount = float(req.get("amount_usd", 0))
        reasons: list[str] = []
        findings: list[str] = []
        risk, route = "low", "auto"
        if amount > cfg.get("manager_limit", 5000):
            risk, route = "medium", "director"
            reasons.append(f"Amount ${amount:,.0f} is above the manager limit")
        elif amount > cfg.get("auto_approve_limit", 500):
            route = "manager"
            reasons.append(f"Amount ${amount:,.0f} is above the auto-approve limit")
        vendor = evidence.get("check_vendor") or {}
        if vendor.get("status") == "blocked":
            risk, route = "high", "director"
            reasons.append(f"Vendor is blocked: {vendor.get('notes', '')}")
        elif vendor.get("status") == "unknown":
            risk = "medium" if risk == "low" else risk
            route = "manager" if route == "auto" else route
            reasons.append("Vendor is not onboarded")
        budget = evidence.get("check_budget") or {}
        if budget.get("would_exceed"):
            risk = "high"
            reasons.append(
                f"Exceeds remaining {budget.get('department')} budget (${budget.get('remaining', 0):,.0f} left)"
            )
        for p in evidence.get("lookup_policy") or []:
            findings.append(f"{p['title']}: {p['text'][:140]}")
        if critique:  # a revision takes the earlier cases into account
            for ep in evidence.get("recall_similar_requests") or []:
                if ep.get("same_vendor") and ep.get("outcome") == "rejected":
                    risk = "high"
                    route = "director" if route != "director" else route
                    reasons.append(
                        f"Earlier request {ep['request_id']} to this vendor was rejected: {ep['reason']}"
                    )
                elif ep.get("same_vendor"):
                    reasons.append(
                        f"Earlier request {ep['request_id']} to this vendor {ep['outcome']}"
                    )
        summary = f"{req.get('requester', 'Requester')} asks for {req.get('item', 'an item')} from {req.get('vendor', 'a vendor')} for ${amount:,.0f}. Risk {risk}; route {route}."
        return AIMessage(content=json.dumps({"summary": summary, "risk": risk, "risk_reasons": reasons,
                                             "policy_findings": findings, "recommended_route": route}))  # fmt: skip

    def _reflect(self, messages: list[BaseMessage], human: str) -> AIMessage:
        evidence = {
            e["tool"]: e["result"]
            for e in (_section(human, "EVIDENCE") or [])
            if isinstance(e, dict)
        }
        draft = _section(human, "DRAFT") or {}
        text = " ".join(draft.get("risk_reasons", []))
        for ep in evidence.get("recall_similar_requests") or []:
            if ep.get("same_vendor") and ep["request_id"] not in text:
                return AIMessage(content=json.dumps({"ok": False, "critique": (
                    f"The draft ignores earlier request {ep['request_id']} to the same vendor, which ended {ep['outcome']}. Take it into account.")}))  # fmt: skip
        return AIMessage(
            content=json.dumps({"ok": True, "critique": "Draft is consistent with the evidence."})
        )


def get_chat_model(settings: Settings) -> BaseChatModel:
    if settings.use_real_llm:
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=settings.llm_model, temperature=0, api_key=settings.openai_api_key.get_secret_value(),  # type: ignore[union-attr,arg-type]
                          model_kwargs={}, timeout=45, max_retries=1)  # fmt: skip
    return RuleBasedChatModel()


async def ask_json[T: BaseModel](
    llm: BaseChatModel, messages: list[BaseMessage], schema: type[T], json_mode: bool = True
) -> T:
    """Call the model for JSON and validate it. One re-ask with the validation error if it is malformed."""
    runner = (
        llm.bind(response_format={"type": "json_object"})
        if json_mode and not isinstance(llm, RuleBasedChatModel)
        else llm
    )
    msgs = list(messages)
    last: Exception | None = None
    for _ in range(2):
        out = await runner.ainvoke(msgs)
        text = str(out.content).strip()
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
        try:
            return schema.model_validate_json(text)
        except (ValidationError, ValueError) as e:
            last = e
            msgs = [
                *msgs,
                out,
                HumanMessage(
                    content=f"That was not valid. Fix it and return only JSON. Error: {str(e)[:300]}"
                ),
            ]
    raise ValueError(f"model returned invalid JSON twice: {last}")
