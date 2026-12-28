"""Bank statement (CSV) parser, for any bank whose export has a header row.

Banks name their columns differently ("Narration" / "Particulars" / "Description", "Withdrawal
Amt." / "Debit", one "Amount" column with a "Dr / Cr" marker, ...), so columns are found by the
words in the header row rather than by a fixed layout. Lines above the table (account number,
holder name, period) and below it (statement summary) are read for the account details and the
opening and closing balances when the bank prints them.

A bank whose source supplies its own narration decoder (``StatementSource.describe``) has its rows
decoded with that, so they reconcile with its alert emails by reference. Every other bank's rows
get generic decoding: UPI, IMPS, NEFT, ATM, card and charges.
"""

from __future__ import annotations

import csv
import io
import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from munshi.domain.money import Money
from munshi.domain.parsed import ParsedTxn, StatementResult, StatementRow, TrimError
from munshi.domain.timeutil import midday
from munshi.sources import registry

PARSER = "csv.statement"
MAX_ROWS = 50_000


class CsvError(Exception):
    """The file can't be read as a statement CSV; the message is safe to show the user."""


# ---------------------------------------------------------------- decoding


def decode(data: bytes) -> str:
    """The file's text. Excel saves UTF-8 (often with a BOM), UTF-16 ("Unicode text") or the
    Windows code page; anything with NUL bytes left over is not a text file."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    if "\x00" in text:
        raise CsvError("This file is not a CSV text file.")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _rows(text: str) -> list[list[str]]:
    sample = "\n".join(text.split("\n")[:80])
    counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
    delimiter = max(counts, key=lambda d: counts[d])
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    out: list[list[str]] = []
    try:
        for row in reader:
            out.append([_clean(c) for c in row])
            if len(out) > MAX_ROWS:
                raise CsvError(f"The file has more than {MAX_ROWS:,} lines.")
    except csv.Error as exc:
        raise CsvError(f"The CSV couldn't be read: {exc}") from exc
    return out


def _clean(cell: str) -> str:
    cell = cell.strip()
    # Excel-protected text: ="0012345678"
    if cell.startswith('="') and cell.endswith('"'):
        cell = cell[2:-1]
    return cell.strip().strip("'").strip()


# ---------------------------------------------------------------- header


def _norm(cell: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9#]+", " ", cell.lower()).split())


def _role(cell: str) -> str | None:
    """The column a header cell names, or None."""
    n = _norm(cell)
    if not n:
        return None
    for role, aliases in registry.column_aliases().items():
        if n in {_norm(a) for a in aliases}:
            return role
    words = set(n.split())
    if "balance" in words or n in {"bal", "closing bal"}:
        return "balance"
    if (
        {"dr", "cr"} <= words
        or {"debit", "credit"} <= words
        or n in {"type", "txn type", "tran type", "transaction type", "d c", "indicator"}
    ):
        return "drcr"
    if "value" in words and ("date" in words or "dt" in words):
        return "value_date"
    if "date" in words or "dt" in words:
        return "date"
    if words & {"narration", "description", "particulars", "particular", "remarks", "remark"}:
        return "desc"
    if words & {"details", "detail"} and "amount" not in words:
        return "desc"
    if words & {"chq", "cheque", "chqno", "chequeno", "ref", "reference", "refno", "utr"} or (
        "id" in words and words & {"tran", "txn", "transaction"}
    ):
        return "ref"
    if words & {"withdrawal", "withdrawals", "debit", "debits", "dr"} or n in {
        "money out",
        "paid out",
    }:
        return "debit"
    if words & {"deposit", "deposits", "credit", "credits", "cr"} or n in {"money in", "paid in"}:
        return "credit"
    if "amount" in words or n in {"amt", "inr"}:
        return "amount"
    if n in {"#", "no", "sl no", "s no", "sr no", "sno", "slno", "srno", "serial no", "sl"}:
        return "no"
    return None


def _header(row: list[str]) -> dict[str, int] | None:
    """Column positions if ``row`` is the table header. The first column of each kind wins,
    except a "Dr / Cr" column right after the balance, which is the balance's own sign."""
    found: dict[str, int] = {}
    for i, cell in enumerate(row):
        role = _role(cell)
        if role is None:
            continue
        if role == "drcr" and found.get("balance") == i - 1:
            found.setdefault("balance_drcr", i)
            continue
        found.setdefault(role, i)
    has_amounts = ("debit" in found and "credit" in found) or "amount" in found
    if "date" not in found and "value_date" in found:
        found["date"] = found["value_date"]
    return found if "date" in found and has_amounts else None


