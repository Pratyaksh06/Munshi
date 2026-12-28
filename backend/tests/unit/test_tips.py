"""Tips come only from the user's own transactions: no data, no tips; each tip quotes the data."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import date, datetime

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi.domain.timeutil import IST
from munshi.ledger.tips import tips
from munshi.platform.models import Txn

_keys = itertools.count()
TODAY = date(2026, 11, 10)  # day 12 of the October cycle (salary 30 Oct)


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def add(
    db: Session,
    day: date,
    amount: int,
    *,
    category: str = "Groceries",
    salary: bool = False,
    counterparty: str = "SHOP",
    review: bool = False,
) -> None:
    db.add(
        Txn(
            key=f"t{next(_keys)}",
            direction="credit" if salary else "debit",
            amount_minor=amount,
            occurred_at=datetime(day.year, day.month, day.day, 12, tzinfo=IST),
            rail="neft" if salary else "upi",
            txn_type="income" if salary else "expense",
            category="Salary" if salary else category,
            counterparty=counterparty,
            needs_review=review,
            explanation=[],
        )
    )
    db.commit()


def test_no_data_means_no_tips(db: Session) -> None:
    assert tips(db, TODAY) == []


def test_tips_quote_the_users_own_figures(db: Session) -> None:
    add(db, date(2026, 9, 30), 85_000_00, salary=True)
    add(db, date(2026, 10, 30), 85_000_00, salary=True)
    add(db, date(2026, 10, 1), 20_000_00)  # with the 3 Oct subscription: 81% of last cycle
    add(db, date(2026, 10, 20), 5_000_00)
    add(db, date(2026, 10, 3), 649_00, category="Subscriptions & software", counterparty="NETFLIX")
    add(db, date(2026, 11, 3), 649_00, category="Subscriptions & software", counterparty="NETFLIX")
    add(db, date(2026, 11, 5), 3_000_00, review=True)

    got = {t["id"]: t for t in tips(db, TODAY)}
    assert {"payday", "subscriptions", "review", "kept"} <= set(got)
    assert got["payday"]["title"] == "81% of last cycle went in its first 5 days"
    assert got["payday"]["params"] == {"period": "S2026-09"}
    assert "Netflix" in got["subscriptions"]["body"].title()
    assert got["review"]["kind"] == "fix"
    assert got["review"]["title"].startswith("1 payment (₹3,000)")
    assert got["kept"]["kind"] == "good"
    # Ordered by priority: data fixes before observations.
    ids = list(got)
    assert ids.index("review") < ids.index("payday") < ids.index("kept")


def test_api(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    client.post("/api/auth/login", json=user)
    assert client.get("/api/tips").json() == {"items": []}
