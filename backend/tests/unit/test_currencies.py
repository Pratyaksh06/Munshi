"""Several currencies side by side: nothing is summed across them, and each reads on its own."""

from __future__ import annotations

from datetime import date

from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.api.deps import CSRF_HEADER
from munshi.domain import display
from munshi.domain.money import Money, default_amounts, minor_exponent, scale_from_inr
from munshi.ledger import reports
from munshi.platform import prefs
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Account, Person, Txn


def login(client: TestClient) -> dict[str, str]:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    return {CSRF_HEADER: client.post("/api/auth/login", json=user).json()["csrf_token"]}


def test_parse_and_format_other_currencies() -> None:
    assert Money.parse("$12.50", "USD").minor == 1250
    assert Money.parse("EUR 1,234.5", "EUR").minor == 123450
    assert Money.parse("¥1,200", "JPY").minor == 1200
    assert minor_exponent("KWD") == 3
    assert Money(123456, "USD").format() == "$1,234.56"
    assert Money(123456, "CHF").format() == "CHF 1,234.56"
    assert Money(12345678, "INR").format() == "₹1,23,456.78"


def test_thresholds_scale_with_the_currency() -> None:
    assert scale_from_inr(2_000_00, "INR") == 2_000_00
    assert 1_000 <= scale_from_inr(2_000_00, "USD") <= 10_000  # tens of dollars, in cents
    assert default_amounts("USD")[0] > 0


def test_display_text_uses_current_currency() -> None:
    with display.using("USD"):
        assert display.text(123456) == "$1,234"
        assert display.text(123456, whole=False) == "$1,234.56"
    with display.using("JPY"):
        assert display.text(1234) == "¥1,234"
    with display.using("INR"):
        assert display.text(12345600) == "₹1,23,456"


def test_preferences_file_round_trip(tmp_path) -> None:
    assert prefs.load(tmp_path).currency == "INR"
    saved = prefs.save(
        tmp_path,
        prefs.Preferences(
            currency="USD",
            currencies=("USD", "EUR"),
            timezone="America/New_York",
            amounts={"USD": {"review": 150, "salary_min": 1000}},
        ),
    )
    assert prefs.load(tmp_path) == saved
    assert not prefs.valid_timezone("Mars/Olympus")