# ---------------------------------------------------------------- values

_DATE_FORMATS = (
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d.%m.%y",
    "%d %b %Y",
    "%d-%b-%Y",
    "%d/%b/%Y",
    "%d %b %y",
    "%d-%b-%y",
    "%d %B %Y",
    "%d-%B-%Y",
    "%d %b, %Y",
    "%Y-%m-%d",
    "%Y/%m/%d",
)


def parse_date(text: str, extra: tuple[str, ...] = ()) -> date | None:
    """A day-first date (Indian banks never print month first), with or without a time.

    ``extra`` are formats a source declares for its own statements; they are tried first."""
    text = text.strip()
    if not text:
        return None
    candidates = [text]
    # "05/09/2026 10:15:00", "2026-09-05T10:15:00"
    head = re.match(r"(.+?)(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)$", text, re.IGNORECASE)
    if head:
        candidates.append(head.group(1).strip())
    for candidate in candidates:
        for fmt in (*extra, *_DATE_FORMATS):
            try:
                return datetime.strptime(candidate, fmt).date()  # noqa: DTZ007 (date only)
            except ValueError:
                continue
    return None


_MARKER = re.compile(r"\(?\s*\b(cr|dr)\b\.?\s*\)?\s*$", re.IGNORECASE)


# The currency of the table being read: amounts are parsed in its minor units (JPY has none,
# KWD has three). Set by ``read_table``.
_CURRENCY: ContextVar[str] = ContextVar("statement_currency", default="INR")


def parse_amount(text: str) -> tuple[int | None, str | None]:
    """(signed amount in minor units of the table's currency, "debit"/"credit" from a Dr/Cr
    suffix). (None, None) if blank; raises ValueError if the cell holds something that isn't an
    amount."""
    t = text.strip().replace("\xa0", " ").strip()
    if t.lower() in {"", "-", "--", "nil", "na", "n/a"}:
        return None, None
    marker: str | None = None
    if m := _MARKER.search(t):
        marker = "debit" if m.group(1).lower() == "dr" else "credit"
        t = t[: m.start()].strip()
    negative = t.startswith("(") and t.endswith(")")
    if negative:
        t = t[1:-1].strip()
    minor = Money.parse(t, _CURRENCY.get()).minor
    return (-minor if negative else minor), marker


def _amount_or_none(text: str) -> tuple[int | None, str | None]:
    try:
        return parse_amount(text)
    except ValueError:
        return None, None


def _direction_word(text: str) -> str | None:
    t = text.strip().lower().rstrip(".")
    if t in {"dr", "d", "debit", "withdrawal"} or t.startswith(("debit", "withdraw")):
        return "debit"
    if t in {"cr", "c", "credit", "deposit"} or t.startswith(("credit", "deposit")):
        return "credit"
    return None


# ---------------------------------------------------------------- the statement around the table

_IFSC = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_DATE_TEXT = r"\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]+\d{2,4}|\d{4}-\d{2}-\d{2}"


@dataclass
class _Info:
    account_number: str | None = None
    holder_name: str | None = None
    ifsc: str | None = None
    institution: str = "bank"
    period_start: date | None = None
    period_end: date | None = None
    opening: int | None = None
    closing: int | None = None


