"""No bank is built in: the user adds their bank's alert address, and what an install already
read is never lost."""

from __future__ import annotations

import bank_samples as s
import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.domain.banks import abbreviates, institution_of, sender_problem
from munshi.domain.parsed import EmailMessage
from munshi.ingest import sms
from munshi.intake import senders
from munshi.ledger import pipeline
from munshi.platform import prefs
from munshi.platform.config import Settings
from munshi.platform.models import Artifact, Observation, SyncState, Txn
from munshi.sources import registry
from munshi.sources.registry import Registry

USER = {"username": "me", "password": "correct horse battery"}
TEA = s.upi_debit("120.00", "Tea Stall", "tea@upi", "800000000003", s.at("2026-09-02"))


def ingest(db: Session, m: EmailMessage, external_id: str) -> None:
    intake.ingest_email(
        db,
        source="test",
        external_id=external_id,
        sender=m.sender,
        subject=m.subject,
        body=m.body,
        received_at=m.received_at,
    )
    pipeline.rebuild(db)
    db.commit()


def test_a_new_install_knows_no_bank() -> None:
    reg = Registry()
    reg.load_defaults()
    assert reg.email_senders() == []
    assert reg.statement_sources() == [] and reg.sms_headers() == []


@pytest.mark.parametrize(
    "address", ["alerts@examplebank.test", "@examplebank.test", "me@gmail.com"]
)
def test_addresses_and_bank_domains_are_accepted(address: str) -> None:
    assert sender_problem(address) is None


@pytest.mark.parametrize(
    "address",
    ["", "examplebank", "@gmail.com", "@co.in", "@bank.in", "@com", "a@b.co) OR (from:x@y.co"],
)
def test_anything_that_would_widen_the_mail_search_is_refused(address: str) -> None:
    assert sender_problem(address)


def test_the_typed_bank_name_joins_the_accounts_already_there() -> None:
    assert institution_of("Sample Bank") == "sample"
    assert institution_of("The Example Bank Ltd") == "example"
    assert institution_of("Acme National Bank", ["acme"]) == "acme"


def test_a_saved_bank_is_known_in_text_messages_too() -> None:
    registry.set_senders((("@acme.test", "Acme", "acme"),))
    assert sms.institution_for("VM-ACMEIN", "Rs.5 debited from a/c 1111") == "acme"


def test_an_upgrade_saves_the_senders_it_already_reads(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    with session_factory() as db:
        ingest(db, TEA, "u1")
        prefs.save(settings.data_dir, prefs.Preferences())  # no senders ever chosen
        registry.set_senders(())
        senders.adopt(db, settings)
    assert settings.preferences.senders == (("alerts@examplebank.test", "Example", "example"),)
    assert registry.email_senders() == ["alerts@examplebank.test"]


def test_a_fresh_install_adopts_nothing(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    with session_factory() as db:
        senders.adopt(db, settings)
    assert settings.preferences.senders == ()


def test_what_a_reader_that_is_gone_read_is_kept_as_it_was(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as db:
        ingest(db, TEA, "g1")
        artifact = db.scalars(select(Artifact)).one()
        row = db.scalars(select(Observation)).one()
        # As an earlier version with a reader of its own for this bank would have left it.
        artifact.template = row.template = "oldbank.upi_debit"
        row.counterparty_name = "What the old reader saw"
        db.commit()
        for saved in ((s.SAVED,), ()):  # with the sender added, and without
            registry.set_senders(saved)
            intake.reparse_all(db)
            pipeline.rebuild(db)
            db.commit()
            (txn,) = db.scalars(select(Txn)).all()
            assert txn.counterparty == "What the old reader saw"
            assert db.scalar(select(Observation.template)) == "oldbank.upi_debit"


def test_adding_and_removing_a_sender_through_the_api(
    client: TestClient, session_factory: sessionmaker[Session], settings: Settings
) -> None:
    client.post("/api/auth/setup", json=USER | SETUP)
    csrf = client.post("/api/auth/login", json=USER).json()["csrf_token"]
    headers = {CSRF_HEADER: csrf}
    registry.set_senders(())
    assert client.get("/api/senders").json() == {"items": []}

    with session_factory() as db:
        ingest(db, TEA, "a1")
        assert db.scalar(select(Artifact.status)) == "unparsed"
        db.add(SyncState(source="gmail", newest_message_at=TEA.received_at))
        db.commit()

    refused = client.post(
        "/api/senders", json={"address": "@gmail.com", "bank": "Mine"}, headers=headers
    )
    assert refused.status_code == 422

    added = client.post(
        "/api/senders",
        json={"address": "Alerts@ExampleBank.test", "bank": "Example Bank"},
        headers=headers,
    )
    assert added.json() == {
        "items": [{"address": "alerts@examplebank.test", "bank": "Example Bank"}]
    }
    with session_factory() as db:
        assert db.scalar(select(Artifact.status)) == "parsed"
        assert [t.amount_minor for t in db.scalars(select(Txn))] == [120_00]
        # The next sync looks back over the whole mailbox for this bank's older mail.
        assert db.scalar(select(SyncState.newest_message_at)) is None

    removed = client.delete("/api/senders/alerts@examplebank.test", headers=headers)
    assert removed.json() == {"items": []} and settings.preferences.senders == ()
    with session_factory() as db:  # what was read stays
        assert [t.amount_minor for t in db.scalars(select(Txn))] == [120_00]
    assert client.delete("/api/senders/nobody@x.test", headers=headers).status_code == 404


def test_changing_senders_needs_a_login(client: TestClient) -> None:
    body = {"address": "alerts@examplebank.test", "bank": "Example"}
    assert client.post("/api/senders", json=body).status_code == 401
    assert client.delete("/api/senders/alerts@examplebank.test").status_code == 401


@pytest.mark.parametrize(
    ("code", "name", "fits"),
    [
        ("EXMPBK", "Example Bank", True),
        ("EXMPUPI", "Example Bank", True),
        ("EXMP", "Example Bank", True),
        ("SMPLBK", "Example Bank", False),
        ("XMPLBK", "Example Bank", False),  # must start as the name does
        ("EX", "Example Bank", False),  # too short to tell
    ],
)
def test_a_bank_code_is_matched_to_the_name_you_gave(code: str, name: str, fits: bool) -> None:
    assert abbreviates(code, name) is fits


def test_an_ifsc_means_your_bank_when_its_letters_fit() -> None:
    assert registry.bank_for_ifsc("EXMP0000001") == "example"  # "Example Bank" is added
    assert registry.bank_for_ifsc("SMPL0000001") == "smpl"  # not added: its own four letters


def test_two_banks_that_both_fit_a_code_are_not_guessed_between() -> None:
    registry.set_senders(
        (("@a.test", "Example Bank", "example"), ("@b.test", "Exampur Bank", "exampur"))
    )
    assert registry.bank_for_code("EXMPBK") is None
