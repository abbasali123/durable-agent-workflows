from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio

from durable.db import Database
from durable.embeddings import HashEmbedder
from durable.seed import seed

TEST_DB = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")


@pytest_asyncio.fixture
async def db():
    """A clean, seeded database per test: truncate rather than recreate, so it stays fast."""
    if not TEST_DB:
        pytest.skip("TEST_DATABASE_URL not set")
    d = await Database(TEST_DB, max_size=4).open()
    await d.migrate()
    await d.execute(
        "TRUNCATE requests, events, policy_docs, episodes, vendors, budgets, reservations, purchase_orders, notifications"
    )
    await seed(d, HashEmbedder())
    yield d
    await d.close()


@pytest.fixture
def rid() -> str:
    return "req-" + uuid.uuid4().hex[:8]


# ---- Temporal -------------------------------------------------------------------------------------
from datetime import timedelta  # noqa: E402

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from temporalio.contrib.pydantic import pydantic_data_converter  # noqa: E402
from temporalio.testing import WorkflowEnvironment  # noqa: E402

from durable.activities import make_deps  # noqa: E402
from durable.config import Settings  # noqa: E402
from durable.models import RequestIn, RunInput, WorkflowConfig  # noqa: E402
from durable.worker import build_worker  # noqa: E402
from durable.workflow import PurchaseRequestWorkflow  # noqa: E402

FAST = WorkflowConfig(reminder_after_s=3600, escalate_after_s=7200, expire_after_s=36000)
DAY = timedelta(days=1)


# One server per test module.
@pytest_asyncio.fixture(scope="module")
async def env():
    e = None
    for attempt in range(
        3
    ):  # the ephemeral server occasionally needs longer than its 5s start-up window
        try:
            e = await WorkflowEnvironment.start_time_skipping(
                data_converter=pydantic_data_converter
            )
            break
        except RuntimeError:
            if attempt == 2:
                raise
    yield e
    await e.shutdown()


class Harness:
    """A worker running against the time-skipping server plus helpers to start and inspect workflows."""

    def __init__(self, env, db, settings):
        self.env, self.db, self.settings = env, db, settings
        self.queue = "q-" + uuid.uuid4().hex[:8]
        self.deps = make_deps(db, settings, InMemorySaver())
        self.worker = build_worker(env.client, self.deps, self.queue)

    async def start(self, rid: str, cfg: WorkflowConfig = FAST, **req):
        r = {
            "requester": "dana",
            "item": "Standing desks",
            "vendor": "Globex Hardware",
            "department": "operations",
            "amount_usd": 2000.0,
            **req,
        }
        return await self.env.client.start_workflow(
            PurchaseRequestWorkflow.run,
            RunInput(request_id=rid, request=RequestIn(**r), config=cfg),
            id=rid,
            task_queue=self.queue,
        )


@pytest_asyncio.fixture
async def h(env, db):
    harness = Harness(env, db, Settings(database_url=TEST_DB or "", openai_api_key=None))
    async with harness.worker:
        yield harness
        # Tests leave workflows running (awaiting a human). With nobody to run them, the time-skipping
        # server would stop skipping time for everyone, so terminate them.
        import asyncio

        for row in await db.fetch("SELECT id FROM requests"):
            handle = env.client.get_workflow_handle(row["id"])
            try:
                for _ in range(
                    60
                ):  # terminating mid-activity stalls the time-skipping server, so let it settle
                    desc = await handle.describe()
                    if not desc.raw_description.pending_activities:
                        break
                    await asyncio.sleep(0.05)
                await handle.terminate("test teardown")
            except Exception:
                pass  # already completed


async def wait_status(handle, status: str, tries: int = 200):
    import asyncio

    for _ in range(tries):
        if (await handle.query(PurchaseRequestWorkflow.state)).status == status:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(
        f"never reached {status}; at {(await handle.query(PurchaseRequestWorkflow.state)).status}"
    )
