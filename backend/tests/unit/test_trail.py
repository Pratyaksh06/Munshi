"""Money trail: your money followed through family accounts. All data is made up.

You send mother ₹50,000. She had ₹20,000 of her own. She passes ₹30,000 to your wife, who pays
it to an aunt the same day; books a ₹10,000 FD; spends ₹5,000; and sends you ₹2,000 back.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator

import bank_samples as s
import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline, trail
from munshi.platform.models import Person, Txn

MOTHER_CSV = """\
Date,Description,Debit,Credit,Balance
01/09/2026,Opening Balance,,,"20,000.00"
02/09/2026,UPI/ARJUN KUMAR VERMA/800000000601/UPI,,"50,000.00","70,000.00"
03/09/2026,UPI/DR/800000000602/NEHA VERMA/SMPL/neha@okexample,"30,000.00",,"40,000.00"
04/09/2026,TO RD 900000000999,"10,000.00",,"30,000.00"
05/09/2026,UPI/DR/800000000603/FRESH MART/SMPL/fresh@upi,"5,000.00",,"25,000.00"
06/09/2026,UPI/DR/800000000604/ARJUN KUMAR VERMA/EXBK/arjun@examplebank,"2,000.00",,"23,000.00"
"""
WIFE_CSV = """\
Date,Description,Debit,Credit,Balance
03/09/2026,UPI/ASHA VERMA/800000000602/UPI,,"30,000.00","30,000.00"
03/09/2026,UPI/Tanvi Mausi/800000000605/UPI,"30,000.00",,0.00
"""


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def setup_family(db: Session) -> tuple[Person, Person]:
    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    wife = Person(name="Neha Verma", relationship="spouse", bank_names=["NEHA VERMA"])
    db.add_all([mother, wife])
    db.flush()
    for i, m in enumerate(
        (
            s.upi_debit("50000.00", "ASHA VERMA", "asha@upi", "800000000601", s.at("2026-09-02")),
            s.upi_credit("2000.00", "ASHA VERMA", "800000000604", s.at("2026-09-06")),
        )
    ):
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id=f"tr{i}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    intake_statements.upload(
        db, data=MOTHER_CSV.encode(), file_name="mother.csv", person_id=mother.id
    )
    intake_statements.upload(db, data=WIFE_CSV.encode(), file_name="wife.csv", person_id=wife.id)
    pipeline.rebuild(db)
    db.commit()
    return mother, wife


def test_your_money_is_followed_to_where_it_ended(db: Session) -> None:
    mother, wife = setup_family(db)
    t = trail.Trail(db)
    assert len(t.mine_by_obs) == 2 and len(t.family_pair) == 2  # one family link, both ends
    sent = db.scalar(select(Txn).where(Txn.amount_minor == 50_000_00))
    assert sent is not None
    ends: dict[str, int] = defaultdict(int)
    for step in t.finals():
        if step.txn_key == sent.key:
            ends[step.kind] += step.amount
    assert dict(ends) == {
        trail.TO_PEOPLE: 10_000_00,  # oldest money first: her ₹20,000, then ₹10,000 of yours
        trail.IN_DEPOSIT: 10_000_00,
        trail.SPENT: 5_000_00,
        trail.BACK_TO_YOU: 2_000_00,
        trail.IN_ACCOUNT: 23_000_00,
    }
    # Every piece of money in each account ends somewhere; balances match the statements.
    assert sum(p.amount for p in t.accounts[mother.id].pieces) == 23_000_00
    assert sum(p.amount for p in t.accounts[wife.id].pieces) == 0
    aunt = next(s for s in t.finals() if s.kind == trail.TO_PEOPLE and s.source == "you")
    assert aunt.rule == "direct" and aunt.path == (mother.id, wife.id)
    assert "Tanvi Mausi" in aunt.label


def test_report_and_transaction_views(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    client.post("/api/auth/login", json=user)
    with session_factory() as db:
        setup_family(db)
        sent = db.scalar(select(Txn.key).where(Txn.amount_minor == 50_000_00))
        back = db.scalar(select(Txn.key).where(Txn.amount_minor == 2_000_00))
    r = client.get("/api/trail").json()
    assert r["your_money"]["sent"] == 50_000_00
    kinds = {b["kind"]: b["amount"] for b in r["your_money"]["by_kind"]}
    assert kinds["in_account"] == 23_000_00 and kinds["in_deposit"] == 10_000_00
    assert r["your_money"]["paid_to"] == [{"name": "Tanvi Mausi", "amount": 10_000_00}]
    link = r["family_links"][0]
    assert (link["from"], link["to"], link["how"], link["your_money"]) == (
        "Asha Verma",
        "Neha Verma",
        "same reference",
        10_000_00,
    )
    mother = next(h for h in r["holders"] if h["name"] == "Asha Verma")
    fd = next(row for row in mother["rows"] if "TO RD" in row["description"])
    assert fd["your_share"] == 10_000_00

    detail = client.get(f"/api/transactions/{sent}").json()
    assert {x["kind"]: x["amount"] for x in detail["trail"]["sent"]["summary"]}["spent"] == 5_000_00
    returned = client.get(f"/api/transactions/{back}").json()["trail"]["returned"]
    assert (returned["yours"], returned["theirs"]) == (2_000_00, 0)
    assert CSRF_HEADER  # read-only endpoints need no CSRF token
