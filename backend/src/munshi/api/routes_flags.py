"""Flags: transactions worth a second look, and the marks you leave on them."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from munshi.api.common import lookups, txn_json
from munshi.api.deps import CurrentSession, DbSession
from munshi.ledger import flags
from munshi.platform.models import Decision, Txn
from munshi.platform.models.audit import record_audit

router = APIRouter(prefix="/api", tags=["flags"])


class FlagIn(BaseModel):
    flagged: bool
    note: str = Field(default="", max_length=255)


class FlagOkIn(BaseModel):
    ok: bool = True


def _txn(db: DbSession, key: str) -> Txn:
    txn = db.scalar(select(Txn).where(Txn.key == key))
    if txn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "transaction not found")
    return txn


def _decision(db: DbSession, key: str, kind: str) -> Decision | None:
    return db.scalar(select(Decision).where(Decision.txn_key == key, Decision.kind == kind))


@router.get("/flags")
def list_flags(
    db: DbSession, _s: CurrentSession, days: int = Query(default=flags.RECENT_DAYS, ge=1, le=3650)
) -> dict[str, Any]:
    """Live flags and your own marks, newest first, with how many of each kind."""
    info = flags.for_all(db)
    people, accounts = lookups(db)
    items = []
    counts: dict[str, int] = {}
    for t in flags.recent(db, days):
        mark = info[t.key]
        for f in mark["flags"]:
            counts[f["kind"]] = counts.get(f["kind"], 0) + 1
        items.append(
            txn_json(t, people, accounts)
            | {"flags": mark["flags"], "flagged": mark["flagged"], "flag_note": mark["note"]}
        )
    return {"items": items, "counts": counts, "days": days}


@router.post("/transactions/{key}/flag")
def mark(key: str, body: FlagIn, db: DbSession, session: CurrentSession) -> dict[str, bool]:
    """Mark a transaction to come back to (or remove the mark). No totals change."""
    _txn(db, key)
    existing = _decision(db, key, "flagged")
    if body.flagged:
        note = body.note.strip() or None
        if existing is None:
            db.add(Decision(txn_key=key, kind="flagged", value=note))
        else:
            existing.value = note
    elif existing is not None:
        db.delete(existing)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.flag" if body.flagged else "txn.unflag",
        object_type="txn",
        object_id=key,
    )
    db.commit()
    return {"flagged": body.flagged}


@router.post("/transactions/{key}/flag-ok")
def looks_fine(key: str, body: FlagOkIn, db: DbSession, session: CurrentSession) -> dict[str, bool]:
    """ "Looks fine": hide the automatic flags on this transaction (or bring them back)."""
    _txn(db, key)
    existing = _decision(db, key, "flag_ok")
    if body.ok:
        kinds = ",".join(sorted(f["kind"] for f in flags.compute(db).get(key, [])))
        if existing is None:
            db.add(Decision(txn_key=key, kind="flag_ok", value=kinds))
        else:
            existing.value = kinds
    elif existing is not None:
        db.delete(existing)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="txn.flag_ok" if body.ok else "txn.flag_undo",
        object_type="txn",
        object_id=key,
    )
    db.commit()
    return {"ok": body.ok}
