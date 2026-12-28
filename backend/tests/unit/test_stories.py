"""Making sense of transactions: entries added by hand and connected transactions (stories)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import bank_samples as s
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.intake import lean_backup
from munshi.ledger import groups, manual, pipeline, reports
from munshi.platform.config import Thresholds
from munshi.platform.models import AuditLog, Decision, Txn

# Paid a friend back for a standing desk he ordered on his credit card.
REPAY = s.upi_debit("6480.00", "ISHAN MEHTA", "ishan@okexample", "800000000501", s.at("2026-10-12"))
SHOP = s.upi_debit("250.00", "ZOMATO", "zomato@upi", "800000000502", s.at("2026-10-13"))
ATM = s.atm("2000.00", "6644", "800000000503", "5000.00", s.at("2026-10-14"))


def feed(db: Session) -> None:
    for i, m in enumerate((REPAY, SHOP, ATM)):
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id=f"st{i}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db)
    db.commit()


def login(client: TestClient) -> dict[str, str]:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    return {CSRF_HEADER: client.post("/api/auth/login", json=user).json()["csrf_token"]}


def key_of(db: Session, amount: int) -> str:
    key = db.scalar(select(Txn.key).where(Txn.amount_minor == amount, Txn.rail != "on_behalf"))
    assert key is not None
    return key


def test_repaid_someone_who_bought_it_for_you(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    h = login(client)
    with session_factory() as db:
        feed(db)
        repay = key_of(db, 6_480_00)
    body = {
        "date": "2026-10-10",
        "amount": "6,480",
        "description": "Amazon",
        "category": "Online shopping",
        "paid_from": "person",
        "repays": repay,
        "note": "Standing desk, ordered on Ishan's credit card",
    }
    resp = client.post("/api/manual-transactions", json=body, headers=h)
    assert resp.status_code == 201, resp.text
    bought = resp.json()
    assert bought["manual"] and bought["counterparty"] == "Amazon"
    assert (bought["txn_type"], bought["category"]) == ("expense", "Online shopping")
    assert bought["person"] == "Ishan Mehta"  # the contact was created from the payment
    story = bought["story"]
    assert story["title"] == "Amazon" and [m["key"] for m in story["members"]][1] == repay

    repaid = client.get(f"/api/transactions/{repay}").json()
    assert (repaid["txn_type"], repaid["purpose"]) == ("loan", "loan_repaid")
    assert repaid["story"]["id"] == story["id"]

    with session_factory() as db:
        t = reports.summary(db, date(2026, 10, 1), date(2026, 10, 31))["totals"]
        assert t["expenses"] == 6_480_00 + 250_00  # the standing desk once, on the purchase date
        dev = next(p for p in reports.loans(db)["people"] if p["name"] == "Ishan Mehta")
        assert (dev["borrowed"], dev["you_repaid"], dev["status"]) == (
            6_480_00,
            6_480_00,
            "settled",
        )
        # Rebuilds and re-reading every source keep the entry, its answers and the story.
        intake.reparse_all(db)
        pipeline.rebuild(db)
        db.commit()
    again = client.get(f"/api/transactions/{bought['key']}").json()
    assert again["category"] == "Online shopping" and again["story"]["id"] == story["id"]

    # Deleting the entry takes it out of the story (a story of one is removed).
    assert client.delete(f"/api/manual-transactions/{bought['key']}", headers=h).status_code == 204
    assert client.get(f"/api/transactions/{repay}").json()["story"] is None
    assert client.delete(f"/api/manual-transactions/{repay}", headers=h).status_code == 422


def test_cash_spent_counts_once_and_not_against_withdrawals(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    h = login(client)
    with session_factory() as db:
        feed(db)
    body = {
        "date": "2026-10-14",
        "amount": "300",
        "description": "Vegetable market",
        "category": "Groceries",
        "paid_from": "cash",
    }
    resp = client.post("/api/manual-transactions", json=body, headers=h)
    assert resp.status_code == 201, resp.text
    assert resp.json()["rail"] == "cash"
    with session_factory() as db:
        t = reports.summary(db, date(2026, 10, 1), date(2026, 10, 31))["totals"]
        assert t["expenses"] == 250_00 + 300_00  # the ₹6,480 to a person awaits an answer
        assert t["cash_withdrawn"] == 2_000_00
    future = dict(body, date="2099-01-01")
    assert client.post("/api/manual-transactions", json=future, headers=h).status_code == 422
    nobody = dict(body, paid_from="person")
    assert client.post("/api/manual-transactions", json=nobody, headers=h).status_code == 422


def test_connect_rename_and_note(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    h = login(client)
    with session_factory() as db:
        feed(db)
        a, b, c = key_of(db, 6_480_00), key_of(db, 250_00), key_of(db, 2_000_00)
    resp = client.post(
        f"/api/transactions/{a}/connect", json={"keys": [b], "title": "Trip"}, headers=h
    )
    assert resp.status_code == 200 and len(resp.json()["story"]["members"]) == 2
    client.post(f"/api/transactions/{b}/connect", json={"keys": [c]}, headers=h)
    story = client.get(f"/api/transactions/{c}").json()["story"]
    assert story["title"] == "Trip" and len(story["members"]) == 3
    gid = story["id"]
    assert (
        client.patch(f"/api/groups/{gid}", json={"note": "Goa"}, headers=h).json()["note"] == "Goa"
    )
    listed = client.get("/api/transactions").json()["items"]
    assert all(i["story"]["title"] == "Trip" for i in listed)

    # The bank's name stays visible after you say who it really was.
    renamed = client.patch(
        f"/api/transactions/{a}", json={"counterparty": "Amazon", "note": "x"}, headers=h
    ).json()
    assert renamed["counterparty"] == "Amazon" and renamed["bank_counterparty"] == "ISHAN MEHTA"
    assert renamed["note"] == "x"

    client.delete(f"/api/transactions/{a}/connect", headers=h)
    client.delete(f"/api/transactions/{b}/connect", headers=h)
    assert client.get(f"/api/transactions/{c}").json()["story"] is None  # one left: removed


def test_story_limit(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        feed(db)
        keys = list(db.scalars(select(Txn.key)))
        groups.connect(db, keys[0], keys[1:3])
        try:
            groups.connect(db, keys[0], ["f" * 20, "e" * 20])
        except groups.GroupError as exc:
            assert "at most 4" in str(exc)
        else:
            raise AssertionError("a fifth member was accepted")


def test_compact_backup_keeps_entries_and_stories(
    engine: Engine, db_key: str, tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        feed(db)
        art = manual.create(
            db,
            manual.Entry(
                day="2026-10-14",
                direction="debit",
                amount_minor=300_00,
                description="Vegetable market",
                txn_type="expense",
                category="Groceries",
                paid_from="cash",
            ),
        )
        pipeline.rebuild(db)
        mine = db.scalar(select(Txn.key).where(Txn.reference == art.external_id))
        assert mine is not None
        groups.connect(db, mine, [key_of(db, 2_000_00)], title="Cash from the ATM")
        db.commit()
        assert db.scalar(select(Decision).where(Decision.kind == "group")) is not None
    lean_backup.write(engine, db_key, tmp_path / "b.lean")
    drill = lean_backup.verify(tmp_path / "b.lean", db_key, Thresholds())
    assert drill.ok, drill.detail


def test_editing_a_story_is_audited_and_a_blank_title_is_refused(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    h = login(client)
    with session_factory() as db:
        feed(db)
        a, b = key_of(db, 6_480_00), key_of(db, 250_00)
    client.post(f"/api/transactions/{a}/connect", json={"keys": [b], "title": "Trip"}, headers=h)
    gid = client.get(f"/api/transactions/{a}").json()["story"]["id"]
    assert client.patch(f"/api/groups/{gid}", json={"title": "   "}, headers=h).status_code == 422
    done = client.patch(f"/api/groups/{gid}", json={"title": "  Goa trip  "}, headers=h)
    assert done.json()["title"] == "Goa trip"  # surrounding spaces are dropped
    with session_factory() as db:
        entry = db.scalars(select(AuditLog).where(AuditLog.action == "txn.group_update")).one()
        assert entry.object_id == str(gid) and entry.details == {"fields": ["title"]}
