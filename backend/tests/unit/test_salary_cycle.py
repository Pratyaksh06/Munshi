"""Salary cycles: from one salary credit (last working day of the month) to the next."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import date, datetime

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi.domain.timeutil import IST
from munshi.ledger import spending as spend
from munshi.platform.models import Txn

_keys = itertools.count()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def add(db: Session, day: date, amount: int, *, salary: bool = False) -> None:
    db.add(
        Txn(
            key=f"t{next(_keys)}",
            direction="credit" if salary else "debit",
            amount_minor=amount,
            occurred_at=datetime(day.year, day.month, day.day, 12, tzinfo=IST),
            rail="neft" if salary else "upi",
            txn_type="income" if salary else "expense",
            category="Salary" if salary else "Groceries",
            explanation=[],
        )
    )
    db.commit()


def test_last_working_day() -> None:
    assert spend.last_working_day(2026, 1) == date(2026, 1, 30)  # 31st is a Saturday
    assert spend.last_working_day(2026, 5) == date(2026, 5, 29)  # 30-31 are the weekend
    assert spend.last_working_day(2026, 8) == date(2026, 8, 31)


def test_cycle_runs_from_credit_to_the_day_before_the_next(db: Session) -> None:
    add(db, date(2026, 9, 30), 85_000_00, salary=True)
    add(db, date(2026, 10, 30), 85_000_00, salary=True)
    p = spend.resolve_period(db, "S2026-09")
    assert (p.start, p.end) == (date(2026, 9, 30), date(2026, 10, 29))
    assert p.label == "Sep 2026 salary cycle"


def test_two_cycles_starting_in_one_month_have_different_names(db: Session) -> None:
    add(db, date(2026, 12, 1), 85_000_00, salary=True)  # November's salary, a day late
    add(db, date(2026, 12, 31), 85_000_00, salary=True)
    labels = [spend.resolve_period(db, key).label for key in ("S2026-11", "S2026-12")]
    assert labels == ["Nov 2026 salary cycle", "Dec 2026 salary cycle"]


def test_late_or_early_credits_move_the_boundary(db: Session) -> None:
    add(db, date(2026, 9, 29), 85_000_00, salary=True)  # a day early (bank holiday)
    add(db, date(2026, 11, 2), 85_000_00, salary=True)  # October's salary, two days late
    p = spend.resolve_period(db, "S2026-09")
    assert (p.start, p.end) == (date(2026, 9, 29), date(2026, 11, 1))
    assert spend.resolve_period(db, "S2026-10").start == date(2026, 11, 2)


def test_cycle_stays_open_until_the_salary_actually_arrives(db: Session) -> None:
    add(db, date(2026, 9, 30), 85_000_00, salary=True)
    credits = spend.salary_credits(db)
    waiting = spend.cycle_containing(credits, date(2026, 10, 31))  # expected 30th, not in yet
    assert (waiting.key, waiting.end) == ("S2026-09", date(2026, 10, 31))
    add(db, date(2026, 10, 30), 85_000_00, salary=True)
    credits = spend.salary_credits(db)
    assert spend.cycle_containing(credits, date(2026, 10, 31)).key == "S2026-10"


def test_the_closed_cycle_is_ready_as_soon_as_salary_arrives(db: Session) -> None:
    add(db, date(2026, 9, 30), 85_000_00, salary=True)
    add(db, date(2026, 9, 29), 500_00)  # before the cycle: not counted
    add(db, date(2026, 10, 5), 2_000_00)
    add(db, date(2026, 10, 29), 1_000_00)
    add(db, date(2026, 10, 30), 85_000_00, salary=True)
    add(db, date(2026, 10, 31), 300_00)
    info = spend.salary_cycle(db, date(2026, 10, 31))
    assert info["current"]["key"] == "S2026-10"
    assert info["just_closed"] is True
    assert info["previous_spent"] == 3_000_00
    assert info["spent_so_far"] == 300_00
    assert info["salary"]["date"] == "2026-10-30"
    later = spend.salary_cycle(db, date(2026, 11, 10))
    assert later["just_closed"] is False


def test_spending_report_by_cycle(db: Session) -> None:
    for month, day in ((8, 31), (9, 30), (10, 30)):
        add(db, date(2026, month, day), 85_000_00, salary=True)
    add(db, date(2026, 9, 15), 700_00)  # August's cycle
    add(db, date(2026, 10, 1), 1_200_00)  # September's cycle
    data = spend.spending(db, spend.resolve_period(db, "S2026-09"))
    assert data["total"] == 1_200_00
    assert data["previous_total"] == 700_00
    assert data["previous_period"]["key"] == "S2026-08"
    assert data["next_period"]["key"] == "S2026-10"
    assert data["trend"]["months"][-2:] == ["2026-08", "2026-09"]
    assert data["trend"]["totals"][-2:] == [700_00, 1_200_00]


def test_api(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        add(db, date(2026, 9, 30), 85_000_00, salary=True)
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    client.post("/api/auth/login", json=user)
    assert client.get("/api/spending", params={"period": "cycle"}).json()["period"]["kind"] == (
        "cycle"
    )
    assert client.get("/api/spending", params={"period": "S2026-13"}).status_code == 422
    assert client.get("/api/salary-cycle").json()["has_salary_data"] is True
