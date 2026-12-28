"""The source plugin layer: TOML specs, Python plugin files, the registry and what it feeds."""

from __future__ import annotations

import argparse
import textwrap
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_api_finance import login

from munshi import cli, intake
from munshi.domain.parsed import EmailMessage
from munshi.ingest import csv_statement, sms
from munshi.ingest import statements as statement_parsers
from munshi.ledger import pipeline
from munshi.platform.models import Artifact, Txn
from munshi.sources import cli as sources_cli
from munshi.sources import declarative, registry
from munshi.sources.registry import Registry

WHEN = datetime(2026, 1, 15, 9, 30, tzinfo=UTC)

SPEC = r"""
[source]
id = "examplebank"
name = "Example Bank"
institution = "examplebank"
version = 1

[email]
senders = ["alerts@examplebank.test"]
ignore_subjects = ["statement"]

[[email.template]]
name = "debit"
subject = "^Debit alert"
match = '''Rs\.? ?(?P<amount>[\d,]+(?:\.\d\d)?) debited from account XX(?P<account>\d{4}) on (?P<date>\d\d-\d\d-\d{4}) to (?P<counterparty>.+?)\. Ref (?P<reference>\w+)'''
direction = "debit"
rail = "upi"
date_format = "%d-%m-%Y"

[[email.template]]
name = "credit"
match = '''Rs\.? ?(?P<amount>[\d,]+(?:\.\d\d)?) credited to account XX(?P<account>\d{4}) on (?P<date>\d\d-\d\d-\d{4}) by (?P<counterparty>.+?)\. Ref (?P<reference>\w+)\. Bal Rs (?P<balance>[\d,.]+)'''
direction = "credit"
rail = "neft"
date_format = "%d-%m-%Y"

[[email.test]]
subject = "Debit alert"
body = "Rs. 1,250.50 debited from account XX1234 on 15-01-2026 to ZOMATO. Ref 123456789012"
expect = { direction = "debit", amount = "1250.50", counterparty = "ZOMATO", account = "1234", reference = "123456789012", rail = "upi" }

[sms]
headers = ["EXMPBK"]

[[sms.template]]
name = "debit"
match = '''Spent INR (?P<amount>[\d,.]+) at (?P<counterparty>.+?) card (?P<card>\d{4}) Ref (?P<reference>\w+)'''
direction = "debit"
rail = "card"

[[sms.test]]
body = "Spent INR 99.00 at BOOKSHOP card 4321 Ref AB12CD34"
expect = { direction = "debit", amount = "99.00", counterparty = "BOOKSHOP", card = "4321", rail = "card" }

[csv]
bank_names = ["example bank"]
ifsc_prefixes = ["EXMP"]
date_formats = ["%m/%d/%Y"]
[csv.columns]
debit = ["money out"]
credit = ["money in"]
date = ["posted"]
desc = ["memo"]
"""

DEBIT_BODY = "Rs. 250.00 debited from account XX1234 on 15-01-2026 to CAFE MEHTA. Ref 987654321098"


@pytest.fixture(autouse=True)
def clean_registry() -> Iterator[None]:
    registry.reset()
    yield
    registry.reset()


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


# ---------------------------------------------------------------- TOML specs


def test_spec_loads_and_its_own_samples_pass(tmp_path: Path) -> None:
    path = write(tmp_path, "examplebank.toml", SPEC)
    sources = declarative.load(path)
    assert [type(x).__name__ for x in sources] == [
        "DeclarativeEmailSource",
        "DeclarativeSmsSource",
        "CsvHints",
    ]
    for src in sources[:2]:
        assert declarative.run_tests(src) == []  # type: ignore[arg-type]


