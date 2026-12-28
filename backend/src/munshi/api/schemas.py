"""The shapes the API promises, as pydantic models.

A route that returns one of these publishes it in the OpenAPI document, and the response is
checked against it. The phone app, the diagnostics card and the preferences form depend on these
exact shapes, so a change here is a change to the contract:
``tests/unit/test_api_contract.py`` fails until the committed snapshot is updated on purpose.

Endpoints still returning plain dicts are listed (and capped) by that same test; moving one here
is how the number goes down.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Health(BaseModel):
    status: str
    version: str
    setup_required: bool


class Created(BaseModel):
    status: str


class DataVersion(BaseModel):
    version: str


# ---------------------------------------------------------------- phone app and devices


class PairingCode(BaseModel):
    code: str
    expires_in: int


class DeviceInfo(BaseModel):
    id: int
    name: str
    linked_at: str
    last_seen_at: str | None
    messages: int


class DeviceList(BaseModel):
    items: list[DeviceInfo]
    server_names: list[str]
    apk_available: bool


class DeviceToken(BaseModel):
    token: str


class DeviceClaim(BaseModel):
    """What the phone gets for a correct pairing code: its token, and how far back to send."""

    token: str
    since: str


class SmsCounts(BaseModel):
    stored: int
    already_had: int
    skipped: int


# ---------------------------------------------------------------- settings


class CurrencyUse(BaseModel):
    code: str
    transactions: int


class CurrencyInfo(BaseModel):
    code: str
    exponent: int


class EffectiveAmounts(BaseModel):
    review: int
    salary_min: int


class Preferences(BaseModel):
    currency: str
    currencies: list[str]
    timezone: str
    amounts: dict[str, dict[str, int]]
    effective_amounts: dict[str, EffectiveAmounts]
    in_use: list[CurrencyUse]
    supported: list[CurrencyInfo]


# ---------------------------------------------------------------- diagnostics


class JobRunInfo(BaseModel):
    at: str
    status: str
    trigger: str
    error: str | None


class BackupInfo(BaseModel):
    count: int
    latest_at: str | None
    folder_bytes: int


class RowCounts(BaseModel):
    artifacts: int
    observations: int
    transactions: int
    statements: int


class SourceCounts(BaseModel):
    email: int
    sms: int
    statements: int
    problems: int


class JobsInfo(BaseModel):
    sync: JobRunInfo | None
    maintenance: JobRunInfo | None


class PreferenceSummary(BaseModel):
    currency: str
    currencies: list[str]
    timezone: str


class Diagnostics(BaseModel):
    version: str
    python: str
    platform: str
    uptime_seconds: int
    data_dir: str
    bind_address: str
    schema_revision: str | None
    schema_up_to_date: bool
    database_bytes: int | None
    backups: BackupInfo
    counts: RowCounts
    sources: SourceCounts
    jobs: JobsInfo
    preferences: PreferenceSummary
    last_start_error: str | None


# ---------------------------------------------------------------- regular payments


class RegularPayment(BaseModel):
    payee: str
    category: str | None
    cadence: str  # weekly | fortnightly | monthly | quarterly | yearly
    payments: int
    first: str
    last: str
    last_amount: int
    usual_amount: int
    fixed_amount: bool
    previous_amount: int | None  # set when a fixed amount just changed
    next_due: str
    status: str  # on_time | late | stopped
    monthly_cost: int
    currency: str


class RegularPayments(BaseModel):
    items: list[RegularPayment]
    monthly_total: int  # what the ones still running cost per month, in the viewed currency


# ---------------------------------------------------------------- bank alert senders


class AlertSender(BaseModel):
    address: str
    bank: str


class AlertSenders(BaseModel):
    items: list[AlertSender]


class NewAlertSender(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = Field(min_length=3, max_length=120)
    bank: str = Field(min_length=1, max_length=60)