def _info(around: list[list[str]]) -> _Info:
    """Account details and summary balances from the lines outside the table."""
    info = _Info()
    lines = [" ".join(c for c in row if c) for row in around]
    text = "\n".join(lines)
    if m := re.search(
        r"(?:account|a/c|acct)\.?\s*(?:no|number|num)?\.?\s*[:\-]?\s*(\d[\d ]{4,20}\d)",
        text,
        re.IGNORECASE,
    ):
        digits = m.group(1).replace(" ", "")
        if 6 <= len(digits) <= 18:
            info.account_number = digits
    if m := re.search(
        r"(?:account\s*(?:holder\s*)?name|customer\s*name|^name)\s*[:\-]\s*"
        r"(?:(?:mr|mrs|ms|smt|shri|sri)\.?\s+)?([A-Za-z][A-Za-z .']{2,60}?)\s*$",
        text,
        re.IGNORECASE | re.MULTILINE,
    ):
        info.holder_name = m.group(1).strip()
    else:
        info.holder_name = _holder_from_cells(around)
    if m := re.search(r"IFS(?:C)?\s*(?:code)?\s*[:\-]?\s*([A-Z]{4}0[A-Z0-9]{6})", text, re.I):
        info.ifsc = m.group(1).upper()
    elif m := _IFSC.search(text):
        info.ifsc = m.group(1)
    by_ifsc = registry.extra_ifsc_prefixes()
    named = re.search(r"^Bank\s*:\s*(.+?)\s*$", text, re.IGNORECASE | re.MULTILINE)
    known = {*by_ifsc.values(), *(bank for _, bank in registry.extra_bank_names())}
    if named and named.group(1).lower() in known:
        info.institution = named.group(1).lower()  # written by ``trim``
    elif info.ifsc and info.ifsc[:4] in by_ifsc:
        info.institution = by_ifsc[info.ifsc[:4]]
    else:
        for pattern, bank in registry.extra_bank_names():
            if pattern.search(text):
                info.institution = bank
                break
        else:
            if info.ifsc:
                info.institution = registry.bank_for_ifsc(info.ifsc)
    if m := re.search(
        rf"(?:from|period)\b[^0-9]{{0,20}}({_DATE_TEXT})\s*(?:to|-|–)\s*:?\s*({_DATE_TEXT})",
        text,
        re.IGNORECASE,
    ) or re.search(  # or a line that is nothing but the two dates
        rf"^({_DATE_TEXT})\s*(?:to|-|–)\s*({_DATE_TEXT})$", text, re.IGNORECASE | re.MULTILINE
    ):
        info.period_start, info.period_end = parse_date(m.group(1)), parse_date(m.group(2))
    info.opening = _labelled_amount(around, r"opening\s*bal")
    info.closing = _labelled_amount(around, r"closing\s*bal")
    return info


_PERSON_NAME = re.compile(r"(?:[A-Za-z.']+ ){1,4}[A-Za-z.']+")
_TITLE = re.compile(r"^(?:mr|mrs|ms|smt|shri|sri)\.?\s+", re.IGNORECASE)
_NOT_A_HOLDER = re.compile(
    r"\b(?:bank|statement|account|ltd|limited|email|mobile|address|phone|branch|nominee"
    r"|balance|particulars|summary|total)\b",
    re.IGNORECASE,
)


def _holder_from_cells(around: list[list[str]]) -> str | None:
    """The holder's name: the cell after a "Name" label cell, else one printed before "Account
    No.", else (some banks) a name alone on a line above the address."""
    for row in around:
        for i, cell in enumerate(row[:-1]):
            if re.fullmatch(r"(?:account\s*(?:holder\s*)?|customer\s*)?name\s*:?", cell, re.I):
                value = _TITLE.sub("", next((c for c in row[i + 1 :] if c), ""))
                if _PERSON_NAME.fullmatch(value) and not _NOT_A_HOLDER.search(value):
                    return value
    for row in around:
        for cell in row:
            m = re.match(r"(.+?)\s+(?:account|a/c)\s*(?:no|number)\b", cell, re.IGNORECASE)
            if m and _PERSON_NAME.fullmatch(m.group(1)) and not _NOT_A_HOLDER.search(m.group(1)):
                return _TITLE.sub("", m.group(1))
    for row in around:
        filled = [c for c in row if c]
        if (
            len(filled) == 1
            and row[0] == filled[0]
            and _PERSON_NAME.fullmatch(filled[0])
            and not _NOT_A_HOLDER.search(filled[0])
        ):
            return _TITLE.sub("", filled[0])
    return None


