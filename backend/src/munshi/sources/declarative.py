"""Sources written as a TOML file, no Python needed.

The format is documented in docs/adding-a-source.md. In short, a file says which senders to read
and gives one regular expression per kind of alert. Named groups in the expression say what each
piece means (``amount``, ``date``, ``reference``, ``counterparty`` ...). Tests written in the same
file are run by ``munshi sources check``.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from munshi.domain.money import Money, is_supported, minor_exponent
from munshi.domain.parsed import (
    EmailMessage,
    ParsedBalance,
    ParsedTxn,
    ParseResult,
)
from munshi.domain.text import flatten
from munshi.domain.timeutil import midday
from munshi.sources.base import CsvHints, EmailSource, SmsSource

RAILS = frozenset(
    {
        "upi", "imps", "neft", "rtgs", "card", "atm", "nach", "cheque", "deposit",
        "billpay", "ft", "internal", "unknown",
    }
)  # fmt: skip
GROUPS = frozenset(
    {
        "amount", "date", "time", "account", "card", "reference", "counterparty", "vpa",
        "ifsc", "balance", "dir",
    }
)  # fmt: skip
KINDS = ("transaction", "balance", "ignored")
_DEBIT_WORDS = re.compile(r"debit|\bdr\b|sent|paid|withdraw|spent|purchase|deducted", re.I)
_CREDIT_WORDS = re.compile(r"credit|\bcr\b|received|deposit|refund|reversal", re.I)

_ALLOWED_TOP = {"source", "email", "sms", "csv"}
_ALLOWED_TEMPLATE = {
    "name", "subject", "match", "direction", "rail", "date_format", "time_format", "status",
    "kind", "counterparty", "currency",
}  # fmt: skip


class SpecError(ValueError):
    """The file isn't a valid source spec. The message says where."""


@dataclass
class SpecTest:
    """One sample from the file: what goes in, what must come out."""

    channel: str  # "email" | "sms"
    sender: str
    subject: str
    body: str
    expect: dict[str, Any]
    label: str = ""


@dataclass
class Template:
    name: str
    pattern: re.Pattern[str]
    subject: re.Pattern[str] | None = None
    direction: str = "auto"
    rail: str = "unknown"
    date_formats: tuple[str, ...] = ("%d-%m-%Y",)
    time_formats: tuple[str, ...] = ("%H:%M:%S", "%H:%M")
    status: str = "success"
    kind: str = "transaction"
    counterparty: str | None = None
    currency: str = "INR"


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    raise SpecError(f"{where} must be a string or a list of strings")


def _compile(pattern: str, where: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise SpecError(f"{where}: bad regular expression ({exc})") from exc


def _template(raw: dict[str, Any], where: str) -> Template:
    unknown = set(raw) - _ALLOWED_TEMPLATE
    if unknown:
        raise SpecError(f"{where}: unknown key(s) {sorted(unknown)}")
    name = raw.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise SpecError(f"{where}: name must be lowercase letters, digits and _")
    where = f"{where} ({name})"
    if "match" not in raw:
        raise SpecError(f"{where}: missing 'match'")
    kind = raw.get("kind", "transaction")
    if kind not in KINDS:
        raise SpecError(f"{where}: kind must be one of {KINDS}")
    pattern = _compile(raw["match"], f"{where} match")
    groups = set(pattern.groupindex)
    bad = groups - GROUPS
    if bad:
        raise SpecError(f"{where}: unknown group(s) {sorted(bad)}; allowed: {sorted(GROUPS)}")
    if kind == "transaction" and "amount" not in groups:
        raise SpecError(f"{where}: the pattern needs an (?P<amount>...) group")
    if kind == "balance" and not {"balance", "account"} <= groups:
        raise SpecError(f"{where}: a balance template needs (?P<balance>...) and (?P<account>...)")
    direction = raw.get("direction", "auto")
    if direction not in ("debit", "credit", "auto"):
        raise SpecError(f"{where}: direction must be debit, credit or auto")
    if direction == "auto" and "dir" not in groups and kind == "transaction":
        raise SpecError(f"{where}: direction = 'auto' needs a (?P<dir>...) group; or set it")
    rail = raw.get("rail", "unknown")
    if rail not in RAILS:
        raise SpecError(f"{where}: rail {rail!r} is not one of {sorted(RAILS)}")
    status = raw.get("status", "success")
    if status not in ("success", "failed"):
        raise SpecError(f"{where}: status must be success or failed")
    currency = str(raw.get("currency", "INR")).upper()
    if not is_supported(currency):
        raise SpecError(f"{where}: currency {currency!r} is not a supported currency code")
    subject = raw.get("subject")
    return Template(
        name=name,
        pattern=pattern,
        subject=_compile(subject, f"{where} subject") if subject else None,
        direction=direction,
        rail=rail,
        date_formats=_strings(raw.get("date_format"), f"{where} date_format") or ("%d-%m-%Y",),
        time_formats=_strings(raw.get("time_format"), f"{where} time_format")
        or ("%H:%M:%S", "%H:%M"),
        status=status,
        kind=kind,
        counterparty=raw.get("counterparty"),
        currency=currency,
    )


def _parse_date(text: str, formats: tuple[str, ...]) -> date:
    text = text.strip()
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007 (date only)
        except ValueError:
            continue
    raise ValueError(f"date {text!r} does not match {list(formats)}")


def _parse_time(text: str, formats: tuple[str, ...]) -> time:
    text = text.strip()
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).time()  # noqa: DTZ007 (time only)
        except ValueError:
            continue
    raise ValueError(f"time {text!r} does not match {list(formats)}")


