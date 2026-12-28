"""Removing all history before a date (munshi delete-before)."""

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
from munshi.ingest import pdf_statement, statements
from munshi.ingest.pdf_layout import Layout
from munshi.intake import cleanup as intake_cleanup
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.platform.models import Artifact, AuditLog, Decision, Statement, SyncState, Txn

_ids = itertools.count()
IST = s.IST
CUT = date(2026, 9, 15)


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def feed(db: Session, *messages: s.EmailMessage) -> None:
    for m in messages:
        intake.ingest_email(
            db,
            source="test",
            external_id=f"d{next(_ids)}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )


def days(db: Session) -> list[date]:
    return sorted(t.occurred_at.astimezone(IST).date() for t in db.scalars(select(Txn)))


def test_trim_keeps_a_consistent_statement() -> None:
    layout = ss.to_layout(ss.september())
    before = pdf_statement.parse(layout)
    trimmed = pdf_statement.trim(layout, CUT)
    assert trimmed is not None
    after = statements.parse_csv(trimmed)
    assert after.period_start == CUT
    assert all(r.txn.occurred_at.astimezone(IST).date() >= CUT for r in after.rows)
    assert len(after.rows) == sum(
        1 for r in before.rows if r.txn.occurred_at.astimezone(IST).date() >= CUT
    )
    assert after.closing_minor == before.closing_minor
    checks = intake_statements.checks(after, None)
    assert checks["balance_chain_ok"] and checks["totals_ok"]
    # Nothing from the removed rows is left in the stored text.
    assert "Tea Stall" in Layout.text(layout) and "Tea Stall" not in trimmed


def test_delete_before_removes_everything_that_depends_on_it(db: Session) -> None:
    feed(
        db,
        s.upi_debit("120.00", "Tea Stall", "tea@upi", "800000000003", s.at("2026-09-02")),
        s.upi_debit("650.00", "Book Shop", "bk@upi", "800000000200", s.at("2026-09-20")),
    )
    me = pipeline.self_person(db).id
    intake_statements.upload(db, data=ss.to_pdf(ss.september()), file_name="sep.pdf", person_id=me)
    pipeline.rebuild(db)
    db.commit()
    old = next(t for t in db.scalars(select(Txn)) if t.amount_minor == 120_00)
    new = next(t for t in db.scalars(select(Txn)) if t.amount_minor == 650_00)
    for key in (old.key, new.key):
        db.add(Decision(txn_key=key, kind="note", value="mine"))
    db.add(AuditLog(actor="user:1", action="txn.update", object_type="txn", object_id=old.key))
    db.commit()

    stats = intake_cleanup.delete_before(db, CUT)
    db.commit()

    assert days(db) and min(days(db)) >= CUT
    assert stats["statements_trimmed"] == 1 and stats["emails_removed"] == 1
    assert [d.txn_key for d in db.scalars(select(Decision))] == [new.key]
    assert db.scalar(select(Txn.note).where(Txn.key == new.key)) == "mine"
    assert not db.scalars(select(AuditLog).where(AuditLog.object_id == old.key)).all()
    (statement,) = db.scalars(select(Statement)).all()
    assert statement.period_start == CUT
    assert statement.checks["balance_chain_ok"] and statement.checks["totals_ok"]
    state = db.get(SyncState, "gmail")
    assert state is not None and state.newest_message_at is not None

    # Re-reading or re-uploading the original file brings nothing back.
    intake.reparse_all(db)
    pipeline.rebuild(db)
    _, created = intake_statements.upload(
        db, data=ss.to_pdf(ss.september()), file_name="sep.pdf", person_id=me
    )
    pipeline.rebuild(db)
    assert not created
    assert min(days(db)) >= CUT
    assert db.scalar(select(Artifact).where(Artifact.received_at < s.at("2026-09-15"))) is None
