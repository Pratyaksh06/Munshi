"""Edge cases: delete-before, statement matching, payee handling, loans and the data fingerprint."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi.ledger import reports
from munshi.platform.models import Person, Txn

_keys = itertools.count()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.mark.parametrize(
    ("start", "end", "previous"),
    [
        # this month so far: the same days of last month (salary lands on the last day)
        ((2026, 10, 1), (2026, 10, 15), ((2026, 9, 1), (2026, 9, 15))),
        # a whole month: the whole previous month, all of it
        ((2026, 9, 1), (2026, 9, 30), ((2026, 8, 1), (2026, 8, 31))),
        ((2026, 3, 1), (2026, 3, 31), ((2026, 2, 1), (2026, 2, 28))),
        ((2026, 3, 1), (2026, 3, 30), ((2026, 2, 1), (2026, 2, 28))),
        # three months to date
        ((2026, 8, 1), (2026, 10, 15), ((2026, 5, 1), (2026, 7, 15))),
        # financial year (Jan-Dec) to date: year on year
        ((2026, 1, 1), (2026, 10, 15), ((2025, 1, 1), (2025, 10, 15))),
        # any other range: the equally long range before it
        ((2026, 10, 5), (2026, 10, 14), ((2026, 9, 25), (2026, 10, 4))),
    ],
)
def test_previous_range(
    start: tuple[int, int, int], end: tuple[int, int, int], previous: tuple[tuple[int, ...], ...]
) -> None:
    got = reports.previous_range(date(*start), date(*end))
    assert got == (date(*previous[0]), date(*previous[1]))


def _loan(db: Session, person: Person, direction: str, amount: int, purpose: str) -> None:
    db.add(
        Txn(
            key=f"l{next(_keys)}",
            direction=direction,
            amount_minor=amount,
            occurred_at=datetime(2026, 10, 1, tzinfo=UTC),
            rail="upi",
            txn_type="loan",
            purpose=purpose,
            person_id=person.id,
            explanation=[],
        )
    )


def test_loans_never_net_repayments_of_older_debts_into_the_totals(db: Session) -> None:
    lender = Person(name="Lender", relationship="friend", bank_names=[])
    old = Person(name="Old Debt", relationship="friend", bank_names=[])
    both = Person(name="Both Ways", relationship="friend", bank_names=[])
    db.add_all([lender, old, both])
    db.flush()
    _loan(db, lender, "credit", 10_000_00, "borrowed")
    _loan(db, old, "debit", 6_480_00, "loan_repaid")  # borrowed before the data starts
    _loan(db, both, "debit", 5_000_00, "loan_given")
    _loan(db, both, "credit", 2_000_00, "borrowed")
    db.commit()
    data = reports.loans(db)
    rows = {r["name"]: r for r in data["people"]}
    assert (rows["Lender"]["status"], rows["Lender"]["you_owe"]) == ("you_owe", 10_000_00)
    assert (rows["Old Debt"]["status"], rows["Old Debt"]["you_owe"]) == ("settled", 0)
    assert rows["Old Debt"]["you_repaid_before_data"] == 6_480_00
    assert (rows["Both Ways"]["net"], rows["Both Ways"]["owed_to_you"]) == (3_000_00, 3_000_00)
    assert data["total_you_owe"] == 10_000_00
    assert data["total_owed_to_you"] == 3_000_00
    assert data["repaid_before_data"] == 6_480_00


def test_data_version_changes_with_the_data(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    client.post("/api/auth/login", json=user)
    first = client.get("/api/system/data-version").json()["version"]
    assert client.get("/api/system/data-version").json()["version"] == first
    with session_factory() as s:
        s.add(
            Txn(
                key="new",
                direction="debit",
                amount_minor=100,
                occurred_at=datetime(2026, 10, 1, tzinfo=UTC),
                rail="upi",
                txn_type="expense",
                explanation=[],
            )
        )
        s.commit()
    assert client.get("/api/system/data-version").json()["version"] != first


def test_background_checks_do_not_keep_an_idle_session_alive(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    from datetime import timedelta

    from sqlalchemy import select

    from munshi.platform.models import AuthSession

    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    client.post("/api/auth/login", json=user)
    with session_factory() as s:
        row = s.scalars(select(AuthSession)).one()
        row.last_seen_at = row.last_seen_at - timedelta(minutes=10)
        before = row.last_seen_at
        s.commit()
    assert client.get("/api/system/data-version").status_code == 200
    with session_factory() as s:
        assert s.scalars(select(AuthSession)).one().last_seen_at == before