def _labelled_amount(rows: list[list[str]], label: str) -> int | None:
    """The amount printed for a label: in the same cell ("Opening Balance: 1,000.00"), in the
    next cell, or under it on the next line (a summary table)."""
    pattern = re.compile(label, re.IGNORECASE)
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            if not pattern.search(cell):
                continue
            inline = re.search(
                r"[:\-]?\s*(-?[\d,]+\.\d{1,2}\s*(?:\(?(?:cr|dr)\)?)?)\s*$", cell, re.I
            )
            options = [inline.group(1)] if inline else []
            options += [x for x in row[c + 1 :] if x][:1]
            if r + 1 < len(rows) and c < len(rows[r + 1]):
                options.append(rows[r + 1][c])
            for option in options:
                value, marker = _amount_or_none(option)
                if value is not None:
                    return -abs(value) if marker == "debit" else value
    return None


# ---------------------------------------------------------------- rows


@dataclass
class _Raw:
    number: int
    day: date
    description: str
    ref: str | None
    direction: str
    amount: int
    balance: int | None
    signed: bool  # the amount's sign was printed (a minus means money out)


def detects(text: str) -> bool:
    return any(_header(row) is not None for row in _rows(text)[:200])


def parse(text: str, start: date | None = None, currency: str = "INR") -> StatementResult:
    """Read a CSV statement in ``currency``. ``start`` drops rows before that date (``trim``),
    taking the opening balance from just before it."""
    rows = _rows(text)
    head_at = next((i for i, row in enumerate(rows[:200]) if _header(row) is not None), None)
    if head_at is None:
        raise CsvError(
            "No table header found in this CSV. It needs a header row with a date column and "
            "withdrawal/deposit (or amount) columns."
        )
    return read_table(
        rows[:head_at],
        rows[head_at],
        rows[head_at + 1 :],
        start,
        PARSER,
        first_line=head_at + 2,
        currency=currency,
    )


def read_table(
    above: list[list[str]],
    header: list[str],
    body: list[list[str]],
    start: date | None = None,
    parser: str = PARSER,
    first_line: int = 1,
    currency: str = "INR",
) -> StatementResult:
    """A statement from its table, as rows of cells under a ``header`` that ``_header``
    accepts, plus the lines ``above`` it. Shared by CSVs and the generic PDF reader.
    Amounts are read as ``currency``."""
    token = _CURRENCY.set(currency)
    try:
        return _read_table(above, header, body, start, parser, first_line, currency)
    finally:
        _CURRENCY.reset(token)


