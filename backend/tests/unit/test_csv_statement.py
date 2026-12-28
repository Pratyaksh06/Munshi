"""CSV bank statements: columns found by name, any order, balances checked, and the upload,
re-read and trim paths. Every sample is made up (placeholder names, numbers and references)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from conftest import SETUP
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from munshi.api.deps import CSRF_HEADER
from munshi.ingest import csv_statement
from munshi.ingest import statements as statement_parsers
from munshi.intake import cleanup as intake_cleanup
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline, reports
from munshi.ledger import statements as stm
from munshi.platform.models import Artifact, Person, Txn

# Separate withdrawal and deposit columns, oldest first, a line of asterisks under the
# header and a summary table at the end.
SEPARATE_COLUMNS = """\
Example Bank Ltd
Account Name : MRS ASHA VERMA
Account No : 00012345678901
IFSC : EXMP0000001
Statement From : 01/09/26 To : 30/09/26

Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
********,********,********,********,********,********,********
02/09/26,UPI-FRESH SABJI-sabji@okexample-SMPL0000001-600000000001-UPI,0000600000000001,02/09/26,300.00,,"9,700.00"
04/09/26,IMPS-600000000002-ARJUN KUMAR VERMA-SMPL-XXXXXXXX1111-family,0000600000000002,04/09/26,,"50,000.00","59,700.00"
09/09/26,UPI-CORNER PHARMACY-pharma@okexample-DEMO0000001-600000000003-UPI,0000600000000003,09/09/26,"1,200.00",,"58,500.00"
15/09/26,NEFT DR-SMPL0000001-RAVI KUMAR-NETBANK-EXMPN52026091500000001,N000000000001,15/09/26,"5,000.00",,"53,500.00"
20/09/26,ATW-416000XXXXXX1234-S1ANWB01-CITY,000000000004,20/09/26,"2,000.00",,"51,500.00"
30/09/26,CREDIT INTEREST CAPITALISED,000000000005,30/09/26,,123.00,"51,623.00"

