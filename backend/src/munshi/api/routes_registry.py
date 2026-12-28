"""People (family members and loan contacts), accounts and categorisation rules."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import delete, func, select, update

from munshi.api.common import (
    Name,
    account_json,
    like_pattern,
    person_json,
    rebuild,
    require_person,
)
from munshi.api.deps import AppSettings, CurrentSession, DbSession, RequestCurrency
from munshi.domain.text import normalize_name
from munshi.ledger import categories as cat
from munshi.ledger.answers import MIN_RULE_PATTERN
from munshi.platform.models import Account, Decision, Person, Rule, Statement, Txn
from munshi.platform.models.audit import record_audit
from munshi.sources import registry

router = APIRouter(prefix="/api", tags=["registry"])

RELATIONSHIP = "^(mother|father|spouse|sibling|child|other|friend)$"


class PersonIn(BaseModel):
    name: Name
    relationship: str = Field(pattern=RELATIONSHIP)
    bank_names: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        default_factory=list, max_length=10
    )
    account_number: str | None = Field(default=None, pattern=r"^\d{6,18}$")
    ifsc: str | None = Field(default=None, pattern=r"^[A-Za-z]{4}0[A-Za-z0-9]{6}$")
    vpa: str | None = Field(default=None, max_length=255)


@router.post("/people", status_code=status.HTTP_201_CREATED)
def add_person(
    body: PersonIn,
    db: DbSession,
    session: CurrentSession,
    settings: AppSettings,
    currency: RequestCurrency,
) -> dict[str, Any]:
    person = Person(
        name=body.name.strip(),
        relationship=body.relationship,
        bank_names=[n.strip().upper() for n in body.bank_names if n.strip()]
        or [body.name.strip().upper()],
        suggested=False,
    )
    db.add(person)
    db.flush()
    _attach_account(db, person, body, currency)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="person.add",
        object_type="person",
        object_id=person.id,
    )
    rebuild(db, settings)
    db.commit()
    return person_json(person)


def _attach_account(db: DbSession, person: Person, body: PersonIn, currency: str) -> None:
    if not (body.account_number or body.vpa):
        return
    number = body.account_number
    db.add(
        Account(
            person_id=person.id,
            institution=registry.bank_for_ifsc(body.ifsc or "OTHR"),
            kind="savings",
            currency=currency,
            label=f"{person.name}'s account" + (f" ••{number[-4:]}" if number else ""),
            last4=number[-4:] if number else None,
            account_number=number,
            ifsc=body.ifsc.upper() if body.ifsc else None,
            vpas=[body.vpa.strip()] if body.vpa else [],
            card_last4s=[],
            tracked=False,
        )
    )


class PersonPatch(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    relationship: str | None = Field(default=None, pattern=RELATIONSHIP)
    bank_names: list[str] | None = None
    confirm: bool | None = None


@router.patch("/people/{person_id}")
def update_person(
    person_id: int,
    body: PersonPatch,
    db: DbSession,
    session: CurrentSession,
    settings: AppSettings,
) -> dict[str, Any]:
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "person not found")
    if person.relationship == "self" and body.relationship:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "cannot change yourself")
    if body.name:
        person.name = body.name.strip()
    if body.relationship:
        person.relationship = body.relationship
    if body.bank_names is not None:
        person.bank_names = [n.strip().upper() for n in body.bank_names if n.strip()]
    if body.confirm:
        person.suggested = False
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="person.update",
        object_type="person",
        object_id=person.id,
    )
    rebuild(db, settings)
    db.commit()
    return person_json(person)


class PersonMerge(BaseModel):
    into: int


@router.post("/people/{person_id}/merge")
def merge_person(
    person_id: int,
    body: PersonMerge,
    db: DbSession,
    session: CurrentSession,
    settings: AppSettings,
) -> dict[str, Any]:
    """One person recorded twice (e.g. "Leela M N Chand" and "Chandan Leela M"): move everything
    to ``into`` and keep both spellings so future payments match."""
    source, target = db.get(Person, person_id), db.get(Person, body.into)
    if source is None or target is None or source.id == target.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "person not found")
    if "self" in (source.relationship, target.relationship):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "cannot merge yourself")
    merged: dict[str, str] = {}
    for name in [*target.bank_names, source.name.upper(), *source.bank_names]:
        merged.setdefault(normalize_name(name), name)
    target.bank_names = list(merged.values())
    target.suggested = target.suggested and source.suggested
    db.execute(
        update(Decision)
        .where(Decision.kind == "person_id", Decision.value == str(source.id))
        .values(value=str(target.id))
    )
    for model in (Account, Rule, Statement):
        db.execute(update(model).where(model.person_id == source.id).values(person_id=target.id))
    db.execute(update(Txn).where(Txn.person_id == source.id).values(person_id=target.id))
    db.delete(source)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="person.merge",
        object_type="person",
        object_id=f"{source.id}->{target.id}",
    )
    db.flush()
    rebuild(db, settings)
    db.commit()
    return person_json(target)


@router.delete("/people/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(
    person_id: int, db: DbSession, session: CurrentSession, settings: AppSettings
) -> None:
    """Remove a person, their accounts and the rules that name them (listed in the audit log)."""
    person = db.get(Person, person_id)
    if person is None or person.relationship == "self":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "person not found")
    if db.scalar(select(Statement.id).where(Statement.person_id == person_id).limit(1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Delete this person's statements first.")
    rule_ids = list(db.scalars(select(Rule.id).where(Rule.person_id == person_id)))
    db.execute(delete(Rule).where(Rule.person_id == person_id))
    db.execute(delete(Account).where(Account.person_id == person_id))
    db.execute(
        delete(Decision).where(Decision.kind == "person_id", Decision.value == str(person_id))
    )
    db.execute(update(Txn).where(Txn.person_id == person_id).values(person_id=None))
    db.delete(person)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="person.delete",
        object_type="person",
        object_id=person_id,
        details={"rules_removed": rule_ids},
    )
    db.flush()
    rebuild(db, settings)
    db.commit()


class AccountPatch(BaseModel):
    # Non-nullable columns: null is rejected (422); leave a field out to keep it.
    label: Name = ""  # the default is never applied: only fields that were sent are
    account_number: str | None = Field(default=None, pattern=r"^\d{6,18}$")
    ifsc: str | None = Field(default=None, pattern=r"^[A-Za-z]{4}0[A-Za-z0-9]{6}$")
    tracked: bool = True
    kind: str = Field(
        default="savings", pattern="^(savings|current|loan|credit_card|wallet|investment|other)$"
    )


@router.patch("/accounts/{account_id}")
def update_account(
    account_id: int,
    body: AccountPatch,
    db: DbSession,
    session: CurrentSession,
    settings: AppSettings,
) -> dict[str, Any]:
    acct = db.get(Account, account_id)
    if acct is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "account not found")
    for name, value in body.model_dump(exclude_unset=True).items():
        setattr(acct, name, value)
    if body.ifsc:
        acct.ifsc = body.ifsc.upper()
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="account.update",
        object_type="account",
        object_id=account_id,
    )
    rebuild(db, settings)
    db.commit()
    return account_json(acct)


@router.get("/rules")
def rules(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return {
        "items": [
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
        ]
    }


class RuleIn(BaseModel):
    pattern: str = Field(min_length=MIN_RULE_PATTERN, max_length=128)
    direction: str | None = Field(default=None, pattern="^(debit|credit)$")
    txn_type: str | None = None
    category: str | None = Field(default=None, max_length=64)
    person_id: int | None = None
    purpose: str | None = None

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, v: str) -> str:
        if len(v.strip()) < MIN_RULE_PATTERN:
            raise ValueError(f"pattern must be at least {MIN_RULE_PATTERN} characters")
        return v.strip()

    @field_validator("txn_type")
    @classmethod
    def _type(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.TXN_TYPES, "transaction type")

    @field_validator("category")
    @classmethod
    def _category(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.ALL_CATEGORIES, "category")

    @field_validator("purpose")
    @classmethod
    def _purpose(cls, v: str | None) -> str | None:
        return cat.check_choice(v, cat.ALL_PURPOSES, "purpose")


@router.post("/rules", status_code=status.HTTP_201_CREATED)
def add_rule(
    body: RuleIn, db: DbSession, session: CurrentSession, settings: AppSettings
) -> dict[str, Any]:
    """Add a rule. ``matches`` is how many existing transactions its pattern names."""
    require_person(db, body.person_id)
    matching = select(func.count()).where(
        Txn.counterparty.ilike(like_pattern(body.pattern), escape="\\")
    )
    if body.direction:
        matching = matching.where(Txn.direction == body.direction)
    matches = db.scalar(matching) or 0
    rule = Rule(**body.model_dump())
    db.add(rule)
    record_audit(db, actor=f"user:{session.user_id}", action="rule.add", object_type="rule")
    rebuild(db, settings)
    db.commit()
    return {"id": rule.id, "matches": matches}


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(
    rule_id: int, db: DbSession, session: CurrentSession, settings: AppSettings
) -> None:
    rule = db.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "rule not found")
    db.delete(rule)
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="rule.delete",
        object_type="rule",
        object_id=rule_id,
    )
    rebuild(db, settings)
    db.commit()
