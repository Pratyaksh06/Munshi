"""A trail as the app shows it: per transfer, per refund, and the whole report."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger.statements import _masked
from munshi.ledger.trail.engine import Trail
from munshi.ledger.trail.model import (
    BACK_TO_YOU,
    DIRECT_DAYS,
    KIND_LABELS,
    SPENT,
    TO_PEOPLE,
    Step,
    _refs,
)
from munshi.platform.models import Txn


def _name(people: dict[int, str], path: tuple[int, ...]) -> str:
    return " → ".join(people.get(pid, "?") for pid in path)


def step_json(s: Step, people: dict[int, str]) -> dict[str, Any]:
    return {
        "amount": s.amount,
        "kind": s.kind,
        "kind_label": KIND_LABELS.get(s.kind, "Moved on" if s.kind == "moved" else "Into FD/RD"),
        "label": s.label,
        "category": s.category,
        "date": s.day.isoformat() if s.day else None,
        "holder": people.get(s.holder),
        "via": _name(people, s.path),
        "row": s.row,
        "rule": s.rule,
    }


def for_transfer(db: Session, key: str, trail: Trail | None = None) -> dict[str, Any] | None:
    """Where the money of one of your transfers to family went."""
    trail = trail or Trail(db)
    people = {a.person.id: a.person.name for a in trail.accounts.values()}
    final = [s for s in trail.finals() if s.txn_key == key]
    if not final and not any(t.key == key for t in trail.mine_by_obs.values()):
        return None
    journey = [s for s in trail.steps if s.txn_key == key and s.kind in ("moved", "deposit")]
    by_kind: dict[str, int] = defaultdict(int)
    for s in final:
        by_kind[s.kind] += s.amount
    return {
        "key": key,
        "summary": [
            {"kind": k, "label": KIND_LABELS[k], "amount": v}
            for k, v in sorted(by_kind.items(), key=lambda kv: -kv[1])
        ],
        "final": [step_json(s, people) for s in sorted(final, key=lambda s: s.day or date.max)],
        "journey": [step_json(s, people) for s in sorted(journey, key=lambda s: s.day or date.max)],
    }


def for_return(db: Session, key: str, trail: Trail | None = None) -> dict[str, Any] | None:
    """Money a family member sent you: how much was your own money coming back."""
    trail = trail or Trail(db)
    obs_id = next((o for o, t in trail.mine_by_obs.items() if t.key == key), None)
    if obs_id is None:
        return None
    steps = [s for s in trail.steps if s.obs_id == obs_id and s.kind == BACK_TO_YOU]
    yours = sum(s.amount for s in steps if s.source == "you")
    return {
        "key": key,
        "yours": yours,
        "theirs": sum(s.amount for s in steps) - yours,
        "from_transfers": sorted({s.txn_key for s in steps if s.txn_key}),
    }


def for_txn(db: Session, txn: Txn) -> dict[str, Any] | None:
    """The trail of one of your transactions with family, if their statement is uploaded."""
    if txn.txn_type != "family" or txn.status != "posted":
        return None
    trail = Trail(db)
    if txn.person_id not in trail.accounts:
        return None
    if txn.direction == "debit":
        return {"sent": for_transfer(db, txn.key, trail)}
    return {"returned": for_return(db, txn.key, trail)}


def report(db: Session) -> dict[str, Any]:
    trail = Trail(db)
    people = {a.person.id: a.person.name for a in trail.accounts.values()}
    finals = trail.finals()
    yours = [s for s in finals if s.source == "you"]

    def buckets(steps: list[Step]) -> dict[str, Any]:
        by_kind: dict[str, int] = defaultdict(int)
        spent: dict[str, int] = defaultdict(int)
        others: dict[str, int] = defaultdict(int)
        for s in steps:
            by_kind[s.kind] += s.amount
            if s.kind == SPENT:
                spent[s.category or "Uncategorized"] += s.amount
            if s.kind == TO_PEOPLE:
                others[s.label.split(": ", 1)[-1]] += s.amount
        return {
            "by_kind": [
                {"kind": k, "label": KIND_LABELS[k], "amount": by_kind.get(k, 0)}
                for k in KIND_LABELS
            ],
            "spent_by_category": sorted(
                ({"category": k, "amount": v} for k, v in spent.items()), key=lambda r: -r["amount"]
            ),
            "paid_to": sorted(
                ({"name": k, "amount": v} for k, v in others.items()), key=lambda r: -r["amount"]
            ),
        }

    holders = []
    for pid, acct in trail.accounts.items():
        mine_in = sum(
            o.amount_minor
            for o in acct.rows
            if o.id in trail.mine_by_obs and o.direction == "credit"
        )
        rows = []
        share: dict[int, int] = defaultdict(int)
        for s in trail.steps:
            if s.obs_id is not None and s.source == "you" and s.holder == pid:
                share[s.obs_id] += s.amount
        for o in acct.rows:
            t = trail.mine_by_obs.get(o.id)
            pair = trail.family_pair.get(o.id)
            rows.append(
                {
                    "row": o.extra.get("statement_row"),
                    "date": o.extra.get("statement_date"),
                    "direction": o.direction,
                    "amount": o.amount_minor,
                    "description": (_masked(o.extra.get("description"), o.account_hint) or "")[
                        :120
                    ],
                    "category": trail._cat(o, acct),
                    "your_share": share.get(o.id, 0)
                    if o.direction == "debit"
                    else (o.amount_minor if t else 0),
                    "linked_key": t.key if t else None,
                    "family_link": next(
                        (
                            a.person.name
                            for a in trail.accounts.values()
                            if pair is not None and pair in a.rows
                        ),
                        None,
                    ),
                }
            )
        holders.append(
            {
                "person_id": pid,
                "name": acct.person.name,
                "relationship": acct.person.relationship,
                "received_from_you": mine_in,
                "your_money": buckets([s for s in yours if s.holder == pid]),
                "rows": rows,
            }
        )

    links = []
    for d_id, c in trail.family_pair.items():
        if c.direction != "credit":
            continue
        a = next(x for x in trail.accounts.values() if any(r.id == d_id for r in x.rows))
        b = next(x for x in trail.accounts.values() if c in x.rows)
        d = next(r for r in a.rows if r.id == d_id)
        links.append(
            {
                "from": a.person.name,
                "to": b.person.name,
                "date": d.extra.get("statement_date"),
                "amount": d.amount_minor,
                "how": "same reference" if _refs(d) & _refs(c) else "same amount within 2 days",
                "your_money": sum(
                    p.amount for p in trail.passed.get(d_id, []) if p.source == "you"
                ),
            }
        )
    links.sort(key=lambda r: r["date"] or "")

    transfers = []
    for t in sorted(
        {t.key: t for t in trail.mine_by_obs.values()}.values(), key=lambda t: t.occurred_at
    ):
        if t.direction != "debit":
            continue
        tr = for_transfer(db, t.key, trail)
        if tr:
            transfers.append(
                {
                    "key": t.key,
                    "date": t.occurred_at.astimezone(LOCAL).date().isoformat(),
                    "amount": t.amount_minor,
                    "to": people.get(t.person_id or 0, ""),
                    "summary": tr["summary"],
                }
            )
    sent = sum(t["amount"] for t in transfers)
    return {
        "method": (
            "Money in an account is interchangeable, so the trail uses two rules: an exact amount "
            f"that leaves within {DIRECT_DAYS} days of arriving is the same money (direct); "
            "otherwise the oldest money is used first, and money sent back to you is taken from "
            "your money first. FD/RD bookings keep track of whose money went in."
        ),
        "your_money": {"sent": sent, **buckets(yours)},
        "holders": holders,
        "family_links": links,
        "transfers": transfers,
        "unpaired_from_you": [
            t.key
            for t in db.scalars(select(Txn).where(Txn.txn_type == "family", Txn.status == "posted"))
            if t.person_id in trail.accounts
            and t.key not in {x.key for x in trail.mine_by_obs.values()}
        ],
    }
