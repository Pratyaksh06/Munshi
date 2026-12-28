"""Lining up your transfers with a family member's statement rows, and their rows together."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.timeutil import LOCAL
from munshi.ledger.statements import classify_row
from munshi.ledger.trail.model import PAIR_DAYS, _Account, _day, _refs
from munshi.platform.models import Observation, Person, Statement, Txn


class _Pairing:
    """The part of a trail that lines up your transfers and the family's statements. ``Trail``
    sets these attributes up before it asks for any pairing."""

    db: Session
    me: Person
    accounts: dict[int, _Account]
    openings: dict[int, tuple[date, int]]
    mine_by_obs: dict[int, Txn]
    family_pair: dict[int, Observation]  # credit obs id -> debit obs, and back

    def _openings(self) -> dict[int, tuple[date, int]]:
        out: dict[int, tuple[date, int]] = {}
        for s in self.db.scalars(select(Statement).order_by(Statement.period_start)):
            if s.person_id in self.accounts and s.person_id not in out and s.period_start:
                out[s.person_id] = (s.period_start, s.opening_minor or 0)
        return out

    def _pair_with_you(self) -> None:
        """Your transfers with each family member <-> the rows on their statement."""
        for pid, acct in self.accounts.items():
            mine = list(
                self.db.scalars(
                    select(Txn)
                    .where(Txn.person_id == pid, Txn.status == "posted")
                    .order_by(Txn.occurred_at)
                )
            )
            used: set[int] = set()
            for exact in (True, False):
                for o in acct.rows:
                    if o.id in self.mine_by_obs:
                        continue
                    refs = _refs(o)
                    day = _day(o)
                    for t in mine:
                        if (
                            t.id in used
                            or t.amount_minor != o.amount_minor
                            or t.currency != o.currency
                            or t.direction == o.direction
                        ):
                            continue
                        same_ref = bool(t.reference and t.reference in refs)
                        near = abs((t.occurred_at.astimezone(LOCAL).date() - day).days)
                        if (exact and same_ref) or (not exact and near <= PAIR_DAYS):
                            self.mine_by_obs[o.id] = t
                            used.add(t.id)
                            break

    def _pair_family(self) -> None:
        """A debit on one family account and the matching credit on another."""
        accts = list(self.accounts.values())
        for a in accts:
            for b in accts:
                if a is b:
                    continue
                for exact in (True, False):
                    for d in a.rows:
                        if (
                            d.direction != "debit"
                            or d.id in self.family_pair
                            or d.id in self.mine_by_obs
                        ):
                            continue
                        for c in b.rows:
                            if (
                                c.direction != "credit"
                                or c.id in self.family_pair
                                or c.id in self.mine_by_obs
                                or c.amount_minor != d.amount_minor
                            ):
                                continue
                            if exact:
                                ok = bool(_refs(d) & _refs(c))
                            else:
                                ok = abs((_day(c) - _day(d)).days) <= PAIR_DAYS and (
                                    self._names(d, b.person) and self._names(c, a.person)
                                )
                            if ok:
                                self.family_pair[d.id] = c
                                self.family_pair[c.id] = d
                                break

    def _names(self, o: Observation, p: Person) -> bool:
        return classify_row(o, p, self.me, []) == "Own transfers"  # the row names ``p``

    # ------------------------------------------------------------ the run
