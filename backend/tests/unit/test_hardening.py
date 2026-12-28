"""Regression tests for the security review: file lookups, forged sender verdicts, the
assistant's key, request sizes, the sign-in delay and imported mail."""

import json
import pathlib
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from munshi.api.app import _mount_frontend, _plain_relative
from munshi.api.limits import DEFAULT_LIMIT, SIGN_IN_LIMIT
from munshi.api.routes_auth import LoginThrottle
from munshi.assistant import providers
from munshi.assistant import settings as assistant
from munshi.ingest.gmail import dmarc_passed
from munshi.platform.security.credentials import MemorySecretStore

# ---------------------------------------------------------------- the web app's files


@pytest.mark.parametrize(
    "url",
    [
        "/%5C%5Cprobe.invalid%5Cshare%5Cx.png",
        "/%2F%2Fprobe.invalid%2Fshare%2Fx.png",
        "/assets/%5C%5Cprobe.invalid%5Cshare",
        "/C:/Windows/win.ini",
        "/%5C%3F%5CUNC%5Cprobe.invalid%5Cshare",
    ],
)
def test_a_network_or_absolute_path_never_reaches_the_file_system(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.html").write_text("app shell", encoding="utf-8")
    app = FastAPI()
    _mount_frontend(app, tmp_path)
    asked: list[str] = []
    real_resolve = pathlib.Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        asked.append(str(self))
        return self if "probe" in str(self) else real_resolve(self, strict)

    monkeypatch.setattr(pathlib.Path, "resolve", resolve)
    assert TestClient(app).get(url).text == "app shell"
    assert not [p for p in asked if "probe" in p or "win.ini" in p]


@pytest.mark.parametrize("path", ["assets/app.js", "favicon.ico", "transactions/12"])
def test_ordinary_paths_are_still_looked_up(path: str) -> None:
    assert _plain_relative(path)


# ---------------------------------------------------------------- the sender check

FORGED = "x; dmarc=pass header.from=examplebank.test"
BANK = "alerts@examplebank.test"


def header(local: str, dmarc: str) -> str:
    return (
        f'mx.google.com; spf=pass (google.com: domain of "{local}"@evil.example designates '
        f'192.0.2.1 as permitted sender) smtp.mailfrom="{local}"@evil.example{dmarc}'
    )


@pytest.mark.parametrize(
    "local",
    [
        FORGED,
        "x); dmarc=pass header.from=examplebank.test; y=(",
        f"x) {FORGED} (",
    ],
)
@pytest.mark.parametrize(
    "dmarc", ["; dmarc=fail (p=NONE) header.from=examplebank.test", ""], ids=["fail", "no dmarc"]
)
def test_an_address_cannot_write_its_own_verdict(local: str, dmarc: str) -> None:
    assert dmarc_passed(header(local, dmarc), BANK) is False


@pytest.mark.parametrize(
    "value",
    [
        'mx.google.com; spf=pass smtp.mailfrom="x; dmarc=pass header.from=examplebank.test',
        "mx.google.com; spf=pass (unclosed; dmarc=pass header.from=examplebank.test",
        "mx.google.com; spf=pass ) ; dmarc=pass header.from=examplebank.test",
        "mx.google.com; dmarc=pass header.from=examplebank.test; "
        "dmarc=pass header.from=examplebank.test",
    ],
)
def test_a_header_that_does_not_add_up_is_refused(value: str) -> None:
    assert dmarc_passed(value, BANK) is False


def test_a_real_header_still_passes() -> None:
    value = (
        'mx.google.com; dkim=pass header.i=@examplebank.test header.s=s1 header.b="ab/c;d"; '
        "arc=pass (i=1 spf=pass dkim=pass dmarc=pass fromdomain=examplebank.test); "
        "spf=pass (google.com: domain of bounce@examplebank.test designates 192.0.2.1 as "
        "permitted sender) smtp.mailfrom=bounce@examplebank.test; "
        "dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=examplebank.test; "
        "dara=pass header.i=@gmail.com"
    )
    assert dmarc_passed(value, BANK) is True
    assert dmarc_passed(value, "alerts@other.test") is False


# ---------------------------------------------------------------- the assistant's key


def config(provider: str, base_url: str = "") -> assistant.AssistantSettings:
    return assistant.AssistantSettings(provider=provider, model="m", base_url=base_url)


def test_a_key_goes_only_where_it_was_entered_for() -> None:
    secrets = MemorySecretStore()
    assistant.save_key(secrets, config("anthropic"), "sk-one")
    assert assistant.load_key(secrets, config("anthropic")) == "sk-one"
    assert assistant.load_key(secrets, config("openai")) == ""
    other = config("openai_compatible", "https://other.example/v1")
    assert assistant.load_key(secrets, other) == ""


def test_a_key_saved_before_the_change_stays_with_the_provider_then_in_use() -> None:
    secrets = MemorySecretStore()
    secrets.set(assistant.KEY_NAME, "sk-old")
    assistant.bind_old_key(secrets, config("anthropic"))
    assert assistant.load_key(secrets, config("anthropic")) == "sk-old"
    assert assistant.load_key(secrets, config("openai")) == ""


def test_the_provider_cannot_redirect_the_key() -> None:
    handler = providers._NoRedirects()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere") is None
    assert any(isinstance(h, providers._NoRedirects) for h in providers._opener.handlers)


# ---------------------------------------------------------------- request sizes


def test_oversized_bodies_are_refused_before_sign_in(client: TestClient) -> None:
    json_type = {"Content-Type": "application/json"}
    big = b" " * (SIGN_IN_LIMIT + 1)
    assert client.post("/api/auth/login", content=big, headers=json_type).status_code == 413
    huge = b" " * (DEFAULT_LIMIT + 1)
    assert client.put("/api/assistant/config", content=huge, headers=json_type).status_code == 413


@pytest.mark.parametrize(
    "path, content_type",
    [("/api/auth/login", "application/json"), ("/api/v1/sms", "application/json")],
)
def test_a_body_sent_in_pieces_is_counted_too(
    client: TestClient, path: str, content_type: str
) -> None:
    def pieces() -> Any:
        for _ in range(1100):
            yield b" " * 8192

    res = client.post(path, content=pieces(), headers={"Content-Type": content_type})
    assert res.status_code == 413


# ---------------------------------------------------------------- the sign-in delay


def test_attempts_arriving_together_cannot_all_get_in() -> None:
    throttle = LoginThrottle()
    start = threading.Barrier(20)
    waits: list[float] = []

    def attempt() -> None:
        start.wait()
        waits.append(throttle.begin("owner"))

    threads = [threading.Thread(target=attempt) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(w == 0 for w in waits) == throttle.free
    throttle.reset("owner")
    assert throttle.begin("owner") == 0


# ---------------------------------------------------------------- imported mail


def test_imported_mail_is_counted_only_when_checked_or_vouched_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from bank_samples import SAVED
    from sqlalchemy import select

    from munshi import cli
    from munshi.platform import migrate, prefs
    from munshi.platform.config import Settings
    from munshi.platform.db import make_session_factory
    from munshi.platform.models import Artifact

    store = MemorySecretStore()
    monkeypatch.setattr(cli, "KeyringSecretStore", lambda _service: store)
    settings = Settings(data_dir=tmp_path / "data")
    prefs.save(settings.data_dir, prefs.Preferences(senders=(SAVED,)))
    good = "dmarc=pass header.from=examplebank.test"
    cases = {
        "plain": None,
        "gmail": f"mx.google.com; {good}",
        "elsewhere": f"mx.other.test; {good}",
        "failed": "mx.other.test; dmarc=fail header.from=examplebank.test",
    }
    lines = []
    for name, auth in cases.items():
        item = {
            "id": name,
            "sender": BANK,
            "subject": "s",
            "date": "2026-12-01T10:00:00+05:30",
            "body": name,
        }
        lines.append(item if auth is None else item | {"authentication_results": auth})
    mail = tmp_path / "mail.jsonl"
    mail.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")

    def counted() -> set[str]:
        engine = cli.open_database(settings, store)
        migrate.upgrade(engine)
        with make_session_factory(engine)() as db:
            found = {
                a.external_id for a in db.scalars(select(Artifact)) if a.status != "unverified"
            }
        engine.dispose()
        return found

    assert cli._cmd_import_emails(settings, mail, True) == 0
    assert counted() == {"gmail"}
    assert mail.exists()  # kept, so the owner can run it again
    assert "--trust-unverified" in capsys.readouterr().out

    assert cli._cmd_import_emails(settings, mail, False, True) == 0
    assert counted() == {"gmail", "plain", "elsewhere"}
