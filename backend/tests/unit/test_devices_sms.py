"""Linking a phone and receiving bank SMS from it."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import bank_samples as s
import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.ledger import pipeline
from munshi.platform.config import Settings
from munshi.platform.models import Artifact, Device, Txn

USER = {"username": "me", "password": "correct horse battery"}
WHEN = s.at("2026-10-15", "10:15")


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """The route accepts only recent messages when the ledger is empty; pin "today" so the
    fixed sample dates above never age out."""
    monkeypatch.setattr("munshi.api.routes_devices.today", lambda: date(2026, 10, 16))


def login(client: TestClient) -> str:
    client.post("/api/auth/setup", json=USER | SETUP)
    token: str = client.post("/api/auth/login", json=USER).json()["csrf_token"]
    return token


def link(client: TestClient) -> str:
    csrf = login(client)
    code = client.post("/api/devices/pair", headers={CSRF_HEADER: csrf}).json()["code"]
    client.cookies.clear()  # the phone has no login, only the code
    r = client.post("/api/devices/claim", json={"code": code, "name": "Pixel"})
    assert r.status_code == 200, r.text
    token: str = r.json()["token"]
    return token


def upload(client: TestClient, token: str, *messages: tuple[str, str, datetime]) -> dict[str, int]:
    body = {
        "messages": [{"sender": a, "body": b, "received_at": c.isoformat()} for a, b, c in messages]
    }
    r = client.post("/api/sms", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    result: dict[str, int] = r.json()
    return result


EXMP = (
    "VM-EXMPBK",
    "Sent Rs.250.00 From Example Bank A/C *1234 To ZOMATO On 15/10/26 Ref 612345678901",
    WHEN,
)


def test_linking_needs_the_code_once(client: TestClient) -> None:
    csrf = login(client)
    code = client.post("/api/devices/pair", headers={CSRF_HEADER: csrf}).json()["code"]
    assert len(code) == 9 and code[4] == "-"
    assert (
        client.post("/api/devices/claim", json={"code": "ABCD-EFGH", "name": "x"}).status_code
        == 403
    )
    ok = client.post("/api/devices/claim", json={"code": code.lower(), "name": "Pixel"})
    assert ok.status_code == 200
    again = client.post("/api/devices/claim", json={"code": code, "name": "Pixel"})
    assert again.status_code == 403  # single use


def test_wrong_guesses_cancel_the_code(client: TestClient) -> None:
    csrf = login(client)
    code = client.post("/api/devices/pair", headers={CSRF_HEADER: csrf}).json()["code"]
    for _ in range(5):
        client.post("/api/devices/claim", json={"code": "ZZZZ-ZZZZ", "name": "x"})
    assert client.post("/api/devices/claim", json={"code": code, "name": "x"}).status_code == 403


def test_pairing_requires_login(client: TestClient) -> None:
    login(client)
    assert client.post("/api/devices/pair").status_code == 403  # no CSRF token
    client.cookies.clear()
    assert client.post("/api/devices/pair").status_code == 401


def test_sms_needs_a_linked_phone(client: TestClient) -> None:
    body = {"messages": []}
    assert client.post("/api/sms", json=body).status_code == 401
    r = client.post("/api/sms", json=body, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_sms_becomes_a_transaction_once(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    token = link(client)
    assert upload(client, token, EXMP) == {"stored": 1, "already_had": 0, "skipped": 0}
    assert upload(client, token, EXMP) == {"stored": 0, "already_had": 1, "skipped": 0}
    with session_factory() as db:
        txn = db.scalar(select(Txn))
        assert txn is not None
        assert (txn.amount_minor, txn.direction, txn.counterparty) == (250_00, "debit", "ZOMATO")
        assert db.scalar(select(Device)).messages == 1  # type: ignore[union-attr]


def test_otps_and_strangers_are_never_stored(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    token = link(client)
    otp = (
        "VM-EXMPBK",
        "123456 is your OTP for Rs.2,000.00 on Example Bank Card x4455. Do not share.",
        WHEN,
    )
    stranger = ("+919876543210", "Rs.5,000.00 credited to your A/c XX1234. Ref 612345678911", WHEN)
    assert upload(client, token, otp, stranger) == {"stored": 0, "already_had": 0, "skipped": 2}
    with session_factory() as db:
        assert db.scalar(select(func.count(Artifact.id))) == 0


def test_messages_from_before_the_ledger_starts_are_skipped(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        m = s.upi_debit("100.00", "SHOP", "shop@upi", "800000000009", s.at("2026-10-01"))
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="e1",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
        pipeline.rebuild(db)
        db.commit()
    token = link(client)
    old = (EXMP[0], EXMP[1], s.at("2026-09-20"))
    assert upload(client, token, old)["skipped"] == 1


def test_an_sms_and_the_email_for_the_same_payment_count_once(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    m = s.upi_debit("799.00", "NETFLIX", "netflix@upi", "612345678907", WHEN)
    with session_factory() as db:
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="e1",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
        pipeline.rebuild(db)
        db.commit()
    token = link(client)
    text = (
        "JM-EXAMPL",
        "Sent Rs.799.00 from Example Bank AC X1111 to netflix@upi on 15-10-26.UPI Ref 612345678907.",
        WHEN + timedelta(seconds=20),
    )
    assert upload(client, token, text)["stored"] == 1
    with session_factory() as db:
        assert db.scalar(select(func.count(Txn.id))) == 1


def test_unlinking_stops_the_phone(client: TestClient) -> None:
    token = link(client)
    csrf = login(client)
    device_id = client.get("/api/devices").json()["items"][0]["id"]
    assert (
        client.delete(f"/api/devices/{device_id}", headers={CSRF_HEADER: csrf}).status_code == 204
    )
    r = client.post("/api/sms", json={"messages": []}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_apk_download_needs_login_and_a_build(client: TestClient, settings: Settings) -> None:
    assert client.get("/api/app/android.apk").status_code == 401
    login(client)
    assert client.get("/api/app/android.apk").status_code == 404
    (settings.data_dir / "app").mkdir(parents=True)
    (settings.data_dir / "app" / "munshi.apk").write_bytes(b"PK\x03\x04apk")
    r = client.get("/api/app/android.apk")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.android.package-archive"


@pytest.mark.parametrize("bad", ["localhost", "a b", "evil.com/x", "127.0.0.1"])
def test_remote_host_names_are_checked(bad: str) -> None:
    with pytest.raises(ValueError, match="host name"):
        Settings(remote_hosts=bad)


def test_remote_host_is_allowed_over_https() -> None:
    st = Settings(remote_hosts="my-pc.tail1234.ts.net")
    assert "my-pc.tail1234.ts.net" in st.allowed_hosts
    assert "https://my-pc.tail1234.ts.net" in st.allowed_origins
    assert st.host == "127.0.0.1"  # still bound to this computer only


def test_session_cookie_is_secure_over_the_private_https_name(
    settings: Settings, session_factory: sessionmaker[Session]
) -> None:
    from conftest import seeded_store

    from munshi.api.app import create_app

    remote = settings.model_copy(update={"remote_hosts": "my-pc.tail1234.ts.net"})
    with TestClient(
        create_app(remote, session_factory, store=seeded_store()), base_url="http://127.0.0.1:8765"
    ) as c:
        c.post("/api/auth/setup", json=USER | SETUP)
        local = c.post("/api/auth/login", json=USER)
        assert "secure" not in local.headers["set-cookie"].lower()
        via_phone = c.post("/api/auth/login", json=USER, headers={"host": "my-pc.tail1234.ts.net"})
        assert "secure" in via_phone.headers["set-cookie"].lower()


def test_change_history_keeps_before_and_after(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    from munshi.platform.models import AuditLog

    with session_factory() as db:
        m = s.upi_debit("120.00", "TEA STALL", "tea@upi", "800000000140", s.at("2026-10-05"))
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="e1",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
        pipeline.rebuild(db)
        db.commit()
        key = db.scalar(select(Txn.key))
    csrf = login(client)
    r = client.patch(
        f"/api/transactions/{key}", json={"category": "Groceries"}, headers={CSRF_HEADER: csrf}
    )
    assert r.status_code == 200, r.text
    with session_factory() as db:
        entry = db.scalar(select(AuditLog).where(AuditLog.action == "txn.update"))
        assert entry is not None
        old, new = entry.details["changes"]["category"]
        assert new == "Groceries" and old != new
        assert "120" not in str(entry.details)  # no amounts in the history


def test_iphone_key_is_made_while_logged_in_and_works(client: TestClient) -> None:
    csrf = login(client)
    assert client.post("/api/devices/key", json={"name": "iPhone"}).status_code == 403  # no CSRF
    r = client.post("/api/devices/key", json={"name": "iPhone"}, headers={CSRF_HEADER: csrf})
    token = r.json()["token"]
    client.cookies.clear()
    bare = (
        "EXMPBK",
        "Sent Rs.250.00 From Example Bank A/C *1234 To ZOMATO On 15/10/26 Ref 612345678901",
        WHEN,
    )
    assert upload(client, token, bare)["stored"] == 1  # iPhone shows the header without prefix
    assert client.post("/api/devices/key", json={"name": "x"}).status_code == 401


def test_recharge_sms_and_recharge_email_count_once(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    m = s.recharge("299", "Jio Prepaid", WHEN)
    with session_factory() as db:
        intake.ingest_email(
            db,
            source="gmail_api",
            external_id="r1",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
        pipeline.rebuild(db)
        db.commit()
    token = link(client)
    text = (
        "JM-EXAMPL",
        "Hi ARJUN, prepaid mobile recharge of Rs. 299  was successful! Example Bank app.",
        WHEN + timedelta(seconds=40),
    )
    assert upload(client, token, text)["stored"] == 1
    with session_factory() as db:
        assert db.scalar(select(func.count(Txn.id))) == 1
