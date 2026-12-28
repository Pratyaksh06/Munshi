"""The pipeline learns what a payee is from the user's own answers, and only from those."""

from __future__ import annotations

import itertools
from collections.abc import Iterator

import bank_samples as s
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.ledger import pipeline
from munshi.platform.models import Decision, Rule, Txn

_ids = itertools.count()
PAYEE = ("Blue Tokai Roasters", "bluetokai@upi")  # reads like a person: filed under "people"


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def pay(db: Session, day: str, payee: tuple[str, str] = PAYEE, amount: str = "240.00") -> None:
    m = s.upi_debit(amount, payee[0], payee[1], f"90000{next(_ids):07d}", s.at(day))
    intake.ingest_email(
        db, source="test", external_id=f"l{next(_ids)}", sender=m.sender, subject=m.subject,
        body=m.body, received_at=m.received_at,
    )  # fmt: skip


def rebuild(db: Session) -> list[Txn]:
    pipeline.rebuild(db)
    db.commit()
    return list(db.scalars(select(Txn).order_by(Txn.occurred_at)))


def answer(db: Session, txn: Txn, **values: str | None) -> None:
    for kind, value in values.items():
        db.add(Decision(txn_key=txn.key, kind=kind, value=value))


def test_two_matching_answers_teach_the_next_payment(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05", "2026-09-09"):
        pay(db, day)
    a, b, c = rebuild(db)
    assert c.category == "Payments to people"  # the app's own guess
    answer(db, a, category="Food & dining")
    answer(db, b, category="Food & dining")
    pay(db, "2026-09-20")
    a, b, c, d = rebuild(db)
    assert d.category == "Food & dining" and d.txn_type == "expense"
    assert any("Learned from your own answers" in line for line in d.explanation)
    assert any("2 of 2" in line for line in d.explanation)
    # The earlier payment nobody answered about is filed the same way now.
    assert c.category == "Food & dining"


def test_one_answer_is_not_enough(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05"):
        pay(db, day)
    first, _ = rebuild(db)
    answer(db, first, category="Food & dining")
    _, second = rebuild(db)
    assert second.category == "Payments to people"


def test_answers_that_disagree_teach_nothing(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05", "2026-09-09"):
        pay(db, day)
    a, b, _ = rebuild(db)
    answer(db, a, category="Food & dining")
    answer(db, b, category="Shopping")
    *_, last = rebuild(db)
    assert last.category == "Payments to people"


def test_the_apps_own_guesses_never_teach_it(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05", "2026-09-09", "2026-09-13"):
        pay(db, day)
    txns = rebuild(db)
    again = rebuild(db)  # a rebuild of its own output changes nothing
    assert [t.category for t in txns] == [t.category for t in again] == ["Payments to people"] * 4
    assert not any("Learned" in line for t in again for line in t.explanation)


def test_confirming_a_guess_twice_counts_as_an_answer(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05", "2026-09-09"):
        pay(db, day)
    a, b, _ = rebuild(db)
    answer(db, a, confirmed="1")
    answer(db, b, confirmed="1")
    *_, last = rebuild(db)
    assert last.category == "Payments to people"
    assert any("Learned from your own answers" in line for line in last.explanation)


def test_an_explicit_rule_beats_what_was_learned(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05", "2026-09-09"):
        pay(db, day)
    a, b, _ = rebuild(db)
    answer(db, a, category="Food & dining")
    answer(db, b, category="Food & dining")
    db.add(Rule(pattern="Blue Tokai", txn_type="expense", category="Shopping"))
    *_, last = rebuild(db)
    assert last.category == "Shopping"


def test_a_lesson_is_only_for_the_same_payee_and_direction(db: Session) -> None:
    for day in ("2026-09-01", "2026-09-05"):
        pay(db, day)
    a, b = rebuild(db)
    answer(db, a, category="Food & dining")
    answer(db, b, category="Food & dining")
    pay(db, "2026-09-12", payee=("Ravi Kumar Mehra", "ravi@upi"))
    *_, other = rebuild(db)
    assert other.category == "Payments to people"
