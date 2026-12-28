"""Bank statement parsers: pick the one that recognises the layout.

A statement is stored as JSON that a parser can read again later: a PDF's positioned words
(``pdf_layout.Layout``), or a CSV's text as ``{"version": 1, "csv": ...}``.
"""

from __future__ import annotations

import json

from munshi.domain.layout import Layout
from munshi.domain.parsed import StatementResult
from munshi.ingest import csv_statement, pdf_statement
from munshi.sources import registry

# Bump when any statement parser changes what it extracts: stored statements are re-read at
# startup. v2: pages without a table header; balances below zero. v3: ATM, RD/FD, IMPS with
# remarks, internal transfers. v4: charge rows marked as charges. v5: neobank-app rows
# carry no counterparty (the app name is not a person). v6: "RD/FD BOOKED" rows are deposits.
# v7: other banks' PDFs: columns from the rows' own extents (centred labels).
# v8: a header like "Withdrawal (Dr.)" printed wide is one column; holder name beside "Account No".
PARSER_VERSION = 8

SUPPORTED_BANKS = [
    "PDF or CSV statements from any bank whose transactions table has a header row (date, "
    "description, withdrawal/deposit or amount, balance)",
    "A bank with its own source file is read with that file's rules",
]


class UnsupportedStatement(Exception):
    pass


def parse(layout: Layout, currency: str = "INR") -> StatementResult:
    """Read a PDF statement. A bank with its own reader says what currency it is in; for the
    generic reader ``currency`` is what the user said the statement is in."""
    for source in registry.statement_sources():
        if source.detects_pdf(layout):
            return source.parse_pdf(layout)
    try:
        return pdf_statement.parse(layout, currency=currency)
    except pdf_statement.PdfTableError as exc:
        raise UnsupportedStatement(str(exc)) from exc


def parse_csv(text: str, currency: str = "INR") -> StatementResult:
    for source in registry.statement_sources():
        if source.detects_csv(text):
            return source.parse_csv(text)
    try:
        return csv_statement.parse(text, currency=currency)
    except csv_statement.CsvError as exc:
        raise UnsupportedStatement(str(exc)) from exc


def csv_body(text: str) -> str:
    return json.dumps({"version": 1, "csv": text}, ensure_ascii=False, separators=(",", ":"))


def is_csv_body(body: str) -> bool:
    return body.startswith('{"version":1,"csv":')


def csv_text(body: str) -> str:
    return str(json.loads(body)["csv"])


def parse_stored(body: str, currency: str = "INR") -> StatementResult:
    """Read a stored statement (PDF layout or CSV text) with the current parsers."""
    if is_csv_body(body):
        return parse_csv(csv_text(body), currency)
    return parse(Layout.from_json(body), currency)
