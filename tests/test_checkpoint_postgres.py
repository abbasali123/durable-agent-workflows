"""The same crash-and-resume scenario as test_agent, but with the real Postgres checkpointer, and a
brand-new connection pool for the second attempt as a restarted worker would have."""

from __future__ import annotations

import pytest
from conftest import TEST_DB, needs_db
from test_agent import CFG, req

from durable.agent.graph import run_assessment
from durable.agent.llm import RuleBasedChatModel
from durable.agent.tools import build_tools
from durable.config import Settings
from durable.embeddings import HashEmbedder
from durable.memory import EpisodicMemory, SemanticMemory
from durable.worker import checkpointer_for

pytestmark = needs_db


async def test_new_worker_resumes_from_postgres_checkpoint(db, rid):
    s = Settings(database_url=TEST_DB or "")
    emb = HashEmbedder()
    tools = build_tools(db, SemanticMemory(db, emb), EpisodicMemory(db, emb), rid)
    boom = {"armed": True}

    class Crashy(RuleBasedChatModel):
        def _draft(self, messages, human):
            if boom["armed"]:
                boom["armed"] = False
                raise RuntimeError("worker killed")
            return super()._draft(messages, human)

    seen: list[str] = []

    async def hook(node, msg, data):
        seen.append(node)

    async with checkpointer_for(s) as cp1:  # worker #1 dies in the draft node
        with pytest.raises(RuntimeError):
            await run_assessment(Crashy(), tools, cp1, rid, req(), CFG, hook)
    assert "tools" in seen
    seen.clear()
    async with checkpointer_for(s) as cp2:  # worker #2: new pool, same database
        a = await run_assessment(Crashy(), tools, cp2, rid, req(), CFG, hook)
    assert seen[0] == "resume" and "plan" not in seen and "tools" not in seen
    assert a.route == "auto"
