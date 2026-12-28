"""Flags: things in your transactions worth a second look, worked out from your own history.

A flag is a question, never a verdict, and it changes no total: the ledger and the review inbox
are separate. Flags are computed when asked for, from the transactions alone, so they stay
correct when data is re-imported or an answer changes.

* ``large``       an expense far above what you usually spend in that category
* ``new_payee``   the first payment to someone, and a big one
* ``duplicate``   the same amount to the same payee within a day of another
* ``price_change`` a regular monthly charge that changed amount
* ``fee``         bank charges, penalties and late fees

Two decisions are kept per transaction, as for any answer you give: ``flagged`` (you marked it,
with an optional note) and ``flag_ok`` (you looked and it is fine; which flags were dismissed).
"""

from __future__ import annotations

import re
import statistics
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from munshi.domain import display
from munshi.domain.text import normalize_name
from munshi.ledger import fingerprint, reports
from munshi.platform.db import CURRENCY_KEY, WRITE_OPTION
from munshi.platform.models import Decision, Txn

RECENT_DAYS = 90  # how far back flags are shown by default
LARGE_FACTOR = 3.0
LARGE_MIN_MINOR = 2_000_00  # in rupees: scaled to the currency being read (display.scaled)
LARGE_MIN_HISTORY = 5
NEW_PAYEE_MIN_MINOR = 5_000_00
NEW_PAYEE_MIN_HISTORY_DAYS = 30
DUPLICATE_MIN_MINOR = 500_00
DUPLICATE_WINDOW = timedelta(hours=24)
PRICE_CHANGE_MIN = 0.05
FEE_PATTERN = re.compile(
    r"\b(?:late (?:payment )?fee|penalt(?:y|ies)|overdue|annual fee|service charge|"
    r"processing fee|gst on|bank charges?|sms charges?|min(?:imum)? balance|bounce|dishonou?r)",
    re.IGNORECASE,
)

FLAG_LABELS = {
    "large": "Larger than usual",
    "new_payee": "First payment to this payee",
    "duplicate": "Possible duplicate",
    "price_change": "Price changed",
    "fee": "Bank charge or penalty",
}


def _rs(minor: float) -> str:
    return reports._inr(round(minor))


def _payee(txn: Txn) -> str:
    return normalize_name(txn.counterparty or "")


def decisions(db: Session) -> tuple[dict[str, str], dict[str, set[str]]]:
    """(flagged key → note, key → dismissed flag kinds)."""
    flagged: dict[str, str] = {}
    ok: dict[str, set[str]] = {}
    for d in db.scalars(select(Decision).where(Decision.kind.in_(("flagged", "flag_ok")))):
        if d.kind == "flagged":
            flagged[d.txn_key] = d.value or ""
        else:
            ok[d.txn_key] = {k for k in (d.value or "").split(",") if k}
    return flagged, ok


def compute(db: Session) -> dict[str, list[dict[str, Any]]]:
    """Automatic flags for every posted transaction, before any are dismissed."""
    txns = list(
        db.scalars(select(Txn).where(Txn.status == "posted").order_by(Txn.occurred_at, Txn.id))
    )
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_category: dict[str, list[int]] = defaultdict(list)
    seen_payee: dict[str, list[Txn]] = defaultdict(list)
    first_day: date | None = txns[0].occurred_at.date() if txns else None

    def add(txn: Txn, kind: str, detail: str) -> None:
        found[txn.key].append({"kind": kind, "label": FLAG_LABELS[kind], "detail": detail})

    for t in txns:
        payee = _payee(t)
        text = f"{t.counterparty or ''} {t.category or ''}"
        is_spend = t.direction == "debit" and t.txn_type in ("expense", "unclassified")

        if is_spend and t.txn_type == "expense" and t.category:
            history = by_category[t.category]
            if len(history) >= LARGE_MIN_HISTORY and t.amount_minor >= display.scaled(
                LARGE_MIN_MINOR
            ):
                usual = statistics.median(history)
                if usual > 0 and t.amount_minor >= LARGE_FACTOR * usual:
                    add(
                        t,
                        "large",
                        f"{_rs(t.amount_minor)} is {t.amount_minor / usual:.1f}× your usual "
                        f"{_rs(usual)} in {t.category}.",
                    )
            history.append(t.amount_minor)

        if is_spend and payee:
            previous = seen_payee[payee]
            old_enough = (
                first_day is not None
                and (t.occurred_at.date() - first_day).days >= NEW_PAYEE_MIN_HISTORY_DAYS
            )
            if (
                not previous
                and old_enough
                and t.amount_minor >= display.scaled(NEW_PAYEE_MIN_MINOR)
            ):
                add(t, "new_payee", f"{_rs(t.amount_minor)} to someone you haven't paid before.")
            if t.amount_minor >= display.scaled(DUPLICATE_MIN_MINOR):
                for p in reversed(previous):
                    if t.occurred_at - p.occurred_at > DUPLICATE_WINDOW:
                        break
                    if p.amount_minor == t.amount_minor:
                        add(
                            t,
                            "duplicate",
                            f"The same {_rs(t.amount_minor)} went to this payee "
                            f"{_ago(t.occurred_at - p.occurred_at)} earlier.",
                        )
                        break
            if len(previous) >= 2:
                a, b = previous[-2], previous[-1]
                gap = (t.occurred_at - b.occurred_at).days
                monthly = 25 <= gap <= 35 and 25 <= (b.occurred_at - a.occurred_at).days <= 35
                if (
                    monthly
                    and a.amount_minor == b.amount_minor
                    and abs(t.amount_minor - b.amount_minor) / b.amount_minor >= PRICE_CHANGE_MIN
                ):
                    add(
                        t,
                        "price_change",
                        f"Was {_rs(b.amount_minor)} each month, now {_rs(t.amount_minor)}.",
                    )
            previous.append(t)

        if is_spend and FEE_PATTERN.search(text):
            add(t, "fee", "Looks like a charge or penalty rather than a purchase.")
    return dict(found)


