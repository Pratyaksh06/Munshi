"""Finding regular payments in the ledger."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import date

import bank_samples as s
import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.ledger import pipeline, recurring

_ids = itertools.count()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def pay(db: Session, day: str, payee: str, amount: str) -> None:
    m = s.upi_debit(amount, payee, "x@upi", f"80000{next(_ids):07d}", s.at(day))
    intake.ingest_email(
        db, source="test", external_id=f"r{next(_ids)}", sender=m.sender, subject=m.subject,
        body=m.body, received_at=m.received_at,
    )  # fmt: skip


def series(db: Session, today: str) -> dict[str, recurring.Series]:
    pipeline.rebuild(db)
    db.commit()
    return {x.payee: x for x in recurring.find(db, date.fromisoformat(today))}


def test_a_monthly_payment_is_found_with_its_next_due_date_and_cost(db: Session) -> None:
    for day in ("2026-07-05", "2026-08-05", "2026-09-05"):
        pay(db, day, "Netflix", "649.00")
    found = series(db, "2026-09-20")["Netflix"]
    assert (found.cadence, found.payments, found.status) == ("monthly", 3, "on_time")
    assert found.next_due == date(2026, 10, 5)
    assert found.fixed_amount and found.last_amount == 649_00
    assert found.monthly_cost == pytest.approx(649_00, rel=0.02)


def test_weekly_and_yearly_rhythms(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-08", "2026-09-15", "2026-09-22"):
        pay(db, day, "Fresh Milk Dairy", "120.00")
    for day in ("2024-03-10", "2025-03-10", "2026-03-10"):
        pay(db, day, "Domain Renewal", "999.00")
    found = series(db, "2026-09-25")
    assert found["Fresh Milk Dairy"].cadence == "weekly"
    assert found["Fresh Milk Dairy"].next_due == date(2026, 9, 29)
    assert found["Domain Renewal"].cadence == "yearly"
    assert found["Domain Renewal"].next_due == date(2027, 3, 10)


def test_an_irregular_payee_is_not_a_regular_payment(db: Session) -> None:
    for day in ("2026-07-02", "2026-07-19", "2026-08-30", "2026-09-04"):
        pay(db, day, "Corner Shop", "300.00")
    assert "Corner Shop" not in series(db, "2026-09-10")


def test_two_payments_are_not_enough(db: Session) -> None:
    for day in ("2026-08-05", "2026-09-05"):
        pay(db, day, "Netflix", "649.00")
    assert series(db, "2026-09-10") == {}


def test_a_missed_payment_is_late_and_a_long_silence_is_stopped(db: Session) -> None:
    for day in ("2026-03-05", "2026-04-05", "2026-05-05"):
        pay(db, day, "Gym Fitness Club", "1500.00")
    assert series(db, "2026-06-04")["Gym Fitness Club"].status == "on_time"
    assert series(db, "2026-06-20")["Gym Fitness Club"].status == "late"
    stopped = series(db, "2026-09-30")["Gym Fitness Club"]
    assert stopped.status == "stopped" and stopped.monthly_cost == 0


def test_a_changed_price_is_noticed(db: Session) -> None:
    for day, amount in [
        ("2026-05-05", "499.00"), ("2026-06-05", "499.00"),
        ("2026-07-05", "499.00"), ("2026-08-05", "649.00"),
    ]:  # fmt: skip
        pay(db, day, "Streamflix", amount)
    found = series(db, "2026-08-20")["Streamflix"]
    assert found.previous_amount == 499_00 and found.last_amount == 649_00


def test_a_bill_that_varies_is_regular_but_not_fixed(db: Session) -> None:
    for day, amount in [
        ("2026-06-10", "1820.00"), ("2026-07-10", "2410.00"), ("2026-08-10", "1990.00")
    ]:  # fmt: skip
        pay(db, day, "Power Board Electricity", amount)
    found = series(db, "2026-08-15")["Power Board Electricity"]
    assert found.cadence == "monthly" and not found.fixed_amount


def test_the_api_lists_regular_payments_after_login(client: TestClient) -> None:
    assert client.get("/api/recurring").status_code == 401
    client.post(
        "/api/auth/setup", json={"username": "me", "password": "correct horse battery"} | SETUP
    )
    client.post("/api/auth/login", json={"username": "me", "password": "correct horse battery"})
    assert client.get("/api/recurring").json() == {"items": [], "monthly_total": 0}
