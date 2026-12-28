"""End-to-end: synthetic alert emails → transactions → reports.

Each test mirrors a pattern observed in real (anonymized) data; see docs/02 §"Real-world patterns".
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import date

import bank_samples as s
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.domain.parsed import EmailMessage
from munshi.ledger import pipeline, reports
from munshi.ledger.journal import lines_for
from munshi.platform.models import Account, Decision, Person, Txn

_ids = itertools.count()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def feed(db: Session, *messages: EmailMessage) -> list[Txn]:
    for m in messages:
        intake.ingest_email(
            db,
            source="test",
            external_id=f"m{next(_ids)}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db)
    db.commit()
    return list(db.scalars(select(Txn).order_by(Txn.occurred_at)))


def period(db: Session) -> reports.Totals:
    return reports.totals(list(db.scalars(select(Txn))))


def decide(db: Session, txn: Txn, **values: str | None) -> list[Txn]:
    for kind, value in values.items():
        db.add(Decision(txn_key=txn.key, kind=kind, value=value))
    pipeline.rebuild(db)
    db.commit()
    return list(db.scalars(select(Txn).order_by(Txn.occurred_at)))


def holder(db: Session) -> None:
    """The weekly balance email teaches the app the account holder's name."""
    feed(db, s.weekly_balance("1000.00", s.at("2026-09-01", "09:00")))


def test_every_transaction_balances(db: Session) -> None:
    txns = feed(
        db,
        s.upi_debit("120.00", "Tea Stall", "tea@upi", "700000000001", s.at("2026-10-01")),
        s.neft_credit("100000", "ACME SERVICES PRIVATE LIM", "ABCDN1", s.at("2026-10-01", "03:00")),
        s.atm("2000.00", s.CARD_A, "700000000002", "500.00", s.at("2026-10-02")),
        s.nach("4,000.00", "FIN NSE Clearing Lim", "UMRN1", s.at("2026-10-03", "08:14")),
    )
    for txn in txns:
        assert sum(line.amount for line in lines_for(txn)) == 0


def test_same_email_ingested_twice_is_idempotent(db: Session) -> None:
    m = s.upi_debit("50.00", "Shop", "shop@upi", "700000000003", s.at("2026-10-01"))
    for _ in range(2):
        intake.ingest_email(
            db,
            source="test",
            external_id="same-id",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db)
    assert len(list(db.scalars(select(Txn)))) == 1


def test_nach_alert_delivered_twice_counts_once_and_asks(db: Session) -> None:
    alert = s.nach("4,000.00", "FIN NSE Clearing Lim", "UMRN1", s.at("2026-10-12", "08:14"))
    txns = feed(db, alert, alert)
    assert len(txns) == 1
    assert txns[0].txn_type == "investment"
    assert txns[0].needs_review  # one debit notified twice, or two ₹4,000 SIPs?
    t = period(db)
    assert t.investments == 400_000
    assert t.expenses == 0


def test_user_can_say_identical_nach_alerts_were_two_debits(db: Session) -> None:
    alert = s.nach("4,000.00", "FIN NSE Clearing Lim", "UMRN1", s.at("2026-10-12", "08:14"))
    txns = feed(db, alert, alert)
    txns = decide(db, txns[0], not_duplicate="1")
    assert len(txns) == 2
    assert period(db).investments == 800_000
    assert not any(t.needs_review for t in txns)


def test_several_sips_on_one_mandate_same_day_are_all_counted(db: Session) -> None:
    when = s.at("2026-09-15", "10:23")
    feed(
        db,
        s.nach("3000.00", "FIN NSE Clearing Lim", "UMRN1", when),
        s.nach("2000.00", "FIN NSE Clearing Lim", "UMRN1", when),
        s.nach("4000.00", "FIN NSE Clearing Lim", "UMRN1", when),
    )
    assert period(db).investments == 900_000


