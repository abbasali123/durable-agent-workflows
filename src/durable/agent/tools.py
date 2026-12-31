"""Tools the investigator can call. Each reads the database through the memory stores."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import StructuredTool

from durable.db import Database
from durable.memory import EpisodicMemory, SemanticMemory


def build_tools(
    db: Database, semantic: SemanticMemory, episodic: EpisodicMemory, request_id: str
) -> list[StructuredTool]:
    async def lookup_policy(query: str) -> str:
        """Search company purchasing policy for rules relevant to the query."""
        hits = await semantic.search(query, k=3)
        return json.dumps([{"title": h["title"], "text": h["body"]} for h in hits])

    async def recall_similar_requests(vendor: str, item: str) -> str:
        """Recall earlier purchase requests for the same vendor or a similar item, and how they ended."""
        return json.dumps(
            await episodic.recall(vendor, item, k=4, exclude_request=request_id), default=str
        )

    async def check_vendor(vendor: str) -> str:
        """Look up a vendor's standing: approved, blocked or unknown."""
        row = await db.fetchone(
            "SELECT name, status, notes FROM vendors WHERE lower(name)=lower(%s)", vendor
        )
        return json.dumps(
            row
            or {"name": vendor, "status": "unknown", "notes": "Vendor not found in the register."}
        )

    async def check_budget(department: str, amount_usd: float) -> str:
        """Check whether the department's remaining monthly budget covers the amount."""
        row = await db.fetchone(
            "SELECT department, monthly_limit, spent FROM budgets WHERE lower(department)=lower(%s)",
            department,
        )
        if not row:
            return json.dumps({"department": department, "known": False, "would_exceed": False})
        remaining = float(row["monthly_limit"]) - float(row["spent"])
        return json.dumps({"department": department, "known": True, "monthly_limit": float(row["monthly_limit"]),
                           "remaining": remaining, "would_exceed": amount_usd > remaining})  # fmt: skip

    return [StructuredTool.from_function(coroutine=f, name=f.__name__, description=f.__doc__ or "")
            for f in (lookup_policy, recall_similar_requests, check_vendor, check_budget)]  # fmt: skip


def parse_result(raw: Any) -> Any:
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return raw
