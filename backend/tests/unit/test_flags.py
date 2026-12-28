"""Flags: what is worth a second look, the marks you leave, and what the review inbox suggests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.deps import CSRF_HEADER
from munshi.ledger import flags
from munshi.platform.models import Txn

USER = {"username": "me", "password": "correct horse battery"}
START = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)


def add(
    db: Session,
    key: str,
    day: int,
    amount: int,
    payee: str,
    category: str = "Groceries",
    kind: str = "expense",
    hours: int = 0,
) -> None:
    db.add(
        Txn(
            key=key,
            direction="debit",
            amount_minor=amount * 100,
            occurred_at=START + timedelta(days=day, hours=hours),
            rail="upi",
            counterparty=payee,
            txn_type=kind,
            category=category,
            explanation=[],
            status="posted",
        )
    )


@pytest.fixture
def signed_in(client: TestClient) -> dict[str, str]:
    client.post("/api/auth/setup", json=USER | SETUP)
    return {CSRF_HEADER: client.post("/api/auth/login", json=USER).json()["csrf_token"]}


def kinds(db: Session, key: str) -> list[str]:
    return [f["kind"] for f in flags.compute(db).get(key, [])]


def test_a_payment_far_above_the_usual_for_its_category_is_flagged(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        for i in range(6):
            add(db, f"g{i}", i * 3, 400, f"Shop {i}")
        add(db, "big", 30, 4200, "Shop 9")
        add(db, "fine", 31, 600, "Shop 10")
        db.commit()
        assert "large" in kinds(db, "big")
        assert kinds(db, "fine") == []


def test_not_enough_history_means_no_large_flag(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        add(db, "a", 0, 400, "Shop 1")
        add(db, "b", 1, 9000, "Shop 2")
        db.commit()
        assert "large" not in kinds(db, "b")


def test_first_big_payment_to_a_new_payee_needs_a_month_of_history(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        add(db, "early", 2, 8000, "First Shop")
        add(db, "old", 0, 300, "Old Shop")
        add(db, "late", 45, 8000, "Brand New Shop")
        add(db, "again", 50, 8000, "Brand New Shop", hours=1)
        db.commit()
        assert "new_payee" not in kinds(db, "early")
        assert "new_payee" in kinds(db, "late")
        assert "new_payee" not in kinds(db, "again")


def test_same_amount_to_the_same_payee_within_a_day_is_a_possible_duplicate(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        add(db, "one", 5, 1299, "Cafe Mehta")
        add(db, "two", 5, 1299, "Cafe Mehta", hours=3)
        add(db, "other", 5, 1300, "Cafe Mehta", hours=5)
        add(db, "next_week", 12, 1299, "Cafe Mehta")
        db.commit()
        assert "duplicate" in kinds(db, "two")
        assert kinds(db, "one") == [] and "duplicate" not in kinds(db, "other")
        assert "duplicate" not in kinds(db, "next_week")


def test_a_monthly_charge_that_changes_price_is_flagged(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        for i, amount in enumerate((499, 499, 499, 649)):
            add(db, f"s{i}", i * 30, amount, "Streamflix", "Subscriptions")
        db.commit()
        found = flags.compute(db)
        assert "price_change" in [f["kind"] for f in found["s3"]]
        assert "price_change" not in [f["kind"] for f in found.get("s2", [])]


def test_fees_are_spotted_by_wording(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        add(db, "fee", 3, 590, "Late payment fee", "Bank charges")
        db.commit()
        assert "fee" in kinds(db, "fee")


def test_you_can_mark_a_transaction_and_say_an_automatic_flag_looks_fine(
    client: TestClient, signed_in: dict[str, str], session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        add(db, "one", 5, 1299, "Cafe Mehta")
        add(db, "two", 5, 1299, "Cafe Mehta", hours=3)
        db.commit()
    got = client.get("/api/flags", params={"days": 3650}).json()
    assert [i["key"] for i in got["items"]] == ["two"] and got["counts"] == {"duplicate": 1}

    assert (
        client.post(
            "/api/transactions/two/flag-ok", json={"ok": True}, headers=signed_in
        ).status_code
        == 200
    )
    assert client.get("/api/flags", params={"days": 3650}).json()["items"] == []

    client.post(
        "/api/transactions/one/flag", json={"flagged": True, "note": "ask Dev"}, headers=signed_in
    )
    item = client.get("/api/flags", params={"days": 3650}).json()["items"][0]
    assert item["key"] == "one" and item["flagged"] and item["flag_note"] == "ask Dev"

    only = client.get("/api/transactions", params={"flagged": True}).json()
    assert [i["key"] for i in only["items"]] == ["one"] and only["items"][0]["flagged"] is True
    assert client.get("/api/transactions/one").json()["flagged"] is True

    client.post("/api/transactions/one/flag", json={"flagged": False}, headers=signed_in)
    assert client.get("/api/flags", params={"days": 3650}).json()["items"] == []
    assert (
        client.post(
            "/api/transactions/nope/flag", json={"flagged": True}, headers=signed_in
        ).status_code
        == 404
    )


def test_payee_history_and_a_steady_suggestion_for_review(
    client: TestClient, signed_in: dict[str, str], session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        for i in range(4):
            add(db, f"p{i}", i * 7, 300 + i * 10, "Fresh Mart")
        add(db, "q", 40, 900, "Fresh Mart")
        db.flush()
        waiting = db.query(Txn).filter_by(key="q").one()
        waiting.needs_review, waiting.txn_type, waiting.category = True, "unclassified", None
        db.commit()
    review = client.get("/api/review").json()["items"][0]
    assert review["suggestion"]["category"] == "Groceries" and review["suggestion"]["count"] == 4
    detail = client.get("/api/transactions/q").json()
    history = detail["payee_history"]
    assert history["count"] == 5 and history["usual_category"] == "Groceries"
    assert history["times_usual"] and history["times_usual"] > 2


def test_flags_are_remembered_until_the_data_changes(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from munshi.platform.db import reader

    monkeypatch.setattr(flags, "_cache", {})
    runs: list[int] = []
    real = flags.compute
    monkeypatch.setattr(flags, "compute", lambda db: runs.append(1) or real(db))
    with session_factory() as db:
        for i in range(6):
            add(db, f"g{i}", i * 3, 400, f"Shop {i}")
        db.commit()

    def ask() -> dict[str, object]:
        with reader(session_factory) as db:
            return dict(flags.for_all(db))

    ask(), ask(), ask()
    assert len(runs) == 1  # a read-only session reuses the first answer
    with session_factory() as db:
        add(db, "big", 30, 4200, "Shop 9")
        db.commit()
    assert "big" in ask()  # new data: worked out again
    assert len(runs) == 2
    with session_factory() as db:  # a session that may write never trusts the memory
        flags.for_all(db)
        flags.for_all(db)
    assert len(runs) == 4


def test_two_databases_never_share_cached_flags(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    import secrets
    from pathlib import Path

    from munshi.platform import migrate
    from munshi.platform.db import make_engine, make_session_factory, reader

    monkeypatch.setattr(flags, "_cache", {})
    answers = []
    for name, extra in (("a", False), ("b", True)):
        engine = make_engine(Path(str(tmp_path)) / f"{name}.db", secrets.token_hex(32))
        migrate.upgrade(engine)
        factory = make_session_factory(engine)
        with factory() as db:
            for i in range(6):
                add(db, f"{name}{i}", i * 3, 400, f"Shop {i}")
            if extra:
                add(db, "bigone", 30, 4200, "Shop 9")
            db.commit()
        with reader(factory) as db:
            answers.append(set(flags.for_all(db)))
        engine.dispose()
    assert "bigone" not in answers[0] and "bigone" in answers[1]


def test_each_currency_keeps_its_own_cached_flags(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import update

    from munshi.platform.db import reader, scope_to_currency

    monkeypatch.setattr(flags, "_cache", {})
    runs: list[int] = []
    real = flags.compute
    monkeypatch.setattr(flags, "compute", lambda db: runs.append(1) or real(db))
    with session_factory() as db:
        for i in range(6):
            add(db, f"g{i}", i * 3, 400, f"Shop {i}")
            add(db, f"u{i}", i * 3, 400, f"Store {i}")
        add(db, "ubig", 30, 4200, "Store 9")
        db.flush()
        db.execute(update(Txn).where(Txn.key.like("u%")).values(currency="USD"))
        db.commit()

    def ask(code: str) -> set[str]:
        with reader(session_factory) as db:
            scope_to_currency(db, code)
            return set(flags.for_all(db))

    first_usd = ask("USD")
    ask("INR"), ask("USD"), ask("INR")
    assert len(runs) == 2  # one answer each: switching back and forth does not evict
    assert "ubig" in first_usd and "ubig" not in ask("INR")
