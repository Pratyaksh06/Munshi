"""Bank statement PDFs from any bank, read by the column names in the table header.

A bank whose source reads its PDFs itself (``StatementSource.parse_pdf``) is read by that source.
For every other bank the transactions
table is found the way the CSV reader finds it: the header line whose labels name a date column
and withdrawal/deposit (or amount) columns ("Narration", "Withdrawal Amt.", "Balance", ...).
Words below it are put in the column they sit under, which turns the PDF into the same rows of
cells a CSV gives, and ``csv_statement.read_table`` does the rest (balances, directions,
descriptions). Scanned statements (pictures of pages) have no words and can't be read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from munshi.domain.layout import Layout, Word
from munshi.domain.parsed import StatementResult
from munshi.ingest import csv_statement

PARSER = "pdf.statement"
# Words closer than this (points) on a header line belong to the same label.
_LABEL_GAP = 6.0
_MAX_HEADER_LINES = 3
_AMOUNT_ROLES = {"debit", "credit", "amount", "balance"}


class PdfTableError(Exception):
    """No transactions table was found; the message is safe to show the user."""


@dataclass
class _Cell:
    text: str
    x0: float
    x1: float


def _cells(line: list[Word]) -> list[_Cell]:
    out: list[_Cell] = []
    for w in line:
        # A bare bracket ("Amount( )": the rupee sign didn't come through) joins its label.
        if out and (w.x0 - out[-1].x1 <= _LABEL_GAP or not re.search(r"\w", w.text)):
            out[-1] = _Cell(f"{out[-1].text} {w.text}", out[-1].x0, max(out[-1].x1, w.x1))
        else:
            out.append(_Cell(w.text, w.x0, w.x1))
    return out


def _labels(line: list[Word]) -> list[_Cell]:
    """A header line's labels. A bracketed note ("Withdrawal   (Dr.)") belongs to the label
    before it however far it sits: alone it would read as a second column of the same kind,
    and the amounts that fell under it would be lost."""
    out: list[_Cell] = []
    for c in _cells(line):
        if out and re.fullmatch(r"\(.*\)", c.text):
            out[-1] = _Cell(f"{out[-1].text} {c.text}", out[-1].x0, max(out[-1].x1, c.x1))
        else:
            out.append(c)
    return out


def _merge(upper: list[_Cell], lower: list[_Cell]) -> list[_Cell]:
    """Two header lines as one: a label on the lower line joins the one above it."""
    out = list(upper)
    for c in lower:
        i = next((i for i, x in enumerate(out) if c.x0 < x.x1 + 2 and c.x1 > x.x0 - 2), None)
        if i is None:
            out.append(c)
        else:
            x = out[i]
            out[i] = _Cell(f"{x.text} {c.text}", min(x.x0, c.x0), max(x.x1, c.x1))
    return sorted(out, key=lambda c: c.x0)


def _texts(cells: list[_Cell]) -> list[str]:
    return [c.text for c in cells]


def _find_header(lines: list[list[Word]]) -> tuple[int, int, list[_Cell]] | None:
    """(first line, number of lines, labels) of the table header on a page. A header on one
    line wins over one assembled from several, so details printed above the table never get
    merged into it."""
    for size in range(1, _MAX_HEADER_LINES + 1):
        for i in range(len(lines) - size + 1):
            cells = _labels(lines[i])
            for extra in lines[i + 1 : i + size]:
                cells = _merge(cells, _labels(extra))
            if csv_statement._header(_texts(cells)) is None:
                continue
            k = size
            # Labels wrapped onto further lines ("Withdrawal" / "Amt. (INR)") carry no digits.
            while (
                k < _MAX_HEADER_LINES
                and i + k < len(lines)
                and not any(ch.isdigit() for w in lines[i + k] for ch in w.text)
            ):
                cells = _merge(cells, _labels(lines[i + k]))
                k += 1
            return i, k, cells
    return None


# An amount as statements print it: 1,234.56 / 1234.56(Cr) / -12.00 Dr.
_MONEY = re.compile(r"^[-+]?(?:₹|Rs\.?|INR)?[\d,]*\d\.\d{1,2}(?:\(?(?:Cr|Dr)\.?\)?)?$", re.I)


def _extents(lines: list[list[Word]], cells: list[_Cell]) -> list[_Cell]:
    """Where each column's text really lies. A label may be centred over a wide column
    ("Remarks" over descriptions that start far to its left), so rows that fill every column
    show each column's true left and right edges; columns no such row shows keep their label's
    span."""
    spans: list[_Cell] = list(cells)
    seen = [False] * len(cells)
    for line in lines:
        chunks = _cells(line)
        if len(chunks) != len(cells) or not any(
            csv_statement.parse_date(c.text) for c in chunks[:2]
        ):
            continue
        for i, chunk in enumerate(chunks):
            s = spans[i]
            spans[i] = (
                _Cell(s.text, min(s.x0, chunk.x0), max(s.x1, chunk.x1))
                if seen[i]
                else _Cell(s.text, chunk.x0, chunk.x1)
            )
            seen[i] = True
    return spans


def _split(line: list[Word], cells: list[_Cell], spans: list[_Cell]) -> list[str]:
    """The line's text in the column each piece belongs to: the column whose extent it
    overlaps most, else the nearest. Pieces are runs of words with no column gap between them,
    and an amount only ever goes to an amount column (withdrawal, deposit, amount, balance),
    other text never does, so a long description can't spill into one."""
    amount_cols = {i for i, c in enumerate(cells) if csv_statement._role(c.text) in _AMOUNT_ROLES}
    parts: list[list[str]] = [[] for _ in cells]
    for chunk in _cells(line):
        money = bool(_MONEY.match(chunk.text))
        allowed = [i for i in range(len(cells)) if (i in amount_cols) == money] or list(
            range(len(cells))
        )

        def distance(i: int, c: _Cell = chunk) -> tuple[int, float]:
            s = spans[i]
            overlap = min(c.x1, s.x1) - max(c.x0, s.x0)
            return (0, -overlap) if overlap > 0 else (1, -overlap)

        parts[min(allowed, key=distance)].append(chunk.text)
    return [" ".join(p) for p in parts]


