"""Regression tests for the second security review."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select

from munshi.api.deps import CSRF_HEADER
from munshi.api.routes_auth import LoginThrottle, unknown_name
from munshi.api.routes_sources import _valid_client_file
from munshi.domain.banks import sender_problem
from munshi.ingest import eml, gmail
from munshi.platform import migrate
from munshi.platform.db import make_engine, make_session_factory
from munshi.platform.logging_setup import redact
from munshi.platform.models import Person
from munshi.platform.models.auth import AppUser
from munshi.platform.security import auth

USER = {"username": "me", "password": "correct horse battery"}


def test_an_invented_username_is_slowed_like_a_real_one_and_no_other() -> None:
    throttle = LoginThrottle()
    for _ in range(throttle.free):
        throttle.record_failure(unknown_name("ghost"))
    assert throttle.retry_after(unknown_name("ghost")) > 0
    # A shared counter would delay every invented name, which would single out the real account.
    # The buckets are salted per run, so a name or two may land in ghost's: leave those out.
    names = (unknown_name(f"name{i}") for i in range(50))
    others = [n for n in names if n != unknown_name("ghost")]
    assert len(others) > 40
    assert not any(throttle.retry_after(n) for n in others)


@pytest.mark.parametrize(
    "line",
    [
        '127.0.0.1:5 - "GET /api/transactions?q=Asha+Verma&person_id=3 HTTP/1.1" 200',
        '127.0.0.1:5 - "POST /api/statements?file_name=Asha%20Verma.pdf HTTP/1.1" 201',
    ],
)
def test_query_strings_stay_out_of_the_log(line: str) -> None:
    cleaned = redact(line)
    assert "Asha" not in cleaned and "?<query> HTTP/1.1" in cleaned


def client_file(tmp_path: Path, **changes: object) -> Path:
    installed = {
        "client_id": "x",
        "client_secret": "s",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    } | changes
    path = tmp_path / "client_secret.json"
    path.write_text(json.dumps({"installed": installed}), encoding="utf-8")
    return path


def test_googles_client_file_is_accepted(tmp_path: Path) -> None:
    assert _valid_client_file(client_file(tmp_path))


@pytest.mark.parametrize(
    "changes",
    [
        {"auth_uri": "https://accounts.google.com.evil.example/o/oauth2/auth"},
        {"auth_uri": "http://accounts.google.com/o/oauth2/auth"},
        {"auth_uri": "https://evil.example\\@accounts.google.com/auth"},
        {"token_uri": "https://evil.example/token"},
        {"token_uri": None},
        {"auth_uri": "https://["},
    ],
)
def test_a_client_file_pointing_elsewhere_is_refused(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    assert not _valid_client_file(client_file(tmp_path, **changes))


@pytest.mark.parametrize("domain", ["@zoho.com", "@outlook.in", "@ymail.com"])
def test_a_shared_mail_host_cannot_be_added_whole(domain: str) -> None:
    assert sender_problem(domain) is not None


@pytest.mark.parametrize("path", ["/" * 16000, "/" + "a" * 16000, "/?" * 8000])
def test_a_long_address_cannot_stall_the_log(path: str) -> None:
    start = time.perf_counter()
    redact(f'127.0.0.1:5 - "GET {path} HTTP/1.1" 200')
    assert time.perf_counter() - start < 1.0  # each took seconds when matching was quadratic


class _Slow:
    """Stands in for the password hasher and notes how many checks overlap."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.lock = threading.Lock()
        self.running = self.most = 0

    def hash(self, _password: str) -> str:
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(self.seconds)
        with self.lock:
            self.running -= 1
        return "hash"


class _NoSuchUser:
    def scalar(self, _query: object) -> None:
        return None

    def commit(self) -> None:
        pass


