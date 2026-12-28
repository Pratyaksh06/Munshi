"""Following each piece of money through the family's accounts."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.ledger import categories as cat
from munshi.ledger import pipeline
from munshi.ledger.statements import _masked, classify_row
from munshi.ledger.trail.model import (
    BACK_TO_YOU,
    CASH,
    DIRECT_DAYS,
    IN_ACCOUNT,
    IN_DEPOSIT,
    KIND_LABELS,
    OTHER_ACCOUNT,
    SPENT,
    STANDING,
    TO_PEOPLE,
    UNKNOWN,
    Piece,
    Step,
    _Account,
    _day,
    _order,
    _row_identity,
)
from munshi.ledger.trail.pairing import _Pairing
from munshi.platform.models import Observation, Person, Statement


class Trail(_Pairing):
    def __init__(self, db: Session) -> None:
        self.db = db
        self.me = pipeline.self_person(db)
        people = {p.id: p for p in db.scalars(select(Person))}
        self.family = [p for p in people.values() if p.relationship in cat.FAMILY_RELATIONSHIPS]
        owners: dict[int, int] = dict(
            db.execute(select(Statement.artifact_id, Statement.person_id)).all()
        )
        rows: dict[int, list[Observation]] = defaultdict(list)
        # Overlapping statements list the same row twice; one statement can list two identical
        # rows that are both real (two equal fees on a day). So the n-th copy of a row within
        # one statement is the same as the n-th copy in another, never the (n+1)-th.
        seen: dict[int, set[tuple[str, int]]] = defaultdict(set)
        nth: dict[tuple[int, str], int] = defaultdict(int)
        query = select(Observation).order_by(Observation.artifact_id, Observation.seq)
        for o in db.scalars(query):
            pid = owners.get(o.artifact_id)
            if pid is None or pid == self.me.id or pid not in people:
                continue
            ident = _row_identity(o)
            nth[(o.artifact_id, ident)] += 1
            copy = (ident, nth[(o.artifact_id, ident)])
            if copy in seen[pid]:
                continue
            seen[pid].add(copy)
            rows[pid].append(o)
        self.accounts = {
            pid: _Account(people[pid], sorted(rs, key=_order)) for pid, rs in rows.items()
        }
        self.openings = self._openings()
        self.mine_by_obs = {}
        self.family_pair = {}
        self._pair_with_you()
        self._pair_family()
        self.steps: list[Step] = []
        self.passed: dict[int, list[Piece]] = {}  # family debit obs id -> pieces it carried
        # debit reference -> (its row, the pieces it took), to undo a failed payment
        self.taken: dict[str, tuple[int, list[Piece]]] = {}
        self.standing_ids = {
            m.group(1)
            for a in self.accounts.values()
            for o in a.rows
            if (
                m := re.search(
                    r"standing instruction\s+(\w+)", o.extra.get("description") or "", re.I
                )
            )
        }
        self.done: set[int] = set()
        self.category: dict[int, str] = {}
        self._run()

    def _run(self) -> None:
        for pid, acct in self.accounts.items():
            start, opening = self.openings.get(
                pid, (_day(acct.rows[0]) if acct.rows else date.min, 0)
            )
            if opening > 0:
                acct.pieces.append(Piece("own", opening, None, (pid,), -pid, start))
        order = sorted(((*_order(o), pid) for pid, a in self.accounts.items() for o in a.rows))
        where = {o_id: pid for _, _, o_id, pid in order}
        rows = {o.id: o for a in self.accounts.values() for o in a.rows}
        waiting: set[int] = set()

        def process(o_id: int) -> None:
            if o_id in self.done:
                return
            o, pid = rows[o_id], where[o_id]
            pair = self.family_pair.get(o_id)
            if o.direction == "credit" and pair is not None and pair.id not in self.done:
                if pair.id in waiting:  # two rows waiting on each other: treat as own
                    self._credit(o, self.accounts[pid], force_own=True)
                    self.done.add(o_id)
                    return
                waiting.add(o_id)
                # Everything on the sender's account up to and including that debit first.
                sender = self.accounts[where[pair.id]]
                for earlier in sender.rows:
                    process(earlier.id)
                    if earlier.id == pair.id:
                        break
                waiting.discard(o_id)
            if o_id in self.done:
                return
            # Rows of one account are processed in their order.
            acct = self.accounts[pid]
            for earlier in acct.rows:
                if earlier.id == o_id:
                    break
                if earlier.id not in self.done:
                    process(earlier.id)
            if o_id in self.done:
                return
            self.done.add(o_id)
            if o.direction == "credit":
                self._credit(o, acct)
            elif o.direction == "debit":
                self._debit(o, acct)

        for _, _, o_id, _ in order:
            process(o_id)
        for pid, acct in self.accounts.items():
            for p in acct.pieces:
                self._step(
                    p, pid, IN_ACCOUNT, KIND_LABELS[IN_ACCOUNT], None, None, None, None, "end"
                )
            for p in acct.deposits:
                self._step(
                    p, pid, IN_DEPOSIT, KIND_LABELS[IN_DEPOSIT], None, None, None, None, "end"
                )
            for p in acct.internal:
                self._step(
                    p, pid, IN_ACCOUNT, KIND_LABELS[IN_ACCOUNT], None, None, None, None, "end"
                )

    def _cat(self, o: Observation, acct: _Account) -> str:
        if o.id not in self.category:
            if o.id in self.mine_by_obs:
                self.category[o.id] = "With you"
            elif o.id in self.family_pair:
                self.category[o.id] = "With family"
            elif o.direction == "debit" and self._standing(o):
                self.category[o.id] = "Standing instruction"
            else:
                self.category[o.id] = classify_row(o, acct.person, self.me, self.family)
        return self.category[o.id]

    def _standing(self, o: Observation) -> bool:
        """A standing-instruction debit (some banks print its id alone on most months)."""
        desc = (o.extra.get("description") or "").strip()
        return bool(
            re.search(r"standing instruction", desc, re.I)
            or any(desc == sid for sid in self.standing_ids)
        )

    def _credit(self, o: Observation, acct: _Account, force_own: bool = False) -> None:
        pid, day = acct.person.id, _day(o)
        mine = self.mine_by_obs.get(o.id)
        pair = None if force_own else self.family_pair.get(o.id)
        if mine is not None:
            acct.pieces.append(Piece("you", o.amount_minor, mine.key, (pid,), o.id, day))
        elif pair is not None and pair.id in self.passed:
            for p in self.passed[pair.id]:
                acct.pieces.append(replace(p, path=(*p.path, pid), arrival=o.id, since=day))
        elif o.rail == "internal":
            back = self._take(acct.internal, o.amount_minor, prefer_yours=False, exact=True)
            for p in back:
                acct.pieces.append(replace(p, arrival=o.id, since=day))
            left = o.amount_minor - sum(p.amount for p in back)
            if left > 0:
                acct.pieces.append(Piece("own", left, None, (pid,), o.id, day))
        elif o.rail == "deposit" or self._cat(o, acct) == "Investments":
            # Deposit proceeds: the tags that went in come back; above that is interest.
            left = o.amount_minor
            back = self._take(acct.deposits, left, prefer_yours=False)
            for p in back:
                acct.pieces.append(replace(p, arrival=o.id, since=day))
                left -= p.amount
            if left > 0:
                acct.pieces.append(Piece("own", left, None, (pid,), o.id, day))
        elif o.original_reference and o.original_reference in self.taken:
            # A failed payment credited back: the same money returns, and the payment's place
            # in the trail is undone.
            debit_id, pieces = self.taken.pop(o.original_reference)
            self.steps = [s for s in self.steps if s.obs_id != debit_id]
            for p in pieces:
                acct.pieces.append(replace(p, arrival=o.id, since=day))
        else:
            acct.pieces.append(Piece("own", o.amount_minor, None, (pid,), o.id, day))

    def _debit(self, o: Observation, acct: _Account) -> None:
        pid, day, amount = acct.person.id, _day(o), o.amount_minor
        category = self._cat(o, acct)
        if o.id in self.mine_by_obs:
            pieces, rule = self._take(acct.pieces, amount, prefer_yours=True), "yours_first"
        else:
            pieces, rule = self._direct(acct, amount, day)
        if o.reference:
            self.taken[o.reference] = (o.id, [replace(p) for p in pieces])
        label = self._label(o, category)
        row = o.extra.get("statement_row")
        if o.id in self.family_pair:
            self.passed[o.id] = pieces
            for p in pieces:
                self._step(p, pid, "moved", label, category, day, row, o.id, rule)
            return
        if o.rail == "internal":
            acct.internal.extend(pieces)
            return
        if o.rail == "deposit" or category == "Investments":
            for p in pieces:
                acct.deposits.append(replace(p, since=day))
                self._step(p, pid, "deposit", label, category, day, row, o.id, rule)
            return
        kind = (
            BACK_TO_YOU
            if o.id in self.mine_by_obs
            else CASH
            if category == "Cash withdrawals"
            else TO_PEOPLE
            if category in ("Payments to people", "With family")
            else STANDING
            if category == "Standing instruction"
            else OTHER_ACCOUNT
            if category == "Own transfers"
            else SPENT
        )
        for p in pieces:
            self._step(p, pid, kind, label, category, day, row, o.id, rule)

    def _label(self, o: Observation, category: str) -> str:
        if o.id in self.mine_by_obs:
            return "Sent back to you"
        pair = self.family_pair.get(o.id)
        if pair is not None:
            to = next(a.person.name for a in self.accounts.values() if pair in a.rows)
            return f"To {to}"
        name = _masked(o.counterparty_name, o.account_hint) or o.extra.get("description") or ""
        return f"{category}: {name}"[:120] if name else category

    def _direct(self, acct: _Account, amount: int, day: date) -> tuple[list[Piece], str]:
        """The exact money that arrived in one credit within DIRECT_DAYS, untouched."""
        arrivals: dict[int, list[Piece]] = defaultdict(list)
        for p in acct.pieces:
            arrivals[p.arrival].append(p)
        for arrival, ps in reversed(list(arrivals.items())):
            if arrival < 0 or (day - ps[0].since).days > DIRECT_DAYS:
                continue
            total = sum(p.amount for p in ps)
            if total == amount and self._untouched(arrival, total):
                for p in ps:
                    acct.pieces.remove(p)
                return ps, "direct"
        return self._take(acct.pieces, amount, prefer_yours=False), "pooled"

    def _untouched(self, arrival: int, total: int) -> bool:
        o = next((r for a in self.accounts.values() for r in a.rows if r.id == arrival), None)
        return o is not None and o.amount_minor == total

    def _take(
        self, pieces: list[Piece], amount: int, prefer_yours: bool, exact: bool = False
    ) -> list[Piece]:
        """Take ``amount`` from ``pieces``, oldest first (your money first if asked). With
        ``exact``, take only what is there (no "not traceable" shortfall)."""
        out: list[Piece] = []
        order = sorted(
            range(len(pieces)),
            key=lambda i: (0 if prefer_yours and pieces[i].source == "you" else 1, i),
        )
        need = amount
        emptied: list[int] = []
        for i in order:
            if need <= 0:
                break
            p = pieces[i]
            use = min(p.amount, need)
            out.append(replace(p, amount=use))
            p.amount -= use
            need -= use
            if p.amount == 0:
                emptied.append(i)
        for i in sorted(emptied, reverse=True):
            del pieces[i]
        if need > 0 and not exact:  # more paid out than the data shows was there
            out.append(Piece("own", need, None, (), 0, date.min))
        return out

    def _step(
        self,
        p: Piece,
        holder: int,
        kind: str,
        label: str,
        category: str | None,
        day: date | None,
        row: int | None,
        obs_id: int | None,
        rule: str,
    ) -> None:
        if p.arrival == 0 and not p.path:
            kind, label = UNKNOWN, "Paid out more than the statements show was in the account"
        self.steps.append(
            Step(
                p.amount,
                p.source,
                p.txn_key,
                holder,
                p.path or (holder,),
                kind,
                label,
                category,
                day,
                row,
                obs_id,
                rule,
            )
        )

    # ------------------------------------------------------------ views

    def finals(self) -> list[Step]:
        return [s for s in self.steps if s.kind in KIND_LABELS]
