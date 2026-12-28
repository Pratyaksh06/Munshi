"""Learning what a payee is from the user's own answers.

When the user has put payments to the same payee in the same place more than once (or said
"looks right" to the same classification), the next payment to that payee is filed the same way,
with the reason in its explanation. Only the user's answers count: what the app guessed never
teaches it, so a wrong guess can't reinforce itself, and an explicit rule or a person match
still comes first.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.text import normalize_name
from munshi.ledger import categories as cat
from munshi.platform.models import Txn

MIN_VOTES = 2  # answers that agree before the app acts on them
MIN_AGREEMENT = 0.8  # share of the payee's answers that must agree
LEARNABLE = ("expense", "income", "refund", "investment")
_CHUNK = 500


@dataclass(frozen=True)
class Lesson:
    txn_type: str
    category: str | None
    votes: int
    of: int


def payee_key(counterparty: str | None) -> str:
    """One key for a merchant however the banks spell it ("ZOMATO ONLINE" and "Zomato")."""
    if not counterparty or not counterparty.strip():
        return ""
    return normalize_name(cat.merchant_name(counterparty))


def learn(
    db: Session, decisions: dict[str, dict[str, str | None]]
) -> dict[tuple[str, str], Lesson]:
    """(payee, direction) -> what the user's answers say it is, where they agree enough."""
    keys = [
        k
        for k, d in decisions.items()
        if not d.get("void") and d.keys() & {"txn_type", "category", "confirmed"}
    ]
    previous: dict[str, Txn] = {}
    for i in range(0, len(keys), _CHUNK):
        chunk = keys[i : i + _CHUNK]
        previous.update({t.key: t for t in db.scalars(select(Txn).where(Txn.key.in_(chunk)))})

    votes: dict[tuple[str, str], Counter[tuple[str, str | None]]] = defaultdict(Counter)
    for key in keys:
        t = previous.get(key)
        if t is None or t.status != "posted":
            continue
        payee = payee_key(t.counterparty)
        if not payee:
            continue
        d = decisions[key]
        kind = d.get("txn_type") or t.txn_type
        category = d.get("category", t.category)
        if kind not in LEARNABLE or (kind == "expense" and category in (None, "Uncategorized")):
            continue
        votes[(payee, t.direction)][(kind, category)] += 1

    lessons: dict[tuple[str, str], Lesson] = {}
    for where, tally in votes.items():
        (kind, category), count = tally.most_common(1)[0]
        total = sum(tally.values())
        if count >= MIN_VOTES and count / total >= MIN_AGREEMENT:
            lessons[where] = Lesson(kind, category, count, total)
    return lessons
