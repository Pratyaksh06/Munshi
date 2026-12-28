"""API regressions."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import bank_samples as s
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.ledger import pipeline
from munshi.platform.models import Decision, Person, Rule, Txn

USER = {"username": "me", "password": "correct horse battery"}


def login(client: TestClient) -> dict[str, str]:
    client.post("/api/auth/setup", json=USER | SETUP)
    return {CSRF_HEADER: client.post("/api/auth/login", json=USER).json()["csrf_token"]}


def seed(factory: sessionmaker[Session]) -> None:
    with factory() as db:
        for i, m in enumerate(
            [
                s.upi_credit("12000.00", "RAHUL MEHTA", "800000000100", s.at("2026-10-02")),
                s.upi_debit("120.00", "Tea Stall", "t@upi", "800000000003", s.at("2026-10-01")),
                s.upi_debit("80.00", "Snack_Bar", "s@upi", "800000000004", s.at("2026-10-01")),
            ]
        ):
            intake.ingest_email(
                db,
                source="test",
                external_id=f"a{i}",
                sender=m.sender,
                subject=m.subject,
                body=m.body,
                received_at=m.received_at,
            )
        pipeline.rebuild(db)
        db.commit()


def key_of(client: TestClient, amount: int) -> str:
    items = client.get("/api/transactions").json()["items"]
    key: str = next(t["key"] for t in items if t["amount"] == amount)
    return key


# ---------------------------------------------------------------- classification & validation


def test_looks_right_keeps_unknown_money_in_review(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    h = login(client)
    key = key_of(client, 12_000_00)
    resp = client.patch(f"/api/transactions/{key}", json={"confirmed": True}, headers=h)
    assert resp.status_code == 200
    assert key in {t["key"] for t in client.get("/api/review").json()["items"]}
    totals = client.get("/api/summary?start=2026-10-01&end=2026-10-31").json()["totals"]
    assert totals["unresolved_count"] == 1


def test_unknown_values_are_rejected(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    h = login(client)
    key = key_of(client, 120_00)
    url = f"/api/transactions/{key}"
    assert client.patch(url, json={"category": "Totally Made Up"}, headers=h).status_code == 422
    assert client.patch(url, json={"purpose": "bribe"}, headers=h).status_code == 422
    assert client.patch(url, json={"person_id": 99999}, headers=h).status_code == 422
    rule = {"pattern": "TE", "category": "Groceries"}
    assert client.post("/api/rules", json=rule, headers=h).status_code == 422
    rule = {"pattern": "Tea Stall", "category": "Nonsense"}
    assert client.post("/api/rules", json=rule, headers=h).status_code == 422
    rule = {"pattern": "Tea Stall", "person_id": 99999}
    assert client.post("/api/rules", json=rule, headers=h).status_code == 422
    resp = client.post(
        "/api/rules", json={"pattern": "Tea Stall", "category": "Groceries"}, headers=h
    )
    assert resp.status_code == 201
    assert resp.json()["matches"] == 1


def test_account_fields_cannot_be_nulled(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    h = login(client)
    acct = client.get("/api/meta").json()["accounts"][0]
    url = f"/api/accounts/{acct['id']}"
    assert client.patch(url, json={"tracked": None}, headers=h).status_code == 422
    assert client.patch(url, json={"label": None}, headers=h).status_code == 422
    resp = client.patch(url, json={"label": "Salary account"}, headers=h)
    assert resp.status_code == 200
    assert (resp.json()["label"], resp.json()["tracked"]) == ("Salary account", acct["tracked"])


def test_search_treats_wildcards_literally(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    login(client)
    assert client.get("/api/transactions", params={"q": "%"}).json()["total"] == 0
    found = client.get("/api/transactions", params={"q": "k_B"}).json()["items"]
    assert [t["counterparty"] for t in found] == ["Snack_Bar"]


def test_deleting_a_person_records_the_rules_it_removes(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    h = login(client)
    with session_factory() as db:
        person = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
        db.add(person)
        db.flush()
        db.add_all(
            [
                Rule(pattern="ASHA", person_id=person.id),
                Rule(pattern="VERMA A", person_id=person.id),
            ]
        )
        db.commit()
        pid = person.id
    assert client.delete(f"/api/people/{pid}", headers=h).status_code == 204
    assert client.get("/api/rules").json()["items"] == []
    history = client.get("/api/audit").json()["items"]
    entry = next(a for a in history if a["action"] == "person.delete")
    assert len(entry["details"]["rules_removed"]) == 2


# ---------------------------------------------------------------- exports & history


def test_csv_export_has_every_row_and_honours_filters(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    login(client)
    with session_factory() as db:
        for i in range(2500):
            db.add(
                Txn(
                    key=f"k{i}",
                    direction="debit",
                    amount_minor=100 + i,
                    occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    rail="upi",
                    txn_type="expense",
                    category="Groceries" if i % 2 else "Fuel",
                    explanation=[],
                )
            )
        db.commit()
    lines = client.get("/api/export/transactions.csv").text.strip().splitlines()
    assert len(lines) == 2501
    fuel = client.get("/api/export/transactions.csv", params={"category": "Fuel"}).text
    rows = fuel.strip().splitlines()[1:]
    assert len(rows) == 1250 and all(",Fuel," in r for r in rows)


def test_full_export_and_history(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    h = login(client)
    key = key_of(client, 120_00)
    client.patch(f"/api/transactions/{key}", json={"category": "Groceries"}, headers=h)
    data = client.get("/api/export/all.json").json()
    assert {"decisions", "rules", "people", "transactions", "statements"} <= set(data)
    assert {"txn_key": key, "kind": "category", "value": "Groceries"}.items() <= data["decisions"][
        0
    ].items()
    history = client.get("/api/audit").json()["items"]
    assert any(a["action"] == "txn.update" and a["object_id"] == key for a in history)


def test_sources_lists_orphaned_answers(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    seed(session_factory)
    login(client)
    with session_factory() as db:
        db.add(Decision(txn_key="gone", kind="category", value="Groceries"))
        db.commit()
    orphans = client.get("/api/sources").json()["orphaned_decisions"]
    assert [o["txn_key"] for o in orphans] == ["gone"]


# ---------------------------------------------------------------- auth & request guard


def test_setup_needs_the_printed_code(client: TestClient) -> None:
    assert client.post("/api/auth/setup", json=USER).status_code == 403
    assert client.post("/api/auth/setup", json=USER | {"setup_code": "WRONG"}).status_code == 403
    assert (
        client.post("/api/auth/setup", json=USER | {"setup_code": "testcode01"}).status_code == 201
    )
    # One-time: the code is gone once used.
    assert client.post("/api/auth/setup", json=USER | SETUP).status_code == 409


def test_failures_for_another_name_never_lock_the_owner_out(client: TestClient) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    for _ in range(6):
        client.post("/api/auth/login", json={"username": "nobody", "password": "guess guess"})
    assert client.post("/api/auth/login", json=USER).status_code == 200
    blocked = client.post("/api/auth/login", json={"username": "nobody", "password": "x"})
    assert blocked.status_code == 429
    assert blocked.json()["detail"].startswith("Too many failed sign-in attempts. Try again in")


def test_change_password(client: TestClient) -> None:
    h = login(client)
    other = TestClient(client.app, base_url=str(client.base_url))
    other.post("/api/auth/login", json=USER)
    new = "an even longer passphrase"
    wrong = {"current_password": "not it at all", "new_password": new}
    assert client.post("/api/auth/password", json=wrong, headers=h).status_code == 403
    short = {"current_password": USER["password"], "new_password": "short"}
    assert client.post("/api/auth/password", json=short, headers=h).status_code == 422
    ok = {"current_password": USER["password"], "new_password": new}
    assert client.post("/api/auth/password", json=ok, headers=h).status_code == 204
    assert client.get("/api/auth/me").status_code == 200  # this session stays
    assert other.get("/api/auth/me").status_code == 401  # every other one ends
    assert client.post("/api/auth/login", json=USER).status_code == 401
    assert (
        client.post("/api/auth/login", json={"username": "me", "password": new}).status_code == 200
    )


def test_validation_errors_do_not_echo_the_password(client: TestClient) -> None:
    resp = client.post("/api/auth/login", json={"password": "SECRETPASS123"})
    assert resp.status_code == 422
    assert "SECRETPASS123" not in resp.text


def test_chunked_non_json_post_rejected(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/login",
        content=iter([b"username=me&password=x"]),
        headers={"content-type": "text/plain"},
    )
    assert resp.status_code == 415


def test_reads_do_not_wait_for_a_writer(
    client: TestClient, session_factory: sessionmaker[Session], engine: Engine
) -> None:
    """a GET answers while another connection holds the write lock."""
    seed(session_factory)
    login(client)
    with engine.connect() as writer:
        writer.begin()  # BEGIN IMMEDIATE: the write lock is now held
        writer.execute(text("UPDATE txn SET note = 'busy'"))
        started = time.monotonic()
        resp = client.get("/api/transactions")
        elapsed = time.monotonic() - started
        writer.rollback()
    assert resp.status_code == 200
    assert elapsed < 5


def test_statement_upload_as_raw_pdf(client: TestClient) -> None:
    import statement_samples as ss

    h = login(client)
    me = next(
        p for p in client.get("/api/statements").json()["people"] if p["relationship"] == "self"
    )
    resp = client.post(
        "/api/statements",
        params={"person_id": me["id"], "file_name": "sep.pdf"},
        content=ss.to_pdf(ss.september()),
        headers=h | {"content-type": "application/pdf"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["rows"] == len(ss.SEPTEMBER)
    # Raw PDFs are accepted on that one route only.
    other = client.post(
        "/api/rules", content=b"%PDF", headers=h | {"content-type": "application/pdf"}
    )
    assert other.status_code == 415
