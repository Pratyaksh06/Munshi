"""Transaction queries shared by the web API and the MCP server."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Select, or_, select

from munshi.domain.timeutil import LOCAL
from munshi.ledger import reports
from munshi.platform.models import Txn


def like_pattern(text: str) -> str:
    r"""``%text%`` for ILIKE with ``\`` as the escape: % and _ typed by the user are literal."""
    escaped = text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    return f"%{escaped}%"


def filtered_txns(
    *,
    start: date | None = None,
    end: date | None = None,
    q: str | None = None,
    txn_type: str | None = None,
    category: str | None = None,
    review: bool | None = None,
    person_id: int | None = None,
) -> Select[Txn]:
    """The transaction query behind the list, the CSV export and the MCP search."""
    stmt = select(Txn)
    if start or end:
        lo, hi = reports.local_bounds(start or date(2000, 1, 1), end or datetime.now(LOCAL).date())
        stmt = stmt.where(Txn.occurred_at >= lo, Txn.occurred_at < hi)
    if q:
        like = like_pattern(q)
        stmt = stmt.where(
            or_(
                Txn.counterparty.ilike(like, escape="\\"),
                Txn.reference.ilike(like, escape="\\"),
                Txn.category.ilike(like, escape="\\"),
                Txn.note.ilike(like, escape="\\"),
            )
        )
    if txn_type:
        stmt = stmt.where(Txn.txn_type == txn_type)
    if category:
        stmt = stmt.where(Txn.category == category)
    if review is not None:
        stmt = stmt.where(Txn.needs_review == review)
    if person_id is not None:
        stmt = stmt.where(Txn.person_id == person_id)
    return stmt
