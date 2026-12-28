"""The bank alert senders the user added.

A new install has none: the user adds their bank's address on the Sources page. An install that
already holds bank mail keeps fetching it: the first start saves the senders that mail came from.
"""

from __future__ import annotations

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from munshi.domain.banks import institution_of, sender_problem
from munshi.platform import prefs
from munshi.platform.config import Settings
from munshi.platform.models import Account, Artifact, BalanceCheckpoint, Observation
from munshi.sources import registry

Sender = tuple[str, str, str]  # address, bank name, institution


def adopt(db: Session, settings: Settings) -> None:
    """Settle ``senders`` the first time it is needed, then make the registry follow it."""
    current = settings.preferences
    if current.senders is None:
        found: dict[str, Sender] = {}
        for rows in (Observation, BalanceCheckpoint):
            query = (
                select(Artifact.sender, rows.institution)
                .join(rows, rows.artifact_id == Artifact.id)
                .where(Artifact.source.not_in(("sms", "statement", "manual")))
                .distinct()
            )
            for sender, institution in db.execute(query):
                address = (sender or "").strip().lower()
                if not sender_problem(address):
                    found[address] = (address, institution.title(), institution)
        current = replace(current, senders=tuple(sorted(found.values())))
        current = prefs.save(settings.data_dir, current)
    registry.set_senders(current.senders)


def listed(settings: Settings) -> list[Sender]:
    return list(settings.preferences.senders or ())


def add(db: Session, settings: Settings, address: str, bank: str) -> None:
    """Save one sender. Raises ``ValueError`` with words for the user."""
    address, bank = address.strip().lower(), " ".join(bank.split())
    if problem := sender_problem(address):
        raise ValueError(problem)
    if not bank:
        raise ValueError("Enter the bank's name.")
    known = db.scalars(select(Account.institution).distinct())
    entry = (address, bank, institution_of(bank, [i for i in known if i]))
    others = [s for s in listed(settings) if s[0] != address]
    _save(settings, (*others, entry))


def remove(settings: Settings, address: str) -> bool:
    """Stop reading one sender's mail. Returns whether it was there."""
    address = address.strip().lower()
    kept = tuple(s for s in listed(settings) if s[0] != address)
    if len(kept) == len(listed(settings)):
        return False
    _save(settings, kept)
    return True


def _save(settings: Settings, senders: tuple[Sender, ...]) -> None:
    saved = prefs.save(settings.data_dir, replace(settings.preferences, senders=senders))
    registry.set_senders(saved.senders)