def _when(
    day: date | None, clock: time | None, received_at: datetime, tz: ZoneInfo
) -> tuple[datetime, bool]:
    """(timestamp, is the time of day genuinely known)."""
    received = received_at.astimezone(tz)
    if day is None:
        return received, False
    if clock is not None:
        return datetime.combine(day, clock, tzinfo=tz), True
    if received.date() == day:
        return received, False
    # A printed day with no time: midday in the reader's own zone, so it reads as printed.
    return midday(day), False


def apply_template(
    t: Template,
    *,
    source_id: str,
    institution: str,
    tz: ZoneInfo,
    subject: str,
    body: str,
    received_at: datetime,
    extra: dict[str, Any] | None = None,
) -> ParseResult | None:
    """The result if ``t`` fits this message, else None (try the next template)."""
    if t.subject is not None and not t.subject.search(flatten(subject)):
        return None
    m = t.pattern.search(flatten(body))
    if m is None:
        return None
    template = f"{source_id}.{t.name}"
    if t.kind == "ignored":
        return ParseResult("ignored", template=template, detail=f"{t.name}: not a transaction")
    g = {k: v.strip() for k, v in m.groupdict().items() if v and v.strip()}
    try:
        day = _parse_date(g["date"], t.date_formats) if g.get("date") else None
        clock = _parse_time(g["time"], t.time_formats) if g.get("time") else None
        if t.kind == "balance":
            if not (g.get("balance") and g.get("account")):
                raise ValueError("balance or account is empty")
            return ParseResult(
                "balance",
                template=template,
                balance=ParsedBalance(
                    template=template,
                    institution=institution,
                    account_hint=g["account"][-4:],
                    as_of=day or received_at.astimezone(tz).date(),
                    balance_minor=Money.parse(g["balance"].replace(",", ""), t.currency).minor,
                    currency=t.currency,
                ),
            )
        amount = Money.parse(g.get("amount", "").replace(",", ""), t.currency).minor
        if amount <= 0:
            return ParseResult("unparsed", template=template, detail="amount is zero")
        direction = t.direction
        if direction == "auto":
            word = g.get("dir") or ""
            is_debit, is_credit = _DEBIT_WORDS.search(word), _CREDIT_WORDS.search(word)
            if is_debit and not is_credit:
                direction = "debit"
            elif is_credit and not is_debit:
                direction = "credit"
            else:
                return ParseResult(
                    "unparsed", template=template, detail=f"cannot tell debit from credit: {word!r}"
                )
        occurred, known = _when(day, clock, received_at, tz)
    except (ValueError, KeyError) as exc:
        return ParseResult("unparsed", template=template, detail=f"{t.name}: {exc}"[:250])
    txn = ParsedTxn(
        template=template,
        institution=institution,
        direction=direction,
        amount_minor=amount,
        currency=t.currency,
        occurred_at=occurred,
        time_known=known,
        status=t.status,
        rail=t.rail,
        account_hint=(g["account"][-4:] if g.get("account") else None),
        card_last4=(g["card"][-4:] if g.get("card") else None),
        reference=g.get("reference"),
        counterparty_name=t.counterparty or g.get("counterparty"),
        counterparty_vpa=g.get("vpa"),
        counterparty_ifsc=(g["ifsc"].upper() if g.get("ifsc") else None),
        balance_after_minor=(
            Money.parse(g["balance"].replace(",", ""), t.currency).minor
            if g.get("balance")
            else None
        ),
        extra=extra or {},
    )
    return ParseResult("transaction", template=template, txn=txn)


# ---------------------------------------------------------------- the source classes


