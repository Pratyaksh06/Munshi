"""Statement PDFs of several layouts, read by their header labels. The layout below is
invented in the style of a typical Indian bank statement: two-line header labels,
right-aligned amounts, a wrapped narration, a second page without a header that repeats the
holder's name, page footers and a summary table."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
import statement_samples as ss
from sqlalchemy.orm import Session, sessionmaker

from munshi.ingest import pdf_statement
from munshi.ingest import statements as statement_parsers
from munshi.intake import cleanup as intake_cleanup
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.platform.models import Artifact, Person

Cell = ss.Cell
W_RIGHT, D_RIGHT, B_RIGHT = 416.0, 465.2, 525.2  # right edges of the amount labels


def right(text: str, edge: float, top: float) -> Cell:
    return Cell(text, edge - ss.CHAR_W * len(text), top)


def row(
    top: float, day: str, narration: str, ref: str, out: str, into: str, bal: str
) -> list[Cell]:
    cells = [Cell(day, 36, top), Cell(narration, 90, top), Cell(ref, 260, top), Cell(day, 330, top)]
    if out:
        cells.append(right(out, W_RIGHT, top))
    if into:
        cells.append(right(into, D_RIGHT, top))
    return [*cells, right(bal, B_RIGHT, top)]


def pages() -> list[list[Cell]]:
    first = [
        Cell("EXAMPLE BANK LTD", 36, 40),
        Cell("MRS ASHA VERMA", 36, 60),
        Cell("Account No : 00012345678901", 300, 60),
        Cell("IFSC : EXMP0000001", 300, 70),
        Cell("Statement From : 01/09/2026 To : 30/09/2026", 300, 80),
        # The header: labels wrap onto a second line.
        Cell("Date", 36, 200),
        Cell("Narration", 90, 200),
        Cell("Chq./Ref.No.", 260, 200),
        Cell("Value Dt", 330, 200),
        Cell("Withdrawal", 380, 200),
        Cell("Deposit", 440, 200),
        Cell("Closing", 500, 200),
        Cell("Amt.", 384, 209),
        Cell("Amt.", 444, 209),
        Cell("Balance", 500, 209),
        *row(
            225,
            "02/09/26",
            "UPI-FRESH SABJI-sabji@okexample-",
            "0000600000000001",
            "300.00",
            "",
            "9,700.00",
        ),
        Cell("SMPL0000001-600000000001-UPI", 90, 234),  # wrapped narration
        *row(
            243,
            "04/09/26",
            "IMPS-600000000002-ARJUN KUMAR",
            "0000600000000002",
            "",
            "50,000.00",
            "59,700.00",
        ),
        Cell("Page 1 of 2", 260, 800),
    ]
    second = [
        Cell("MRS ASHA VERMA", 36, 40),  # repeated above the rows, no header on this page
        *row(
            60,
            "09/09/26",
            "UPI-CORNER PHARMACY-ph@okexample",
            "0000600000000003",
            "1,200.00",
            "",
            "58,500.00",
        ),
        *row(
            69, "30/09/26", "CREDIT INTEREST CAPITALISED", "000000000005", "", "123.00", "58,623.00"
        ),
        Cell("STATEMENT SUMMARY :-", 36, 120),
        Cell("Opening Balance", 36, 130),
        Cell("Dr Count", 120, 130),
        Cell("Closing Bal", 450, 130),
        Cell("10,000.00", 36, 139),
        Cell("2", 120, 139),
        Cell("58,623.00", 450, 139),
        Cell("Page 2 of 2", 260, 800),
    ]
    return [first, second]


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


def test_reads_any_bank_by_its_header_labels() -> None:
    r = statement_parsers.parse(ss.to_layout(pages()))
    assert r.parser == "pdf.statement" and r.institution == "example"
    assert (r.account_number, r.holder_name) == ("00012345678901", "ASHA VERMA")
    assert (r.period_start, r.period_end) == (date(2026, 9, 1), date(2026, 9, 30))
    assert (r.opening_minor, r.closing_minor) == (10_000_00, 58_623_00)
    assert [(x.txn.direction, x.txn.amount_minor) for x in r.rows] == [
        ("debit", 300_00),
        ("credit", 50_000_00),
        ("debit", 1_200_00),
        ("credit", 123_00),
    ]
    assert r.unread_lines == []
    checks = intake_statements.checks(r, None)
    assert checks["balance_chain_ok"] and checks["totals_ok"]
    upi = r.rows[0]
    assert upi.description.endswith("SMPL0000001-600000000001-UPI")
    assert (upi.txn.rail, upi.txn.reference, upi.txn.counterparty_name) == (
        "upi",
        "600000000001",
        "FRESH SABJI",
    )
    assert upi.bank_ref == "0000600000000001"


def test_no_table_is_unsupported() -> None:
    blank = ss.to_layout([[Cell("Some letter from a bank", 36, 60)]])
    with pytest.raises(statement_parsers.UnsupportedStatement, match="No transactions table"):
        statement_parsers.parse(blank)


def test_upload_reread_and_trim(db: Session) -> None:
    mother = Person(name="Asha Verma", relationship="mother", bank_names=["ASHA VERMA"])
    db.add(mother)
    db.flush()
    statement, created = intake_statements.upload(
        db, data=ss.to_pdf(pages()), file_name="asha.pdf", person_id=mother.id
    )
    assert created and statement.rows == 4 and statement.checks["balance_chain_ok"]
    intake_statements.reparse(db, statement)
    assert statement.rows == 4
    pipeline.rebuild(db)
    db.commit()

    trimmed = pdf_statement.trim(ss.to_layout(pages()), date(2026, 9, 9))
    assert trimmed is not None and "FRESH SABJI" not in trimmed

    stats = intake_cleanup.delete_before(db, date(2026, 9, 9))
    assert stats["statements_trimmed"] == 1
    artifact = db.get(Artifact, statement.artifact_id)
    assert artifact is not None and statement_parsers.is_csv_body(artifact.body)
    after = statement_parsers.parse_stored(artifact.body)
    assert len(after.rows) == 2 and after.opening_minor == 59_700_00


def other_style() -> list[list[Cell]]:
    """Centred column labels over wide columns, one "Amount" column marked (Cr)/(Dr), the
    rupee sign lost from the labels ("Amount( )"), the holder's name after a "Name" label."""

    def line(top: float, day: str, tid: str, remarks: str, amount: str, bal: str) -> list[Cell]:
        return [
            Cell(day, 26, top),
            Cell(tid, 84, top),
            Cell(remarks, 155, top),
            right(amount, 486, top),
            right(bal, 560, top),
        ]

    return [
        [
            Cell("Name", 34, 60),
            Cell("MS ASHA VERMA", 157, 60),
            Cell("Account Number", 300, 60),
            Cell("900011112222333", 420, 60),
            Cell("IFSC", 300, 70),
            Cell("TSTB0000001", 420, 70),
            Cell("Statement Period", 34, 80),
            Cell("01-09-2026 to 30-09-2026", 157, 80),
            Cell("Date", 39, 100),
            Cell("Transaction Id", 76, 100),
            Cell("Remarks", 263, 100),
            Cell("Amount(", 438, 100),
            Cell(")", 482, 100),
            Cell("Balance(", 511, 100),
            Cell(")", 555, 100),
            *line(
                122,
                "02-09-2026",
                "T1000001",
                "IMPS/600000000002/ARJUN KUMAR VER/9000000000",
                "5000.00(Cr)",
                "6000.00(Cr)",
            ),
            *line(144, "10-09-2026", "W2000002", "AA0000001", "1500.00(Dr)", "4500.00(Cr)"),
            *line(
                166,
                "12-09-2026",
                "W3000003",
                "UPI/600000000004/DR/ EKART/ /ekart@mk",
                "300.00(Dr)",
                "4200.00(Cr)",
            ),
            *line(
                188,
                "14-09-2026",
                "S4000004",
                "UPI REVERSAL 600000000004",
                "300.00(Cr)",
                "4500.00(Cr)",
            ),
            *line(
                210,
                "20-09-2026",
                "A5000005",
                "TO RD 900011112222999",
                "2000.00(Dr)",
                "2500.00(Cr)",
            ),
            Cell("Page 1 of 1", 549, 800),
        ]
    ]


def test_centred_labels_and_amount_with_cr_dr() -> None:
    r = statement_parsers.parse(ss.to_layout(other_style()))
    assert (r.institution, r.holder_name, r.account_number) == (
        "tstb",
        "ASHA VERMA",
        "900011112222333",
    )
    assert (r.period_start, r.period_end) == (date(2026, 9, 1), date(2026, 9, 30))
    assert r.opening_minor == 1_000_00 and r.closing_minor == 2_500_00
    assert r.unread_lines == [] and intake_statements.checks(r, None)["balance_chain_ok"]
    imps, standing, upi, failed, deposit = r.rows
    assert (imps.txn.direction, imps.txn.rail, imps.txn.counterparty_name) == (
        "credit",
        "imps",
        "ARJUN KUMAR VER",
    )
    # A short remark far left of the centred "Remarks" label is still a remark.
    assert standing.description == "AA0000001" and standing.bank_ref == "W2000002"
    assert upi.txn.counterparty_name == "EKART"
    assert failed.txn.original_reference == "600000000004"
    assert deposit.txn.rail == "deposit"