def _read_table(
    above: list[list[str]],
    header: list[str],
    body: list[list[str]],
    start: date | None,
    parser: str,
    first_line: int,
    currency: str,
) -> StatementResult:
    columns = _header(header) or {}

    def cell(row: list[str], role: str) -> str:
        i = columns.get(role)
        return row[i] if i is not None and i < len(row) else ""

    own_formats = registry.date_formats_for(_info(above).institution)
    dated = [
        i for i, row in enumerate(body) if parse_date(cell(row, "date"), own_formats) is not None
    ]
    last = dated[-1] if dated else -1
    trailer = body[last + 1 :]
    info = _info(above + trailer)
    text_roles = {columns.get(r) for r in ("desc", "ref", "value_date", "no")} - {None}

    raw: list[_Raw] = []
    unread: list[str] = []
    opening_row: int | None = None
    for i, row in enumerate(body[: last + 1]):
        joined = " ".join(c for c in row if c)
        if not re.search(r"[A-Za-z0-9]", joined):
            continue  # blank, or a line of asterisks under the header
        day = parse_date(cell(row, "date"), own_formats)
        balance, bal_marker = _amount_or_none(cell(row, "balance"))
        if balance is not None and (
            bal_marker == "debit" or _direction_word(cell(row, "balance_drcr")) == "debit"
        ):
            balance = -abs(balance)
        if _OPENING_ROW.search(joined) and balance is not None and not _has_amount(row, cell):
            opening_row = balance
            continue
        if day is None:
            filled = {i for i, c in enumerate(row) if c}
            if raw and filled <= text_roles and (cell(row, "desc") or cell(row, "ref")):
                # A wrapped description or reference.
                if cell(row, "desc"):
                    raw[-1].description += " " + cell(row, "desc")
                if cell(row, "ref"):
                    raw[-1].ref = (raw[-1].ref or "") + cell(row, "ref")
            else:
                unread.append(joined[:160])
            continue
        parsed = _row_amount(row, columns, cell)
        if parsed is None:
            unread.append(joined[:160])
            continue
        direction, amount, signed = parsed
        number_text = cell(row, "no")
        ref = cell(row, "ref")
        if re.fullmatch(r"\d(?:\.\d+)?E\+\d+", ref, re.IGNORECASE):
            ref = ""  # a long number Excel rounded ("6.11316E+11"): the real one is lost
        raw.append(
            _Raw(
                number=int(number_text) if number_text.isdigit() else first_line + i,
                day=day,
                description=cell(row, "desc") or joined,
                ref=ref or None,
                direction=direction,
                amount=amount,
                balance=balance,
                signed=signed,
            )
        )

    # Newest first in the file: read it oldest first. Same-day rows keep the file's order.
    if raw and raw[0].day > raw[-1].day:
        raw.reverse()
    _infer_directions(raw, info.opening if info.opening is not None else opening_row)

    opening = info.opening if info.opening is not None else opening_row
    first = raw[0] if raw else None
    if opening is None and first and first.balance is not None and first.direction != "unknown":
        opening = first.balance - (first.amount if first.direction == "credit" else -first.amount)
    closing = info.closing
    if closing is None and raw:
        closing = raw[-1].balance

    period_start = info.period_start or (raw[0].day if raw else None)
    period_end = info.period_end or (raw[-1].day if raw else None)
    if start is not None:
        dropped = [r for r in raw if r.day < start]
        raw = [r for r in raw if r.day >= start]
        if dropped:
            opening = _balance_after(dropped, opening)
            period_start = max(period_start, start) if period_start else start

    account_hint = info.account_number[-4:] if info.account_number else None
    return StatementResult(
        institution=info.institution,
        parser=parser,
        account_number=info.account_number,
        holder_name=info.holder_name,
        ifsc=info.ifsc,
        period_start=period_start,
        period_end=period_end,
        opening_minor=opening,
        closing_minor=closing,
        generated_at=None,
        rows=_build_rows(raw, info.institution, account_hint, currency),
        unread_lines=unread,
        currency=currency,
    )


def trim(text: str, cut: date, currency: str = "INR") -> str:
    """The statement without its rows dated before ``cut``, as if it had been downloaded from
    ``cut`` onwards (see ``rewrite``). Returns ``text`` itself if nothing is earlier."""
    if not any(_day(r) < cut for r in parse(text, currency=currency).rows):
        return text
    return rewrite(parse(text, cut, currency))


def rewrite(kept: StatementResult) -> str:
    """A statement written out in a plain CSV layout (account details, then # / Date /
    Description / Ref / Withdrawal / Deposit / Amount / Balance) that reads back the same.
    Raises ``TrimError`` if it wouldn't."""

    def money(minor: int | None) -> str:
        return "" if minor is None else f"{Money(minor, kept.currency).to_decimal():f}"

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow([f"Bank: {kept.institution}"])
    if kept.account_number:
        w.writerow([f"Account No: {kept.account_number}"])
    if kept.holder_name:
        w.writerow([f"Account Name: {kept.holder_name}"])
    if kept.ifsc:
        w.writerow([f"IFSC: {kept.ifsc}"])
    if kept.period_start and kept.period_end:
        w.writerow([f"Period: from {kept.period_start:%d/%m/%Y} to {kept.period_end:%d/%m/%Y}"])
    if kept.opening_minor is not None:
        w.writerow([f"Opening Balance: {money(kept.opening_minor)}"])
    w.writerow(["#", "Date", "Description", "Ref", "Withdrawal", "Deposit", "Amount", "Balance"])
    for r in kept.rows:
        d, amount = r.txn.direction, r.txn.amount_minor
        w.writerow(
            [
                r.number,
                f"{_day(r):%d/%m/%Y}",
                r.description,
                r.bank_ref or "",
                money(amount) if d == "debit" else "",
                money(amount) if d == "credit" else "",
                money(amount) if d not in ("debit", "credit") else "",
                money(r.balance_minor),
            ]
        )
    if kept.closing_minor is not None:
        w.writerow([f"Closing Balance: {money(kept.closing_minor)}"])
    trimmed = out.getvalue()
    after = parse(trimmed, currency=kept.currency)
    if (
        len(after.rows) != len(kept.rows)
        or after.opening_minor != kept.opening_minor
        or after.closing_minor != kept.closing_minor
        or after.institution != kept.institution
        or after.period_start != kept.period_start
    ):
        raise TrimError("the trimmed statement doesn't read back the same; nothing changed")
    return trimmed