def test_session_scope_filters_accounts(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as db:
        me = Person(name="Me", relationship="self", bank_names=["ME"], suggested=False)
        db.add(me)
        db.flush()
        db.add_all(
            [
                Account(person_id=me.id, institution="a", kind="savings", label="Rupee"),
                Account(
                    person_id=me.id, institution="a", kind="savings", label="Dollar", currency="USD"
                ),
            ]
        )
        db.flush()
        scope_to_currency(db, "USD")
        assert set(db.scalars(select(Account.label))) == {"Dollar"}
        assert db.scalar(select(func.count()).select_from(Account)) == 1
        scope_to_currency(db, None)
        assert db.scalar(select(func.count()).select_from(Account)) == 2


def test_manual_entries_stay_in_their_own_currency(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    h = login(client)
    body = {"date": "2026-10-14", "amount": "300", "description": "Market", "category": "Groceries"}
    assert client.post("/api/manual-transactions", json=body, headers=h).status_code == 201
    usd = client.post(
        "/api/manual-transactions",
        json=body | {"amount": "12.50"},
        headers=h | {"X-Currency": "USD"},
    )
    assert usd.status_code == 201, usd.text
    assert usd.json()["currency"] == "USD"
    assert usd.json()["amount"] == 1250

    with session_factory() as db:
        scope_to_currency(db, "INR")
        inr = reports.summary(db, date(2026, 10, 1), date(2026, 10, 31))["totals"]["expenses"]
        scope_to_currency(db, "USD")
        dollars = reports.summary(db, date(2026, 10, 1), date(2026, 10, 31))["totals"]["expenses"]
        scope_to_currency(db, None)
        assert db.scalar(select(func.count()).select_from(Txn).where(Txn.currency == "USD")) == 1
    assert dollars == 1250  # not 1250 + 30000
    assert inr == 300_00

    # The API reads the currency named in the header.
    listed = client.get(
        "/api/summary",
        params={"start": "2026-10-01", "end": "2026-10-31"},
        headers={"X-Currency": "USD"},
    ).json()
    assert listed["totals"]["expenses"] == 1250
    assert client.get("/api/summary", headers={"X-Currency": "ZZZ"}).status_code == 422


def test_preferences_endpoint(client: TestClient) -> None:
    h = login(client)
    got = client.get("/api/preferences").json()
    assert got["currency"] == "INR"
    assert any(c["code"] == "USD" for c in got["supported"])
    put = client.put(
        "/api/preferences",
        json={
            "currency": "USD",
            "currencies": ["INR"],
            "timezone": "America/New_York",
            "amounts": {},
        },
        headers=h,
    )
    assert put.status_code == 200, put.text
    assert put.json()["currency"] == "USD"
    assert set(put.json()["currencies"]) == {"INR", "USD"}  # the main one is always listed
    bad = client.put(
        "/api/preferences",
        json={"currency": "XXX", "currencies": [], "timezone": "UTC", "amounts": {}},
        headers=h,
    )
    assert bad.status_code == 422
    client.put(
        "/api/preferences",
        json={"currency": "INR", "currencies": ["INR"], "timezone": "Asia/Kolkata", "amounts": {}},
        headers=h,
    )


# ---------------------------------------------------------------- review fixes


def test_a_damaged_preferences_file_falls_back_instead_of_failing(tmp_path) -> None:
    path = tmp_path / prefs.PREFS_FILE
    for text in (
        '{"currencies": null, "amounts": [1], "currency": 5, "timezone": []}',
        '{"currencies": 3, "amounts": {"USD": 7, "EUR": {"review": "x", "salary_min": 1}}}',
        "[1, 2]",
        "not json",
    ):
        path.write_text(text, encoding="utf-8")
        assert prefs.load(tmp_path) == prefs.Preferences()


def test_preferences_are_read_again_when_the_file_changes(tmp_path) -> None:
    prefs.save(tmp_path, prefs.Preferences(currency="USD", currencies=("USD",)))
    assert prefs.load(tmp_path).currency == "USD"
    path = tmp_path / prefs.PREFS_FILE
    path.write_text('{"currency": "EUR", "currencies": ["EUR", "USD"]}', encoding="utf-8")
    assert prefs.load(tmp_path).currency == "EUR"
    path.unlink()
    assert prefs.load(tmp_path).currency == "INR"


def test_whole_amounts_read_the_same_for_either_sign() -> None:
    with display.using("USD"):
        assert display.text(123456) == "$1,234"
        assert display.text(-123456) == "-$1,234"
        assert display.text(-123456, whole=False) == "-$1,234.56"
    with display.using("INR"):
        assert display.text(-12345600) == "-₹1,23,456"


def test_masking_an_account_number_that_has_letters() -> None:
    from munshi.ledger.statements import _masked

    assert _masked("Interest on 00123456789 credited", "6789") == "Interest on ••6789 credited"
    assert _masked("to AB12345678", "5678") == "to ••5678"
    assert _masked("odd ending (12", "(12") == "odd ending (12"  # nothing matches, nothing breaks


def test_midday_keeps_the_day_in_any_zone() -> None:
    from munshi.domain import timeutil

    before = timeutil.zone_name()
    try:
        for zone in ("Asia/Kolkata", "America/Los_Angeles", "Pacific/Auckland", "Europe/Berlin"):
            timeutil.set_zone(zone)
            assert timeutil.midday(date(2026, 10, 15)).astimezone(timeutil.LOCAL).date() == date(
                2026, 10, 15
            )
    finally:
        timeutil.set_zone(before)


def _prefs_body(**over: object) -> dict[str, object]:
    body: dict[str, object] = {
        "currency": "INR",
        "currencies": ["INR", "USD"],
        "timezone": "Asia/Kolkata",
        "amounts": {},
    }
    return body | over


def test_the_preferences_page_counts_every_currency_whichever_is_viewed(
    client: TestClient,
) -> None:
    h = login(client)
    body = {"date": "2026-10-14", "amount": "300", "description": "Market", "category": "Groceries"}
    client.post("/api/manual-transactions", json=body, headers=h)
    client.post("/api/manual-transactions", json=body, headers=h | {"X-Currency": "USD"})
    got = client.get("/api/preferences", headers={"X-Currency": "USD"}).json()
    assert {u["code"]: u["transactions"] for u in got["in_use"]} == {"INR": 1, "USD": 1}
    assert {"INR", "USD"} <= set(got["effective_amounts"])


def test_the_rupee_amounts_are_not_taken_from_the_page(client: TestClient) -> None:
    h = login(client)
    amounts = {"INR": {"review": 1, "salary_min": 2}}
    bad = client.put("/api/preferences", json=_prefs_body(amounts=amounts), headers=h)
    assert bad.status_code == 422


def test_a_failed_save_puts_the_old_preferences_and_zone_back(
    client: TestClient, session_factory: sessionmaker[Session], monkeypatch
) -> None:
    import pytest

    from munshi.domain import timeutil

    h = login(client)
    settings = client.app.state.settings  # type: ignore[attr-defined]
    start = prefs.load(settings.data_dir)

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("rebuild failed")

    monkeypatch.setattr("munshi.api.routes_preferences.rebuild", boom)
    with pytest.raises(RuntimeError):
        client.put(
            "/api/preferences",
            json=_prefs_body(
                timezone="America/Los_Angeles", amounts={"USD": {"review": 500, "salary_min": 900}}
            ),
            headers=h,
        )
    assert prefs.load(settings.data_dir) == start
    assert timeutil.zone_name() == start.timezone
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Txn)) == 0


