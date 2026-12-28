"""Grouping alerts into one candidate per payment, and reconciling statement rows with them."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from munshi.domain.timeutil import LOCAL
from munshi.ledger.pipeline.context import _Context, _Group
from munshi.ledger.pipeline.identity import identity, statement_identity, txn_key
from munshi.platform.models import Observation
from munshi.sources import registry


def _group(observations: list[Observation], ctx: _Context) -> list[_Group]:
    by_identity: dict[str, _Group] = {}
    groups: list[_Group] = []
    deferred: list[Observation] = []
    texts: list[Observation] = []
    for o in observations:
        if o.template.startswith("sms."):
            texts.append(o)  # placed after the emails, which carry more detail
            continue
        if registry.confirmation_for(o.template) is not None:
            deferred.append(o)
            continue
        ident = identity(o)
        if ident in by_identity:
            existing = by_identity[ident]
            if registry.is_ambiguous_repeat(o.template):
                # Identical auto-debit alerts can be one debit notified twice, or two real
                # debits of the same amount. Count one and ask, unless the user said "separate".
                if ctx.decisions.get(txn_key(ident), {}).get("not_duplicate"):
                    n = sum(1 for g in groups if g.ident.split("#")[0] == ident) + 1
                    split = _Group(o, ident=f"{ident}#{n}")
                    split.notes.append("You said this identical alert was a separate debit.")
                    groups.append(split)
                    continue
                existing.possible_duplicate = True
            existing.corroborating.append(o)
            existing.notes.append("The bank sent this same alert more than once; counted once.")
            continue
        group = _Group(o, ident=ident)
        by_identity[ident] = group
        groups.append(group)

    for o in deferred:
        match = _find_partner(o, groups, ctx)
        if match is not None:
            match.corroborating.append(o)
            confirmation = registry.confirmation_for(o.template)  # always set: it was deferred
            if confirmation is not None:
                match.notes.append(confirmation.note)
        else:
            groups.append(_Group(o, ident=identity(o)))
    for o in texts:
        match = by_identity.get(identity(o)) or _find_sms_partner(o, groups, ctx)
        if match is not None:
            match.corroborating.append(o)
            match.notes.append(SMS_DUPLICATE_NOTE)
            continue
        group = _Group(o, ident=identity(o))
        by_identity.setdefault(group.ident, group)
        groups.append(group)
    groups.sort(key=lambda g: (g.primary.occurred_at, g.primary.id))
    return groups


SMS_DUPLICATE_NOTE = "The bank also sent an SMS for this; counted once."

STATEMENT_ONLY_NOTE = "Only in your bank statement: no alert email was received for this."


def _reconcile(groups: list[_Group], rows: list[Observation], ctx: _Context) -> list[_Group]:
    """Attach statement rows to the alert groups they confirm; unmatched rows become groups."""
    if not rows:
        return groups
    by_ident = {g.ident: g for g in groups}
    # Confirmation alerts assumed to duplicate another payment (a bank's generic "successful"
    # mail): a statement row with their reference proves they were a separate movement of money.
    generic = {
        c.reference: (g, conf)
        for g in groups
        for c in g.corroborating
        if c.reference and (conf := registry.confirmation_for(c.template)) and conf.separate_note
    }
    # Overlapping statements list the same row twice: keep one, remember the copies.
    unique: dict[str, Observation] = {}
    copies: dict[str, list[Observation]] = {}
    for o in sorted(rows, key=lambda r: (r.occurred_at, r.id)):
        base = sid = statement_identity(o)
        first = unique.get(sid)
        if first is not None and first.artifact_id != o.artifact_id:
            copies.setdefault(sid, []).append(o)
            continue
        n = 2
        while first is not None:  # one statement listing two identical rows: both are real
            sid, n = f"{base}#{n}", n + 1
            first = unique.get(sid)
        unique[sid] = o

    claimed: set[int] = set()
    matched: dict[str, _Group] = {}
    new_groups: list[_Group] = []

    def attach(g: _Group, sid: str, o: Observation) -> None:
        g.corroborating.append(o)
        g.absorbed.append(sid)
        g.in_statement = True
        claimed.add(id(g))
        matched[sid] = g
        if g.possible_duplicate:
            g.possible_duplicate = False
            g.notes.append("Checked against your bank statement, which lists each debit.")
        else:
            g.notes.append("Confirmed by your bank statement.")

    for sid, o in unique.items():  # 1. the alert with the same reference
        if not o.reference:
            continue
        g = by_ident.get(identity(o))
        if g is not None and id(g) not in claimed and _same_money(g.primary, o):
            attach(g, sid, o)
        elif o.reference in generic:
            old, confirmation = generic.pop(o.reference)
            receipt = next(c for c in old.corroborating if c.reference == o.reference)
            old.corroborating.remove(receipt)
            if confirmation.note in old.notes:
                old.notes.remove(confirmation.note)
            g = _Group(o, ident=identity(o), corroborating=[receipt], in_statement=True)
            g.notes.append(confirmation.separate_note)
            claimed.add(id(g))
            matched[sid] = g
            new_groups.append(g)

    # Step 2 only ever pairs a row with an alert of the same direction and amount that also went
    # by the same rail, or to the same account (banks don't name a transfer's rail alike).
    buckets: dict[tuple[str, str, int, str], list[_Group]] = defaultdict(list)
    to_account: dict[tuple[str, str, int, str], list[_Group]] = defaultdict(list)
    for g in groups:
        p = g.primary
        if p.status == "success":
            buckets[(p.rail, p.direction, p.amount_minor, p.currency)].append(g)
            if p.counterparty_account:
                to_account[
                    (p.counterparty_account, p.direction, p.amount_minor, p.currency)
                ].append(g)

    for sid, o in unique.items():  # 2. no shared reference: same rail, amount and day (±1)
        if sid in matched:
            continue
        money = (o.direction, o.amount_minor, o.currency)
        candidates = list(buckets.get((o.rail, *money), []))
        if o.counterparty_account:
            same = to_account.get((o.counterparty_account, *money), [])
            candidates += [g for g in same if g.primary.rail != o.rail]
        if not candidates:
            continue
        account = ctx.resolve_account(o)
        day = _statement_day(o)
        best: tuple[int, datetime] | None = None
        choice: _Group | None = None
        for g in candidates:
            p = g.primary
            if id(g) in claimed or (o.reference and p.reference and ":" not in p.reference):
                continue
            gap = abs((p.occurred_at.astimezone(LOCAL).date() - day).days)
            other = ctx.resolve_account(p)
            if gap > 1 or (other is not None and account is not None and other.id != account.id):
                continue
            rank = (gap, p.occurred_at)
            if best is None or rank < best:
                best, choice = rank, g
        if choice is not None:
            attach(choice, sid, o)

    for sid, o in unique.items():  # 3. rows no alert reported
        if sid not in matched:
            # An alert can hold this reference yet be another payment: the row needs its own key.
            ident = f"{sid}:statement" if sid in by_ident else sid
            g = _Group(o, ident=ident, in_statement=True)
            g.notes.append(STATEMENT_ONLY_NOTE)
            matched[sid] = g
            new_groups.append(g)

    for sid, extra in copies.items():
        matched[sid].corroborating.extend(extra)
    out = groups + new_groups
    out.sort(key=lambda g: (g.primary.occurred_at, g.primary.id))
    return out


def _same_money(alert: Observation, row: Observation) -> bool:
    """A shared reference is not proof on its own: the money has to go the same way and, in the
    same currency, be the same amount. Anything else stays visible as a separate item."""
    return alert.direction == row.direction and (
        alert.currency != row.currency or alert.amount_minor == row.amount_minor
    )


def _statement_day(o: Observation) -> date:
    raw = o.extra.get("statement_date")
    return date.fromisoformat(raw) if raw else o.occurred_at.astimezone(LOCAL).date()


def _find_partner(o: Observation, groups: list[_Group], ctx: _Context) -> _Group | None:
    key = txn_key(identity(o))
    if ctx.decisions.get(key, {}).get("not_duplicate"):
        return None
    confirmation = registry.confirmation_for(o.template)
    window = timedelta(minutes=confirmation.window_minutes if confirmation else 30)
    candidates = [
        g
        for g in groups
        if g.primary.direction == "debit"
        and g.primary.status == "success"
        and g.primary.amount_minor == o.amount_minor
        and g.primary.currency == o.currency
        and abs(g.primary.occurred_at - o.occurred_at) <= window
        and not any(c.template == o.template for c in g.corroborating)
    ]
    # Only attach when exactly one candidate exists; ambiguity stays visible as its own item.
    return candidates[0] if len(candidates) == 1 else None


def _find_sms_partner(o: Observation, groups: list[_Group], ctx: _Context) -> _Group | None:
    """The alert (email, or an earlier SMS) this SMS reports again: same bank, direction and
    amount, within half an hour (the same day for date-only alerts), and no conflicting
    reference. Only a single candidate is attached; ambiguity stays visible as its own item."""
    if ctx.decisions.get(txn_key(identity(o)), {}).get("not_duplicate"):
        return None
    day = o.occurred_at.astimezone(LOCAL).date()

    def close(g: _Group) -> bool:
        p = g.primary
        if not p.time_known:
            return p.occurred_at.astimezone(LOCAL).date() == day
        return abs(p.occurred_at - o.occurred_at) <= timedelta(minutes=30)

    candidates = [
        g
        for g in groups
        if g.primary.institution == o.institution
        and g.primary.direction == o.direction
        and g.primary.amount_minor == o.amount_minor
        and g.primary.currency == o.currency
        and not (o.reference and g.primary.reference and o.reference != g.primary.reference)
        and close(g)
        and not any(x.template == o.template for x in (g.primary, *g.corroborating))
    ]
    return candidates[0] if len(candidates) == 1 else None
