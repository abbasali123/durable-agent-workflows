"""Temporal worker and client wiring."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.worker import Worker

from durable.activities import Activities, Deps, make_deps
from durable.config import Settings
from durable.db import Database
from durable.workflow import PurchaseRequestWorkflow

log = logging.getLogger("durable.worker")


async def connect(settings: Settings) -> Client:
    return await Client.connect(
        settings.temporal_address,
        namespace=settings.temporal_namespace,
        data_converter=pydantic_data_converter,
    )


def build_worker(client: Client, deps: Deps, task_queue: str) -> Worker:
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[PurchaseRequestWorkflow],
        activities=Activities(deps).all(),
    )


@asynccontextmanager
async def checkpointer_for(settings: Settings) -> Any:
    """LangGraph checkpoints live in the same Postgres, so a restarted worker can pick the agent back up."""
    pool = AsyncConnectionPool(
        settings.database_url, min_size=1, max_size=5, open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )  # fmt: skip
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool)  # type: ignore[arg-type]
        await saver.setup()
        yield saver
    finally:
        await pool.close()


async def run_worker(settings: Settings) -> None:
    db = await Database(settings.database_url).open()
    await db.migrate()
    async with checkpointer_for(settings) as saver:
        client = await connect(settings)
        deps = make_deps(db, settings, saver)
        log.info(
            "worker up: queue=%s llm=%s",
            settings.task_queue,
            "openai" if settings.use_real_llm else "rule-based",
        )
        try:
            await build_worker(client, deps, settings.task_queue).run()
        finally:
            await db.close()
