"""Deriving every transaction from the observations, and keeping the user's answers."""

from __future__ import annotations

import logging
import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from munshi.domain.text import normalize_name
from munshi.ledger.pipeline.classify import _apply_decisions, _classify
from munshi.ledger.pipeline.common import _review
from munshi.ledger.pipeline.context import RebuildStats, _Context, _Group
from munshi.ledger.pipeline.grouping import _group, _reconcile
from munshi.ledger.pipeline.identity import txn_key
from munshi.ledger.pipeline.refunds import _match_refunds
from munshi.platform.config import Thresholds
from munshi.platform.models import Decision, Observation, Statement, Txn, TxnEvidence
from munshi.sources import registry

log = logging.getLogger("munshi.ledger.pipeline")


def rebuild(db: Session, thresholds: Thresholds | None = None) -> RebuildStats:
    started = time.perf_counter()
    ctx = _Context(db, thresholds or Thresholds())
    observations = list(
        db.scalars(select(Observation).order_by(Observation.occurred_at, Observation.id))
    )
    for o in observations:
        if registry.has_nicknames(o.template):
            ctx.suggest_person(o)

    owners = dict(db.execute(select(Statement.artifact_id, Statement.person_id)).all())
    alerts = [o for o in observations if o.artifact_id not in owners]
    rows = [o for o in observations if owners.get(o.artifact_id) == ctx.me.id]
    groups = _reconcile(_group(alerts, ctx), rows, ctx)
    _carry_decisions(groups, ctx)
    for g in groups:
        p = g.primary
        if p.direction == "debit" and p.status == "success" and p.counterparty_name:
            ctx.debits_to[normalize_name(p.counterparty_name)].append(p.occurred_at)

    db.execute(delete(TxnEvidence))
    db.execute(delete(Txn))
    db.flush()

    by_reference: dict[str, Txn] = {}
    txns: list[tuple[Txn, _Group]] = []
    for group in groups:
        txn = _make_txn(group, ctx)
        txns.append((txn, group))
        if group.primary.reference:
            by_reference[group.primary.reference] = txn

    for txn, group in txns:
        original = by_reference.get(group.primary.original_reference or "")
        _classify(txn, group, ctx, original)
        if group.possible_duplicate and txn.status == "posted":
            _review(
                txn,
                "The bank sent identical alerts for this debit. Was it one debit, or "
                "several of the same amount?",
            )
    _match_refunds([t for t, _ in txns], ctx)
    for txn, _ in txns:
        _apply_decisions(txn, ctx.decisions.get(txn.key, {}))
        if txn.txn_type == "unclassified" and txn.status == "posted" and not txn.needs_review:
            # Money of unknown type is in no total: it must stay in the queue until typed,
            # even after "Looks right".
            _review(txn, "Choose what this was: until then it's in no total.")
        db.add(txn)
    db.flush()
    for txn, group in txns:
        db.add(TxnEvidence(txn_id=txn.id, observation_id=group.primary.id, role="primary"))
        for extra in group.corroborating:
            db.add(TxnEvidence(txn_id=txn.id, observation_id=extra.id, role="corroborating"))
    db.flush()
    stats = RebuildStats(
        observations=len(alerts) + len(rows),
        transactions=len(txns),
        needs_review=sum(1 for t, _ in txns if t.needs_review),
    )
    elapsed = (time.perf_counter() - started) * 1000
    log.info("rebuild: %d txns in %.0f ms", stats.transactions, elapsed)
    return stats


def _carry_decisions(groups: list[_Group], ctx: _Context) -> None:
    """Keep the user's answers when a transaction's key changes.

    A statement row with no alert is keyed by its statement identity. When its alert arrives
    later, the row joins the alert's transaction, whose key is the alert's identity. Answers
    saved under the row's old key move to the new one (answers already on it win).
    """
    for g in groups:
        primary = txn_key(g.ident)
        for old in {txn_key(sid) for sid in g.absorbed} - {primary}:
            moved = ctx.decisions.pop(old, None)
            if not moved:
                continue
            target = ctx.decisions.setdefault(primary, {})
            for kind, value in moved.items():
                existing = ctx.db.scalar(
                    select(Decision).where(Decision.txn_key == old, Decision.kind == kind)
                )
                if existing is None:
                    continue
                if kind in target:
                    ctx.db.delete(existing)
                else:
                    existing.txn_key = primary
                    target[kind] = value
            log.info("carried %d saved answer(s) to a re-keyed transaction", len(moved))
    ctx.db.flush()


def _make_txn(group: _Group, ctx: _Context) -> Txn:
    o = group.primary
    account = ctx.resolve_account(o)
    if account is None:
        for extra in group.corroborating:
            account = ctx.resolve_account(extra) if extra.account_hint else None
            if account:
                break
    return Txn(
        key=txn_key(group.ident),
        account_id=account.id if account else None,
        direction=o.direction,
        amount_minor=o.amount_minor,
        currency=o.currency,
        occurred_at=o.occurred_at,
        time_known=o.time_known,
        rail=o.rail,
        reference=o.reference,
        counterparty=o.counterparty_name,
        status="posted" if o.status == "success" else "failed",
        txn_type="unclassified",
        explanation=list(group.notes),
        needs_review=False,
        knowledge="inferred",
    )
