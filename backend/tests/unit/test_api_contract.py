"""The API as a published contract.

* The OpenAPI document is committed (``tests/golden/openapi.json``). Changing a route, a request
  body or a typed response fails here until the file is regenerated on purpose:
  ``UPDATE_GOLDEN=1 uv run pytest tests/unit/test_api_contract.py``, then review the diff.
* A cap on how many JSON endpoints still return an untyped dict; it only goes down.
* The phone app's two calls work on ``/api/v1`` and on the old paths already installed apps use.
* Every route that changes data rejects a request that has a session but no CSRF token.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient

from munshi.api.deps import CSRF_HEADER

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "openapi.json"
USER = {"username": "me", "password": "correct horse battery"}
UNSAFE = {"post", "put", "patch", "delete"}

# JSON endpoints that still return a plain dict. Move one to a model in ``api/schemas.py`` and
# lower this number; never raise it.
MAX_UNTYPED = 58

# Unsafe routes that are not behind a browser session: they have no session to forge a request
# with (setup and login create it; the phone authenticates with its own token or a one-time code).
NO_SESSION = {
    "/api/auth/setup",
    "/api/auth/login",
    "/api/devices/claim",
    "/api/v1/devices/claim",
    "/api/sms",
    "/api/v1/sms",
}


def _spec(client: TestClient) -> dict[str, Any]:
    spec: dict[str, Any] = client.app.openapi()  # type: ignore[attr-defined]
    return spec


def _typed(operation: dict[str, Any]) -> bool:
    for code, response in operation.get("responses", {}).items():
        if not code.startswith("2"):
            continue
        schema = response.get("content", {}).get("application/json", {}).get("schema", {})
        if "$ref" in schema or schema.get("properties"):
            return True
    return False


def test_the_openapi_document_matches_the_committed_snapshot(client: TestClient) -> None:
    spec = _spec(client)
    spec.pop("info", None)  # the version changes with every release; the shapes are the contract
    text = json.dumps(spec, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.write_text(text, encoding="utf-8", newline="\n")
        pytest.skip("snapshot regenerated")
    assert GOLDEN.is_file(), "run once with UPDATE_GOLDEN=1 to create the snapshot"
    assert text == GOLDEN.read_text(encoding="utf-8"), (
        "the API changed. If that is intended (and the phone app still works), regenerate with "
        "UPDATE_GOLDEN=1 and review the diff"
    )


def test_untyped_responses_only_go_down(client: TestClient) -> None:
    untyped = sorted(
        f"{method.upper()} {path}"
        for path, operations in _spec(client)["paths"].items()
        for method, operation in operations.items()
        if method in {"get", "post", "put", "patch", "delete"}
        and any(
            r.get("content", {}).get("application/json")
            for c, r in operation["responses"].items()
            if c.startswith("2")
        )
        and not _typed(operation)
    )
    assert len(untyped) <= MAX_UNTYPED, (
        f"{len(untyped)} JSON endpoints return an untyped dict (cap {MAX_UNTYPED}); "
        "give the new one a model in api/schemas.py"
    )
    if len(untyped) < MAX_UNTYPED:
        pytest.fail(f"only {len(untyped)} are untyped now: lower MAX_UNTYPED to {len(untyped)}")


def test_the_phone_app_paths_exist_under_v1_and_the_old_paths_still_work(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("munshi.api.routes_devices.today", lambda: date(2026, 10, 16))
    paths = _spec(client)["paths"]
    assert "/api/v1/devices/claim" in paths and "/api/v1/sms" in paths
    assert "/api/devices/claim" not in paths  # served, but not the documented path

    client.post("/api/auth/setup", json=USER | SETUP)
    csrf = client.post("/api/auth/login", json=USER).json()["csrf_token"]
    for claim_path, sms_path in [
        ("/api/devices/claim", "/api/sms"),
        ("/api/v1/devices/claim", "/api/v1/sms"),
    ]:
        client.cookies.set("munshi_session", client.cookies.get("munshi_session") or "")
        code = client.post("/api/devices/pair", headers={CSRF_HEADER: csrf}).json()["code"]
        saved = dict(client.cookies)
        client.cookies.clear()
        claimed = client.post(claim_path, json={"code": code, "name": "Pixel"})
        assert claimed.status_code == 200, claimed.text
        body = claimed.json()
        assert set(body) == {"token", "since"}
        sent = client.post(
            sms_path,
            json={"messages": []},
            headers={"Authorization": f"Bearer {body['token']}"},
        )
        assert sent.status_code == 200, sent.text
        assert sent.json() == {"stored": 0, "already_had": 0, "skipped": 0}
        for name, value in saved.items():
            client.cookies.set(name, value)


def test_every_route_that_changes_data_rejects_a_missing_csrf_token(client: TestClient) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    client.post("/api/auth/login", json=USER)  # a valid session cookie, deliberately no CSRF header
    checked = []
    for path, operations in _spec(client)["paths"].items():
        if path in NO_SESSION:
            continue
        for method in operations.keys() & UNSAFE:
            url = re.sub(r"\{[^}]+\}", "1", path)
            response = client.request(method.upper(), url)
            assert response.status_code == 403, (
                f"{method.upper()} {path} answered {response.status_code} without a CSRF token"
            )
            checked.append(f"{method.upper()} {path}")
    assert len(checked) > 25  # the loop really did walk the routes
