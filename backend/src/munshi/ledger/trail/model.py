"""The pieces a trail is made of: kinds of ending, a piece of money, a step of its journey."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from munshi.platform.models import Observation, Person

DIRECT_DAYS = 3
PAIR_DAYS = 2
_RRN = re.compile(r"(?<!\d)(\d{12})(?!\d)")

# Where a piece of money ends up (final) and how it got there.
IN_ACCOUNT = "in_account"
IN_DEPOSIT = "in_deposit"
BACK_TO_YOU = "back_to_you"
SPENT = "spent"
TO_PEOPLE = "to_people"
CASH = "cash"
STANDING = "standing"
OTHER_ACCOUNT = "other_account"
UNKNOWN = "unknown"
KIND_LABELS = {
    IN_ACCOUNT: "Still in their account",
    IN_DEPOSIT: "Saved in their FD/RD",
    BACK_TO_YOU: "Sent back to you",
    SPENT: "Spent by them",
    TO_PEOPLE: "Paid to others",
    CASH: "Withdrawn as cash",
    STANDING: "Standing instruction (purpose not shown)",
    OTHER_ACCOUNT: "Moved to their other account",
    UNKNOWN: "Not traceable",
}


@dataclass
class Piece:
    """A piece of money in a family account, and where it came from."""

    source: str  # "you" | "own"
    amount: int
    txn_key: str | None  # your transfer it came from (source "you")
    path: tuple[int, ...]  # person ids it passed through, first holder first
    arrival: int  # id of the credit row that brought it (for direct links)
    since: date


@dataclass
class Step:
    """Part of a piece's journey: it reached ``kind`` (final) or moved on (``moved``)."""

    amount: int
    source: str
    txn_key: str | None
    holder: int
    path: tuple[int, ...]
    kind: str  # one of the final kinds, or "moved" (to family) / "deposit" (into an FD/RD)
    label: str
    category: str | None
    day: date | None
    row: int | None  # the statement row number on the holder's statement
    obs_id: int | None
    rule: str  # direct | pooled | yours_first | returned | end


@dataclass
class _Account:
    person: Person
    rows: list[Observation]
    pieces: list[Piece] = field(default_factory=list)
    deposits: list[Piece] = field(default_factory=list)
    # Money the bank moved between its own ledgers (out and back in): parked, not spent.
    internal: list[Piece] = field(default_factory=list)


def _refs(o: Observation) -> set[str]:
    text = f"{o.extra.get('description') or ''} {o.extra.get('bank_ref') or ''}"
    out = set(_RRN.findall(text))
    if o.reference:
        out.add(o.reference.removeprefix("reversal:"))
    return out


def _day(o: Observation) -> date:
    return date.fromisoformat(o.extra["statement_date"])


def _order(o: Observation) -> tuple[date, int, int]:
    """The statement's own row order. A card row's exact time can sort before money that the
    statement shows arriving earlier that day, so the time of day is never used."""
    return (_day(o), o.seq, o.id)


def _row_identity(o: Observation) -> str:
    """The same statement row in two overlapping statements of one account."""
    e = o.extra
    ref = e.get("bank_ref") or e.get("description")
    return f"{o.account_hint}:{e.get('statement_date')}:{o.direction}:{o.amount_minor}:{ref}"
