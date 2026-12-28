"""What a rebuild knows while it runs: people, accounts, rules and the user's answers."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.text import normalize_name
from munshi.ledger import categories as cat
from munshi.ledger.pipeline.learning import Lesson, learn, payee_key
from munshi.platform.config import Thresholds
from munshi.platform.models import Account, Decision, Observation, Person, Rule


@dataclass
class _Group:
    primary: Observation
    ident: str = ""
    corroborating: list[Observation] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    possible_duplicate: bool = False
    in_statement: bool = False
    # Identities of statement rows this group absorbed. While a row had no matching alert it
    # was its own transaction under that identity, and the user may have classified it then.
    absorbed: list[str] = field(default_factory=list)


@dataclass
class RebuildStats:
    observations: int = 0
    transactions: int = 0
    needs_review: int = 0


class _Context:
    def __init__(self, db: Session, thresholds: Thresholds) -> None:
        self.db = db
        self.thresholds = thresholds
        self.me = self_person(db)
        self.people = list(db.scalars(select(Person)))
        self.accounts = list(db.scalars(select(Account)))
        self.rules = list(db.scalars(select(Rule).order_by(Rule.id)))
        self.decisions: dict[str, dict[str, str | None]] = {}
        for d in db.scalars(select(Decision)):
            self.decisions.setdefault(d.txn_key, {})[d.kind] = d.value
        # What the user's own answers say each payee is; see ``learning``.
        self.lessons = learn(db, self.decisions)
        # When each counterparty was paid (normalised name -> times); see _classify_credit.
        self.debits_to: dict[str, list[datetime]] = defaultdict(list)

    def lesson_for(self, o: Observation) -> Lesson | None:
        return self.lessons.get((payee_key(o.counterparty_name), o.direction))

    # -- accounts

    def resolve_account(self, o: Observation) -> Account | None:
        if o.account_hint:
            acct = self._by_last4(o.institution, o.account_hint, o.currency)
            if acct is None:
                acct = self._create_own_account(o.institution, o.account_hint, currency=o.currency)
            if o.card_last4 and o.card_last4 not in acct.card_last4s:
                acct.card_last4s = [*acct.card_last4s, o.card_last4]
            return acct
        if o.card_last4:
            for acct in self.accounts:
                if (
                    acct.institution == o.institution
                    and acct.currency == o.currency
                    and o.card_last4 in acct.card_last4s
                ):
                    return acct
        # Alerts such as an app's UPI payments name no account: use the only tracked one, if unique.
        tracked = [
            a
            for a in self.accounts
            if a.institution == o.institution
            and a.currency == o.currency
            and a.tracked
            and a.person_id == self.me.id
        ]
        return tracked[0] if len(tracked) == 1 else None

    def _by_last4(self, institution: str, last4: str, currency: str) -> Account | None:
        # An account holds one currency; a bank account that holds several (a wallet, a travel
        # card) shows up as one account per currency.
        for acct in self.accounts:
            if (
                acct.institution == institution
                and acct.last4 == last4
                and acct.currency == currency
            ):
                return acct
        return None

    def _create_own_account(
        self,
        institution: str,
        last4: str,
        number: str | None = None,
        ifsc: str | None = None,
        tracked: bool = True,
        currency: str = "INR",
    ) -> Account:
        suffix = "" if currency == "INR" else f" ({currency})"
        acct = Account(
            person_id=self.me.id,
            institution=institution,
            kind="savings",
            currency=currency,
            label=f"{institution.upper()} ••{last4}{suffix}",
            last4=last4,
            account_number=number,
            ifsc=ifsc,
            vpas=[],
            card_last4s=[],
            tracked=tracked,
            auto_created=True,
        )
        self.db.add(acct)
        self.db.flush()
        self.accounts.append(acct)
        return acct

    def own_account_for(
        self, number: str | None, ifsc: str | None, currency: str | None = None
    ) -> Account | None:
        """Your account with this number (in this currency: one number can hold several)."""
        if not number:
            return None
        for acct in self.accounts:
            if (
                acct.person_id == self.me.id
                and acct.account_number == number
                and (currency is None or acct.currency == currency)
            ):
                return acct
        return None

    # -- people

    def person_for(self, o: Observation) -> tuple[Person | None, Person | None]:
        """(the person this counterparty is, a person whose name it only partly matches).

        Banks cut long names short, so a known name may be a prefix of the counterparty, but
        only on a word boundary: "RAHULKUMAR SHARMA" is Rahulkumar; "RAHUL KUMARSWAMY" is not
        Rahul Kumar, only possibly him (the caller asks the user).
        """
        if o.counterparty_account:
            for acct in self.accounts:
                if acct.account_number == o.counterparty_account and acct.person_id != self.me.id:
                    return self._person(acct.person_id), None
        if o.counterparty_vpa:
            for acct in self.accounts:
                if o.counterparty_vpa.lower() in (v.lower() for v in acct.vpas):
                    return self._person(acct.person_id), None
        raw = o.counterparty_name or ""
        name = normalize_name(raw)
        if len(name) < 6:
            return None, None
        words = [w for w in (normalize_name(x) for x in raw.split()) if w]
        partial: Person | None = None
        for person in self.people:
            for known in [person.name, *person.bank_names]:
                k = normalize_name(known)
                if len(k) < 6:
                    continue
                if name == k or (len(k) >= 8 and _starts_with_words(words, k)):
                    return person, None
                if len(k) >= 8 and name.startswith(k) and partial is None:
                    partial = person
        return None, partial

    def _person(self, person_id: int) -> Person | None:
        return next((p for p in self.people if p.id == person_id), None)

    def suggest_person(self, o: Observation) -> None:
        """Propose a family member from a payee nickname such as "Asha Rao Mother"."""
        if not o.counterparty_name:
            return
        words = o.counterparty_name.split()
        if len(words) < 2 or words[-1].lower() not in cat.RELATIONSHIP_WORDS:
            return
        relationship = cat.RELATIONSHIP_WORDS[words[-1].lower()]
        name = " ".join(words[:-1]).title()
        if any(normalize_name(name) == normalize_name(p.name) for p in self.people):
            return
        person = Person(
            name=name,
            relationship=relationship,
            bank_names=[name.upper()],
            suggested=True,
            evidence=f'Your UPI payee nickname "{o.counterparty_name}"',
        )
        self.db.add(person)
        self.db.flush()
        self.people.append(person)


def _starts_with_words(words: list[str], known: str) -> bool:
    """Whether the first few (normalised) words, joined, spell exactly ``known``."""
    joined = ""
    for word in words:
        joined += word
        if joined == known:
            return True
        if len(joined) >= len(known):
            return False
    return False


def self_person(db: Session) -> Person:
    me = db.scalar(select(Person).where(Person.relationship == "self"))
    if me is None:
        me = Person(name="Me", relationship="self", bank_names=[])
        db.add(me)
        db.flush()
    return me