def _ago(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    return "less than an hour" if hours < 1 else f"{hours} h"


_cache_lock = threading.Lock()
# One remembered answer per database and currency: the flags (and the sentences in them) differ
# with the currency being read, and switching between two should not make them evict each other.
_cache: dict[tuple[str | None, str | None], tuple[str, dict[str, list[dict[str, Any]]]]] = {}
_CACHE_MAX = 16


def _automatic(db: Session) -> dict[str, list[dict[str, Any]]]:
    """``compute``, remembered until the data changes.

    Walking every transaction on each page of the list is wasted work while nothing changed. Only
    read-only sessions use the memory: they see one consistent snapshot, so the fingerprint and
    the flags come from the same data. A session that may have written (and may roll back) always
    computes afresh."""
    if db.get_bind().get_execution_options().get(WRITE_OPTION, True):
        return compute(db)
    # Two databases never share an answer, nor do two currencies.
    slot = (db.get_bind().engine.url.database, db.info.get(CURRENCY_KEY))
    # A rebuild recreates every transaction, so the newest id moves with it.
    version = f"{fingerprint.data_version(db)}|{db.scalar(select(func.max(Txn.id)))}"
    with _cache_lock:
        hit = _cache.get(slot)
        if hit is not None and hit[0] == version:
            return hit[1]
    found = compute(db)
    with _cache_lock:
        if slot not in _cache and len(_cache) >= _CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[slot] = (version, found)
    return found


def for_all(db: Session) -> dict[str, dict[str, Any]]:
    """key → {"flags": [...], "flagged": bool, "note": str} for transactions that have any."""
    auto = _automatic(db)
    marked, dismissed = decisions(db)
    out: dict[str, dict[str, Any]] = {}
    for key in {*auto, *marked}:
        flags = [f for f in auto.get(key, []) if f["kind"] not in dismissed.get(key, set())]
        if flags or key in marked:
            out[key] = {"flags": flags, "flagged": key in marked, "note": marked.get(key, "")}
    return out


def recent(db: Session, days: int = RECENT_DAYS, today: datetime | None = None) -> list[Txn]:
    """Transactions with a live flag (or your own mark) in the last ``days`` days, newest first."""
    info = for_all(db)
    if not info:
        return []
    cutoff = (today or datetime.now().astimezone()) - timedelta(days=days)
    rows = db.scalars(select(Txn).where(Txn.key.in_(list(info)))).all()
    keep = [t for t in rows if t.occurred_at >= cutoff or info[t.key]["flagged"]]
    return sorted(keep, key=lambda t: t.occurred_at, reverse=True)


def payee_history(db: Session, txn: Txn) -> dict[str, Any] | None:
    """How this payee usually looks: how often, how much, and where this payment sits."""
    payee = _payee(txn)
    if not payee:
        return None
    rows = [
        t
        for t in db.scalars(
            select(Txn).where(
                Txn.status == "posted",
                Txn.direction == txn.direction,
                Txn.counterparty.is_not(None),
            )
        )
        if _payee(t) == payee
    ]
    if len(rows) < 2:
        return None
    amounts = [t.amount_minor for t in rows]
    categories: dict[str, int] = defaultdict(int)
    for t in rows:
        if t.category:
            categories[t.category] += 1
    median = statistics.median(amounts)
    return {
        "count": len(rows),
        "total": sum(amounts),
        "average": round(sum(amounts) / len(amounts)),
        "median": round(median),
        "largest": max(amounts),
        "first": min(t.occurred_at for t in rows).date().isoformat(),
        "last": max(t.occurred_at for t in rows).date().isoformat(),
        "usual_category": max(categories, key=lambda c: categories[c]) if categories else None,
        "times_usual": round(txn.amount_minor / median, 1) if median else None,
    }


def suggestion(
    db: Session, txn: Txn, cache: dict[str, list[Txn]] | None = None
) -> dict[str, Any] | None:
    """For a transaction waiting in review: what you decided for this payee before, if steady."""
    payee = _payee(txn)
    if not payee:
        return None
    if cache is None:
        cache = decided_by_payee(db)
    rows = [t for t in cache.get(payee, []) if t.direction == txn.direction]
    if len(rows) < 2:
        return None
    tally: dict[tuple[str, str | None], int] = defaultdict(int)
    for t in rows:
        tally[(t.txn_type, t.category)] += 1
    (kind, category), count = max(tally.items(), key=lambda kv: kv[1])
    if count < 2 or count / len(rows) < 0.7:
        return None
    return {"txn_type": kind, "category": category, "count": count, "of": len(rows)}


def decided_by_payee(db: Session) -> dict[str, list[Txn]]:
    out: dict[str, list[Txn]] = defaultdict(list)
    for t in db.scalars(
        select(Txn).where(
            Txn.status == "posted",
            Txn.needs_review.is_(False),
            Txn.txn_type.in_(("expense", "income")),
            Txn.counterparty.is_not(None),
        )
    ):
        out[_payee(t)].append(t)
    return out