class DeclarativeEmailSource(EmailSource):
    def __init__(
        self,
        *,
        id: str,
        name: str,
        institution: str,
        version: int,
        senders: tuple[str, ...],
        templates: list[Template],
        ignore: list[re.Pattern[str]],
        tz: ZoneInfo,
        tests: list[SpecTest],
    ) -> None:
        self.id, self.name, self.institution = id, name, institution
        self.parser_version, self.senders = version, senders
        self.templates, self.ignore, self.tz, self.tests = templates, ignore, tz, tests

    def parse(self, msg: EmailMessage) -> ParseResult:
        for t in self.templates:
            result = apply_template(
                t,
                source_id=self.id,
                institution=self.institution,
                tz=self.tz,
                subject=msg.subject,
                body=msg.body,
                received_at=msg.received_at,
            )
            if result is not None:
                return result
        subject = flatten(msg.subject)
        if any(p.search(subject) for p in self.ignore):
            return ParseResult("ignored", detail="known non-transaction mail")
        return ParseResult("unparsed", detail="no matching template")


class DeclarativeSmsSource(SmsSource):
    def __init__(
        self,
        *,
        id: str,
        name: str,
        institution: str,
        version: int,
        headers: tuple[str, ...],
        templates: list[Template],
        tz: ZoneInfo,
        tests: list[SpecTest],
    ) -> None:
        self.id, self.name, self.institution = id, name, institution
        self.parser_version, self.headers = version, headers
        self.templates, self.tz, self.tests = templates, tz, tests

    def parse(self, sender: str, body: str, received_at: datetime) -> ParseResult | None:
        for t in self.templates:
            result = apply_template(
                t,
                source_id=self.id,
                institution=self.institution,
                tz=self.tz,
                subject="",
                body=body,
                received_at=received_at,
                extra={"sender": sender.strip().upper()},
            )
            if result is not None:
                if result.txn is not None:
                    result.txn.time_known = True
                return result
        return None  # the generic SMS reader gets a go


# ---------------------------------------------------------------- loading


