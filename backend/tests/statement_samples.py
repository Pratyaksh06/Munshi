"""Synthetic Example Bank account statements, as positioned text and as real (tiny) PDFs.

A made-up statement layout: newest row first, wrapped descriptions,
right-hand amount columns. All names, numbers and amounts are invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from munshi.ingest.pdf_layout import Layout, Word

ACCOUNT = "9000001111"  # last4 matches bank_samples.ACCT
HOLDER = "Arjun Kumar Verma"
PAGE_W, PAGE_H = 595.0, 842.0
CHAR_W = 3.6  # rough Helvetica 7pt advance; only used to fake word widths
SPACE_W = 1.9

# Column x positions (left edge of the text) as on the real statement.
X_NO, X_DATE, X_DESC, X_REF, X_DEBIT, X_CREDIT, X_BAL = (
    39.0,
    73.1,
    119.2,
    274.7,
    380.0,
    448.0,
    515.0,
)
HEADER = [
    ("#", 44.0),
    ("Date", 75.2),
    ("Description", 124.2),
    ("Chq/Ref.", 279.7),
    ("No.", 314.1),
    ("Withdrawal", 354.9),
    ("(Dr.)", 399.8),
    ("Deposit", 428.9),
    ("(Cr.)", 459.6),
    ("Balance", 497.9),
]


@dataclass
class Row:
    day: date
    description: str  # "\n" marks where the bank wraps the text
    amount: int  # paise; negative = withdrawal
    ref: str | None = None


@dataclass
class Cell:
    text: str
    x: float
    top: float


def inr(minor: int) -> str:
    """Indian digit grouping: 123456789 -> '12,34,567.89'."""
    rupees, paise = divmod(abs(minor), 100)
    s = str(rupees)
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail]) + f".{paise:02d}"


def statement_cells(
    rows: list[Row],
    *,
    opening: int,
    start: date,
    end: date,
    account: str = ACCOUNT,
    holder: str = HOLDER,
    generated: str = "30 Sep 2026, 21:00",
    rows_per_page: int = 6,
    headerless: frozenset[int] = frozenset(),
) -> list[list[Cell]]:
    """Pages of positioned text. ``rows`` are given oldest first; the statement lists newest
    first, numbering from 1, with running balances (printed without a minus sign, as some
    banks do). Pages in ``headerless`` omit the table header, as some real pages do."""
    balances = []
    running = opening
    for r in rows:
        running += r.amount
        balances.append(running)
    closing = running
    numbered = list(reversed(list(zip(rows, balances, strict=True))))
    period = f"{start:%d %b %Y} - {end:%d %b %Y}"
    pages: list[list[Cell]] = []
    chunks = [numbered[i : i + rows_per_page] for i in range(0, len(numbered), rows_per_page)]
    n = 0
    carried: list[str] = []
    for p, chunk in enumerate(chunks):
        cells: list[Cell] = []
        if p == 0:
            cells += [
                Cell("Account Statement", 36, 60),
                Cell(period, 36, 72),
                Cell(f"{holder} Account No. {account}", 36, 90),
                Cell("Account Type Savings", 348, 102),
                Cell("IFSC Code EXBK0000001", 36, 114),
            ]
        else:
            cells += [Cell(holder.upper(), 36, 16), Cell(f"Account No.{account}", 36, 28)]
        if p in headerless:
            cells.append(Cell(f"Account Statement{period}", 36, 40))
        else:
            cells.append(Cell("Savings Account Transactions", 222.8, 140))
            cells += [Cell(text, x, 166) for text, x in HEADER]
        top = 186.0
        for extra in carried:  # the previous page's last row continues here
            cells.append(Cell(extra, X_DESC, top))
            top += 7.7
        carried = []
        for i, (row, balance) in enumerate(chunk):
            n += 1
            lines = row.description.split("\n")
            cells += [
                Cell(str(n), X_NO, top),
                Cell(f"{row.day:%d %b %Y}", X_DATE, top),
                Cell(lines[0], X_DESC, top),
                Cell(inr(row.amount), X_DEBIT if row.amount < 0 else X_CREDIT, top),
                Cell(inr(balance), X_BAL, top),
            ]
            if row.ref:
                cells.append(Cell(row.ref, X_REF, top))
            if i == len(chunk) - 1 and p < len(chunks) - 1:
                carried = lines[1:]
                lines = lines[:1]
            for extra in lines[1:]:
                top += 7.7
                cells.append(Cell(extra, X_DESC, top))
            top += 14.0
        if p == len(chunks) - 1:
            cells += [
                Cell("-", X_NO, top),
                Cell("Opening Balance", X_DESC, top),
                Cell(inr(opening), X_BAL, top),
            ]
        cells.append(Cell(f"Statement Generated on {generated} Page {p + 1}", 36, 820))
        pages.append(cells)
    pages.append(
        [
            Cell("Account Summary", 36, 100),
            Cell("Particulars Opening Balance Closing Balance", 36, 120),
            Cell(f"Savings Account (SA): {inr(opening)} {inr(closing)}", 36, 132),
            Cell("End of Statement", 36, 150),
            Cell("Example Bank Ltd.", 36, 170),
        ]
    )
    return pages


def to_layout(pages: list[list[Cell]]) -> Layout:
    out: list[list[Word]] = []
    for cells in pages:
        words: list[Word] = []
        for cell in cells:
            x = cell.x
            for token in cell.text.split(" "):
                width = CHAR_W * len(token)
                words.append(Word(token, x, x + width, cell.top, cell.top + 7.7))
                x += width + SPACE_W
        out.append(words)
    return Layout(out)


def to_pdf(pages: list[list[Cell]]) -> bytes:
    """A minimal valid PDF drawing each cell with Helvetica 7pt."""

    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # pages, filled below
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for cells in pages:
        stream = "".join(
            f"BT /F1 7 Tf 1 0 0 1 {c.x:.1f} {PAGE_H - c.top - 6:.1f} Tm ({esc(c.text)}) Tj ET\n"
            for c in cells
        ).encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")
        content_id = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << /Font << /F1 3 0 R"
            b" >> >> /Contents %d 0 R >>" % (int(PAGE_W), int(PAGE_H), content_id)
        )
        kids.append(len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def d(day: int, month: int = 9) -> date:
    return date(2026, month, day)


OPENING = 50_000_00
# Oldest first. Rows 1, 3-4, 5, 8 and 12 have matching alerts in test_statements.py.
SEPTEMBER = [
    Row(d(2), "UPI/Tea Stall/SMPL/800000000003/UPI", -120_00, "UPI-100000000001"),
    Row(d(3), "UPI/MEESHO\nTECHNOL/MOCK/800000000010/UPI", 242_00, "UPI-100000000002"),
    Row(d(5), "NACH-MUT-DR-FIN NSE CLEARING LIM-\n100000001 01", -2_000_00, "NACHDR050926000001"),
    Row(d(5), "NACH-MUT-DR-FIN NSE CLEARING LIM-\n100000001 02", -2_000_00, "NACHDR050926000002"),
    Row(d(6), "BD/260000000001/JIO PREPAID", -39_00, "BP-260000000001"),
    Row(d(7), "PCD/2222/Example\nStore/MUMBAI070926/13:27", -1_500_00, "700000000001"),
    Row(d(8), "UPI/SHOPNAME/EXMP/800000000020/Paymen\nt for", -500_00, "UPI-100000000003"),
    Row(d(10), "UPI/EKART/MOCK/800000000030/UPIQR", -302_00, "UPI-100000000004"),
    Row(d(10), "REV-UPI/EKART/MOCK/800000000030/UPIQR", 302_00, "UPI-100000000004"),
    Row(d(12), "CASHBACK FOR BILLPAY", 39, "ONBF-abc123"),
    Row(d(15), "MB:SENT FT ASHA 0099887766", -10_000_00, "mbabcdef01"),
    Row(d(20), "NEFT EXMPN00000000001 EXAMPLE TECH\nSERVICES PRI", 50_000_00, "NEFTINW-1"),
    Row(d(25), "Int.Pd:9000001111:01-07-2026 to 30-09-2026", 131_00),
    Row(d(28), "CHRG: DCC FEE FOR 2222 ECOM TXN ON 14-\nAUG-2026", -99_08),
]


def september(**kwargs: object) -> list[list[Cell]]:
    params: dict[str, object] = {
        "opening": OPENING,
        "start": d(1),
        "end": d(30),
        "rows_per_page": 8,
        **kwargs,
    }
    return statement_cells(SEPTEMBER, **params)  # type: ignore[arg-type]
