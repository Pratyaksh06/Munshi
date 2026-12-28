import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bank_samples as s
import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.ledger import pipeline

USER = {"username": "me", "password": "correct horse battery"}


def login(client: TestClient) -> str:
    client.post("/api/auth/setup", json=USER | SETUP)
    token: str = client.post("/api/auth/login", json=USER).json()["csrf_token"]
    return token


def seed(factory: sessionmaker[Session]) -> None:
    with factory() as db:
        for i, m in enumerate(
            [
                s.weekly_balance("1000.00", s.at("2026-09-01")),
                s.upi_failed(
                    "50000.00", "Asha verma Mother", "800000000001", s.at("2026-09-30"), "b"
                ),
                s.imps_debit(
                    "50000.00",
                    "ASHA VERMA",
                    "99990000123",
                    "TSTB0000001",
                    "800000000002",
                    s.at("2026-09-30", "03:10"),
                ),
                s.upi_debit("120.00", "Tea Stall", "t@upi", "800000000003", s.at("2026-10-01")),
            ]
        ):
            intake.ingest_email(
                db,
                source="test",
                external_id=f"x{i}",
                sender=m.sender,
                subject=m.subject,
                body=m.body,
                received_at=m.received_at,
            )
        pipeline.rebuild(db)
        db.commit()


def test_dashboard_endpoints_survive_parallel_requests(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """The dashboard fires several requests at once; none may fail with 'database is locked'."""
    seed(session_factory)
    login(client)
    paths = [
        "/api/meta",
        "/api/summary",
        "/api/monthly?months=6",
        "/api/flow",
        "/api/review",
        "/api/family",
        "/api/assets",
        "/api/transactions",
    ] * 4
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda p: client.get(p).status_code, paths))
    assert codes == [200] * len(paths)


def test_confirming_a_suggested_family_member(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    csrf = login(client)
    people = client.get("/api/meta").json()["people"]
    mother = next(p for p in people if p["relationship"] == "mother")
    assert mother["suggested"] is True
    resp = client.patch(
        f"/api/people/{mother['id']}", json={"confirm": True}, headers={CSRF_HEADER: csrf}
    )
    assert resp.status_code == 200
    again = next(p for p in client.get("/api/meta").json()["people"] if p["id"] == mother["id"])
    assert again["suggested"] is False


def test_temporary_loan_to_a_friend_and_partial_repayment(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """Lend ₹40,000, get ₹20,000 back: ₹20,000 outstanding, no spending, no income."""
    with session_factory() as db:
        for i, m in enumerate(
            [
                s.upi_debit(
                    "40000.00", "Ravi Kumar", "ravi@okexample", "810000000001", s.at("2026-09-04")
                ),
                s.upi_credit("20000.00", "RAVI KUMAR", "810000000002", s.at("2026-09-05")),
                s.upi_debit(
                    "5000.00", "Ravi Kumar", "ravi@okexample", "810000000003", s.at("2026-09-20")
                ),
            ]
        ):
            intake.ingest_email(
                db,
                source="test",
                external_id=f"l{i}",
                sender=m.sender,
                subject=m.subject,
                body=m.body,
                received_at=m.received_at,
            )
        pipeline.rebuild(db)
        db.commit()
    csrf = login(client)
    items = {
        t["direction"] + str(t["amount"]): t for t in client.get("/api/review").json()["items"]
    }
    lent = items["debit4000000"]
    resp = client.patch(
        f"/api/transactions/{lent['key']}",
        json={"loan_with_counterparty": True, "purpose": "loan_given"},
        headers={CSRF_HEADER: csrf},
    )
    assert resp.status_code == 200
    assert resp.json()["txn_type"] == "loan"

    # The contact now exists, so the repayment is recognised as part of the loan automatically.
    back = next(t for t in client.get("/api/review").json()["items"] if t["direction"] == "credit")
    assert back["txn_type"] == "loan"
    client.patch(
        f"/api/transactions/{back['key']}",
        json={"purpose": "loan_repayment_received"},
        headers={CSRF_HEADER: csrf},
    )
    data = client.get("/api/loans").json()
    ravi = data["people"][0]
    assert (ravi["lent"], ravi["repaid_to_you"], ravi["owed_to_you"]) == (
        4_000_000,
        2_000_000,
        2_000_000,
    )
    assert ravi["unclassified_count"] == 1  # the later ₹5,000 transfer awaits a purpose
    totals = client.get("/api/summary?start=2026-09-01&end=2026-09-30").json()["totals"]
    assert totals["income"] == 0
    assert totals["expenses"] == 0
    buckets = {b["id"]: b for b in client.get("/api/assets").json()["buckets"]}
    assert [(e["label"], e["amount"]) for e in buckets["lent"]["entries"]] == [
        ("Ravi Kumar", 2_000_000)
    ]


def test_google_client_file_is_picked_up_from_downloads(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csrf = login(client)
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    url = "/api/sources/gmail/client-file"
    assert client.post(url, headers={CSRF_HEADER: csrf}).status_code == 404

    (home / "Downloads" / "client_secret_web.json").write_text('{"web": {}}', encoding="utf-8")
    assert client.post(url, headers={CSRF_HEADER: csrf}).status_code == 422

    good = (
        '{"installed": {"client_id": "x.apps.googleusercontent.com", "client_secret": "s", '
        '"auth_uri": "https://accounts.google.com/o/oauth2/auth", '
        '"token_uri": "https://oauth2.googleapis.com/token"}}'
    )
    newer = home / "Downloads" / "client_secret_123.json"
    newer.write_text(good, encoding="utf-8")
    os.utime(newer, (time.time() + 10, time.time() + 10))
    resp = client.post(url, headers={CSRF_HEADER: csrf})
    assert resp.status_code == 200
    settings = client.app.state.settings  # type: ignore[attr-defined]
    assert settings.google_client_secret.read_text(encoding="utf-8") == good
    assert not newer.exists()  # the secret no longer lingers in Downloads
    assert resp.json()["removed_from_downloads"] is True


def test_classifying_from_the_review_inbox(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    csrf = login(client)
    items = client.get("/api/review").json()["items"]
    family = next(t for t in items if t["txn_type"] == "family")
    resp = client.patch(
        f"/api/transactions/{family['key']}",
        json={"purpose": "savings_contribution"},
        headers={CSRF_HEADER: csrf},
    )
    assert resp.status_code == 200
    assert not any(t["key"] == family["key"] for t in client.get("/api/review").json()["items"])
    fam = client.get("/api/family").json()["people"][0]
    assert fam["savings_held"] == 5_000_000