def load(path: Path) -> list[Any]:
    """The sources a spec file defines. Raises ``SpecError`` with the file name on any problem."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise SpecError(f"{path.name}: not valid TOML ({exc})") from exc
    try:
        return _build(raw, path.name)
    except SpecError as exc:
        raise SpecError(f"{path.name}: {exc}") from exc


def _build(raw: dict[str, Any], fname: str) -> list[Any]:
    unknown = set(raw) - _ALLOWED_TOP
    if unknown:
        raise SpecError(f"unknown section(s) {sorted(unknown)}; expected {sorted(_ALLOWED_TOP)}")
    head = raw.get("source")
    if not isinstance(head, dict):
        raise SpecError("missing the [source] section")
    sid = head.get("id")
    if not isinstance(sid, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", sid):
        raise SpecError("[source] id must be lowercase letters, digits, - or _")
    institution = head.get("institution") or sid
    name = head.get("name") or sid
    version = head.get("version", 1)
    if not isinstance(version, int) or version < 1:
        raise SpecError("[source] version must be a whole number, 1 or more")
    try:
        tz = ZoneInfo(head.get("timezone", "Asia/Kolkata"))
    except ZoneInfoNotFoundError as exc:
        raise SpecError(f"[source] unknown timezone {head.get('timezone')!r}") from exc

    out: list[Any] = []
    email = raw.get("email")
    if email is not None:
        templates = [_template(t, "[[email.template]]") for t in email.get("template", [])]
        senders = _strings(email.get("senders"), "[email] senders")
        if not senders or not templates:
            raise SpecError("[email] needs senders and at least one [[email.template]]")
        for s in senders:
            if not re.fullmatch(r"(?:[^@\s]+)?@[^@\s]+\.[^@\s]+", s):
                raise SpecError(f"[email] sender {s!r} is not an address or @domain")
        out.append(
            DeclarativeEmailSource(
                id=sid,
                name=name,
                institution=institution,
                version=version,
                senders=tuple(s.lower() for s in senders),
                templates=templates,
                ignore=[
                    _compile(p, "[email] ignore_subjects")
                    for p in _strings(email.get("ignore_subjects"), "[email] ignore_subjects")
                ],
                tz=tz,
                tests=_tests(email.get("test", []), "email", fname),
            )
        )
    sms = raw.get("sms")
    if sms is not None:
        headers = tuple(h.upper() for h in _strings(sms.get("headers"), "[sms] headers"))
        if not headers or any(not re.fullmatch(r"[A-Z0-9]{2,12}", h) for h in headers):
            raise SpecError("[sms] headers must be codes like EXMPBK (letters and digits)")
        out.append(
            DeclarativeSmsSource(
                id=sid,
                name=name,
                institution=institution,
                version=version,
                headers=headers,
                templates=[_template(t, "[[sms.template]]") for t in sms.get("template", [])],
                tz=tz,
                tests=_tests(sms.get("test", []), "sms", fname),
            )
        )
    csv = raw.get("csv")
    if csv is not None:
        out.append(_csv_hints(sid, institution, csv))
    if not out:
        raise SpecError("nothing to load: add an [email], [sms] or [csv] section")
    return out


def _csv_hints(sid: str, institution: str, raw: dict[str, Any]) -> CsvHints:
    roles = {"date", "desc", "ref", "debit", "credit", "amount", "balance", "drcr"}
    cols = raw.get("columns", {})
    if set(cols) - roles:
        raise SpecError(f"[csv.columns] unknown role(s) {sorted(set(cols) - roles)}")
    formats = list(_strings(raw.get("date_formats"), "[csv] date_formats"))
    for fmt in formats:
        if "%" not in fmt:
            raise SpecError(f"[csv] date format {fmt!r} has no % codes")
    return CsvHints(
        id=sid,
        institution=institution,
        bank_names=list(_strings(raw.get("bank_names"), "[csv] bank_names")),
        ifsc_prefixes=[
            p.upper() for p in _strings(raw.get("ifsc_prefixes"), "[csv] ifsc_prefixes")
        ],
        columns={k: list(_strings(v, f"[csv.columns] {k}")) for k, v in cols.items()},
        date_formats=formats,
    )


def _tests(items: list[dict[str, Any]], channel: str, fname: str) -> list[SpecTest]:
    out: list[SpecTest] = []
    for i, item in enumerate(items, 1):
        if "body" not in item or "expect" not in item:
            raise SpecError(f"[[{channel}.test]] #{i} needs 'body' and 'expect'")
        out.append(
            SpecTest(
                channel=channel,
                sender=str(item.get("sender", "")),
                subject=str(item.get("subject", "")),
                body=str(item["body"]),
                expect=dict(item["expect"]),
                label=f"{fname} {channel} test #{i}",
            )
        )
    return out


# ---------------------------------------------------------------- self-tests


def run_tests(src: DeclarativeEmailSource | DeclarativeSmsSource) -> list[str]:
    """Run a spec's embedded samples. Returns a list of failure messages (empty = all pass)."""
    failures: list[str] = []
    for t in src.tests:
        when = datetime(2026, 1, 15, 12, 0, tzinfo=src.tz)
        if isinstance(src, DeclarativeEmailSource):
            sender = t.sender or (src.senders[0].lstrip("@") if src.senders else "")
            if sender.startswith("@"):
                sender = "alerts" + sender
            result: ParseResult | None = src.parse(EmailMessage(sender, t.subject, t.body, when))
        else:
            result = src.parse(t.sender or src.headers[0], t.body, when)
        failures += check_expect(t.label, result, t.expect)
    return failures


def _plain(minor: int, currency: str) -> str:
    """An amount as the plain decimal a sample writes: "1250.50", or "1200" for yen."""
    return f"{Money(minor, currency).to_decimal():.{minor_exponent(currency)}f}"


def check_expect(label: str, result: ParseResult | None, expect: dict[str, Any]) -> list[str]:
    if result is None:
        return [f"{label}: nothing matched"]
    want = dict(expect)
    got: dict[str, Any] = {"kind": result.kind}
    if result.txn is not None:
        t = result.txn
        got |= {
            "direction": t.direction,
            "amount": _plain(t.amount_minor, t.currency),
            "currency": t.currency,
            "rail": t.rail,
            "status": t.status,
            "reference": t.reference,
            "counterparty": t.counterparty_name,
            "vpa": t.counterparty_vpa,
            "account": t.account_hint,
            "card": t.card_last4,
            "date": t.occurred_at.date().isoformat(),
            "balance": (
                None if t.balance_after_minor is None else _plain(t.balance_after_minor, t.currency)
            ),
            "template": result.template,
        }
    elif result.balance is not None:
        b = result.balance
        got |= {
            "account": b.account_hint,
            "date": b.as_of.isoformat(),
            "balance": _plain(b.balance_minor, b.currency),
            "currency": b.currency,
            "template": result.template,
        }
    else:
        got["template"] = result.template
    want.setdefault("kind", "transaction")
    problems = []
    for key, value in want.items():
        if key not in got:
            problems.append(f"{label}: cannot check {key!r}; known fields: {sorted(got)}")
        elif got[key] != str(value) and got[key] != value:
            problems.append(f"{label}: {key} is {got[key]!r}, expected {value!r}")
    if problems and result.detail:
        problems.append(f"{label}: parser said: {result.detail}")
    return problems
