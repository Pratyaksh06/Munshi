from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import SETUP, seeded_store
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.app import create_app
from munshi.api.deps import CSRF_HEADER
from munshi.platform.config import Settings

BASE_URL = "http://127.0.0.1:8765"
USER = {"username": "me", "password": "correct horse battery"}


@pytest.fixture
def ui_client(tmp_path: Path, session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app shell</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside dist", encoding="utf-8")
    settings = Settings(data_dir=tmp_path / "data", frontend_dist=dist)
    app = create_app(settings, session_factory, store=seeded_store())
    with TestClient(app, base_url=BASE_URL) as c:
        yield c


def test_index_and_assets_served(ui_client: TestClient) -> None:
    assert "app shell" in ui_client.get("/").text
    assert ui_client.get("/assets/app.js").text == "console.log(1)"


def test_client_side_routes_fall_back_to_index(ui_client: TestClient) -> None:
    assert "app shell" in ui_client.get("/transactions/123").text


def test_unknown_api_paths_are_not_swallowed(ui_client: TestClient) -> None:
    assert ui_client.get("/api/nope").status_code == 404


def test_path_traversal_blocked(ui_client: TestClient) -> None:
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"):
        assert "outside dist" not in ui_client.get(path).text


def test_ui_pages_carry_security_headers(ui_client: TestClient) -> None:
    headers = ui_client.get("/").headers
    assert "script-src 'self'" in headers["content-security-policy"]


def test_system_status_requires_login(ui_client: TestClient) -> None:
    assert ui_client.get("/api/system/status").status_code == 401
    ui_client.post("/api/auth/setup", json=USER | SETUP)
    csrf = ui_client.post("/api/auth/login", json=USER).json()["csrf_token"]
    body = ui_client.get("/api/system/status", headers={CSRF_HEADER: csrf}).json()
    assert body["schema_up_to_date"] is True
    assert body["database_encrypted"] is True


def test_diagnostics_needs_a_login_and_holds_nothing_private(ui_client: TestClient) -> None:
    assert ui_client.get("/api/system/diagnostics").status_code == 401
    ui_client.post("/api/auth/setup", json=USER | SETUP)
    csrf = ui_client.post("/api/auth/login", json=USER).json()["csrf_token"]
    response = ui_client.get("/api/system/diagnostics", headers={CSRF_HEADER: csrf})
    assert response.status_code == 200
    body = response.json()
    assert body["schema_up_to_date"] is True
    assert set(body["counts"]) == {"artifacts", "observations", "transactions", "statements"}
    assert body["counts"]["transactions"] == 0
    assert body["preferences"]["currencies"]
    assert body["jobs"] == {"sync": None, "maintenance": None}
    # Nothing that identifies the owner or unlocks the data: no account names, no keys, no tokens.
    text = response.text.lower()
    for word in ("password", "token", "secret"):
        assert word not in text
    # The home folder carries the Windows account name, so it is shown as "~".
    assert str(Path.home()).lower() not in text
