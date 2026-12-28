"""Exports (transactions CSV, everything as JSON) and the change history (audit log)."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from datetime import date
from typing import Any

from fastapi import APIRouter, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from munshi.api.common import account_json, filtered_txns, lookups, person_json, today
from munshi.api.deps import CurrentSession, DbSession
from munshi.domain.money import Money
from munshi.domain.timeutil import LOCAL
from munshi.ledger import capack, statements
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Account, AuditLog, Decision, Person, Rule, Txn

router = APIRouter(prefix="/api", tags=["export"])

CSV_HEADER = [
    "date",
    "direction",
    "amount",
    "currency",
    "type",
    "category",
    "purpose",
    "counterparty",
    "person",
    "account",
    "reference",
    "status",
    "needs_review",
    "note",
]


def _cell(value: object) -> str:
    """Neutralise spreadsheet formula injection (cells starting with = + - @ tab CR)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/export/transactions.csv")
def export_csv(
    db: DbSession,
    _s: CurrentSession,
    start: date | None = None,
    end: date | None = None,
    q: str | None = Query(default=None, max_length=100),
    txn_type: str | None = None,
    category: str | None = None,
    review: bool | None = None,
    person_id: int | None = None,
) -> StreamingResponse:
    """Every matching transaction (same filters as the list), oldest first, no row limit."""
    stmt = filtered_txns(
        start=start,
        end=end,
        q=q,
        txn_type=txn_type,
        category=category,
        review=review,
        person_id=person_id,
    ).order_by(Txn.occurred_at, Txn.id)
    people, accounts = lookups(db)
    rows = list(db.scalars(stmt))  # read now: the session closes when the response starts

    def lines() -> Iterator[str]:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(CSV_HEADER)
        for i, t in enumerate(rows):
            writer.writerow(
                [
                    _cell(x)
                    for x in (
                        t.occurred_at.astimezone(LOCAL).isoformat(),
                        t.direction,
                        f"{Money(t.amount_minor, t.currency).to_decimal():f}",
                        t.currency,
                        t.txn_type,
                        t.category,
                        t.purpose,
                        t.counterparty,
                        people.get(t.person_id) if t.person_id else None,
                        accounts.get(t.account_id) if t.account_id else None,
                        t.reference,
                        t.status,
                        t.needs_review,
                        t.note,
                    )
                ]
            )
            if i % 500 == 0:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()

    return StreamingResponse(
        lines(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=transactions.csv"},
    )


@router.get("/export/ca-pack.zip")
def export_ca_pack(
    db: DbSession, _s: CurrentSession, tax_year: int = Query(ge=2000, le=2100)
) -> Response:
    """A zip of CSV files for one tax year (Apr-Mar; ``tax_year=2026`` is Apr 2026 - Mar 2027)."""
    return Response(
        capack.build(db, tax_year, today()),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=ca-pack-{tax_year}-{tax_year + 1}.zip"
        },
    )


@router.get("/export/all.json")
def export_all(db: DbSession, _s: CurrentSession) -> Response:
    """Everything the user entered or the app derived, to inspect or move elsewhere: every
    currency, each row carrying its own."""
    scope_to_currency(db, None)
    people, accounts = lookups(db)
    data: dict[str, Any] = {
        "exported_on": today().isoformat(),
        "format": "munshi-export-1",
        "amounts": "integer minor units of each row's own currency (paise for INR, cents for USD)",
        "people": [person_json(p) for p in db.scalars(select(Person).order_by(Person.id))],
        "accounts": [account_json(a) for a in db.scalars(select(Account).order_by(Account.id))],
        "rules": [
            {
                "id": r.id,
                "pattern": r.pattern,
                "direction": r.direction,
                "txn_type": r.txn_type,
                "category": r.category,
                "person_id": r.person_id,
                "purpose": r.purpose,
            }
            for r in db.scalars(select(Rule).order_by(Rule.id))
        ],
        "decisions": [
            {
                "txn_key": d.txn_key,
                "kind": d.kind,
                "value": d.value,
                "saved_at": d.created_at.isoformat(),
            }
            for d in db.scalars(select(Decision).order_by(Decision.id))
        ],
        "transactions": [
            {
                "key": t.key,
                "date": t.occurred_at.astimezone(LOCAL).isoformat(),
                "direction": t.direction,
                "amount": t.amount_minor,
                "currency": t.currency,
                "rail": t.rail,
                "reference": t.reference,
                "counterparty": t.counterparty,
                "status": t.status,
                "txn_type": t.txn_type,
                "category": t.category,
                "purpose": t.purpose,
                "person": people.get(t.person_id) if t.person_id else None,
                "account": accounts.get(t.account_id) if t.account_id else None,
                "needs_review": t.needs_review,
                "classified_by": "you" if t.knowledge == "user_confirmed" else "rules",
                "note": t.note,
                "explanation": t.explanation,
            }
            for t in db.scalars(select(Txn).order_by(Txn.occurred_at, Txn.id))
        ],
        "statements": statements.list_statements(db),
    }
    return Response(
        json.dumps(data, ensure_ascii=False, indent=1),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=munshi-export.json"},
    )


@router.get("/audit")
def audit(
    db: DbSession, _s: CurrentSession, limit: int = Query(default=200, ge=1, le=1000)
) -> dict[str, Any]:
    """The latest changes, newest first: what was done to which object, and when."""
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))
    return {
        "items": [
            {
                "id": a.id,
                "at": a.at.astimezone(LOCAL).isoformat(),
                "actor": a.actor,
                "action": a.action,
                "object_type": a.object_type,
                "object_id": a.object_id,
                "details": a.details,
            }
            for a in rows
        ]
    }
