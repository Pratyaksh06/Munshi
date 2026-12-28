"""Investment holdings (e.g. a mutual-fund portfolio on Example Wealth) in net worth."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.deps import CSRF_HEADER
from munshi.platform.models import Txn


def sip(db: Session, key: str, when: datetime, amount: int) -> None:
    db.add(
        Txn(
            key=key,
            direction="debit",
            amount_minor=amount,
            occurred_at=when,
            rail="nach",
            txn_type="investment",
            category="Mutual funds / SIP",
            explanation=[],
        )
    )


def test_holding_value_plus_sips_since(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    h = {CSRF_HEADER: client.post("/api/auth/login", json=user).json()["csrf_token"]}
    now = datetime.now(UTC)
    as_of = (now - timedelta(days=3)).date()
    with session_factory() as db:
        sip(db, "before", now - timedelta(days=5), 4_000_00)  # already inside the value
        sip(db, "after", now - timedelta(days=1), 4_000_00)
        db.commit()
    body = {
        "name": "Example Wealth mutual funds",
        "provider": "Example Wealth",
        "invested": 600_000_00,
        "value": 650_000_00,
        "as_of": as_of.isoformat(),
        "monthly_sip": 30_000_00,
    }
    resp = client.post("/api/holdings", json=body, headers=h)
    assert resp.status_code == 201, resp.text
    holding = resp.json()["holding"]
    assert holding["gain"] == 50_000_00 and holding["added_since"] == 4_000_00
    assert (
        client.post("/api/holdings", json=body | {"category": "Gold"}, headers=h).status_code == 422
    )

    buckets = {b["id"]: b for b in client.get("/api/assets").json()["buckets"]}
    (entry,) = buckets["investments"]["entries"]
    assert entry["amount"] == 650_000_00 + 4_000_00  # no double counting of the earlier SIP
    assert entry["holding"]["monthly_sip"] == 30_000_00

    hid = holding["id"]
    update = {
        "value": 680_000_00,
        "invested": 620_000_00,
        "as_of": datetime.now(UTC).date().isoformat(),
    }
    assert (
        client.patch(f"/api/holdings/{hid}", json=update, headers=h).json()["amount"] == 680_000_00
    )
    assert client.delete(f"/api/holdings/{hid}", headers=h).status_code == 204
    buckets = {b["id"]: b for b in client.get("/api/assets").json()["buckets"]}
    assert [e["amount"] for e in buckets["investments"]["entries"]] == [8_000_00]  # at cost again
