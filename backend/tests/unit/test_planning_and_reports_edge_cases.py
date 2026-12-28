"""Edge cases: person payees, overlap-safe CSVs, tax year, CA pack, bank loans, budgets,
the cash cushion and backup warnings."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker
from test_csv_statement import SEPARATE_COLUMNS

from munshi import intake
from munshi.api.common import today
from munshi.api.deps import CSRF_HEADER
from munshi.intake import statements as intake_statements
from munshi.ledger import categories as cat
from munshi.ledger import reports
from munshi.ledger.loans import _months_to_clear
from munshi.ledger.spending import parse_period
from munshi.platform import backup
from munshi.platform.models import Person

USER = {"username": "me", "password": "correct horse battery"}


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def headers(client: TestClient) -> dict[str, str]:
    client.post("/api/auth/setup", json=USER | SETUP)
    return {CSRF_HEADER: client.post("/api/auth/login", json=USER).json()["csrf_token"]}


# ---------------------------------------------------------------- people vs shops


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Omkar Deshpande", True),
        ("Rohan Deshpande So", True),
        ("Kavya Kavya", True),
        ("Sai Medicine", False),  # a business word
        ("Laxmi Bazar", False),
        ("Example Payments Bank", False),
        ("Ramesh", False),  # one word: too little to say
        ("Store 24x7", False),
        ("", False),
        (None, False),
    ],
)
def test_looks_like_person(name: str | None, expected: bool) -> None:
    assert cat.looks_like_person(name) is expected


# ---------------------------------------------------------------- overlapping CSV uploads

LATER = """\
Example Bank Ltd
Account Name : MRS ASHA VERMA
Account No : 00012345678901
IFSC : EXMP0000001
Statement From : 20/09/26 To : 05/10/26

Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
********,********,********,********,********,********,********
20/09/26,ATW-416000XXXXXX1234-S1ANWB01-CITY,000000000004,20/09/26,"2,000.00",,"51,500.00"
30/09/26,CREDIT INTEREST CAPITALISED,000000000005,30/09/26,,123.00,"51,623.00"
02/10/26,UPI-CHAI-chai@okexample-SMPL0000001-600000000009-UPI,06000009,02/10/26,100.00,,"51,523.00"