def test_changing_the_zone_keeps_days_without_a_time_on_the_same_day(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    from munshi.domain import timeutil
    from munshi.platform.models import Observation

    h = login(client)
    body = {"date": "2026-10-14", "amount": "300", "description": "Market", "category": "Groceries"}
    assert client.post("/api/manual-transactions", json=body, headers=h).status_code == 201
    try:
        for zone in ("America/Los_Angeles", "Pacific/Auckland", "Asia/Kolkata"):
            put = client.put("/api/preferences", json=_prefs_body(timezone=zone), headers=h)
            assert put.status_code == 200, put.text
            with session_factory() as db:
                at = db.scalar(select(Observation.occurred_at))
                assert at is not None
                assert at.astimezone(timeutil.LOCAL).date() == date(2026, 10, 14), zone
            shown = client.get("/api/transactions").json()["items"][0]["date"]
            assert shown.startswith("2026-10-14"), (zone, shown)
    finally:
        timeutil.set_zone("Asia/Kolkata")


def test_one_account_number_in_two_currencies_is_two_accounts(
    session_factory: sessionmaker[Session],
) -> None:
    from munshi.domain.parsed import StatementResult
    from munshi.intake.statements import _register_account

    def result(currency: str) -> StatementResult:
        return StatementResult(
            institution="wisebank",
            parser="csv.statement",
            account_number="123456789012",
            holder_name=None,
            ifsc=None,
            period_start=None,
            period_end=None,
            opening_minor=None,
            closing_minor=None,
            generated_at=None,
            rows=[],
            currency=currency,
        )

    with session_factory() as db:
        me = Person(name="Me", relationship="self", bank_names=["ME"], suggested=False)
        db.add(me)
        db.flush()
        for code in ("USD", "EUR", "USD"):
            _register_account(db, me, result(code))
        accounts = list(db.scalars(select(Account).order_by(Account.id)))
        assert [(a.currency, a.account_number) for a in accounts] == [
            ("USD", "123456789012"),
            ("EUR", "123456789012"),
        ]
        assert [a.label for a in accounts] == ["WISEBANK ••9012 (USD)", "WISEBANK ••9012 (EUR)"]


def test_a_printed_day_with_no_time_keeps_its_day_in_any_zone(
    session_factory: sessionmaker[Session],
) -> None:
    from datetime import UTC, datetime

    from munshi.domain import timeutil
    from munshi.domain.parsed import ParsedTxn, ParseResult
    from munshi.ingest import alert_email
    from munshi.platform.models import Artifact, Observation

    received = datetime(2026, 10, 20, 8, 0, tzinfo=UTC)
    try:
        timeutil.set_zone("America/Los_Angeles")
        at, known = alert_email._printed_when("on 15-10-26", received)
        assert not known and at.astimezone(timeutil.LOCAL).date() == date(2026, 10, 15)
        txn = ParsedTxn(
            template="plugin.x",
            institution="plugin",
            direction="debit",
            amount_minor=500,
            occurred_at=at,
            time_known=False,
            status="success",
            rail="unknown",
        )
        with session_factory() as db:
            art = Artifact(
                source="gmail",
                external_id="m1",
                sender="alerts@bank.example",
                subject="s",
                received_at=received,
                sha256="x",
                body="b",
                status="new",
            )
            db.add(art)
            db.flush()
            intake._store_result(db, art, ParseResult("transaction", template="t", txn=txn), 1)
            db.flush()
            obs = db.scalars(select(Observation)).one()
            assert obs.extra["statement_date"] == "2026-10-15"
            for zone in ("Pacific/Auckland", "Asia/Kolkata", "America/Los_Angeles"):
                timeutil.set_zone(zone)
                intake.reanchor_days(db)
                assert obs.occurred_at.astimezone(timeutil.LOCAL).date() == date(2026, 10, 15)
    finally:
        timeutil.set_zone("Asia/Kolkata")


def test_the_mcp_server_follows_a_zone_change(
    session_factory: sessionmaker[Session], tmp_path, monkeypatch
) -> None:
    from munshi.domain import timeutil
    from munshi.mcp import server as mcp_server

    monkeypatch.setenv("MUNSHI_DATA_DIR", str(tmp_path))
    try:
        with mcp_server.use_factory(session_factory):
            for zone in ("Europe/Berlin", "America/Los_Angeles"):
                prefs.save(tmp_path, prefs.Preferences(timezone=zone))
                with mcp_server._db():
                    assert timeutil.zone_name() == zone
    finally:
        timeutil.set_zone("Asia/Kolkata")