def test_email_template_fields(tmp_path: Path) -> None:
    (email, *_) = declarative.load(write(tmp_path, "x.toml", SPEC))
    res = email.parse(EmailMessage("alerts@examplebank.test", "Debit alert", DEBIT_BODY, WHEN))  # type: ignore[union-attr]
    t = res.txn
    assert res.kind == "transaction" and t is not None
    assert (t.direction, t.amount_minor, t.rail, t.institution) == (
        "debit",
        25000,
        "upi",
        "examplebank",
    )
    assert (t.counterparty_name, t.reference, t.account_hint) == (
        "CAFE MEHTA",
        "987654321098",
        "1234",
    )
    assert t.template == "examplebank.debit"
    assert t.occurred_at.date().isoformat() == "2026-01-15"


def test_credit_template_reads_balance(tmp_path: Path) -> None:
    (email, *_) = declarative.load(write(tmp_path, "x.toml", SPEC))
    body = (
        "Rs 500.00 credited to account XX1234 on 16-01-2026 by ASHA VERMA. Ref N1. Bal Rs 12,000.00"
    )
    t = email.parse(EmailMessage("alerts@examplebank.test", "Credit", body, WHEN)).txn  # type: ignore[union-attr]
    assert t is not None and t.direction == "credit" and t.balance_after_minor == 12_000_00


def test_unknown_mail_is_unparsed_and_known_noise_is_ignored(tmp_path: Path) -> None:
    (email, *_) = declarative.load(write(tmp_path, "x.toml", SPEC))
    mail = EmailMessage("alerts@examplebank.test", "Your statement is ready", "hello", WHEN)
    assert email.parse(mail).kind == "ignored"  # type: ignore[union-attr]
    mail = EmailMessage("alerts@examplebank.test", "Something new", "hello", WHEN)
    assert email.parse(mail).kind == "unparsed"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        ("match = '''Rs (?P<value>\\d+)'''", "unknown group"),
        ("match = '''Rs (\\d+'''", "bad regular expression"),
        ("match = '''no amount here'''", "amount"),
        ('rail = "carrier-pigeon"', "rail"),
        ('direction = "sideways"', "direction"),
    ],
)
def test_bad_specs_say_what_is_wrong(tmp_path: Path, edit: str, message: str) -> None:
    text = """
    [source]
    id = "bad"
    [email]
    senders = ["a@bad.test"]
    [[email.template]]
    name = "t"
    match = '''Rs (?P<amount>\\d+)'''
    direction = "debit"
    """
    key = edit.split("=")[0].strip()
    lines = [ln for ln in textwrap.dedent(text).splitlines() if not ln.startswith(key)]
    lines.append(edit)
    path = write(tmp_path, "bad.toml", "\n".join(lines))
    with pytest.raises(declarative.SpecError, match=message):
        declarative.load(path)


def test_spec_without_sections_or_unknown_sections_is_refused(tmp_path: Path) -> None:
    with pytest.raises(declarative.SpecError, match="nothing to load"):
        declarative.load(write(tmp_path, "a.toml", '[source]\nid = "a"\n'))
    with pytest.raises(declarative.SpecError, match="unknown section"):
        declarative.load(write(tmp_path, "b.toml", '[source]\nid = "b"\n[mail]\nx = 1\n'))
    with pytest.raises(declarative.SpecError, match="not valid TOML"):
        declarative.load(write(tmp_path, "c.toml", "[source"))


def test_a_failing_sample_is_reported(tmp_path: Path) -> None:
    text = SPEC.replace('amount = "1250.50"', 'amount = "1.00"')
    (email, *_) = declarative.load(write(tmp_path, "x.toml", text))
    failures = declarative.run_tests(email)  # type: ignore[arg-type]
    assert len(failures) == 1 and "amount is '1250.50', expected '1.00'" in failures[0]


# ---------------------------------------------------------------- registry