def test_two_failed_attempts_then_success_is_one_expense(db: Session) -> None:
    txns = feed(
        db,
        s.upi_failed("302.00", "EKART", "700000000010", s.at("2026-10-04", "16:46")),
        s.upi_failed("302.00", "EKART", "700000000011", s.at("2026-10-04", "16:47")),
        s.upi_debit("302.00", "EKART", "ekart@demo", "700000000012", s.at("2026-10-04", "16:46")),
    )
    assert [t.txn_type for t in txns].count("failed") == 2
    t = period(db)
    assert t.expenses == 30_200
    assert t.by_category == {"Online shopping": 30_200}


def test_generic_success_email_after_upi_payment_is_not_double_counted(db: Session) -> None:
    holder(db)
    txns = feed(
        db,
        s.upi_debit(
            "10000.00", "Some Shop Owner", "shop@upi", "700000000020", s.at("2026-10-12", "00:59")
        ),
        s.generic_success("10000.00", "700000000021", s.at("2026-10-12", "01:00")),
    )
    posted = [t for t in txns if t.status == "posted"]
    assert len(posted) == 1
    assert any("duplicate notification" in line for line in posted[0].explanation)


def test_failed_upi_then_imps_to_mother(db: Session) -> None:
    holder(db)
    txns = feed(
        db,
        s.upi_failed(
            "100000.00",
            "Asha verma Mother",
            "700000000030",
            s.at("2026-09-30", "03:09"),
            variant="b",
        ),
        s.imps_debit(
            "100000.00",
            "ASHA VERMA",
            "99990000123",
            "TSTB0000001",
            "700000000031",
            s.at("2026-09-30", "03:10"),
        ),
    )
    mother = db.scalar(select(Person).where(Person.relationship == "mother"))
    assert mother is not None and mother.suggested  # learned from the payee nickname
    imps = next(t for t in txns if t.rail == "imps")
    assert imps.txn_type == "family" and imps.person_id == mother.id
    assert imps.needs_review
    t = period(db)
    assert t.expenses == 0 and t.income == 0
    assert t.family_out == 10_000_000  # only the IMPS; the failed UPI moved nothing