def to_table(layout: Layout) -> tuple[list[list[str]], list[str], list[list[str]]]:
    """(lines above and around the table, header labels, rows of cells) of a statement PDF."""
    above: list[list[str]] = []
    body: list[list[str]] = []
    header: list[str] | None = None
    first: dict[str, int] = {}
    cells: list[_Cell] = []
    for page in range(len(layout.pages)):
        lines = layout.lines(page)
        found = _find_header(lines)
        if found is not None:
            at, size, cells = found
            if header is None:
                header = _texts(cells)
                first = csv_statement._header(header) or {}
                above += [_texts(_cells(line)) for line in lines[:at]]
            lines = lines[at + size :]  # later pages repeat the name/address above the table
        elif header is None:
            above += [_texts(_cells(line)) for line in lines]
            continue
        roles = csv_statement._header(_texts(cells)) or {}
        spans = _extents(lines, cells)
        previous_bottom: float | None = None
        in_rows = found is not None
        for line in lines:
            parts = _split(line, cells, spans)
            row = [""] * len(header)
            for role, i in roles.items():
                if role in first:
                    row[first[role]] = parts[i]
            dated = csv_statement.parse_date(row[first["date"]]) is not None
            if not (in_rows or dated):
                # A page without a header repeats the name and address above its rows.
                above.append(_texts(_cells(line)))
                continue
            in_rows = True
            top = min(w.top for w in line)
            height = max(w.bottom - w.top for w in line)
            # A line well below the last one is not a wrapped description: a footer, a page
            # number, a summary. Keep it for the account details and balances only.
            detached = previous_bottom is not None and top - previous_bottom > 1.2 * height
            if dated or not detached:
                body.append(row)
                previous_bottom = max(w.bottom for w in line)
            else:
                above.append(_texts(_cells(line)))
    if header is None:
        raise PdfTableError(
            "No transactions table was found in this PDF (a header row with a date column and "
            "withdrawal/deposit or amount columns). If it is a scanned copy, download the "
            "statement again as a PDF or CSV from net banking."
        )
    return above, header, body


def detects(layout: Layout) -> bool:
    try:
        _, header, body = to_table(layout)
    except PdfTableError:
        return False
    date_at = (csv_statement._header(header) or {})["date"]
    return any(csv_statement.parse_date(row[date_at]) for row in body)


def parse(layout: Layout, start: date | None = None, currency: str = "INR") -> StatementResult:
    above, header, body = to_table(layout)
    return csv_statement.read_table(above, header, body, start, parser=PARSER, currency=currency)


def trim(layout: Layout, cut: date, currency: str = "INR") -> str | None:
    """The statement from ``cut`` onwards as CSV text (``csv_statement.rewrite``): a PDF's
    words can't be cut cleanly without knowing its layout, so it is stored as CSV from then on.
    None if nothing is earlier. Raises ``TrimError`` unless the result reads back the same."""
    rows = parse(layout, currency=currency).rows
    if not any(date.fromisoformat(r.txn.extra["statement_date"]) < cut for r in rows):
        return None
    return csv_statement.rewrite(parse(layout, cut, currency))
