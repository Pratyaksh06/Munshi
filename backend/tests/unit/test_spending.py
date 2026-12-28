"""Spend analysis: periods, group → category → merchant hierarchy, trend, API and MCP."""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator
from datetime import date

import bank_samples as s
import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from munshi import intake
from munshi.domain.parsed import EmailMessage
from munshi.ledger import categories as cat
from munshi.ledger import pipeline
from munshi.ledger.spending import parse_period, spending
from munshi.mcp import server as mcp_server

_ids = itertools.count()


def feed(db: Session, *messages: EmailMessage) -> None:
    for m in messages:
        intake.ingest_email(
            db,
            source="test",
            external_id=f"sp{next(_ids)}",
            sender=m.sender,
            subject=m.subject,
            body=m.body,
            received_at=m.received_at,
        )
    pipeline.rebuild(db)
    db.commit()


SAMPLE = [
    # September
    s.upi_debit("200.00", "Tea Stall", "tea@upi", "910000000001", s.at("2026-09-10")),
    s.upi_debit("500.00", "ekart", "ekart@demo", "910000000002", s.at("2026-09-12")),
    # October
    s.card_online("1197.00", "PAY*Flipkart Internet", s.CARD_A, "920000000001", "9000.00",
                  s.at("2026-10-02", "13:27")),
    s.upi_debit("1213.00", "ekart", "ekart@demo", "910000000003", s.at("2026-10-03")),
    s.upi_debit("569.00", "MEESHO TECHNOLOGIES", "meesho@upi", "910000000004", s.at("2026-10-04")),
    s.upi_credit("242.00", "MEESHO TECHNOLOGIES", "910000000005", s.at("2026-10-05")),
    s.upi_debit("150.00", "MPD 1 SUNRISE FILLING STATION", "p@upi", "910000000006",
                s.at("2026-10-06")),
    s.upi_debit("120.00", "Tea Stall", "tea@upi", "910000000007", s.at("2026-10-07")),
    s.nach("2000.00", "FIN NSE Clearing Limited", "EXBK0000000000000009", s.at("2026-10-08")),
]  # fmt: skip


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        feed(session, *SAMPLE)
        yield session


def test_periods_and_their_neighbours() -> None:
    oct26 = parse_period("2026-10")
    assert (oct26.start, oct26.end, oct26.label) == (
        date(2026, 10, 1),
        date(2026, 10, 31),
        "October 2026",
    )
    assert parse_period("2026-01").previous().key == "2025-12"
    assert parse_period("2026-12").next().key == "2027-01"
    fy = parse_period("FY2026")  # the financial year is the calendar year
    assert (fy.kind, fy.start, fy.end, fy.key) == (
        "year",
        date(2026, 1, 1),
        date(2026, 12, 31),
        "2026",
    )
    assert fy.previous().key == "2025"
    assert parse_period("2026").previous().key == "2025"
    with pytest.raises(ValueError):
        parse_period("Oct 2026")
    with pytest.raises(ValueError):
        parse_period("2026-13")


def test_every_category_has_one_group() -> None:
    assert {c for _, cats in cat.SPEND_GROUPS for c in cats} == set(cat.EXPENSE_CATEGORIES)
    assert cat.spend_group("Something I made up") == "Other"


def test_month_breakdown_rolls_merchants_into_groups(db: Session) -> None:
    data = spending(db, parse_period("2026-10"))
    groups = {g["group"]: g for g in data["groups"]}
    ecommerce = groups["E-commerce"]
    (online,) = ecommerce["categories"]
    merchants = {m["merchant"]: m for m in online["merchants"]}
    # "PAY*Flipkart Internet" and "ekart" are one merchant; the Meesho refund nets off.
    assert merchants["Flipkart"]["amount"] == 1_197_00 + 1_213_00
    assert merchants["Flipkart"]["count"] == 2
    assert merchants["Meesho"]["amount"] == 569_00 - 242_00
    assert any(t["refund"] for t in merchants["Meesho"]["transactions"])
    assert ecommerce["previous"] == 500_00
    assert groups["Petrol & travel"]["amount"] == 150_00
    assert groups["Food & groceries"]["previous"] == 200_00
    assert data["total"] == 1_197_00 + 1_213_00 + 569_00 - 242_00 + 150_00 + 120_00
    assert data["previous_total"] == 700_00
    # Investments are money that left, not spending.
    assert data["not_spending"]["investments"] == 2_000_00
    assert "Mutual funds / SIP" not in json.dumps(data["groups"])


def test_trend_covers_twelve_months_ending_with_the_period(db: Session) -> None:
    trend = spending(db, parse_period("2026-10"))["trend"]
    assert trend["months"][-1] == "2026-10" and len(trend["months"]) == 12
    assert trend["totals"][-2:] == [700_00, 1_197_00 + 1_213_00 + 569_00 - 242_00 + 270_00]
    year = spending(db, parse_period("FY2026"))  # = calendar 2026
    assert year["trend"]["months"][0] == "2026-01"
    assert year["total"] == 700_00 + year["trend"]["totals"][9]


def test_spending_api(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        feed(session, *SAMPLE)
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    client.post("/api/auth/login", json=user)
    data = client.get("/api/spending?period=2026-10").json()
    assert data["period"]["label"] == "October 2026"
    assert data["previous_period"]["key"] == "2026-09"
    assert client.get("/api/spending?period=October").status_code == 422
    assert client.get("/api/spending").status_code == 200
    meta = client.get("/api/meta").json()
    assert meta["spend_groups"][1] == {"group": "E-commerce", "categories": ["Online shopping"]}


def test_spending_tool_reports_rupees(
    engine: Engine, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with session_factory() as session:
        feed(session, *SAMPLE)
    monkeypatch.setattr(mcp_server, "_engine", engine)
    data = json.loads(mcp_server.munshi_spending("2026-10"))
    assert data["previous_total"] == "700.00"
    assert data["trend"]["totals"][-2] == "700.00"
    assert data["not_spending"]["investments"] == "2000.00"
