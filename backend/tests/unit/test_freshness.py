"""The Overview says how current the data is and how much is waiting to be classified."""

from __future__ import annotations

import bank_samples as s
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.ledger import pipeline, reports
from munshi.platform.models import Txn

USER = {"username": "me", "password": "correct horse battery"}


def test_freshness_reports_newest_alert_and_no_backup_yet(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    client.post("/api/auth/login", json=USER)
    assert client.get("/api/system/freshness").json()["latest_alert"] is None
    with session_factory() as db:
        m = s.upi_debit(
            "120.00", "TEA STALL", "tea@upi", "800000000301", s.at("2026-10-05", "09:30")
        )
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="e1",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
        db.commit()
    body = client.get("/api/system/freshness").json()
    assert body["latest_alert"].startswith("2026-10-05")
    assert body["backup"] == {"at": None, "restore_ok": None, "failed": False}


def test_unknown_money_is_split_into_in_and_out(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        big_in = s.upi_credit("9000.00", "RAVI KUMAR", "800000000302", s.at("2026-10-06"))
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="e2",
            sender=big_in.sender,
            subject=big_in.subject,
            body=big_in.body,
            received_at=big_in.received_at,
        )
        pipeline.rebuild(db)
        t = reports.totals(list(db.scalars(select(Txn))))
    assert (t.unresolved_in, t.unresolved_out) == (9000_00, 0)