def _day(row: StatementRow) -> date:
    return date.fromisoformat(row.txn.extra["statement_date"])


_OPENING_ROW = re.compile(r"opening\s*bal|\bb/f\b|brought\s*forward", re.IGNORECASE)


def _has_amount(row: list[str], cell: Any) -> bool:
    return any(_amount_or_none(cell(row, role))[0] for role in ("debit", "credit", "amount"))


def _row_amount(row: list[str], columns: dict[str, int], cell: Any) -> tuple[str, int, bool] | None:
    """(direction, amount in minor units, sign printed) for a row, or None if it has no amount."""
    if "debit" in columns and "credit" in columns:
        debit, _ = _amount_or_none(cell(row, "debit"))
        credit, _ = _amount_or_none(cell(row, "credit"))
        d, c = abs(debit or 0), abs(credit or 0)
        if d and not c:
            return "debit", d, True
        if c and not d:
            return "credit", c, True
        if not ("amount" in columns and cell(row, "amount")):
            return None
    value, marker = _amount_or_none(cell(row, "amount"))
    if not value:
        return None
    word = _direction_word(cell(row, "drcr")) if cell(row, "drcr") else None
    if word or marker:
        return (word or marker or "unknown"), abs(value), True
    if value < 0:
        return "debit", -value, True
    return "unknown", value, False


def _infer_directions(rows: list[_Raw], opening: int | None) -> None:
    """Amounts printed without a sign or Dr/Cr: the running balance says which way each went.
    Failing that, if the file prints a minus for money out, an unsigned amount came in."""
    previous = opening
    for r in rows:
        if r.direction == "unknown" and previous is not None and r.balance is not None:
            if previous + r.amount == r.balance:
                r.direction = "credit"
            elif previous - r.amount == r.balance:
                r.direction = "debit"
        if r.balance is not None:
            previous = r.balance
    if any(r.signed for r in rows):
        for r in rows:
            if r.direction == "unknown":
                r.direction = "credit"


def _balance_after(rows: list[_Raw], opening: int | None) -> int | None:
    if rows[-1].balance is not None:
        return rows[-1].balance
    if opening is None:
        return None
    sign = {"credit": 1, "debit": -1}
    return opening + sum(sign.get(r.direction, 0) * r.amount for r in rows)


def _build_rows(
    raw: list[_Raw], institution: str, account_hint: str | None, currency: str = "INR"
) -> list[StatementRow]:
    template = f"{institution}.statement"
    decode = registry.statement_decoder(institution)
    seq_in_day: dict[date, int] = {}
    out: list[StatementRow] = []
    for r in raw:
        n = seq_in_day.get(r.day, 0)
        seq_in_day[r.day] = n + 1
        fields = (decode(r.description, r.ref) if decode else None) or describe(
            r.description, r.ref
        )
        exact: datetime | None = fields.pop("occurred_at", None)
        out.append(
            StatementRow(
                number=r.number,
                description=r.description,
                bank_ref=r.ref,
                balance_minor=r.balance,
                txn=ParsedTxn(
                    template=template,
                    institution=institution,
                    direction=r.direction,
                    amount_minor=r.amount,
                    currency=currency,
                    occurred_at=exact or midday(r.day, n),
                    time_known=exact is not None,
                    status="success",
                    account_hint=account_hint,
                    extra={
                        "statement_row": r.number,
                        "statement_date": r.day.isoformat(),
                        "bank_ref": r.ref,
                        "description": r.description,
                        **fields.pop("extra", {}),
                    },
                    **fields,
                ),
            )
        )
    return out


