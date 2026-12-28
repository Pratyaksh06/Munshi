from datetime import timedelta

from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.deps import CSRF_HEADER, SESSION_COOKIE
from munshi.platform.models import AuditLog, AuthSession

USER = {"username": "me", "password": "correct horse battery"}


def _setup_and_login(client: TestClient) -> str:
    assert client.post("/api/auth/setup", json=USER | SETUP).status_code == 201
    resp = client.post("/api/auth/login", json=USER)
    assert resp.status_code == 200
    csrf: str = resp.json()["csrf_token"]
    return csrf


def test_health_reports_setup_required(client: TestClient) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["setup_required"] is True


def test_security_headers(client: TestClient) -> None:
    headers = client.get("/api/health").headers
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert headers["cache-control"] == "no-store"


def test_foreign_host_header_rejected(client: TestClient) -> None:
    """DNS-rebinding protection."""
    resp = client.get("/api/health", headers={"host": "attacker.example:8765"})
    assert resp.status_code == 400


def test_no_api_docs_exposed(client: TestClient) -> None:
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_setup_login_me_logout(client: TestClient) -> None:
    csrf = _setup_and_login(client)
    assert client.cookies.get(SESSION_COOKIE)
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "me"
    assert client.get("/api/health").json()["setup_required"] is False

    assert client.post("/api/auth/logout", headers={CSRF_HEADER: csrf}).status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_session_cookie_flags(client: TestClient) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    cookie = client.post("/api/auth/login", json=USER).headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie


def test_session_token_not_stored_in_plaintext(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    _setup_and_login(client)
    token = client.cookies.get(SESSION_COOKIE)
    with session_factory() as db:
        stored = db.scalars(select(AuthSession.token_hash)).all()
    assert stored
    assert token not in stored


def test_setup_only_once(client: TestClient) -> None:
    assert client.post("/api/auth/setup", json=USER | SETUP).status_code == 201
    again = {"username": "intruder", "password": "another long password"}
    assert client.post("/api/auth/setup", json=again | SETUP).status_code == 409


def test_weak_password_rejected(client: TestClient) -> None:
    resp = client.post("/api/auth/setup", json={"username": "me", "password": "short"} | SETUP)
    assert resp.status_code == 422


def test_wrong_password(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    resp = client.post("/api/auth/login", json={"username": "me", "password": "wrong password!"})
    assert resp.status_code == 401
    with session_factory() as db:
        actions = db.scalars(select(AuditLog.action)).all()
    assert "auth.login_failed" in actions


def test_login_throttled_after_repeated_failures(client: TestClient) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    bad = {"username": "me", "password": "wrong password!"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    assert client.post("/api/auth/login", json=USER).status_code == 429


def test_csrf_required_for_authenticated_mutations(client: TestClient) -> None:
    _setup_and_login(client)
    assert client.post("/api/auth/logout").status_code == 403
    assert client.post("/api/auth/logout", headers={CSRF_HEADER: "forged"}).status_code == 403


def test_cross_origin_post_rejected(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/setup", json=USER | SETUP, headers={"origin": "https://evil.example"}
    )
    assert resp.status_code == 403


def test_same_origin_post_allowed(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/setup", json=USER | SETUP, headers={"origin": "http://127.0.0.1:8765"}
    )
    assert resp.status_code == 201


def test_form_posts_rejected(client: TestClient) -> None:
    resp = client.post("/api/auth/setup", data={"username": "me", "password": "x" * 20})
    assert resp.status_code == 415


def test_idle_session_expires(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    _setup_and_login(client)
    with session_factory() as db:
        row = db.scalars(select(AuthSession)).one()
        row.last_seen_at = row.last_seen_at - timedelta(minutes=31)
        db.commit()
    assert client.get("/api/auth/me").status_code == 401
    with session_factory() as db:
        assert db.scalars(select(AuthSession)).all() == []
