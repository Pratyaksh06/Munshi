"""Net worth buckets: loans netted per person, pre-data positions kept out, merging people."""

from __future__ import annotations

import itertools

import bank_samples as s
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.ledger import pipeline
from munshi.ledger.networth import networth, similar_people
from munshi.platform.models import Decision, Person, Txn

_ids = itertools.count()
USER = {"username": "me", "password": "correct horse battery"}


def feed(db: Session, *messages: s.EmailMessage) -> None:
    for m in messages:
        intake.ingest_email(
            db,
            source="test",
            external_id=f"nw{next(_ids)}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db)


def decide(db: Session, counterparty: str, direction: str, purpose: str) -> None:
    txn = db.scalar(select(Txn).where(Txn.counterparty == counterparty, Txn.direction == direction))
    assert txn is not None
    contact = db.scalar(select(Person).where(Person.name == counterparty.title()))
    if contact is None:
        contact = Person(
            name=counterparty.title(), relationship="friend", bank_names=[counterparty]
        )
        db.add(contact)
        db.flush()
    db.add(Decision(txn_key=txn.key, kind="txn_type", value="loan"))
    db.add(Decision(txn_key=txn.key, kind="person_id", value=str(contact.id)))
    db.add(Decision(txn_key=txn.key, kind="purpose", value=purpose))
    pipeline.rebuild(db)


def bucket(data: dict, bid: str) -> list[tuple[str, int]]:  # type: ignore[type-arg]
    b = next(b for b in data["buckets"] if b["id"] == bid)
    return [(e["label"], e["amount"]) for e in b["entries"]]


def test_loans_are_netted_and_pre_data_repayments_are_only_flagged(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        feed(
            db,
            s.upi_debit("40000.00", "RAVI KUMAR", "r@upi", "940000000001", s.at("2026-09-02")),
            s.upi_credit("10000.00", "RAVI KUMAR", "940000000002", s.at("2026-09-09")),
            s.upi_credit("25000.00", "LAKSHMI BOSE", "940000000003", s.at("2026-09-10")),
            s.upi_credit("50000.00", "VIKAS GILL", "940000000004", s.at("2026-09-11")),
        )
        decide(db, "RAVI KUMAR", "debit", "loan_given")
        decide(db, "RAVI KUMAR", "credit", "loan_repayment_received")
        decide(db, "LAKSHMI BOSE", "credit", "loan_repayment_received")  # lent before the data
        decide(db, "VIKAS GILL", "credit", "borrowed")
        data = networth(db)
    assert bucket(data, "lent") == [("Ravi Kumar", 30_000_00)]
    assert bucket(data, "borrowed") == [("Vikas Gill", 50_000_00)]
    (check,) = data["checks"]
    assert check["label"] == "Loan to Lakshmi Bose" and check["amount"] == 25_000_00
    assert data["total_liabilities"] == 50_000_00
    assert data["net_worth"] == data["total_assets"] - 50_000_00


def test_similar_names_are_suggested_for_merging() -> None:
    people = [
        Person(id=1, name="Leela M N Chand", relationship="friend", bank_names=["LEELA M N CHAND"]),
        Person(id=2, name="Chandan Leela M", relationship="friend", bank_names=["CHANDAN LEELA M"]),
        Person(id=3, name="Pranav Iyer", relationship="friend", bank_names=[]),
        Person(id=4, name="Aditya Iyer", relationship="friend", bank_names=[]),
        Person(id=5, name="Nandini Rao", relationship="spouse", bank_names=["NANDINI RAO"]),
        Person(id=6, name="Nandini", relationship="friend", bank_names=["NANDINI"]),
        Person(id=7, name="Ravi", relationship="friend", bank_names=[]),  # too short to be sure
        Person(id=8, name="Yash Nair", relationship="friend", bank_names=[]),
    ]
    pairs = [(p["a"]["id"], p["b"]["id"]) for p in similar_people(people)]
    assert pairs == [(1, 2), (5, 6)]


def test_merging_people_moves_their_loans(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        feed(
            db,
            s.upi_debit(
                "100000.00", "LEELA M N CHAND", "u@upi", "950000000001", s.at("2026-09-02")
            ),
            s.upi_credit("50000.00", "CHANDAN LEELA M", "950000000002", s.at("2026-09-20")),
        )
        decide(db, "LEELA M N CHAND", "debit", "loan_given")
        decide(db, "CHANDAN LEELA M", "credit", "loan_repayment_received")
        db.commit()
        ids = {p.name: p.id for p in db.scalars(select(Person))}
    client.post("/api/auth/setup", json=USER | SETUP)
    csrf = client.post("/api/auth/login", json=USER).json()["csrf_token"]
    before = client.get("/api/assets").json()
    assert len(before["similar_people"]) == 1 and len(before["checks"]) == 1

    resp = client.post(
        f"/api/people/{ids['Chandan Leela M']}/merge",
        json={"into": ids["Leela M N Chand"]},
        headers={CSRF_HEADER: csrf},
    )
    assert resp.status_code == 200
    assert "CHANDAN LEELA M" in resp.json()["bank_names"]
    after = client.get("/api/assets").json()
    assert after["checks"] == [] and after["similar_people"] == []
    lent = next(b for b in after["buckets"] if b["id"] == "lent")["entries"]
    assert [(e["label"], e["amount"]) for e in lent] == [("Leela M N Chand", 50_000_00)]