def test_user_folder_toml_is_loaded_and_lookups_work(tmp_path: Path) -> None:
    write(tmp_path, "examplebank.toml", SPEC)
    reg = Registry()
    reg.load_user_dir(tmp_path)
    assert reg.email_source_for("ALERTS@ExampleBank.test") is not None
    assert reg.email_source_for("alerts@nowhere.test") is None
    assert "alerts@examplebank.test" in reg.email_senders()
    assert ("EXMPBK", "examplebank") in reg.sms_headers()
    assert {"email", "sms", "csv hints"} <= {k for s in reg.summaries() for k in s.kinds}


def test_python_plugin_file_registers_with_the_decorator(tmp_path: Path) -> None:
    write(
        tmp_path,
        "mine.py",
        """
        from munshi.domain.parsed import ParseResult
        from munshi.sources import EmailSource, register

        @register
        class Mine(EmailSource):
            id = "mine"
            institution = "mine"
            senders = ("@mine.test",)

            def parse(self, msg):
                return ParseResult("ignored", detail="mine")
        """,
    )
    reg = Registry()
    reg.load_user_dir(tmp_path)
    assert reg.problems == []
    found = reg.email_source_for("anything@alerts.mine.test")
    assert found is not None and found.id == "mine" and "mine.py" in found.origin


def test_a_broken_file_is_reported_and_the_rest_still_load(tmp_path: Path) -> None:
    write(tmp_path, "a-broken.toml", "[source")
    write(tmp_path, "b-broken.py", "raise RuntimeError('boom')")
    write(tmp_path, "c-good.toml", SPEC)
    reg = Registry()
    reg.load_user_dir(tmp_path)
    assert len(reg.problems) == 2
    assert {p.where.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for p in reg.problems} == {
        "a-broken.toml",
        "b-broken.py",
    }
    assert reg.email_source_for("alerts@examplebank.test") is not None


def test_fingerprint_changes_with_sources_and_versions(tmp_path: Path) -> None:
    reg = Registry()
    base = reg.fingerprint()
    write(tmp_path, "x.toml", SPEC)
    reg2 = Registry()
    reg2.load_user_dir(tmp_path)
    with_spec = reg2.fingerprint()
    assert with_spec != base
    write(tmp_path, "x.toml", SPEC.replace("version = 1", "version = 2"))
    reg3 = Registry()
    reg3.load_user_dir(tmp_path)
    assert reg3.fingerprint() not in {base, with_spec}


def test_reload_picks_up_a_file_added_later(tmp_path: Path) -> None:
    reg = Registry()
    reg.load_user_dir(tmp_path)
    assert reg.email_source_for("alerts@examplebank.test") is None
    write(tmp_path, "x.toml", SPEC)
    reg.reload(tmp_path)
    assert reg.email_source_for("alerts@examplebank.test") is not None


# ---------------------------------------------------------------- the ledger uses them


