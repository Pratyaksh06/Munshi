"""Alert emails from any bank, from a sender address you added.

The same approach as the SMS reader: read what every alert shares (an amount, a debit or credit
word, the account or card, a reference, the other party) instead of one bank's wording. A mail
with money in it that can't be placed is ``unparsed`` and kept as evidence. Rupee alerts only;
a bank that words things unusually can have its own source file (docs/adding-a-source.md).
"""

from __future__ import annotations

import re
from datetime import date, datetime

from munshi.domain.parsed import EmailMessage, ParsedBalance, ParsedTxn, ParseResult
from munshi.domain.text import flatten
from munshi.domain.timeutil import LOCAL, midday
from munshi.ingest import sms

PARSER_VERSION = 1

_IGNORED_SUBJECT = re.compile(
    r"\botp\b|one[\s-]?time|password|log-?in|registration|reminder|bill (?:is )?generated"
    r"|statement|\boffer|pre-?approved|newsletter|downtime|maintenance|\bkyc\b|nominee"
    r"|failed attempt|upi pin|biller",
    re.IGNORECASE,
)
# Where the alert stops and the small print starts (looked for after the amount only).
_SMALL_PRINT = re.compile(
    r"never share|do not share|do not reply|please do not|this (?:message|e-?mail) (?:was|is)"
    r"|disclaimer|terms (?:and|&) conditions|unsubscribe|in case (?:of fraud|you have not)"
    r"|if (?:you (?:have )?(?:not|didn'?t|did not)|this (?:transaction )?was not)"
    r"|to raise (?:a )?dispute|have concerns|for any (?:queries|assistance)|\bregards,",
    re.IGNORECASE,
)
# An email may mention OTPs ("processed without OTP"); only one that hands you a code is one.
_OTP = re.compile(
    r"\b(?:otp|one[\s-]?time[\s-]?pass(?:word|code))\b\s*(?:is\b|for\b|:)"
    r"|is your (?:otp|one[\s-]?time|verification)",
    re.IGNORECASE,
)
# Debit wording emails use that text messages don't; tried only when no usual verb is there.
_ALSO_DEBIT = re.compile(
    r"made a [\w ]{0,20}payment|transaction of (?:rs\.?|inr|₹)|you(?:'ve| have) paid",
    re.IGNORECASE,
)
# Money coming back, naming the payment it returns by that payment's reference.
_REVERSAL = re.compile(
    r"(?:(?:reversal|refund) of (?:upi )?(?:transaction|txn|payment|ref(?:erence)?)"
    r"\s*(?:no\.?|id|number)?"
    r"|credited\b.{0,80}?\bagainst (?:a|your) (?:recent )?[\w ]{0,30}?transaction,?"
    r"\s*(?:rrn|ref(?:erence)?(?: no\.?| number)?))"
    r"\s*[:#]?\s*(\d{9,16})",
    re.IGNORECASE,
)
# "Beneficiary Name: Asha Verma", as alerts that list their details write it.
_LABELLED = re.compile(
    r"\b(?:beneficiary(?: name)?|receiver|sender(?: name)?|payee|merchant(?: name)?)\s*:"
    r"[ \t*|]*([^\n:|*]{2,60}?)[ \t]*(?=\n|\||\*|$|\b(?:umrn|upi|imps|sender|beneficiary"
    r"|amount|ref|reference|transaction|refund|date|remarks)\b)",
    re.IGNORECASE,
)
# A receipt that only says a payment went through: it repeats another alert, or stands alone
# with its direction unknown.
_SUCCESS_ONLY = re.compile(
    r"transaction\b.{0,40}?\b(?:processed|completed) successfully", re.IGNORECASE
)
_LONG_NUMBER = re.compile(r"transaction id\b.{0,60}?\b(\d{9,16})\b", re.IGNORECASE)
_THEIR_ACCOUNT = re.compile(
    r"beneficiary account(?: no\.?| number)?\s*:[ \t*|]*([Xx*\d]{4,20})", re.IGNORECASE
)
_ON_MERCHANT = re.compile(r"\bon (.{2,60}?) using\b", re.IGNORECASE)
_WHEN = re.compile(
    r"\b(\d{1,2}(?:[-/](?:\d{1,2}|[A-Za-z]{3})[-/]| [A-Za-z]{3,9} )\d{2,4})"
    r"(?:\s+(\d{1,2}:\d{2}(?::\d{2})?))?"
)
_PROVIDER = re.compile(
    r"(?:service provider|operator)[ \t]*:[ \t*]*([A-Za-z][A-Za-z .&-]{1,30})", re.IGNORECASE
)
_DATE_FORMATS = (
    *("%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y", "%d/%m/%y"),
    *("%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %B %Y"),
)
_GREETING = re.compile(r"\b(?:Dear|Hello) ([A-Z]+(?: [A-Z]+)+),")
_NOT_A_GREETING = re.compile(r"CUSTOMER|SIR|MADAM|MEMBER|USER|VALUED")


def _printed_when(text: str, received_at: datetime) -> tuple[datetime, bool]:
    """(when the alert says it happened, whether the time of day is known). A date far from when
    the mail arrived is something else (an expiry, a due date), so arrival time is used."""
    received = received_at.astimezone(LOCAL)
    for m in _WHEN.finditer(text):
        for fmt in _DATE_FORMATS:
            try:
                day: date = datetime.strptime(m.group(1), fmt).date()  # noqa: DTZ007 (date only)
            except ValueError:
                continue
            if not -1 <= (received.date() - day).days <= 7:
                break
            if m.group(2):
                clock = m.group(2) if m.group(2).count(":") == 2 else m.group(2) + ":00"
                t = datetime.strptime(clock, "%H:%M:%S").time()  # noqa: DTZ007 (time only)
                return datetime.combine(day, t, tzinfo=LOCAL), True
            if day == received.date():
                return received, False
            return midday(day), False
    return received, True