# ---------------------------------------------------------------- generic descriptions

_RRN = re.compile(r"(?<!\d)(\d{12})(?!\d)")
_VPA = re.compile(r"\b([\w.]{2,64}@[A-Za-z][\w.]{1,30})\b")
_UTR = re.compile(r"\b[A-Z]{4}[A-Z0-9]{8,18}\b")
# Pieces of a description that are never a name.
_NOT_NAME = re.compile(
    r"^(?:(?:UPI|IMPS|NEFT|RTGS|MMT|TO|BY|PAYMENT|PAY|PAID|SENT|RECEIVED|RECD)\b.*|"
    r"DR|CR|P2A|P2M|P2P|TRANSFER|INB|MB|IB|FT|NA|NULL|UPIINTENT|COLLECT|.*\bBANK\b.*)$",
    re.IGNORECASE,
)


def _name(description: str) -> str | None:
    """The first piece of a separated description that reads like a person or shop name."""
    codes: list[str] = []  # four capitals: most likely the other bank, as in its IFSC
    for piece in re.split(r"[/\-:|*]", description):
        piece = piece.strip()
        if (
            len(piece) >= 3
            and re.fullmatch(r"[A-Za-z][A-Za-z .&']*[A-Za-z.]", piece)
            and not _NOT_NAME.match(piece)
            and piece.upper() not in registry.extra_ifsc_prefixes()
        ):
            if not re.fullmatch(r"[A-Z]{4}", piece):
                return piece
            codes.append(piece)
    return codes[0] if codes else None


def _utr(description: str) -> str | None:
    """A NEFT/RTGS UTR: bank code then digits (an IFSC or a long name is not one)."""
    for token in _UTR.findall(re.sub(r"[-/*:]", " ", description.upper())):
        if sum(ch.isdigit() for ch in token) >= 6 and not _IFSC.fullmatch(token):
            return str(token)
    return None


# Money into, or back out of, the user's own recurring or fixed deposit.
_OWN_DEPOSIT = re.compile(
    r"\b(?:TO|FROM) (RD|FD) (\d{4,})"
    r"|\b(RD|FD) (?:PREMAT|MATURITY|BOOKED|CLOSURE|INSTAL)\w*\W*(?:PROCEEDS\W*)?(\d{4,})?"
)
# A card payment written as "POS/1234/MERCHANT/...".
_CARD_SWIPE = re.compile(r"(?:POS|PCD|PCI|ECOM)[/ -][X*]*(\d{4})[/ -]([^/]+)", re.IGNORECASE)


# Money sent straight to an account: "SENT FT ASHA 0099887766", "TRF TO 0099887766".
_FUND_TRANSFER = re.compile(
    r"\b(?:FT|IFT|TPT|TRF|FUND TRANSFER)\b(?:\s*(?:TO|FROM)\b)?[\s\-/:]+"
    r"(?:([A-Za-z][A-Za-z .]{0,40}?)[\s\-/:]+)?(\d{8,18})\b",
    re.IGNORECASE,
)


