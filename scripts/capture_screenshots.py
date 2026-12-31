"""Populate a running stack with realistic requests and capture the UI for the README.

Run against a stack started with short timers so reminders and escalation show up within a minute:
    REMINDER_AFTER_S=25 ESCALATE_AFTER_S=70 EXPIRE_AFTER_S=3000 docker compose up -d
    python scripts/capture_screenshots.py            # needs playwright + a Chrome install
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

WEB = os.environ.get("WEB_URL", "http://localhost:3000")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)

REQUESTS = {
    "keyboards": dict(
        requester="Dana",
        item="Ergonomic keyboards",
        vendor="Globex Hardware",
        department="operations",
        amount_usd=320,
        justification="Replace worn keyboards on the support floor.",
    ),
    "desks": dict(
        requester="Sam",
        item="Standing desks (10)",
        vendor="Globex Hardware",
        department="operations",
        amount_usd=2400,
        justification="New office layout.",
    ),
    "feed": dict(
        requester="Priya",
        item="Customer data feed",
        vendor="Umbrella Data",
        department="engineering",
        amount_usd=800,
        justification="Enrich inbound leads.",
    ),
    "audit": dict(
        requester="Alex",
        item="Security audit retainer",
        vendor="Initech Consulting",
        department="engineering",
        amount_usd=18000,
        justification="Annual audit.",
    ),
    "observability": dict(
        requester="Lee",
        item="Annual observability platform",
        vendor="Acme Cloud",
        department="engineering",
        amount_usd=9000,
        justification="Consolidate monitoring tools.",
    ),
    "ads": dict(
        requester="Jo",
        item="Conference sponsorship",
        vendor="Northwind Office",
        department="marketing",
        amount_usd=1200,
        justification="Booth at DevDays.",
    ),
}


def wait(c: httpx.Client, rid: str, *statuses: str, timeout: int = 180) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        r = c.get(f"/api/requests/{rid}").json()
        if r["status"] in statuses:
            return r
        time.sleep(1.5)
    raise TimeoutError(f"{rid} never reached {statuses}")


def main() -> None:
    c = httpx.Client(base_url=WEB, timeout=20)
    ids = {k: c.post("/api/requests", json=v).json()["id"] for k, v in REQUESTS.items()}
    print("created", ids)
    wait(c, ids["keyboards"], "completed")
    for k in ("desks", "feed", "audit", "observability", "ads"):
        wait(c, ids[k], "awaiting_approval")
    c.post(
        f"/api/requests/{ids['desks']}/decision",
        json={
            "approver": "Morgan",
            "level": "manager",
            "approved": True,
            "comment": "Fits the Q1 office budget.",
        },
    ).raise_for_status()
    wait(c, ids["desks"], "completed")
    # let the remaining manager-level requests get reminders and be escalated to a director
    end = time.time() + 150
    while time.time() < end:
        live = c.get(f"/api/requests/{ids['feed']}").json().get("live") or {}
        if live.get("escalated") and live.get("reminders_sent", 0) >= 1:
            break
        time.sleep(2)
    c.post(
        f"/api/requests/{ids['observability']}/decision",
        json={
            "approver": "Riley",
            "level": "director",
            "approved": False,
            "comment": "Overlaps with the existing monitoring contract.",
        },
    ).raise_for_status()
    wait(c, ids["observability"], "rejected")

    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome")
        page = b.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        shots = [
            ("#/", "text=Purchase requests", "01-requests"),
            (f"#/requests/{ids['feed']}", "text=Waiting for", "02-waiting-escalated"),
            (f"#/requests/{ids['desks']}", "text=Purchase order", "03-completed"),
            (f"#/requests/{ids['audit']}", "text=Agent assessment", "04-blocked-vendor"),
            ("#/new", "text=New purchase request", "05-new-request"),
            ("#/inbox", "text=Approver inbox", "06-inbox"),
            ("#/memory", "text=Episodic memory", "07-memory"),
        ]
        for route, ready, name in shots:
            page.goto(WEB + "/")
            page.evaluate(f"location.hash = '{route}'")
            page.reload()
            page.wait_for_selector(ready)
            page.wait_for_timeout(1500)
            if name == "06-inbox":
                page.get_by_role("button", name="director").click()
                page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
            print("shot", name)
        b.close()


if __name__ == "__main__":
    main()
