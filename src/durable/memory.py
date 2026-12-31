"""The agent's two memories. Semantic: documents it can search (policy). Episodic: what happened to
earlier requests, so a vendor that was rejected last month is remembered this month."""

from __future__ import annotations

from typing import Any

from durable.db import Database
from durable.embeddings import Embedder, cosine


class SemanticMemory:
    def __init__(self, db: Database, embedder: Embedder):
        self.db, self.embedder = db, embedder

    async def add(self, doc_id: str, title: str, body: str) -> None:
        (vec,) = await self.embedder.embed([f"{title}. {body}"])
        await self.db.execute(
            """INSERT INTO policy_docs (id, title, body, embedding) VALUES (%s,%s,%s,%s)
               ON CONFLICT (id) DO UPDATE SET title=EXCLUDED.title, body=EXCLUDED.body, embedding=EXCLUDED.embedding""",
            doc_id, title, body, vec,
        )  # fmt: skip

    async def search(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        (q,) = await self.embedder.embed([query])
        rows = await self.db.fetch("SELECT id, title, body, embedding FROM policy_docs")
        scored = sorted(((cosine(q, r["embedding"]), r) for r in rows), key=lambda x: -x[0])
        return [
            {"id": r["id"], "title": r["title"], "body": r["body"], "score": round(s, 3)}
            for s, r in scored[:k]
            if s > 0.05
        ]

    async def all(self) -> list[dict[str, Any]]:
        return await self.db.fetch("SELECT id, title, body FROM policy_docs ORDER BY id")


class EpisodicMemory:
    def __init__(self, db: Database, embedder: Embedder):
        self.db, self.embedder = db, embedder

    async def record(
        self,
        request_id: str,
        vendor: str,
        item: str,
        department: str,
        amount_usd: float,
        outcome: str,
        reason: str,
    ) -> None:
        (vec,) = await self.embedder.embed([f"{vendor} {item}"])
        await self.db.execute(
            """INSERT INTO episodes (request_id, vendor, item, department, amount_usd, outcome, reason, embedding)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (request_id) DO NOTHING""",
            request_id, vendor, item, department, amount_usd, outcome, reason, vec,
        )  # fmt: skip

    async def recall(
        self, vendor: str, item: str, k: int = 4, exclude_request: str | None = None
    ) -> list[dict[str, Any]]:
        """Earlier requests for the same vendor first, then those most similar to the item."""
        (q,) = await self.embedder.embed([f"{vendor} {item}"])
        rows = await self.db.fetch(
            "SELECT request_id, vendor, item, department, amount_usd, outcome, reason, embedding, created_at FROM episodes "
            "WHERE request_id <> %s ORDER BY created_at DESC LIMIT 300",
            exclude_request or "",
        )  # fmt: skip
        scored = []
        for r in rows:
            same_vendor = r["vendor"].strip().lower() == vendor.strip().lower()
            scored.append(
                (cosine(q, r["embedding"]) + (1.0 if same_vendor else 0.0), same_vendor, r)
            )
        scored.sort(key=lambda x: -x[0])
        return [
            {"request_id": r["request_id"], "vendor": r["vendor"], "item": r["item"], "amount_usd": r["amount_usd"], "outcome": r["outcome"],
             "reason": r["reason"], "same_vendor": sv, "when": r["created_at"].date().isoformat()}
            for s, sv, r in scored[:k] if sv or s > 0.35
        ]  # fmt: skip

    async def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT request_id, vendor, item, department, amount_usd, outcome, reason, created_at FROM episodes ORDER BY created_at DESC LIMIT %s", limit
        )  # fmt: skip