def describe(description: str, bank_ref: str | None) -> dict[str, Any]:
    """Decode a generic bank description into ParsedTxn fields (rail, reference, name)."""
    d = description.strip()
    upper = d.upper()
    extra: dict[str, Any] = {}
    out: dict[str, Any] = {"rail": "other", "counterparty_name": d[:120] or None, "extra": extra}

    def named(fallback: str | None = None) -> str | None:
        return (_name(d) or fallback or d)[:120] or None

    if re.match(r"(?:CHRG|CHRGS|CHG|CHARGES?)\b", upper):  # a fee about a payment, not it
        about = re.sub(r"^\w+[\s:\-]*", "", d)  # what the fee was for
        out.update(counterparty_name=f"Bank charges: {about or d}"[:120])
        extra["kind"] = "charge"
    elif m := _OWN_DEPOSIT.search(upper):
        kind = "Recurring deposit" if (m.group(1) or m.group(3)) == "RD" else "Fixed deposit"
        number = m.group(2) or m.group(4)
        out.update(rail="deposit", counterparty_name=f"{kind} ••{number[-4:]}" if number else kind)
    elif m := _CARD_SWIPE.match(d):
        out.update(rail="card", card_last4=m.group(1), counterparty_name=m.group(2).strip()[:120])
    elif re.search(r"\b(?:REV|REVERSAL|RET|RETURN|FAILED)\b", upper) and "UPI" in upper:
        rrn = _RRN.search(d)
        payee = re.sub(r"^\W*(?:REV|REVERSAL|RET|RETURN|FAILED)\b\W*", "", d, flags=re.IGNORECASE)
        out.update(rail="upi", counterparty_name=(_name(payee) or "UPI reversal")[:120])
        if rrn:
            out.update(reference=f"reversal:{rrn.group(1)}", original_reference=rrn.group(1))
        extra["refund"] = True
    elif "UPI" in upper:
        rrn = _RRN.search(d) or (_RRN.search(bank_ref) if bank_ref else None)
        vpa = _VPA.search(d)
        out.update(rail="upi", counterparty_name=named(), reference=rrn.group(1) if rrn else None)
        if vpa:
            out["counterparty_vpa"] = vpa.group(1).lower()
    elif "IMPS" in upper or upper.startswith("MMT"):
        rrn = _RRN.search(d) or (_RRN.search(bank_ref) if bank_ref else None)
        out.update(rail="imps", counterparty_name=named(), reference=rrn.group(1) if rrn else None)
    elif m := re.search(r"\b(NEFT|RTGS)\b", upper):
        ifsc = _IFSC.search(d)
        out.update(
            rail=m.group(1).lower(),
            counterparty_name=named(),
            reference=_utr(d),
            counterparty_ifsc=ifsc.group(1) if ifsc else None,
        )
    elif re.search(r"\b(?:ATM|ATW|ATL|NWD|EAW|CASH WDL|CASH WITHDRAWAL)\b", upper):
        out.update(rail="atm", counterparty_name="ATM cash withdrawal")
    elif re.search(r"\b(?:NACH|ACH|ECS)\b", upper):
        # "NACH-DR-NAME" or "NACH-MUT-DR-NAME": the words up to "DR" are the bank's, not the payee.
        name = re.sub(
            r"^.*?\b(?:NACH|ACH|ECS)\b[\s/\-:]*(?:(?:[A-Z]{2,4}[\s/\-:]+)?DR\b[\s/\-:]*)?",
            "",
            d,
            flags=re.IGNORECASE,
        )
        out.update(rail="nach", counterparty_name=(re.sub(r"[-/\s\d]+$", "", name) or d)[:120])
    elif re.search(r"\b(?:POS|PCD|PCI|ECOM|DEBIT CARD|VISA|MASTERCARD|RUPAY)\b", upper):
        card = re.search(r"(?:X{2,}|\*{2,})(\d{4})", upper)
        out.update(
            rail="card", counterparty_name=named(), card_last4=card.group(1) if card else None
        )
    elif re.search(r"cashback", d, re.IGNORECASE):
        out.update(counterparty_name="Cashback")
        extra["kind"] = "cashback"
    elif m := _FUND_TRANSFER.search(d):
        payee = (m.group(1) or "").strip(" .")
        out.update(rail="ft", counterparty_name=payee or d[:120], counterparty_account=m.group(2))
    elif m := re.search(r"\b(?:BD/\d+|BILL ?PAY\w*|RECHARGE|PREPAID)\b/?", upper):
        out.update(rail="billpay", counterparty_name=(d[m.end() :].strip(" /-") or d)[:120])
    elif re.search(r"\binterest\b|\bint\.? ?(?:pd|paid|cr|credit)\b|\bsb int\b", d, re.IGNORECASE):
        out.update(counterparty_name="Interest")
    elif re.search(r"\b(?:CHRG|CHRGS|CHARGES?|CHG|FEE|GST)\b", upper):
        out.update(counterparty_name=f"Bank charges: {d}"[:120])
        extra["kind"] = "charge"
    return out
