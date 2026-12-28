"""Currencies and time zone: what the app opens in, which currencies the user keeps money in,
and the amounts that decide what needs a look in each."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from munshi import intake
from munshi.api.common import rebuild
from munshi.api.deps import AppSettings, CurrentSession, DbSession
from munshi.api.schemas import Preferences
from munshi.domain import timeutil
from munshi.domain.money import DEFAULT_CURRENCY, MINOR_UNIT_EXPONENT, is_supported, minor_exponent
from munshi.platform import prefs
from munshi.platform.db import scope_to_currency
from munshi.platform.models import Txn
from munshi.platform.models.audit import record_audit

router = APIRouter(prefix="/api/preferences", tags=["preferences"])


class AmountsIn(BaseModel):
    review: int = Field(ge=0, le=10**12)
    salary_min: int = Field(ge=0, le=10**12)


class PreferencesIn(BaseModel):
    currency: str
    currencies: list[str] = Field(default_factory=list, max_length=40)
    timezone: str
    amounts: dict[str, AmountsIn] = Field(default_factory=dict)

    @field_validator("currency", "currencies")
    @classmethod
    def _known(cls, v: str | list[str]) -> str | list[str]:
        for code in [v] if isinstance(v, str) else v:
            if not is_supported(code):
                raise ValueError(f"unknown currency: {code!r}")
        return v

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str) -> str:
        if not prefs.valid_timezone(v):
            raise ValueError(f"unknown time zone: {v!r}")
        return v

    @field_validator("amounts")
    @classmethod
    def _amount_codes(cls, v: dict[str, AmountsIn]) -> dict[str, AmountsIn]:
        for code in v:
            if not is_supported(code):
                raise ValueError(f"unknown currency: {code!r}")
            if code == DEFAULT_CURRENCY:
                raise ValueError(
                    "the rupee's amounts are set in the server's environment "
                    "(MUNSHI_REVIEW_THRESHOLD_RUPEES, MUNSHI_SALARY_MIN_RUPEES)"
                )
        return v


def _current(db: DbSession, settings: AppSettings) -> dict[str, Any]:
    # This page is about every currency, not the one being viewed.
    scope_to_currency(db, None)
    p = settings.preferences
    in_use = dict(db.execute(select(Txn.currency, func.count()).group_by(Txn.currency)).all())
    th = settings.thresholds
    shown = dict.fromkeys([*p.currencies, *in_use])
    return {
        "currency": p.currency,
        "currencies": list(p.currencies),
        "timezone": p.timezone,
        "amounts": p.amounts,
        # What is in force for each currency in the picker (the saved amount or the default),
        # in whole units: the Settings form starts from these.
        "effective_amounts": {
            code: {
                "review": th.review(code) // 10 ** minor_exponent(code),
                "salary_min": th.salary_min(code) // 10 ** minor_exponent(code),
            }
            for code in shown
        },
        # Currencies that already have transactions, with how many.
        "in_use": [{"code": c, "transactions": n} for c, n in sorted(in_use.items())],
        "supported": [
            {"code": code, "exponent": exp} for code, exp in sorted(MINOR_UNIT_EXPONENT.items())
        ],
    }


@router.get("", response_model=Preferences)
def get_preferences(db: DbSession, settings: AppSettings, _s: CurrentSession) -> dict[str, Any]:
    return _current(db, settings)


@router.put("", response_model=Preferences)
def put_preferences(
    body: PreferencesIn, db: DbSession, settings: AppSettings, session: CurrentSession
) -> dict[str, Any]:
    old = settings.preferences
    if body.currency not in body.currencies:
        body.currencies.append(body.currency)
    # A currency that has transactions can't be dropped from the list: they'd vanish from the
    # switcher while still counting.
    in_use = set(db.scalars(select(Txn.currency).distinct()))
    missing = in_use - set(body.currencies)
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{', '.join(sorted(missing))} still has transactions, so it stays in the list.",
        )
    new = prefs.save(
        settings.data_dir,
        prefs.Preferences(
            currency=body.currency,
            currencies=tuple(body.currencies),
            timezone=body.timezone,
            amounts={
                c: {"review": a.review, "salary_min": a.salary_min} for c, a in body.amounts.items()
            },
            senders=old.senders,  # changed on the Sources page
        ),
    )
    timeutil.set_zone(new.timezone)
    try:
        record_audit(
            db,
            actor=f"user:{session.user_id}",
            action="preferences.update",
            object_type="preferences",
            object_id="app",
            details={
                "currency": new.currency,
                "currencies": list(new.currencies),
                "timezone": new.timezone,
            },
        )
        if new.timezone != old.timezone:
            # Days that came without a time are placed at midday in the zone in force.
            intake.reanchor_days(db)
        if new.amounts != old.amounts or new.timezone != old.timezone:
            # The amounts decide how transfers are classified; the zone, which day they fall on.
            rebuild(db, settings)
        db.commit()
    except BaseException:
        # The file and the zone were changed before the database: put them back, or they would
        # disagree with the ledger (and a retry would see nothing to rebuild).
        db.rollback()
        prefs.save(settings.data_dir, old)
        timeutil.set_zone(old.timezone)
        raise
    return _current(db, settings)
