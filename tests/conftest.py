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