def _holder(body: str) -> str | None:
    m = _GREETING.search(body)
    return m.group(1) if m and not _NOT_A_GREETING.search(m.group(1)) else None


def parse(msg: EmailMessage, institution: str) -> ParseResult:
    subject = flatten(msg.subject)
    if _IGNORED_SUBJECT.search(subject):
        return ParseResult("ignored", detail="not a transaction alert")
    body = msg.body.replace("\u00a0", " ")
    text = flatten(re.sub(r"[*|]+", " ", body))
    holder = _holder(body)
    first = sms._AMOUNT.search(text)
    if first is None:
        return ParseResult("ignored", detail="no amount in this mail", holder_name=holder)
    end = _SMALL_PRINT.search(text, first.end())
    core = text[: end.start()] if end else text
    if _OTP.search(core):
        return ParseResult("ignored", detail="one-time password")
    if sms._NOT_A_TRANSACTION.search(core):
        return ParseResult("ignored", detail="not a transaction", holder_name=holder)

    account = sms._ACCOUNT.search(core)
    account_hint = account.group(1)[-4:] if account else None
    amount = sms._amount(core)
    reversal = _REVERSAL.search(core)
    recharge = re.search(r"\brecharge\b.{0,40}?\bsuccess", f"{subject} {core}", re.IGNORECASE)
    failed = sms._FAILED.search(f"{subject} {core}") is not None and reversal is None
    direction = sms._direction(core)
    if direction is None and _ALSO_DEBIT.search(core):
        direction = "debit"
    if reversal:
        direction = "credit"
    if failed or recharge:
        direction = "debit"

    if amount is None or direction is None:
        balance = sms._balance(core, account_hint)
        if balance is not None and account_hint and sms._direction(core) is None:
            as_of = _printed_when(core, msg.received_at)[0].date()
            return ParseResult(
                "balance",
                template="mail.balance",
                holder_name=holder,
                balance=ParsedBalance(
                    template="mail.balance",
                    institution=institution,
                    account_hint=account_hint,
                    as_of=as_of,
                    balance_minor=balance,
                ),
            )
    if amount is None:
        return ParseResult("ignored", detail="no amount in this mail", holder_name=holder)

    card = sms._CARD.search(core)
    reference = f"reversal:{reversal.group(1)}" if reversal else sms._reference(core)
    success_only = False
    receipt = not (account or card) and sms._direction(core) is None
    if receipt and _SUCCESS_ONLY.search(core) and (found_id := _LONG_NUMBER.search(core)):
        reference, direction, success_only = found_id.group(1), "unknown", True
    labelled = _LABELLED.search(body)
    if not (account or card or reference or recharge or sms._VPA.search(core) or labelled):
        # Every real alert names an account, a card or a reference; offers don't.
        return ParseResult("ignored", detail="no account, card or reference", holder_name=holder)
    if direction is None:
        return ParseResult("unparsed", detail="amount without debit/credit", holder_name=holder)

    rail = "billpay" if recharge else "unknown" if success_only else sms._rail(core)
    if card and rail in ("nach", "ft"):
        rail = "card"  # a standing instruction on a card is a card payment
    name: str | None = None
    if recharge:
        provider = _PROVIDER.search(msg.body)
        name = f"{provider.group(1).strip()} recharge" if provider else "Mobile recharge"
    elif rail == "atm":
        name = "ATM cash withdrawal"
    vpa: str | None = None
    if not (recharge or success_only or rail == "atm"):
        found = sms._VPA.search(core)
        vpa = found.group(1) if found else None
        name = sms._name(labelled.group(1)) if labelled else None
        if name is None and (on := _ON_MERCHANT.search(core)):
            name = sms._name(on.group(1))
        if name is None:
            name, vpa = sms._counterparty(core, direction)
    kind = direction
    if recharge:
        kind = "recharge"
    elif success_only:
        kind = "generic_success"
    elif failed and rail == "upi":
        kind = "upi_failed"
    elif rail == "nach" and not reference:
        kind = "nach_debit"  # the same advice twice can't be told from two debits
    occurred, known = _printed_when(core, msg.received_at)
    ifsc = sms._IFSC.search(core)
    their_ifsc = ifsc.group(1) if ifsc else None
    theirs = _THEIR_ACCOUNT.search(body)
    their_account = theirs.group(1) if theirs else None
    if vpa and vpa.lower().endswith(".ifsc.npci"):  # the address is an account and its branch
        their_account, _, branch = vpa.partition("@")
        their_ifsc = branch.split(".")[0].upper()
    txn = ParsedTxn(
        template=f"mail.{kind}",
        institution=institution,
        direction=direction,
        amount_minor=amount,
        occurred_at=occurred,
        time_known=known,
        status="failed" if failed else "success",
        rail=rail,
        account_hint=account_hint,
        card_last4=card.group(1) if card else None,
        reference=reference,
        original_reference=reversal.group(1) if reversal else None,
        counterparty_name=name,
        counterparty_vpa=vpa,
        counterparty_account=their_account,
        counterparty_ifsc=their_ifsc,
        balance_after_minor=sms._balance(core, account_hint),
    )
    return ParseResult("transaction", template=txn.template, txn=txn, holder_name=holder)
