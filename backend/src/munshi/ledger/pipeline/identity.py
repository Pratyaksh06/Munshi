"""Stable identities and keys: what makes two observations the same transaction."""

from __future__ import annotations

import hashlib

from munshi.platform.models import Observation


def _cur(o: Observation) -> str:
    """Part of an identity only for currencies other than rupees: the keys of rows made before
    currencies existed must stay as they were (decisions are stored against them)."""
    return "" if o.currency == "INR" else f"@{o.currency}"


def identity(o: Observation) -> str:
    if o.reference:
        return f"{o.institution}:{o.reference}"
    stamp = o.occurred_at.strftime("%Y%m%d%H%M")
    return (
        f"{o.institution}:{o.template}:{o.account_hint}:{o.direction}:{o.amount_minor}"
        f"{_cur(o)}:{stamp}:{o.counterparty_name or ''}"
    )


def statement_identity(o: Observation) -> str:
    """A statement row's identity: its reference when it has one (shared with the alert), else
    the bank's own row reference. Equal across overlapping statements of the same account."""
    if o.reference:
        return identity(o)
    day = o.extra.get("statement_date") or o.occurred_at.date().isoformat()
    ref = o.extra.get("bank_ref") or o.extra.get("description") or ""
    return (
        f"{o.institution}:stmt:{o.account_hint}:{day}:{o.direction}:{o.amount_minor}{_cur(o)}:{ref}"
    )


def txn_key(identity: str) -> str:
    return hashlib.sha1(identity.encode()).hexdigest()[:20]  # noqa: S324 (identifier, not security)