def test_a_flood_of_sign_ins_is_capped_and_the_rest_turned_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slow = _Slow(0.05)
    monkeypatch.setattr(auth, "_hasher", slow)
    turned_away: list[int] = []

    def sign_in() -> None:
        try:
            auth.authenticate(_NoSuchUser(), "ghost", "password")  # type: ignore[arg-type]
        except auth.SignInBusyError:
            turned_away.append(1)

    threads = [threading.Thread(target=sign_in) for _ in range(auth.MAX_SIGN_INS_WAITING + 8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert slow.most == auth.MAX_HASHES_AT_ONCE
    assert len(turned_away) == 8


def test_the_database_is_free_while_a_password_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = make_engine(tmp_path / "munshi.db", "ab" * 32)
    migrate.upgrade(engine)
    factory = make_session_factory(engine)
    seen: list[bool] = []

    class Writes:
        def hash(self, _password: str) -> str:
            with factory() as other:  # would wait for the lock, then fail, if it were still held
                other.add(Person(name="Asha Verma", relationship="friend"))
                other.commit()
            seen.append(True)
            return "hash"

    monkeypatch.setattr(auth, "_hasher", Writes())
    with factory() as db:
        db.scalar(select(AppUser.id))
        assert auth.authenticate(db, "ghost", "password") is None
    engine.dispose()
    assert seen


@pytest.mark.parametrize(
    ("by", "kept"),
    [
        ("2002:a05:6a20:1234:b0:1ab:2cd", True),
        ("mx.google.com", True),
        ("mail.elsewhere.example", False),
        ("mail.google.com.elsewhere.example", False),
    ],
)
def test_a_gmail_verdict_under_another_servers_stamp_is_ignored(
    tmp_path: Path, by: str, kept: bool
) -> None:
    message = tmp_path / "saved.eml"
    message.write_text(
        f"Received: by {by} (Postfix) with ESMTP id 1;\n"
        " Mon, 1 Dec 2025 10:00:00 +0000\n"
        "Authentication-Results: mx.google.com; dmarc=pass header.from=example-bank.test\n"
        "From: alerts@example-bank.test\nSubject: s\n\nbody\n",
        encoding="utf-8",
    )
    item = eml.read_eml(message)
    assert ("authentication_results" in item) is kept


def test_a_huge_pdf_runs_out_of_its_own_memory_only() -> None:
    code = (
        "from munshi.ingest.memory_limit import limit_memory\n"
        "assert limit_memory(300 * 1024 * 1024)\n"
        "try:\n    bytearray(1024 * 1024 * 1024)\n"
        "except MemoryError:\n    print('stopped')\n"
    )
    command = [sys.executable, "-c", code]  # our own interpreter and our own few lines
    done = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    assert done.stdout.strip() == "stopped"


@pytest.mark.parametrize(
    ("choice", "still_linked"), [({}, False), ({"unlink_phones": False}, True)]
)
def test_changing_the_password_unlinks_phones_and_keys(
    client: TestClient, choice: dict[str, bool], still_linked: bool
) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    headers = {CSRF_HEADER: client.post("/api/auth/login", json=USER).json()["csrf_token"]}
    made = client.post("/api/devices/key", json={"name": "Shortcut"}, headers=headers)
    assert made.status_code == 200
    body = {"current_password": USER["password"], "new_password": "an even longer passphrase"}
    assert client.post("/api/auth/password", json=body | choice, headers=headers).status_code == 204
    assert bool(client.get("/api/devices").json()["items"]) is still_linked


def test_a_client_file_with_a_second_section_is_refused(tmp_path: Path) -> None:
    path = client_file(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["web"] = data["installed"] | {"auth_uri": "https://evil.example/auth"}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not _valid_client_file(path)  # Google's library would have used "web"


# The headers of a message delivered straight to Gmail, top first.
DELIVERED = [
    ("Delivered-To", "me@example.com"),
    ("Received", "by 2002:a05:6a20:1234:b0:1ab:2cd with SMTP id x;\r\n Mon, 1 Dec 2025"),
    (
        "Received",
        "from a.example-bank.test (a.example-bank.test. [192.0.2.1])\r\n"
        "        by mx.google.com with ESMTPS id y (version=TLS1_3)",
    ),
    ("Authentication-Results", "mx.google.com; dmarc=pass header.from=example-bank.test"),
    ("Received", "from app.internal by a.example-bank.test with ESMTP"),
]


def test_gmails_own_verdict_is_still_believed() -> None:
    assert gmail.trusted_results(DELIVERED) == DELIVERED[3][1]
    older = [("Received", "by 10.140.1.2 with SMTP id z"), *DELIVERED[1:]]
    assert gmail.trusted_results(older) == DELIVERED[3][1]


def test_the_gmail_sync_ignores_a_verdict_that_came_with_collected_mail() -> None:
    collected = [
        ("Received", "by 2002:a05:6a20:1234:b0:1ab:2cd with SMTP id x"),
        ("Received", "from sender.example by mail.other.example with ESMTP"),
        ("Authentication-Results", "mx.google.com; dmarc=pass header.from=example-bank.test"),
    ]
    assert gmail.trusted_results(collected) is None
