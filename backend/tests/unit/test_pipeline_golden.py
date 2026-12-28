"""The pipeline's output on a fixed, synthetic scenario, frozen.

This is a characterization test: it does not say the output is right (the other pipeline tests do
that), it says the output did not change. Refactoring ``ledger/pipeline`` must leave it identical.
When a change to it is intended, regenerate with ``UPDATE_GOLDEN=1 uv run pytest
tests/unit/test_pipeline_golden.py`` and review the diff of ``tests/golden/pipeline_scenario.json``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import bank_samples as s
import pytest
import statement_samples as ss
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.platform.models import Decision, Observation, Person, Rule, Txn

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "pipeline_scenario.json"


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def _emails() -> list[Any]:
    d = s.at
    return [
        s.weekly_balance("52,400.00", d("2026-08-30", "08:00")),
        s.upi_debit("120.00", "Tea Stall", "tea@upi", "800000000003", d("2026-09-02")),
        s.upi_debit("640.00", "Fresh Mart", "fresh@upi", "800000000004", d("2026-09-03")),
        s.upi_debit("90.00", "Tea Stall", "tea@upi", "800000000005", d("2026-09-09")),
        s.upi_credit("2500.00", "ASHA VERMA", "800000000006", d("2026-09-04")),
        s.upi_debit(
            "5200.00", "Sunrise Filling Station", "sunrise@upi", "800000000007", d("2026-09-11")
        ),
        s.nach(
            "2000.00", "FIN NSE Clearing Limited", "EXBK0000000000000001", d("2026-09-05", "07:00")
        ),
        s.nach(
            "2000.00", "FIN NSE Clearing Limited", "EXBK0000000000000001", d("2026-09-05", "07:00")
        ),
        s.recharge("39", "Jio Prepaid", d("2026-09-06", "20:00")),
        s.card_online(
            "1500.00",
            "Example Store",
            s.CARD_A,
            "700000000001",
            "10,000.00",
            d("2026-09-07", "13:27"),
        ),
        s.card_recurring(
            "499.00", "Streamflix", s.CARD_A, "700000000002", "9,500.00", d("2026-08-07")
        ),
        s.card_recurring(
            "499.00", "Streamflix", s.CARD_A, "700000000003", "9,000.00", d("2026-09-07")
        ),
        s.atm("3000.00", s.CARD_B, "700000000004", "6,000.00", d("2026-09-12")),
        s.card_credit("250.00", "700000000005", d("2026-09-13")),
        s.upi_debit("302.00", "EKART", "ekart@upi", "800000000030", d("2026-09-10")),
        s.upi_reversal("302.00", "800000000030", d("2026-09-10", "11:00")),
        s.imps_debit(
            "10000.00", "ASHA VERMA", "0099887766", "EXBK0000000", "mbabcdef01", d("2026-09-15")
        ),
        s.imps_credit("700.00", "RAHUL MEHTA", "700000000009", d("2026-09-16")),
        s.neft_credit(
            "50000.00",
            "EXAMPLE TECH SERVICES PRIVATE LIMITED",
            "EXMPN00000000001",
            d("2026-09-20", "09:00"),
        ),
        s.generic_success("75.00", "TX0000000001", d("2026-09-21")),
        s.upi_failed("410.00", "Book Shop", "800000000040", d("2026-09-22")),
    ]


def _snapshot(db: Session) -> dict[str, Any]:
    rows = []
    for t in db.scalars(select(Txn).order_by(Txn.occurred_at, Txn.key)):
        rows.append(
            {
                "key": t.key,
                "at": t.occurred_at.isoformat(),
                "time_known": t.time_known,
                "amount": t.amount_minor,
                "currency": t.currency,
                "direction": t.direction,
                "rail": t.rail,
                "status": t.status,
                "type": t.txn_type,
                "category": t.category,
                "purpose": t.purpose,
                "person": t.person_id,
                "counterparty": t.counterparty,
                "review": t.needs_review,
                "review_reason": t.review_reason,
                "knowledge": t.knowledge,
                "linked": t.linked_key,
                "explanation": list(t.explanation),
            }
        )
    return {
        "observations": db.query(Observation).count(),
        "transactions": rows,
    }


def test_pipeline_output_is_frozen(db: Session) -> None:
    for i, m in enumerate(_emails()):
        intake.ingest_email(
            db,
            source="test",
            external_id=f"g{i}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    me = pipeline.self_person(db)
    db.add(Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"]))
    db.add(Rule(pattern="Fresh Mart", txn_type="expense", category="Groceries"))
    pipeline.rebuild(db)
    db.commit()
    intake_statements.upload(
        db, data=ss.to_pdf(ss.september()), file_name="sep.pdf", person_id=me.id
    )
    first = next(t for t in db.scalars(select(Txn).order_by(Txn.occurred_at)) if t.counterparty)
    db.add(Decision(txn_key=first.key, kind="note", value="kept for the golden test"))
    pipeline.rebuild(db)
    db.commit()

    got = _snapshot(db)

    # Rebuilding again, and re-reading every stored artifact, changes nothing.
    pipeline.rebuild(db)
    db.commit()
    assert _snapshot(db) == got
    intake.reparse_all(db)
    pipeline.rebuild(db)
    db.commit()
    assert _snapshot(db) == got

    text = json.dumps(got, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.write_text(text, encoding="utf-8", newline="\n")
        pytest.skip("golden file regenerated")
    assert GOLDEN.is_file(), "run once with UPDATE_GOLDEN=1 to create the golden file"
    assert text == GOLDEN.read_text(encoding="utf-8")
