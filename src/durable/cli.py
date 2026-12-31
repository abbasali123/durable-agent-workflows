"""`durable serve | worker | migrate | seed`"""

from __future__ import annotations

import argparse
import asyncio
import logging

from durable.config import get_settings
from durable.db import Database
from durable.embeddings import make_embedder
from durable.seed import seed


def main() -> None:
    p = argparse.ArgumentParser(prog="durable")
    p.add_argument("command", choices=["serve", "worker", "migrate", "seed"])
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args()
    s = get_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if a.command == "serve":
        import uvicorn

        uvicorn.run("durable.api.main:app", host=a.host, port=a.port, log_level=s.log_level.lower())
    elif a.command == "worker":
        from durable.worker import run_worker

        asyncio.run(run_worker(s))
    else:

        async def go() -> None:
            db = await Database(s.database_url).open()
            try:
                print("applied migrations:", await db.migrate() or "none")
                if a.command == "seed":
                    await seed(db, make_embedder(s))
                    print("seeded policies, vendors, budgets and episodes")
            finally:
                await db.close()

        asyncio.run(go())


if __name__ == "__main__":
    main()
