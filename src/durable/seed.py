"""Reference data: policy documents, vendors, department budgets and a few earlier cases."""

from __future__ import annotations

from durable.db import Database
from durable.embeddings import Embedder
from durable.memory import EpisodicMemory, SemanticMemory

POLICIES = [
    (
        "pol-thresholds",
        "Approval thresholds",
        "Purchases up to 500 USD from an approved vendor are auto-approved. Purchases up to 5,000 USD need a manager. Anything above 5,000 USD needs a director.",
    ),  # noqa: E501
    (
        "pol-vendors",
        "Vendor standing",
        "Only buy from approved vendors. Purchases from unknown vendors need at least manager approval regardless of amount and a vendor onboarding check. Blocked vendors must never be paid; escalate to a director.",
    ),  # noqa: E501
    (
        "pol-software",
        "Software and subscriptions",
        "Software subscriptions and SaaS licences need a security review when they process customer data. Prefer annual plans for savings, but never prepay more than 12 months.",
    ),  # noqa: E501
    (
        "pol-hardware",
        "Hardware and equipment",
        "Laptops, monitors and equipment must come from the preferred catalogue. Off-catalogue hardware above 2,000 USD needs a written justification.",
    ),  # noqa: E501
    (
        "pol-splitting",
        "Split purchases",
        "Splitting a purchase into several smaller orders to stay under an approval threshold is prohibited. Repeated purchases of the same item from the same vendor in one month are treated as one purchase.",
    ),  # noqa: E501
    (
        "pol-budget",
        "Department budgets",
        "A request that would exceed the remaining monthly budget of its department cannot be fulfilled until the budget owner raises the limit.",
    ),  # noqa: E501
    (
        "pol-consulting",
        "Consulting and services",
        "Consulting and professional services above 10,000 USD need a statement of work and legal review before payment.",
    ),  # noqa: E501
]
VENDORS = [
    ("Acme Cloud", "approved", "Preferred cloud and SaaS reseller."),
    ("Globex Hardware", "approved", "Preferred hardware catalogue."),
    ("Northwind Office", "approved", "Office supplies."),
    ("Initech Consulting", "blocked", "Failed security review in 2025."),
    ("Umbrella Data", "unknown", "Not yet onboarded."),
]
BUDGETS = [
    ("engineering", 50_000, 12_000),
    ("marketing", 20_000, 15_500),
    ("operations", 30_000, 4_000),
    ("support", 10_000, 9_800),
]
EPISODES = [
    (
        "seed-1",
        "Initech Consulting",
        "Security audit retainer",
        "engineering",
        18_000,
        "rejected",
        "Vendor is blocked after a failed security review.",
    ),  # noqa: E501
    (
        "seed-2",
        "Acme Cloud",
        "Annual monitoring licence",
        "engineering",
        4_200,
        "completed",
        "Approved by a manager. Standard SaaS renewal.",
    ),  # noqa: E501
    (
        "seed-3",
        "Umbrella Data",
        "Customer data enrichment feed",
        "marketing",
        7_500,
        "rejected",
        "Vendor not onboarded and data processing terms missing.",
    ),  # noqa: E501
    (
        "seed-4",
        "Globex Hardware",
        "Laptops for new hires",
        "operations",
        3_900,
        "completed",
        "From the preferred catalogue.",
    ),
]


async def seed(db: Database, embedder: Embedder) -> None:
    sem, epi = SemanticMemory(db, embedder), EpisodicMemory(db, embedder)
    for doc_id, title, body in POLICIES:
        await sem.add(doc_id, title, body)
    for name, status, notes in VENDORS:
        await db.execute(
            "INSERT INTO vendors (name, status, notes) VALUES (%s,%s,%s) ON CONFLICT (name) DO NOTHING",
            name,
            status,
            notes,
        )
    for dept, limit, spent in BUDGETS:
        await db.execute(
            "INSERT INTO budgets (department, monthly_limit, spent) VALUES (%s,%s,%s) ON CONFLICT (department) DO NOTHING",
            dept,
            limit,
            spent,
        )
    for rid, vendor, item, dept, amount, outcome, reason in EPISODES:
        await epi.record(rid, vendor, item, dept, amount, outcome, reason)