STATEMENT SUMMARY :-
Opening Balance,Dr Count,Cr Count,Debits,Credits,Closing Bal
"53,500.00",2,1,"2,100.00","123.00","51,523.00"
"""


def test_overlapping_csv_keeps_only_new_days(db: Session) -> None:
    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    db.add(mother)
    db.flush()
    intake_statements.upload(
        db, data=SEPARATE_COLUMNS.encode(), file_name="sep.csv", person_id=mother.id
    )
    later, created = intake_statements.upload(
        db, data=LATER.encode(), file_name="later.csv", person_id=mother.id
    )
    assert created
    assert later.rows == 1  # only 2 Oct is new
    note = later.checks["overlap_trimmed"]
    assert note["covered_to"] == "2026-09-30" and note["rows_dropped"] == 2
    assert later.period_start == date(2026, 10, 1) or later.period_start == date(2026, 10, 2)
    assert later.checks["balance_chain_ok"]


def test_csv_fully_inside_earlier_statements_is_refused(db: Session) -> None:
    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    db.add(mother)
    db.flush()
    intake_statements.upload(
        db, data=SEPARATE_COLUMNS.encode(), file_name="sep.csv", person_id=mother.id
    )
    inside = LATER.replace("To : 05/10/26", "To : 30/09/26").replace(
        '02/10/26,UPI-CHAI-chai@okexample-SMPL0000001-600000000009-UPI,06000009,02/10/26,100.00,,"51,523.00"\n',
        "",
    )
    inside = inside.replace('"2,100.00","123.00","51,523.00"', '"2,000.00","123.00","51,623.00"')
    inside = inside.replace(",2,1,", ",1,1,")
    with pytest.raises(intake_statements.StatementError) as err:
        intake_statements.upload(
            db, data=inside.encode(), file_name="inside.csv", person_id=mother.id
        )
    assert err.value.code == "covered"


# ---------------------------------------------------------------- tax year


def test_tax_year_period() -> None:
    p = parse_period("TY2026")
    assert (p.start, p.end) == (date(2026, 4, 1), date(2027, 3, 31))
    assert "2026-27" in p.label
    assert parse_period("TY2026").previous().key == "TY2025"
    assert parse_period("TY2026").next().key == "TY2027"
    assert parse_period("FY2026").start == date(2026, 1, 1)  # old links still mean Jan-Dec


def test_ca_pack_is_a_zip_of_csv_files(client: TestClient) -> None:
    h = headers(client)
    r = client.get("/api/export/ca-pack.zip", params={"tax_year": 2026}, headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "ca-pack-2026-27/README.txt" in names
    assert "ca-pack-2026-27/1_income_by_head.csv" in names
    assert "ca-pack-2026-27/9_statement_checks.csv" in names
    assert client.get("/api/export/ca-pack.zip", params={"tax_year": 1}).status_code == 422


# ---------------------------------------------------------------- bank loans and net worth


def test_months_to_clear() -> None:
    assert _months_to_clear(100_000_00, None, 10_000_00) == 10
    assert _months_to_clear(0, 900, 10_000_00) == 0
    assert _months_to_clear(100_000_00, 900, None) is None
    assert _months_to_clear(100_000_00, 1200, 500_00) is None  # never beats the interest
    with_interest = _months_to_clear(100_000_00, 1200, 10_000_00)
    assert with_interest is not None and 10 < with_interest < 13


def test_bank_loan_counts_as_what_you_owe(client: TestClient) -> None:
    h = headers(client)
    body = {
        "name": "Education loan",
        "lender": "Sample Bank",
        "outstanding": 300_000_00,
        "as_of": (today() - timedelta(days=30)).isoformat(),
        "rate_percent": 9.0,
        "emi": 10_000_00,
    }
    r = client.post("/api/loan-accounts", json=body, headers=h)
    assert r.status_code == 201, r.text
    loan = r.json()["items"][0]
    assert loan["amount"] > 300_000_00  # about a month of interest has accrued
    assert loan["loan"]["estimate"] and loan["loan"]["months_left"] > 30
    assets = client.get("/api/assets").json()
    owed = next(b for b in assets["buckets"] if b["id"] == "loans")
    assert owed["total"] == loan["amount"] and assets["total_liabilities"] == loan["amount"]
    assert client.delete(f"/api/loan-accounts/{loan['id']}", headers=h).status_code == 204
    assert client.get("/api/assets").json()["total_liabilities"] == 0


def test_net_worth_reports_unverified_money_and_cushion(client: TestClient) -> None:
    headers(client)
    d = client.get("/api/assets").json()
    assert d["unverified"] == [] and d["unverified_total"] == 0
    assert set(d["cushion"]) >= {"monthly_need", "months_own", "months_with_family", "basis"}


# ---------------------------------------------------------------- budgets


def test_budget_set_progress_and_remove(client: TestClient) -> None:
    h = headers(client)
    assert (
        client.put("/api/budgets", json={"category": "Nope", "limit": 100}, headers=h).status_code
        == 422
    )
    r = client.put("/api/budgets", json={"category": "Groceries", "limit": 5_000_00}, headers=h)
    assert r.status_code == 200
    row = r.json()["items"][0]
    assert row["category"] == "Groceries" and row["spent"] == 0 and row["status"] == "ok"
    # Setting it again changes the limit, not the count.
    r = client.put("/api/budgets", json={"category": "Groceries", "limit": 6_000_00}, headers=h)
    assert len(r.json()["items"]) == 1 and r.json()["items"][0]["limit"] == 6_000_00
    assert client.delete(f"/api/budgets/{row['id']}", headers=h).status_code == 204
    assert client.get("/api/budgets").json()["items"] == []


# ---------------------------------------------------------------- headline figures


def test_uncategorized_is_called_out_not_crowned_top(db: Session) -> None:
    t = reports.Totals(
        income=100_000_00,
        expenses=10_000_00,
        by_category={"Uncategorized": 6_000_00, "Groceries": 4_000_00},
    )
    out = reports.insights(db, date(2026, 12, 1), date(2026, 12, 21), t, reports.Totals())
    kinds = {i["kind"]: i for i in out}
    assert "60%" in kinds["uncategorized"]["title"]
    assert "Groceries" in kinds["top"]["title"]  # the biggest KNOWN category


def test_savings_insight_does_not_count_family_money_as_saved(db: Session) -> None:
    t = reports.Totals(
        income=100_000_00,
        expenses=20_000_00,
        investments=10_000_00,
        family_out=50_000_00,
        family_in=10_000_00,
        by_category={"Groceries": 20_000_00},
    )
    out = reports.insights(db, date(2026, 12, 1), date(2026, 12, 21), t, reports.Totals())
    item = next(i for i in out if i["kind"] == "savings_rate")
    assert item["title"].startswith("10% of your income went into investments")
    assert "net to family" in item["detail"] and "not counted as saved" in item["detail"]
    assert t.invested_rate == pytest.approx(0.10)


# ---------------------------------------------------------------- backups


def test_missing_daily_backups_and_offsite_marker(tmp_path: Path) -> None:
    for day in ("20261208", "20261210", "20261211", "20261217"):
        (tmp_path / f"munshi-{day}.lean").write_bytes(b"x")
    missing = backup.missing_daily_backups(tmp_path, date(2026, 12, 18))
    assert date(2026, 12, 9) in missing and date(2026, 12, 12) in missing
    assert date(2026, 12, 10) not in missing and date(2026, 12, 7) not in missing  # before 1st
    assert backup.missing_daily_backups(tmp_path / "empty-nowhere", date(2026, 12, 18)) == []
    assert backup.last_offsite(tmp_path) is None
    # Same disk as itself: never counts as off-disk.
    assert backup.record_offsite(tmp_path, tmp_path) is False
    assert backup.last_offsite(tmp_path) is None


def test_freshness_warns_when_nothing_has_ever_left_the_disk(client: TestClient) -> None:
    headers(client)
    warnings = client.get("/api/system/freshness").json()["warnings"]
    assert any("off this disk" in w for w in warnings)
    assert any("No bank alert" in w for w in warnings)


def test_pipeline_import_is_used() -> None:
    assert intake.IngestOutcome  # keeps the import honest for static checkers
