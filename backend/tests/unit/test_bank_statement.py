"""A bank's statement read by the generic reader alone, on synthetic layouts and a real PDF."""

from __future__ import annotations

from datetime import date

import pytest
import statement_samples as ss

from munshi.ingest import pdf_layout, statements
from munshi.intake.statements import checks


def parsed() -> statements.StatementResult:
    return statements.parse(ss.to_layout(ss.september()))


def test_reads_header_and_every_row_in_posting_order() -> None:
    r = parsed()
    assert (r.institution, r.parser) == ("example", "pdf.statement")  # named by the saved bank
    assert (r.account_number, r.holder_name, r.ifsc) == (ss.ACCOUNT, ss.HOLDER, "EXBK0000001")
    assert (r.period_start, r.period_end) == (date(2026, 9, 1), date(2026, 9, 30))
    assert r.opening_minor == ss.OPENING
    assert r.closing_minor == ss.OPENING + sum(row.amount for row in ss.SEPTEMBER)
    # The header prints "Withdrawal   (Dr.)": one column, so no amount is lost under "(Dr.)".
    assert [row.txn.amount_minor for row in r.rows] == [abs(x.amount) for x in ss.SEPTEMBER]
    assert [row.txn.direction for row in r.rows] == [
        "debit" if x.amount < 0 else "credit" for x in ss.SEPTEMBER
    ]
    assert r.unread_lines == []


def test_balance_column_agrees_with_every_row() -> None:
    c = checks(parsed(), None)
    assert c["balance_chain_ok"] and c["totals_ok"]
    assert c["mismatched_rows"] == []


def test_wrapped_descriptions_are_rejoined() -> None:
    descriptions = [row.description for row in parsed().rows]
    # a single over-long token is cut mid-word, and continues on the next page
    assert any(d.endswith("/Paymen") or d.endswith("/Payment for") for d in descriptions)
    assert any(d.startswith("CHRG:") and d.endswith("AUG-2026") for d in descriptions)


def test_layout_survives_storage_round_trip() -> None:
    layout = ss.to_layout(ss.september())
    assert pdf_layout.Layout.from_json(layout.to_json()) == layout


def test_generated_pdf_parses_like_its_layout() -> None:
    from_pdf = statements.parse(pdf_layout.extract(ss.to_pdf(ss.september())))
    from_layout = parsed()
    assert [
        (r.number, r.txn.amount_minor, r.txn.direction, r.txn.reference) for r in from_pdf.rows
    ] == [
        (r.number, r.txn.amount_minor, r.txn.direction, r.txn.reference) for r in from_layout.rows
    ]
    assert from_pdf.closing_minor == from_layout.closing_minor


def test_non_pdf_and_unknown_formats_are_refused() -> None:
    with pytest.raises(pdf_layout.PdfError):
        pdf_layout.extract(b"hello")
    other = ss.to_pdf([[ss.Cell("Some Other Bank statement", 36, 60)]])
    with pytest.raises(statements.UnsupportedStatement):
        statements.parse(pdf_layout.extract(other))


def test_page_without_a_table_header_is_still_read() -> None:
    cells = ss.september(rows_per_page=4, headerless=frozenset({1, 2}))
    r = statements.parse(ss.to_layout(cells))
    assert len(r.rows) == len(ss.SEPTEMBER)
    assert r.unread_lines == []
