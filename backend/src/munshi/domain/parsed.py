from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class EmailMessage:
    """What a parser needs from an email, independent of how it was fetched."""

    sender: str
    subject: str
    body: str  # plain text (HTML already converted)
    received_at: datetime  # timezone-aware


@dataclass
class ParsedTxn:
    template: str
    institution: str
    direction: str  # debit | credit | unknown
    amount_minor: int
    occurred_at: datetime
    time_known: bool
    status: str  # success | failed
    rail: str
    currency: str = "INR"  # ISO 4217; ``amount_minor`` is in its minor units
    account_hint: str | None = None
    card_last4: str | None = None
    reference: str | None = None
    original_reference: str | None = None
    counterparty_name: str | None = None
    counterparty_vpa: str | None = None
    counterparty_account: str | None = None
    counterparty_ifsc: str | None = None
    balance_after_minor: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedBalance:
    template: str
    institution: str
    account_hint: str
    as_of: date
    balance_minor: int
    currency: str = "INR"


@dataclass
class ParseResult:
    # transaction | balance | ignored | unparsed
    kind: str
    template: str | None = None
    txn: ParsedTxn | None = None
    balance: ParsedBalance | None = None
    detail: str | None = None
    # Account-holder name as greeted by the bank ("Dear FIRST LAST,"), if present.
    holder_name: str | None = None


@dataclass
class StatementRow:
    """One transaction line of a bank statement, in the statement's own order."""

    number: int  # the row number printed on the statement (or position, if none)
    txn: ParsedTxn
    description: str
    bank_ref: str | None  # the statement's own "Chq/Ref. No." column
    balance_minor: int | None  # running balance printed on the row


@dataclass
class StatementResult:
    institution: str
    parser: str
    account_number: str | None
    holder_name: str | None
    ifsc: str | None
    period_start: date | None
    period_end: date | None
    opening_minor: int | None
    closing_minor: int | None
    generated_at: datetime | None
    rows: list[StatementRow]
    currency: str = "INR"
    # Lines inside the transaction table that could not be read as a row (shown to the user).
    unread_lines: list[str] = field(default_factory=list)


class TrimError(Exception):
    """A statement couldn't be cut down safely; nothing was changed."""