def test_savings_with_mother_and_partial_withdrawal(db: Session) -> None:
    """Brief §7A example 1: ₹20,000 to mother as savings, ₹8,000 taken back → ₹12,000 held."""
    holder(db)
    db.add(Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"]))
    db.commit()
    txns = feed(
        db,
        s.imps_debit(
            "20000.00",
            "ASHA VERMA",
            "99990000123",
            "TSTB0000001",
            "700000000040",
            s.at("2026-09-01"),
        ),
        s.imps_credit("8000.00", "ASHAVERMA", "700000000041", s.at("2026-09-20")),
    )
    out, back = txns[-2], txns[-1]
    decide(db, out, purpose="savings_contribution")
    decide(
        db, db.scalar(select(Txn).where(Txn.key == back.key)) or back, purpose="savings_withdrawal"
    )
    fam = reports.family(db)["people"][0]
    assert fam["savings_held"] == 1_200_000
    t = period(db)
    assert t.income == 0 and t.expenses == 0
    assert t.unresolved_count == 0


def test_large_unknown_credit_is_not_income_until_classified(db: Session) -> None:
    txns = feed(db, s.upi_credit("10000.00", "SOMEONE NEW", "700000000050", s.at("2026-10-12")))
    assert txns[0].txn_type == "unclassified" and txns[0].needs_review
    t = period(db)
    assert t.income == 0 and t.unresolved_amount == 1_000_000
    decide(db, txns[0], txn_type="income", category="Gifts received")
    assert period(db).income == 1_000_000


def test_transfer_to_own_account_at_another_bank(db: Session) -> None:
    holder(db)
    txns = feed(
        db,
        s.upi_debit(
            "5000.00",
            "Arjun Kumar Verma",
            "12345678901@SMPL0001234.ifsc.npci",
            "700000000060",
            s.at("2026-10-12", "00:59"),
        ),
    )
    assert txns[-1].txn_type == "transfer_own"
    other = db.scalar(select(Account).where(Account.institution == "smpl"))
    assert other is not None and other.last4 == "8901" and not other.tracked
    t = period(db)
    assert t.expenses == 0 and t.own_transfers == 500_000


def test_card_verification_charge_and_its_refund_net_to_zero(db: Session) -> None:
    txns = feed(
        db,
        s.card_online(
            "2.00",
            "MICROSOFT INDIA",
            s.CARD_A,
            "700000000070",
            "100.00",
            s.at("2026-09-17", "12:07"),
        ),
        s.card_credit("2.00", "700000000070", s.at("2026-09-19", "17:27")),
    )
    refund = next(t for t in txns if t.txn_type == "refund")
    assert refund.linked_key == txns[0].key
    assert period(db).expenses == 0


def test_two_debit_cards_map_to_one_account(db: Session) -> None:
    feed(
        db,
        s.card_online("10.00", "SHOP", s.CARD_A, "700000000080", "100.00", s.at("2026-09-01")),
        s.atm("100.00", s.CARD_B, "700000000081", "0.00", s.at("2026-09-02")),
        s.card_recurring(
            "50.00", "SOME SAAS", s.CARD_B, "700000000082", "0.00", s.at("2026-09-03")
        ),
    )
    accounts = list(db.scalars(select(Account).where(Account.institution == "example")))
    assert len(accounts) == 1
    assert sorted(accounts[0].card_last4s) == sorted([s.CARD_A, s.CARD_B])
    assert all(t.account_id == accounts[0].id for t in db.scalars(select(Txn)))


def test_salary_and_cash_are_classified(db: Session) -> None:
    txns = feed(
        db,
        s.neft_credit("150000", "ACME SERVICES PRIVATE LIM", "ABCDN2", s.at("2026-09-30", "03:09")),
        s.atm("6500.00", s.CARD_B, "700000000090", "0.00", s.at("2026-10-01")),
    )
    assert txns[0].category == "Salary"
    t = period(db)
    assert t.income == 15_000_000
    assert t.cash_withdrawn == 650_000
    assert t.expenses == 0


def test_rebuild_is_deterministic_and_keeps_decisions(db: Session) -> None:
    txns = feed(db, s.upi_debit("99.00", "Mystery", "m@upi", "700000000100", s.at("2026-10-01")))
    decide(db, txns[0], category="Groceries")
    keys_before = sorted(t.key for t in db.scalars(select(Txn)))
    pipeline.rebuild(db)
    pipeline.rebuild(db)
    after = list(db.scalars(select(Txn)))
    assert sorted(t.key for t in after) == keys_before
    assert after[0].category == "Groceries" and after[0].knowledge == "user_confirmed"


def test_monthly_matrix_and_summary(db: Session) -> None:
    feed(
        db,
        s.upi_debit("100.00", "Fruit Shop", "f@upi", "700000000110", s.at("2026-09-05")),
        s.upi_debit("300.00", "Fruit Shop", "f@upi", "700000000111", s.at("2026-10-05")),
    )
    data = reports.monthly(db, 2, date(2026, 10, 13))
    assert data["matrix"]["rows"][0] == {"category": "Groceries", "values": [10_000, 30_000]}
    summary = reports.summary(db, date(2026, 10, 1), date(2026, 10, 31))
    assert summary["totals"]["expenses"] == 30_000
    assert summary["previous"]["expenses"] == 0 or summary["previous"]["expenses"] == 10_000


def test_bank_shortened_own_name_is_still_a_transfer(db: Session) -> None:
    holder(db)  # ARJUN KUMAR VERMA
    txns = feed(
        db,
        s.upi_debit(
            "20000.00", "Arjun Kumar", "arjun@okexample", "700000000061", s.at("2026-10-12")
        ),
        s.upi_debit("20000.00", "Arjun", "arjun2@okexample", "700000000062", s.at("2026-10-13")),
    )
    assert txns[-2].txn_type == "transfer_own"
    assert txns[-1].txn_type != "transfer_own"  # too short to be sure