def test_new_source_turns_old_unparsed_mail_into_transactions(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    registry.set_senders(())  # nothing reads this sender until the source is added
    with session_factory() as db:
        out = intake.ingest_email(
            db,
            source="test",
            external_id="e1",
            sender="alerts@examplebank.test",
            subject="Debit alert",
            body=DEBIT_BODY,
            received_at=WHEN,
        )
        assert out.status == "unparsed"  # no source knows this sender yet
        db.commit()

        write(tmp_path, "x.toml", SPEC)
        registry.load_user_dir(tmp_path)
        intake.reparse_all(db)
        pipeline.rebuild(db)
        db.commit()

        art = db.scalar(select(Artifact))
        assert art is not None and art.status == "parsed" and art.template == "examplebank.debit"
        txn = db.scalar(select(Txn))
        assert txn is not None and txn.amount_minor == 250_00 and txn.direction == "debit"


def test_sms_template_beats_the_generic_reader_and_header_is_recognised(tmp_path: Path) -> None:
    write(tmp_path, "x.toml", SPEC)
    registry.load_user_dir(tmp_path)
    assert sms.institution_for("VM-EXMPBK-S") == "examplebank"
    res = sms.parse("VM-EXMPBK-S", "Spent INR 99.00 at BOOKSHOP card 4321 Ref AB12CD34", WHEN)
    assert res.kind == "transaction" and res.txn is not None
    assert (res.txn.counterparty_name, res.txn.card_last4, res.txn.rail) == (
        "BOOKSHOP",
        "4321",
        "card",
    )
    # Text the template doesn't fit falls back to the generic SMS reader.
    other = sms.parse(
        "VM-EXMPBK-S", "Rs.40.00 debited from A/c XX1234 to TEA STALL Ref 99887766", WHEN
    )
    assert other.kind == "transaction" and other.template == "sms.examplebank"


def test_csv_hints_teach_the_generic_reader_a_new_layout(tmp_path: Path) -> None:
    text = (
        "Example Bank statement\n"
        "Account No: 11112222\n"
        "Posted,Memo,Money out,Money in,Balance\n"
        "01/31/2026,UPI/123456789012/CAFE/x,100.00,,900.00\n"
        "02/01/2026,SALARY,,500.00,1400.00\n"
    )
    with pytest.raises(statement_parsers.UnsupportedStatement):
        statement_parsers.parse_csv(text)
    write(tmp_path, "x.toml", SPEC)
    registry.load_user_dir(tmp_path)
    res = statement_parsers.parse_csv(text)
    assert [r.txn.direction for r in res.rows] == ["debit", "credit"]
    assert res.institution == "examplebank"
    assert res.rows[0].txn.occurred_at.date().isoformat() == "2026-01-31"
    # The declared format only applies to this bank's files, never to the day-first default.
    assert csv_statement.parse_date("02/01/2026") is not None
    assert csv_statement.parse_date("02/01/2026").month == 1  # type: ignore[union-attr]


# ---------------------------------------------------------------- command line


def test_cli_new_check_and_test(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert sources_cli._new("mybank", tmp_path) == 0
    assert sources_cli._new("mybank", tmp_path) == 1  # won't overwrite
    assert sources_cli._new("Bad Name", tmp_path) == 2
    from munshi.platform.config import Settings

    settings = Settings(data_dir=tmp_path / "data")
    assert sources_cli._check([tmp_path / "mybank.toml"], settings) == 0
    assert "1 sample(s) run, 0 problem(s)" in capsys.readouterr().out

    body = tmp_path / "mail.txt"
    body.write_text("Rs. 75.00 debited from account XX1234 on 15-01-2026 to TEA STALL. Ref R1")
    args = argparse.Namespace(
        file=tmp_path / "mybank.toml", email=body, subject="Debit alert", sender="", sms=None
    )
    assert sources_cli._test(args) == 0
    assert '"counterparty": "TEA STALL"' in capsys.readouterr().out


def test_cli_check_fails_on_a_broken_sample(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(tmp_path, "x.toml", SPEC.replace('account = "1234"', 'account = "9999"'))
    from munshi.platform.config import Settings

    assert sources_cli._check([path], Settings(data_dir=tmp_path / "d")) == 1
    assert "FAIL" in capsys.readouterr().out


def test_import_emails_reads_eml_files(tmp_path: Path) -> None:
    eml = (
        "From: Example Bank <alerts@examplebank.test>\n"
        "Subject: Debit alert\n"
        "Date: Thu, 15 Jan 2026 15:00:00 +0530\n"
        "Message-ID: <abc123@mail.test>\n"
        "Content-Type: text/plain; charset=utf-8\n\n" + DEBIT_BODY + "\n"
    )
    (tmp_path / "one.eml").write_text(eml, encoding="utf-8")
    items = list(cli._email_items(tmp_path))
    assert len(items) == 1
    assert items[0]["sender"] == "alerts@examplebank.test"
    assert items[0]["id"] == "<abc123@mail.test>"
    assert "CAFE MEHTA" in items[0]["body"]
    assert datetime.fromisoformat(items[0]["date"]) == datetime(2026, 1, 15, 9, 30, tzinfo=UTC)


# ---------------------------------------------------------------- API


def test_plugin_api_lists_reloads_and_reprocesses(client: TestClient, settings: object) -> None:
    from munshi.platform.config import Settings

    assert isinstance(settings, Settings)
    assert client.get("/api/source-plugins").status_code == 401
    token = login(client)
    body = client.get("/api/source-plugins").json()
    assert body["sources"] == [] and body["problems"] == []  # no bank is built in

    write(settings.sources_dir, "examplebank.toml", SPEC)
    resp = client.post("/api/source-plugins/reload", headers={"X-CSRF-Token": token})
    assert resp.status_code == 200 and resp.json()["problems"] == 0
    ids = {s["id"] for s in client.get("/api/source-plugins").json()["sources"]}
    assert ids == {"examplebank"}


def test_template_currency_is_read_and_checked(tmp_path: Path) -> None:
    usd = SPEC.replace(
        'name = "debit"\nsubject = "^Debit alert"',
        'name = "debit"\ncurrency = "usd"\nsubject = "^Debit alert"',
    )
    (email, *_) = declarative.load(write(tmp_path, "usd.toml", usd))
    res = email.parse(EmailMessage("alerts@examplebank.test", "Debit alert", DEBIT_BODY, WHEN))  # type: ignore[union-attr]
    assert res.txn is not None and res.txn.currency == "USD" and res.txn.amount_minor == 25000
    # A template without one is still in rupees.
    (plain, *_) = declarative.load(write(tmp_path, "inr.toml", SPEC))
    plain_res = plain.parse(
        EmailMessage("alerts@examplebank.test", "Debit alert", DEBIT_BODY, WHEN)
    )  # type: ignore[union-attr]
    assert plain_res.txn is not None and plain_res.txn.currency == "INR"
    bad = SPEC.replace('name = "debit"\nsubject', 'name = "debit"\ncurrency = "ZZZ"\nsubject')
    with pytest.raises(declarative.SpecError, match="currency"):
        declarative.load(write(tmp_path, "bad.toml", bad))


# ---------------------------------------------------------------- alert quirks


def test_a_source_describes_its_alert_quirks_and_the_registry_answers_for_the_pipeline() -> None:
    from munshi.domain.parsed import ParseResult
    from munshi.sources.base import AlertQuirks, Confirmation, EmailSource

    class Quirky(EmailSource):
        id = "quirky"
        institution = "quirkbank"
        senders = ("alerts@quirk.example",)
        quirks = AlertQuirks(
            ambiguous_repeats=frozenset({"quirk.autodebit"}),
            confirmations={"quirk.receipt": Confirmation(window_minutes=7, note="matched receipt")},
            nickname_templates=frozenset({"quirk.failed"}),
        )

        def parse(self, msg: EmailMessage) -> ParseResult:
            raise NotImplementedError

    reg = Registry()
    reg.add(Quirky)
    assert reg.is_ambiguous_repeat("quirk.autodebit")
    assert not reg.is_ambiguous_repeat("quirk.other")
    confirmation = reg.confirmation_for("quirk.receipt")
    assert confirmation is not None and confirmation.window_minutes == 7
    assert reg.confirmation_for("quirk.other") is None
    assert reg.has_nicknames("quirk.failed") and not reg.has_nicknames("quirk.receipt")
    # The generic reader's quirks come through the same door.
    assert reg.is_ambiguous_repeat("mail.nach_debit")
    assert reg.confirmation_for("mail.generic_success") is not None


def test_plugins_written_against_the_old_parsed_path_still_import() -> None:
    from munshi.domain import parsed as new
    from munshi.ingest import parsed as old

    assert old.ParsedTxn is new.ParsedTxn and old.ParseResult is new.ParseResult
    assert old.EmailMessage is new.EmailMessage and old.TrimError is new.TrimError