STATEMENT SUMMARY :-
Opening Balance,Dr Count,Cr Count,Debits,Credits,Closing Bal
"10,000.00",4,2,"8,500.00","50,123.00","51,623.00"
"""

# One amount column with Dr/Cr, a second Dr/Cr for the balance, newest first.
AMOUNT_AND_DRCR = """\
Example Bank - Account Statement
Account No.,9000002222
Sl. No.,Transaction Date,Value Date,Description,Chq / Ref No.,Amount,Dr / Cr,Balance,Dr / Cr
3,05-09-2026,05-09-2026,UPI/Tea Stall/SMPL/800000000003/UPI,UPI-800000000003,120.00,DR,880.00,CR
2,03-09-2026,03-09-2026,Recd:IMPS/800000000002/ASHA VERMA/TSTB/X1234/IMPS,800000000002,500.00,CR,"1,000.00",CR
1,01-09-2026,01-09-2026,UPI/Grocer/SMPL/800000000001/UPI,UPI-800000000001,700.00,DR,500.00,CR
"""

# A signed amount column only (minus = money out) and an opening balance row.
SIGNED_AMOUNT = """\
Txn Date;Description;Amount;Balance
01 Sep 2026;OPENING BALANCE;;2000.00
04 Sep 2026;UPI/DR/600000000010/BOOK SHOP/SMPL/books@okexample/UPI;-250.50;1749.50
06 Sep 2026;BY TRANSFER-NEFT*EXMP0000001*N260000000020*EXAMPLE TECH;1000.00;2749.50
"""


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def test_separate_withdrawal_and_deposit_columns() -> None:
    r = csv_statement.parse(SEPARATE_COLUMNS)
    assert r.institution == "example"
    assert r.account_number == "00012345678901"
    assert r.holder_name == "ASHA VERMA"
    assert (r.period_start, r.period_end) == (date(2026, 9, 1), date(2026, 9, 30))
    assert (r.opening_minor, r.closing_minor) == (10_000_00, 51_623_00)
    assert [x.txn.direction for x in r.rows] == [
        "debit",
        "credit",
        "debit",
        "debit",
        "debit",
        "credit",
    ]
    assert r.unread_lines == []
    checks = intake_statements.checks(r, None)
    assert checks["balance_chain_ok"] and checks["totals_ok"]

    upi, imps, _, neft, atm, interest = r.rows
    assert (upi.txn.rail, upi.txn.reference, upi.txn.counterparty_name) == (
        "upi",
        "600000000001",
        "FRESH SABJI",
    )
    assert upi.txn.counterparty_vpa == "sabji@okexample"
    assert (imps.txn.rail, imps.txn.counterparty_name) == ("imps", "ARJUN KUMAR VERMA")
    assert (neft.txn.rail, neft.txn.reference) == ("neft", "EXMPN52026091500000001")
    assert neft.txn.counterparty_name == "RAVI KUMAR"
    assert atm.txn.rail == "atm"
    assert interest.txn.counterparty_name == "Interest"


def test_amount_with_dr_cr_newest_first() -> None:
    r = csv_statement.parse(AMOUNT_AND_DRCR)
    assert r.institution == "example"  # a saved bank, named above the table
    assert [x.number for x in r.rows] == [1, 2, 3]  # oldest first
    assert [x.txn.direction for x in r.rows] == ["debit", "credit", "debit"]
    assert r.opening_minor == 1_200_00 and r.closing_minor == 880_00
    assert intake_statements.checks(r, None)["balance_chain_ok"]
    # The reference in a narration is what matches the row to its alert.
    assert r.rows[0].txn.template == "example.statement"
    assert r.rows[2].txn.reference == "800000000003"


def test_signed_amount_and_opening_row() -> None:
    r = csv_statement.parse(SIGNED_AMOUNT)
    assert r.opening_minor == 2_000_00
    assert [(x.txn.direction, x.txn.amount_minor) for x in r.rows] == [
        ("debit", 250_50),
        ("credit", 1_000_00),
    ]
    assert r.rows[0].txn.counterparty_name == "BOOK SHOP"
    assert r.rows[1].txn.rail == "neft"
    assert intake_statements.checks(r, None)["totals_ok"]


def test_unsigned_amounts_take_their_direction_from_the_balance() -> None:
    text = "Date,Particulars,Amount,Balance\n01/09/2026,Opening Balance,,100.00\n"
    text += "02/09/2026,Shop,40.00,60.00\n03/09/2026,Salary,500.00,560.00\n"
    r = csv_statement.parse(text)
    assert [x.txn.direction for x in r.rows] == ["debit", "credit"]


def test_text_encodings_and_rejections() -> None:
    utf16 = "Date\tNarration\tDebit\tCredit\tBalance\n01/09/2026\tShop\t10.00\t\t90.00\n"
    r = csv_statement.parse(csv_statement.decode(utf16.encode("utf-16")))
    assert r.rows[0].txn.amount_minor == 10_00
    with pytest.raises(csv_statement.CsvError):
        csv_statement.decode(b"\x00\x01binary")
    with pytest.raises(csv_statement.CsvError, match="header"):
        csv_statement.parse("just,some,words\n1,2,3\n")


def test_upload_family_csv_and_reread(db: Session) -> None:
    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    db.add(mother)
    db.flush()
    statement, created = intake_statements.upload(
        db, data=SEPARATE_COLUMNS.encode(), file_name="asha.csv", person_id=mother.id
    )
    pipeline.rebuild(db)
    db.commit()
    assert created and statement.rows == 6 and statement.institution == "example"
    assert statement.checks["balance_chain_ok"] and statement.checks["holder_name_matches"]
    detail = stm.detail(db, statement)
    assert not detail["is_own"]
    # Cash she withdrew counts as her spending; the deposit from the user does not.
    assert detail["family_view"]["spending"] == 300_00 + 1_200_00 + 5_000_00 + 2_000_00
    # A family statement never becomes the user's transactions.
    assert db.scalars(select(Txn)).first() is None
    assert reports.summary(db, date(2026, 9, 1), date(2026, 9, 30))["totals"]["expenses"] == 0

    # Same file again: recognised; re-reading the stored text gives the same rows.
    assert not intake_statements.upload(
        db, data=SEPARATE_COLUMNS.encode(), file_name="asha.csv", person_id=mother.id
    )[1]
    intake_statements.reparse(db, statement)
    assert statement.rows == 6


def test_own_csv_becomes_transactions(db: Session) -> None:
    me = pipeline.self_person(db)
    intake_statements.upload(
        db, data=AMOUNT_AND_DRCR.encode(), file_name="mine.csv", person_id=me.id
    )
    pipeline.rebuild(db)
    assert len(list(db.scalars(select(Txn)))) == 3


def test_trim_rewrites_without_earlier_rows(db: Session) -> None:
    trimmed = csv_statement.trim(SEPARATE_COLUMNS, date(2026, 9, 9))
    assert "FRESH SABJI" not in trimmed and "ARJUN" not in trimmed
    r = csv_statement.parse(trimmed)
    assert len(r.rows) == 4 and r.period_start == date(2026, 9, 9)
    assert r.opening_minor == 59_700_00 and r.closing_minor == 51_623_00
    assert r.institution == "example" and r.account_number == "00012345678901"
    assert intake_statements.checks(r, None)["balance_chain_ok"]
    assert csv_statement.trim(SEPARATE_COLUMNS, date(2026, 8, 1)) == SEPARATE_COLUMNS

    me = pipeline.self_person(db)
    statement, _ = intake_statements.upload(
        db, data=SEPARATE_COLUMNS.encode(), file_name="mine.csv", person_id=me.id
    )
    db.commit()
    stats = intake_cleanup.delete_before(db, date(2026, 9, 9))
    assert stats["statements_trimmed"] == 1
    artifact = db.get(Artifact, statement.artifact_id)
    assert artifact is not None and "FRESH SABJI" not in artifact.body
    assert statement_parsers.parse_stored(artifact.body).opening_minor == 59_700_00


def test_csv_upload_api(client: TestClient) -> None:
    user = {"username": "me", "password": "correct horse battery"}
    client.post("/api/auth/setup", json=user | SETUP)
    csrf = client.post("/api/auth/login", json=user).json()["csrf_token"]
    me = next(
        p for p in client.get("/api/statements").json()["people"] if p["relationship"] == "self"
    )
    resp = client.post(
        f"/api/statements?person_id={me['id']}&file_name=sep.csv",
        content=AMOUNT_AND_DRCR.encode(),
        headers={CSRF_HEADER: csrf, "Content-Type": "text/csv"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["rows"] == 3
    bad = client.post(
        f"/api/statements?person_id={me['id']}&file_name=x.csv",
        content=b"nothing,useful\n",
        headers={CSRF_HEADER: csrf, "Content-Type": "text/csv"},
    )
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "unsupported"


# A bank's own CSV export: holder alone on a line, posting times, Excel-rounded card refs
# and RD/FD bookings.
BANK_EXPORT = """\
,,Account Statement,,,,,,
Asha Verma,,,,,,,,
Example Bank,,,,,,,,
"VIL. EXAMPLE, POST EXAMPLE",,,,Cust. Reln. No.,100000001,,,
EXAMPLE DIST,,,,Account No.,90000033,,,
,,,,Period,From 01/09/2026 To 30/09/2026,,,
,,,,IFSC,EXBK0000001,,,
,,,,,,,,
Sl. No.,Transaction Date,Value Date,Description,Chq /Ref No.,Amount,Dr / Cr,Balance,Dr / Cr
1,01-09-2026 15:08,01-09-2026,APP/600000000101,,"5,000.00",CR,"5,000.00",CR
2,02-09-2026 10:00,02-09-2026,PCD/9999/EXAMPLE SHOP/MUMBAI020926/10:00,6.11316E+11,499,DR,"4,501.00",CR
3,03-09-2026 00:10,03-09-2026,RD BOOKED/0000000101/ASHA VERMA,,"2,000.00",DR,"2,501.00",CR
4,04-09-2026 02:10,04-09-2026,App:From Acct 0000000033 to RD 0000000101,,"1,000.00",DR,"1,501.00",CR
Closing Balance,"as on 30/09/2026 INR 1,501.00",,,,,,,
,,,,,,,,
Important Note:,,,,,,,,
"""


def test_a_bank_export(db: Session) -> None:
    r = csv_statement.parse(BANK_EXPORT)
    assert (r.institution, r.account_number, r.holder_name) == ("example", "90000033", "Asha Verma")
    assert (r.opening_minor, r.closing_minor) == (0, 1_501_00)
    assert r.unread_lines == [] and intake_statements.checks(r, None)["balance_chain_ok"]
    assert r.rows[1].bank_ref is None  # "6.11316E+11" is not the real reference
    assert [x.txn.rail for x in r.rows[2:]] == ["deposit", "deposit"]

    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    db.add(mother)
    db.flush()
    statement, _ = intake_statements.upload(
        db, data=BANK_EXPORT.encode(), file_name="asha.csv", person_id=mother.id
    )
    view = stm.detail(db, statement)["family_view"]
    # Only the shop counts: RD bookings are not spending.
    assert view["spending"] == 499_00
