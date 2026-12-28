"""Connected transactions: 2-4 transactions the user ties into one story.

Real life often spans several transactions, some on someone else's account: a standing desk
bought on a friend's credit card and paid back by UPI; money sent to mother who passes it to an
aunt; a loan given and repaid in three parts. A group records that they belong together, with a
title and a note. Each member keeps its own classification (the purchase is spending, the
repayment is not), so nothing is counted twice.

Membership is stored as a ``Decision`` (kind ``group``) on each transaction's stable key, so it
survives rebuilds, backups and re-uploaded statements like any other answer.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from munshi.platform.models import Decision, TxnGroup

KIND = "group"
MAX_MEMBERS = 4


class GroupError(Exception):
    pass


def group_id_of(db: Session, key: str) -> int | None:
    value = db.scalar(select(Decision.value).where(Decision.txn_key == key, Decision.kind == KIND))
    return int(value) if value and value.isdigit() else None


def members(db: Session, group_id: int) -> list[str]:
    return list(
        db.scalars(
            select(Decision.txn_key)
            .where(Decision.kind == KIND, Decision.value == str(group_id))
            .order_by(Decision.id)
        )
    )


def connect(
    db: Session, key: str, others: list[str], title: str | None = None, note: str | None = None
) -> TxnGroup:
    """Put ``key`` and ``others`` in one group (``key``'s, or a new one)."""
    others = [k for k in dict.fromkeys(others) if k != key]
    if not others:
        raise GroupError("Choose at least one other transaction.")
    for k in others:
        gid = group_id_of(db, k)
        if gid is not None and gid != group_id_of(db, key):
            raise GroupError("One of those transactions is already connected to another story.")
    gid = group_id_of(db, key)
    group = db.get(TxnGroup, gid) if gid is not None else None
    current = members(db, group.id) if group else [key]
    combined = list(dict.fromkeys([*current, *others]))
    if len(combined) > MAX_MEMBERS:
        raise GroupError(f"A story connects at most {MAX_MEMBERS} transactions.")
    if group is None:
        group = TxnGroup(title=(title or "Connected transactions").strip()[:120], note=note)
        db.add(group)
        db.flush()
    else:
        if title:
            group.title = title.strip()[:120]
        if note is not None:
            group.note = note or None
    for k in combined:
        if group_id_of(db, k) is None:
            db.add(Decision(txn_key=k, kind=KIND, value=str(group.id)))
    db.flush()
    return group


def disconnect(db: Session, key: str) -> None:
    """Take ``key`` out of its group; a group left with one member is removed."""
    gid = group_id_of(db, key)
    if gid is None:
        return
    db.execute(delete(Decision).where(Decision.txn_key == key, Decision.kind == KIND))
    db.flush()
    rest = members(db, gid)
    if len(rest) < 2:
        db.execute(delete(Decision).where(Decision.kind == KIND, Decision.value == str(gid)))
        group = db.get(TxnGroup, gid)
        if group is not None:
            db.delete(group)
    db.flush()


def titles_for(db: Session, keys: list[str]) -> dict[str, dict[str, object]]:
    """{txn key: {id, title, size}} for the keys that are in a group."""
    if not keys:
        return {}
    rows = list(
        db.execute(
            select(Decision.txn_key, Decision.value).where(
                Decision.kind == KIND, Decision.txn_key.in_(keys)
            )
        ).all()
    )
    ids = {int(v) for _, v in rows if v and v.isdigit()}
    if not ids:
        return {}
    groups = {g.id: g for g in db.scalars(select(TxnGroup).where(TxnGroup.id.in_(ids)))}
    sizes: dict[int, int] = defaultdict(int)
    for (value,) in db.execute(
        select(Decision.value).where(
            Decision.kind == KIND, Decision.value.in_([str(i) for i in ids])
        )
    ).all():
        if value:
            sizes[int(value)] += 1
    return {
        k: {"id": groups[int(v)].id, "title": groups[int(v)].title, "size": sizes[int(v)]}
        for k, v in rows
        if v and v.isdigit() and int(v) in groups
    }
