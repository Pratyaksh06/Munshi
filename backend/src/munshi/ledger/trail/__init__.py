"""Money trail: where the money you send to family goes next, through their accounts.

You send money to your mother and wife to save; their statements show what happened to it.
Money in an account is interchangeable, so the trail follows it with explicit, simple rules:

* Each family account is a pool of pieces of money, each tagged with where it came from: one of
  your transfers (by its key), the other family member (carrying the tags of the money they
  passed on, so you -> mother -> wife is followed), or their own money (the opening balance,
  their income, interest, refunds).
* **Direct**: when the exact amount that arrived in one credit leaves within ``DIRECT_DAYS``,
  untouched, it is taken to be the same money (₹98,000 in from mother, ₹98,000 out to an aunt
  the same day).
* **Pooled**: otherwise the oldest money in the account is used first (first in, first out).
  Money sent back to you is taken from your money first: it is your savings coming back.
* Into an FD/RD the tags travel with the money; proceeds coming back return them (FIFO), and
  anything above that (interest) is their own.
* A UPI payment that failed and was credited back returns the very pieces it took.

Every piece of your money ends up in exactly one place: still in their account, in their
deposits, spent by them (by category), paid to someone else (by name), withdrawn as cash, sent
back to you, or "unknown" (the account paid out more than the data shows it had). Totals are
exact integers (minor units); nothing is estimated beyond the two rules above, and each piece says
which rule placed it.

The parts: ``model`` (pieces and steps), ``pairing``, ``engine`` (``Trail``), ``views`` (the JSON).
"""

from __future__ import annotations

from munshi.ledger.trail.engine import (
    Trail,
)
from munshi.ledger.trail.model import (
    _RRN,
    BACK_TO_YOU,
    CASH,
    DIRECT_DAYS,
    IN_ACCOUNT,
    IN_DEPOSIT,
    KIND_LABELS,
    OTHER_ACCOUNT,
    PAIR_DAYS,
    SPENT,
    STANDING,
    TO_PEOPLE,
    UNKNOWN,
    Piece,
    Step,
    _Account,
    _day,
    _order,
    _refs,
    _row_identity,
)
from munshi.ledger.trail.views import (
    _name,
    for_return,
    for_transfer,
    for_txn,
    report,
    step_json,
)

__all__ = [
    "BACK_TO_YOU",
    "CASH",
    "DIRECT_DAYS",
    "IN_ACCOUNT",
    "IN_DEPOSIT",
    "KIND_LABELS",
    "OTHER_ACCOUNT",
    "PAIR_DAYS",
    "SPENT",
    "STANDING",
    "TO_PEOPLE",
    "UNKNOWN",
    "_RRN",
    "Piece",
    "Step",
    "Trail",
    "_Account",
    "_day",
    "_name",
    "_order",
    "_refs",
    "_row_identity",
    "for_return",
    "for_transfer",
    "for_txn",
    "report",
    "step_json",
]
