"""PostgreSQL access: one async pool, SQL migrations and the queries the rest of the app needs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

MIGRATIONS = Path(__file__).parent / "migrations"
_LOCK = 727274


class Database:
    def __init__(self, url: str, max_size: int = 10):
        self.url = url
        self.pool = AsyncConnectionPool(
            url, min_size=1, max_size=max_size, open=False,
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
        )  # fmt: skip

    async def open(self) -> Database:
        await self.pool.open()
        await self.pool.wait()
        return self

    async def close(self) -> None:
        await self.pool.close()

    async def ping(self) -> bool:
        try:
            async with self.pool.connection() as c:
                await c.execute("SELECT 1")
            return True
        except Exception:
            return False

    async def migrate(self) -> list[str]:
        """Apply pending NNN_name.sql files in order, each in a transaction, under an advisory lock."""
        applied: list[str] = []
        async with self.pool.connection() as c:
            await c.execute("SELECT pg_advisory_lock(%s)", (_LOCK,))
            try:
                await c.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
                )
                cur = await c.execute("SELECT version FROM schema_migrations")
                done = {r["version"] for r in await cur.fetchall()}
                for f in sorted(MIGRATIONS.glob("*.sql")):
                    if f.name in done:
                        continue
                    async with c.transaction():
                        await c.execute(f.read_text())
                        await c.execute(
                            "INSERT INTO schema_migrations (version) VALUES (%s)", (f.name,)
                        )
                    applied.append(f.name)
            finally:
                await c.execute("SELECT pg_advisory_unlock(%s)", (_LOCK,))
        return applied

    async def fetch(self, sql: str, *args: Any) -> list[dict]:
        async with self.pool.connection() as c:
            cur = await c.execute(sql, args)
            return await cur.fetchall()

    async def fetchone(self, sql: str, *args: Any) -> dict | None:
        rows = await self.fetch(sql, *args)
        return rows[0] if rows else None

    async def execute(self, sql: str, *args: Any) -> int:
        async with self.pool.connection() as c:
            cur = await c.execute(sql, args)
            return cur.rowcount

    # ------------------------------------------------------------------ requests (read model)
    async def insert_request(self, request_id: str, r: dict) -> None:
        await self.execute(
            """INSERT INTO requests (id, requester, item, vendor, department, amount_usd, justification, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,'submitted')
               ON CONFLICT (id) DO UPDATE SET requester=EXCLUDED.requester, item=EXCLUDED.item, vendor=EXCLUDED.vendor,
                 department=EXCLUDED.department, amount_usd=EXCLUDED.amount_usd, justification=EXCLUDED.justification""",
            request_id, r["requester"], r["item"], r["vendor"], r["department"], r["amount_usd"], r.get("justification", ""),
        )  # fmt: skip

    _FIELDS = {"status", "level", "risk", "route", "assessment", "decided_by", "po_number", "detail",
               "item", "vendor", "department", "amount_usd", "justification"}  # fmt: skip

    async def update_request(self, request_id: str, **fields: Any) -> None:
        bad = set(fields) - self._FIELDS
        if bad:
            raise ValueError(f"unknown request fields: {sorted(bad)}")
        if not fields:
            return
        sets = ", ".join(f"{k} = %s" for k in fields)
        vals = [Jsonb(v) if k == "assessment" and v is not None else v for k, v in fields.items()]
        await self.execute(
            f"UPDATE requests SET {sets}, updated_at = now() WHERE id = %s", *vals, request_id
        )

    async def get_request(self, request_id: str) -> dict | None:
        return await self.fetchone("SELECT * FROM requests WHERE id = %s", request_id)

    async def list_requests(
        self, status: str | None = None, level: str | None = None, limit: int = 100
    ) -> list[dict]:
        where, args = [], []
        if status:
            where.append("status = %s")
            args.append(status)  # noqa: E702
        if level:
            where.append("level = %s")
            args.append(level)  # noqa: E702
        args.append(limit)
        sql = f"SELECT * FROM requests {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY created_at DESC LIMIT %s"
        return await self.fetch(sql, *args)

    # ------------------------------------------------------------------ events
    async def add_event(
        self, request_id: str, source: str, kind: str, message: str, data: dict | None = None
    ) -> int:
        row = await self.fetchone(
            "INSERT INTO events (request_id, source, kind, message, data) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            request_id, source, kind, message, Jsonb(data or {}),
        )  # fmt: skip
        return row["id"]  # type: ignore[index]

    async def list_events(self, request_id: str, after_id: int = 0) -> list[dict]:
        return await self.fetch(
            "SELECT * FROM events WHERE request_id = %s AND id > %s ORDER BY id",
            request_id,
            after_id,
        )

    async def count_events(self, request_id: str, kind: str, message_like: str = "%") -> int:
        row = await self.fetchone(
            "SELECT count(*)::int AS n FROM events WHERE request_id = %s AND kind = %s AND message LIKE %s", request_id, kind, message_like
        )  # fmt: skip
        return row["n"]  # type: ignore[index]


def dumps(v: Any) -> str:
    return json.dumps(v, default=str)
