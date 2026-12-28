"""Ledger regressions: statement-only rows, unknown-type money, name matching, refunds, thresholds."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import date

import bank_samples as s
import pytest
import statement_samples as ss
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.routes_sources import orphaned_decisions
from munshi.domain.parsed import EmailMessage
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.platform.config import Thresholds
from munshi.platform.models import Decision, Person, Txn

_ids = itertools.count()
IST = s.IST


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def feed(db: Session, *messages: EmailMessage, thresholds: Thresholds | None = None) -> None:
    for m in messages:
        intake.ingest_email(
            db,
            source="test",
            external_id=f"f{next(_ids)}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db, thresholds)
    db.commit()


def only(db: Session, amount: int) -> Txn:
    (txn,) = [t for t in db.scalars(select(Txn)) if t.amount_minor == amount]
    return txn


def decide(db: Session, key: str, **answers: str) -> None:
    for kind, value in answers.items():
        db.add(Decision(txn_key=key, kind=kind, value=value))
    pipeline.rebuild(db)
    db.commit()


def test_answers_survive_when_a_statement_row_meets_its_late_alert(db: Session) -> None:
    """a statement-only NACH row is classified; its alert arrives later."""
    rows = [ss.Row(ss.d(5), "NACH-MUT-DR-FIN NSE CLEARING LIM-\n100000001 01", -2_000_00, "N1")]
    cells = ss.statement_cells(rows, opening=10_000_00, start=ss.d(1), end=ss.d(30))
    intake_statements.upload(
        db, data=ss.to_pdf(cells), file_name="sep.pdf", person_id=pipeline.self_person(db).id
    )
    pipeline.rebuild(db)
    db.commit()
    row_txn = only(db, 2_000_00)
    assert row_txn.category == "Mutual funds / SIP"
    decide(db, row_txn.key, txn_type="expense", category="Gifts & donations", note="for Asha")
    assert only(db, 2_000_00).category == "Gifts & donations"

    feed(db, s.nach("2000.00", "FIN NSE Clearing Limited", "EXBK0000000001", s.at("2026-09-05")))
    txn = only(db, 2_000_00)
    assert txn.key != row_txn.key  # now keyed by the alert
    assert (txn.txn_type, txn.category, txn.note) == ("expense", "Gifts & donations", "for Asha")
    assert txn.knowledge == "user_confirmed"
    assert orphaned_decisions(db) == []


def test_orphaned_answers_are_listed(db: Session) -> None:
    feed(db, s.upi_debit("120.00", "Tea Stall", "t@upi", "800000000003", s.at("2026-10-01")))
    db.add(Decision(txn_key="no-such-transaction", kind="category", value="Groceries"))
    db.commit()
    (orphan,) = orphaned_decisions(db)
    assert orphan["answers"] == {"category": "Groceries"}


def test_looks_right_on_an_unclassified_item_keeps_it_in_review(db: Session) -> None:
    """confirming money of unknown type must not take it out of every total and queue."""
    feed(db, s.upi_credit("12000.00", "RAHUL MEHTA", "800000000100", s.at("2026-10-02")))
    txn = only(db, 12_000_00)
    assert txn.needs_review and txn.txn_type == "unclassified"
    assert txn.review_reason == "What is this money from Rahul Mehta?"  # shown in title case
    decide(db, txn.key, confirmed="1")
    txn = only(db, 12_000_00)
    assert txn.needs_review and txn.txn_type == "unclassified"


def test_family_prefix_match_needs_a_whole_word(db: Session) -> None:
    """ "RAHUL KUMARSWAMY" is not the family member "Rahul Kumar"."""
    db.add(Person(name="Rahul Kumar", relationship="sibling", bank_names=["RAHUL KUMAR"]))
    db.add(Person(name="Rahulkumar", relationship="other", bank_names=["RAHULKUMAR"]))
    feed(
        db,
        s.upi_debit("300.00", "RAHUL KUMARSWAMY", "rk@upi", "800000000101", s.at("2026-10-02")),
        s.upi_debit("400.00", "RAHULKUMAR SHARMA", "rs@upi", "800000000102", s.at("2026-10-03")),
    )
    stranger = only(db, 300_00)
    assert stranger.txn_type != "family"
    assert stranger.needs_review and "Rahul Kumar" in (stranger.review_reason or "")
    assert only(db, 400_00).txn_type == "family"


def test_shop_word_in_a_persons_name_is_not_a_refund(db: Session) -> None:
    """a credit from "Cafe Mehta" counts as a refund only after paying them."""
    feed(db, s.upi_credit("200.00", "CAFE MEHTA", "800000000110", s.at("2026-10-02")))
    assert (only(db, 200_00).txn_type, only(db, 200_00).category) == (
        "income",
        "Received from people",
    )
    feed(
        db,
        s.upi_debit("450.00", "CAFE MEHTA", "cafe@upi", "800000000111", s.at("2026-10-05")),
        s.upi_credit("150.00", "CAFE MEHTA", "800000000112", s.at("2026-10-06")),
    )
    assert only(db, 150_00).txn_type == "refund"


def test_review_threshold_is_configurable(db: Session) -> None:
    """with a ₹10,000 threshold a ₹6,000 transfer is not flagged."""
    transfer = s.imps_debit(
        "6000.00", "SOME PERSON", "99990000999", "TSTB0000001", "800000000120", s.at("2026-10-02")
    )
    feed(db, transfer)
    assert only(db, 6_000_00).needs_review
    pipeline.rebuild(db, Thresholds(review_minor=10_000_00))
    assert not only(db, 6_000_00).needs_review


def test_unverified_alert_never_becomes_a_transaction(db: Session) -> None:
    """a mail without DMARC pass is kept but not counted."""
    m = s.upi_debit("999.00", "Somebody", "x@upi", "800000000130", s.at("2026-10-02"))
    outcome = intake.ingest_email(
        db,
        source="test",
        external_id="spoofed",
        sender=m.sender,
        subject=m.subject,
        body=m.body,
        received_at=m.received_at,
        verified=False,
    )
    pipeline.rebuild(db)
    assert outcome.status == pipeline.UNVERIFIED
    assert db.scalars(select(Txn)).all() == []
    intake.reparse_all(db)  # re-reading stored mail must not let it in either
    pipeline.rebuild(db)
    assert db.scalars(select(Txn)).all() == []


def test_statement_pdf_is_read_before_the_database_is_touched(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """no transaction (so no lock) is open while the PDF is parsed."""
    seen: list[bool] = []
    layout = ss.to_layout(
        ss.statement_cells(
            [ss.Row(ss.d(4), "UPI/Tea Stall/SMPL/800000000003/UPI", -120_00, "U1")],
            opening=1_000_00,
            start=ss.d(1),
            end=ss.d(30),
        )
    )

    def fake_extract(_data: bytes, _password: str | None = None) -> object:
        seen.append(db.in_transaction())
        return layout

    me = pipeline.self_person(db).id
    db.commit()
    monkeypatch.setattr(intake_statements.pdf_layout, "extract", fake_extract)
    intake_statements.upload(db, data=b"%PDF-fake", file_name="x.pdf", person_id=me)
    assert seen == [False]
    pipeline.rebuild(db)
    (txn,) = db.scalars(select(Txn)).all()
    assert txn.occurred_at.astimezone(IST).date() == date(2026, 9, 4)


def test_small_bank_transfer_from_a_shop_is_a_refund(db: Session) -> None:
    """A Myntra refund arrives by IMPS from "MYNTRA DESIGNS PRIVATE LIMITED": not income."""
    feed(
        db,
        s.imps_credit(
            "751.00", "MYNTRA DESIGNS PRIVATE LIMITED", "800000000130", s.at("2026-10-16")
        ),
    )
    t = only(db, 751_00)
    assert (t.txn_type, t.category) == ("refund", "Online shopping")


def test_a_refund_without_reference_finds_the_payment_of_the_same_amount(db: Session) -> None:
    """Myntra pays back ₹751 by IMPS; the only ₹751 purchase was an Ekart (Myntra) order."""
    feed(
        db,
        s.card_online(
            "751.00", "ekart", s.CARD_A, "700000000751", "9000.00", s.at("2026-10-13", "12:00")
        ),
        s.card_online(
            "300.00", "ekart", s.CARD_A, "700000000300", "8700.00", s.at("2026-10-13", "12:30")
        ),
        s.imps_credit(
            "751.00", "MYNTRA DESIGNS PRIVATE LIMITED", "800000000131", s.at("2026-10-16")
        ),
    )
    rows = list(db.scalars(select(Txn).where(Txn.amount_minor == 751_00)))
    (order,) = [t for t in rows if t.direction == "debit"]
    (refund,) = [t for t in rows if t.direction == "credit"]
    assert refund.txn_type == "refund"
    assert refund.linked_key == order.key
    assert refund.category == order.category


def test_ambiguous_refunds_stay_unlinked(db: Session) -> None:
    feed(
        db,
        s.card_online(
            "500.00", "AMAZON PAY INDIA", s.CARD_A, "700000000501", "9000.00", s.at("2026-10-10")
        ),
        s.card_online(
            "500.00", "AMAZON RETAIL", s.CARD_A, "700000000502", "8500.00", s.at("2026-10-11")
        ),
        s.imps_credit(
            "500.00", "AMAZON SELLER SERVICES PRIVATE LIMITED", "800000000132", s.at("2026-10-12")
        ),
    )
    (refund,) = db.scalars(select(Txn).where(Txn.direction == "credit"))
    assert refund.txn_type == "refund"
    assert refund.linked_key is None


def test_partial_refund_from_the_same_shop_links_to_its_only_purchase(db: Session) -> None:
    feed(
        db,
        s.card_online(
            "1535.00", "FLIPKART PAYMENTS", s.CARD_A, "700000000601", "9000.00", s.at("2026-10-11")
        ),
        s.card_online("1197.00", "SWIGGY", s.CARD_A, "700000000602", "7800.00", s.at("2026-10-12")),
        s.imps_credit(
            "890.00", "FLIPKART INTERNET PRIVATE LIMITED", "800000000133", s.at("2026-10-14")
        ),
    )
    refund = only(db, 890_00)
    flipkart = only(db, 1535_00)
    assert (refund.txn_type, refund.linked_key) == ("refund", flipkart.key)
    assert not refund.needs_review


def test_a_refund_that_could_be_several_purchases_is_asked_and_the_answer_sticks(
    db: Session,
) -> None:
    feed(
        db,
        s.card_online(
            "500.00", "AMAZON PAY INDIA", s.CARD_A, "700000000701", "9000.00", s.at("2026-10-10")
        ),
        s.card_online(
            "700.00", "AMAZON RETAIL", s.CARD_A, "700000000702", "8300.00", s.at("2026-10-11")
        ),
        s.imps_credit(
            "300.00", "AMAZON SELLER SERVICES PRIVATE LIMITED", "800000000134", s.at("2026-10-12")
        ),
    )
    refund = only(db, 300_00)
    assert refund.needs_review and refund.review_reason == pipeline.REFUND_QUESTION
    choice = only(db, 700_00).key
    decide(db, refund.key, refund_of=choice)
    refund = only(db, 300_00)
    assert (refund.linked_key, refund.needs_review) == (choice, False)
    answer = db.scalar(select(Decision).where(Decision.txn_key == refund.key))
    assert answer is not None
    answer.value = "none"
    pipeline.rebuild(db)
    refund = only(db, 300_00)
    assert (refund.linked_key, refund.needs_review) == (None, False)


def test_truncated_power_board_name_is_utilities() -> None:
    from munshi.ledger import categories as c

    assert c.keyword_category("IND Uttar Pradesh Powe") == "Utilities"
    assert c.keyword_category("POWER HOUSE GYM") is None
