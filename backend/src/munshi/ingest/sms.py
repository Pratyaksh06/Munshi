"""Bank alert SMS parser, for any Indian bank.

Indian banks send transaction alerts from registered (DLT) sender headers such as
``VM-EXMPBK`` or ``AD-EXMUPI-S``. Each bank words its alerts differently, so instead of one
template per bank this parser reads the parts every alert shares: an amount, a debit or credit
verb, the account or card, a reference and the other party. Messages that only look like money
(OTPs, payment requests, due-date reminders, offers) are ``ignored``; anything with an amount and
a direction it can't place is ``unparsed`` and kept as evidence. Nothing is dropped silently.

One-time passwords never reach the database: ``is_otp`` is checked before storing (the phone app
drops them too).
"""

from __future__ import annotations

import re
from datetime import datetime

from munshi.domain.banks import short_code
from munshi.domain.money import Money
from munshi.domain.parsed import ParsedTxn, ParseResult
from munshi.sources import registry

PARSER_VERSION = 1
SOURCE = "sms"

# DLT header: two-letter operator/circle prefix, a six-character entity code, and (since 2024)
# an optional -S/-T/-P/-G suffix. "VM-EXMPBK", "AD-EXMUPI-S", "JD-EXMPBK-T".
_HEADER = re.compile(r"^[A-Z]{2}-([A-Z0-9]{6})(?:-[A-Z])?$", re.IGNORECASE)
# Shown without the operator prefix ("EXMPBK") or without its hyphen ("JMEXMPBK") on iPhone.
# Letters only: a phone number never matches.
_BARE_HEADER = re.compile(r"^([A-Z]{6})$", re.IGNORECASE)
_JOINED_HEADER = re.compile(r"^[A-Z]{2}([A-Z]{6})$", re.IGNORECASE)

OTP_PATTERN = re.compile(
    r"\bOTP\b|one[\s-]?time[\s-]?pass(?:word|code)|verification code|security code"
    r"|\bis your (?:\w+ )?code\b|do not share (?:this|it|the code)|never share",
    re.IGNORECASE,
)

# Money-shaped messages that are not money moving: requests, future debits, dues, set-ups.
# (Offers are caught later: a real alert always names an account, card or reference.)
_NOT_A_TRANSACTION = re.compile(
    r"has requested|requested money|collect request|request(?:ed)? (?:of|for) (?:rs|inr)"
    r"|will be (?:debited|deducted|auto[\s-]?debited)|is due|due (?:on|date|by)|due amount"
    r"|min(?:imum)?\.? (?:amt|amount) due|total (?:amt|amount) due"
    r"|statement (?:is|has been) generated|bill (?:is )?generated"
    r"|mandate (?:is )?(?:created|registered|set up)|autopay (?:is )?(?:set|registered|created)"
    r"|upcoming (?:debit|payment)|scheduled for|will expire|expir(?:es|ing) (?:on|soon)",
    re.IGNORECASE,
)
# A bank's own confirmation of a recharge it made for you ("prepaid mobile recharge of Rs. 299
# was successful"): it names no account or reference, but the money left your account.
_RECHARGE = re.compile(
    r"\brecharge of\s*(?:rs\.?|inr|₹)\s*\d[\d,]*(?:\.\d{1,2})?\s*(?:was|is|has been)?\s*successful",
    re.IGNORECASE,
)

_AMT = r"(\d[\d,]*(?:\.\d{1,2})?)"
_CUR = r"(?:rs\.?|inr|₹)"
_AMOUNT = re.compile(_CUR + r"\s*" + _AMT, re.IGNORECASE)
# Some banks write "debited by 250.0" with no currency.
_BARE_AMOUNT = re.compile(
    r"(?:debited|credited|deducted|withdrawn|paid|sent|received)\s+(?:by|with|for|of)?\s*"
    + _CUR
    + r"?\s*"
    + _AMT,
    re.IGNORECASE,
)

# What follows these words is the balance or a limit, never the transaction amount.
_TAIL = re.compile(
    r"(?:avl\.?|avbl\.?|available|avail\.?|total|net|clear|cur(?:rent)?\.?)\s*(?:bal|balance|lmt|limit|amt)"
    r"|\bbal(?:ance)?\s*(?:is|:|-|rs|inr|₹)|\blimit\b|\blmt\b",
    re.IGNORECASE,
)
_BALANCE = re.compile(
    r"(?:avl\.?|avbl\.?|available|avail\.?|clear|cur(?:rent)?\.?|a/c|acct?)?\s*bal(?:ance)?\.?"
    r"\s*(?:is|of|:|-)?\s*(?:" + _CUR + r")\s*:?\s*(-?" + _AMT[1:],
    re.IGNORECASE,
)

_DEBIT = re.compile(
    r"\b(?:debited|debit(?:ed)? (?:of|for|by)|spent|sent|paid|withdrawn|withdrawal|deducted|"
    r"transferred to|trf to|purchase|txn of|used (?:at|for|on)|dr\.?\b|money sent)",
    re.IGNORECASE,
)
_CREDIT = re.compile(
    r"\b(?:credited|credit(?:ed)? (?:of|for|by|with)|received|deposited|refund(?:ed)?|"
    r"reversed|reversal|cr\.?\b|money received|added to)",
    re.IGNORECASE,
)
_FAILED = re.compile(
    r"\b(?:failed|declined|unsuccessful|could not be processed|not (?:been )?processed)\b",
    re.IGNORECASE,
)

_ACCOUNT = re.compile(
    r"\b(?:a/c|acct|account|ac)\.?\s*(?:no\.?|number)?\s*[:\-]?\s*"
    r"(?:ending\s*(?:with|in)?\s*)?\(?[x*.]*\s*(\d{3,6})\b",
    re.IGNORECASE,
)
_CARD = re.compile(
    r"\bcard\s*(?:no\.?|number)?\s*(?:ending\s*(?:with|in)?\s*)?[:\-]?\s*[x*.\s]*(\d{4})\b",
    re.IGNORECASE,
)
_REFERENCE = re.compile(
    r"(?:upi\s*(?:ref(?:erence)?|txn|transaction)?\.?\s*(?:no|id|number)?\.?|ref(?:erence)?\.?\s*(?:no|id|number)?\.?"
    r"|rrn|utr(?:\s*no)?\.?|txn\s*(?:id|no)\.?|transaction\s*(?:id|no)\.?|imps\s*ref(?:erence)?\.?(?:\s*no)?\.?)"
    r"\)?(?:\s+is\b)?\s*[:\-#]?\s*([A-Z0-9]{6,22})\b",
    re.IGNORECASE,
)
_SLASH_UPI = re.compile(r"\bUPI/(?:P2[AM]|CR|DR)?/?(\d{12})/([^/\n]+?)(?:/|\s|$)", re.IGNORECASE)
# "name@bank", or "account@IFSC.ifsc.npci". Not followed by ".com": that is an email address.
_VPA = re.compile(
    r"\b([a-z0-9][a-z0-9.\-_]{1,63}@"
    r"(?:[a-z]{4}0[a-z0-9]{6}\.ifsc\.npci|[a-z][a-z0-9]{2,31}\b(?!\.[a-z])))",
    re.IGNORECASE,
)
_IFSC = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")

# The other party: words after "to"/"at" (debits) or "from"/"by" (credits), up to a boundary.
_STOP = (
    r"(?=\s+(?:on|ref|refno|upi|via|avl|avbl|bal|info|dated|thru|through|by|for|txn|is|has|was"
    r"|not|if|call|sms|frm|from|-|at)\b|[.;,](?:\s|$)|\s*\(|\s*$|\s+\d{2}[-/])"
)
_TO = re.compile(
    r"\b(?:to|at|towards|trf to|transfer to|paid to|sent to|in favou?r of)\s+(?:vpa\s+)?"
    r"(.{2,60}?)" + _STOP,
    re.IGNORECASE,
)
_FROM = re.compile(
    r"\b(?:from|by|frm|transfer from|received from|sent by)\s+(?:vpa\s+)?(.{2,60}?)" + _STOP,
    re.IGNORECASE,
)
_THEY_CREDITED = re.compile(r";\s*([A-Za-z][\w .&'-]{1,60}?)\s+credited", re.IGNORECASE)
_THEY_DEBITED = re.compile(r";\s*([A-Za-z][\w .&'-]{1,60}?)\s+debited", re.IGNORECASE)
_NOT_A_NAME = re.compile(
    r"^(?:(?:your|you|the|a|an|my|our|self|own|bank|a/c|ac|acct|account|card|net\s?banking"
    r"|mobile|atm|pos|ecom|e-com|upi|neft|imps|rtgs|inr)\b|rs\b|₹|\d)",
    re.IGNORECASE,
)


# A header code, or a message, that marks the sender as a bank.
_BANK_CODE_WORD = re.compile(r"BK|BNK|BANK")
_SAYS_BANK = re.compile(r"\bbank\b", re.IGNORECASE)
_MASKED_ACCOUNT = re.compile(
    r"\b(?:a/c|acct|account|ac)\.?\s*(?:no\.?|number)?\s*[:\-]?\s*"
    r"(?:ending\s*(?:with|in)?\s*)?\(?[x*]+[x*.\s\-]*\d{3,6}\b",
    re.IGNORECASE,
)


def _known_bank(code: str) -> str | None:
    """A bank from your sources (they come first) or one you added, by its header's first
    letters."""
    known = [*registry.sms_headers(), *registry.saved_bank_codes()]
    return next((name for prefix, name in known if code.startswith(prefix)), None)


def institution_for(sender: str, body: str = "") -> str | None:
    """The bank behind a sender header, or ``None`` if it isn't a bank alert header."""
    m = _HEADER.match(sender.strip())
    if m is None:
        # iPhone may show the header without its operator prefix ("EXMPBK"): accepted only for
        # your own banks, never by the looser guess below.
        bare = _BARE_HEADER.match(sender.strip()) or _JOINED_HEADER.match(sender.strip())
        if bare is None:
            return None
        code = bare.group(1).upper()
        return _known_bank(code) or registry.bank_for_code(code)
    code = m.group(1).upper()
    if name := _known_bank(code):
        return name
    if not (
        _BANK_CODE_WORD.search(code) or _SAYS_BANK.search(body) or _MASKED_ACCOUNT.search(body)
    ):
        return None
    # A bank you added under its full name, else its own short code, so accounts stay separate.
    return registry.bank_for_code(code) or short_code(code)[:4] or code.lower()


def is_otp(body: str) -> bool:
    return OTP_PATTERN.search(body) is not None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(" ", " ")).strip()


def _head(body: str) -> str:
    """The message up to the first balance/limit phrase (where the transaction amount is)."""
    m = _TAIL.search(body)
    return body[: m.start()] if m else body


def _amount(body: str) -> int | None:
    head = _head(body)
    for pattern in (_AMOUNT, _BARE_AMOUNT):
        m = pattern.search(head)
        if m:
            minor = Money.parse(m.group(1).replace(",", "")).minor
            if minor > 0:
                return minor
    return None


def _direction(body: str) -> str | None:
    """Debit or credit: whichever verb comes first ("A/c debited ...; ZOMATO credited" is a
    debit; "Received Rs.500 in your A/c" is a credit)."""
    d, c = _DEBIT.search(body), _CREDIT.search(body)
    if d and c:
        return "debit" if d.start() < c.start() else "credit"
    if d:
        return "debit"
    if c:
        return "credit"
    return None


def _rail(body: str) -> str:
    text = body.lower()
    if re.search(r"\batm\b|cash withdrawal|withdrawn at", text):
        return "atm"
    if re.search(
        r"\bnach\b|\becs\b|auto[\s-]?debit|mandate|standing instruction|\bsi\b|autopay", text
    ):
        return "nach"
    if re.search(r"\bupi\b|\bvpa\b", text) or _VPA.search(body):
        return "upi"
    if re.search(r"\bneft\b", text):
        return "neft"
    if re.search(r"\brtgs\b", text):
        return "rtgs"
    if re.search(r"\bimps\b", text):
        return "imps"
    if re.search(r"\bcard\b|\bpos\b", text):
        return "card"
    if re.search(r"\bcheque\b|\bchq\b|\bclg\b", text):
        return "cheque"
    if re.search(r"\bcash deposit|deposited", text):
        return "deposit"
    return "ft"


def _name(raw: str | None) -> str | None:
    if not raw:
        return None
    name = _clean(raw).strip(" .:-*")
    if not name or _NOT_A_NAME.match(name) or len(name) < 2:
        return None
    return name[:80]


def _counterparty(body: str, direction: str) -> tuple[str | None, str | None]:
    """(name, vpa) of the other party."""
    m = _SLASH_UPI.search(body)
    if m:
        return _name(m.group(2)), None
    vpas = _VPA.findall(body)
    vpa = vpas[0] if vpas else None
    if direction == "debit":
        named = _THEY_CREDITED.search(body)
        candidates = [named.group(1)] if named else []
        candidates += [x.group(1) for x in _TO.finditer(body)]
    else:
        named = _THEY_DEBITED.search(body)
        candidates = [named.group(1)] if named else []
        candidates += [x.group(1) for x in _FROM.finditer(body)]
    for raw in candidates:
        name = _name(raw)
        if name is None:
            continue
        found = _VPA.search(name)
        if found:
            return None, found.group(1)
        if re.search(r"\b(?:bank|a/c|acct|account)\b", name, re.IGNORECASE):
            continue  # "from Example Bank A/c *1234": that's your own account
        return name, vpa
    return None, vpa


def _reference(body: str) -> str | None:
    m = _SLASH_UPI.search(body)
    if m:
        return m.group(1)
    for m in _REFERENCE.finditer(body):
        ref = m.group(1)
        if any(ch.isdigit() for ch in ref):
            return ref.upper()
    return None


def _balance(body: str, account: str | None) -> int | None:
    if account is None:
        return None  # a card's "available limit" isn't a balance
    m = _BALANCE.search(body)
    if not m:
        return None
    try:
        return Money.parse(m.group(1).replace(",", "")).minor
    except ValueError:
        return None


def parse(sender: str, body: str, received_at: datetime) -> ParseResult:
    """Read one SMS. ``received_at`` (timezone-aware) is when the phone got it: banks send alerts
    within seconds, so it is the transaction time."""
    text = _clean(body)
    institution = institution_for(sender, text)
    if institution is None:
        return ParseResult("ignored", detail="not a bank sender")
    if is_otp(text):
        return ParseResult("ignored", detail="one-time password")
    for source in registry.sms_source_for(institution):
        custom = source.parse(sender, text, received_at)
        if custom is not None:
            return custom
    template = f"sms.{institution}"[:32]
    if _NOT_A_TRANSACTION.search(text):
        return ParseResult("ignored", template=template, detail="not a transaction")
    amount = _amount(text)
    if amount is None:
        return ParseResult("ignored", template=template, detail="no amount in this message")
    direction = _direction(text)
    acct = _ACCOUNT.search(text)
    card = _CARD.search(text)
    reference = _reference(text)
    recharge = _RECHARGE.search(text) is not None
    if recharge:
        direction = "debit"
    if not (acct or card or reference or recharge or _VPA.search(text)):
        # Every real alert names an account, a card or a reference; offers and loan pitches don't.
        return ParseResult("ignored", template=template, detail="no account, card or reference")
    if direction is None:
        return ParseResult("unparsed", template=template, detail="amount without debit/credit")
    account_hint = acct.group(1)[-4:] if acct else None
    name, vpa = ("Mobile recharge", None) if recharge else _counterparty(text, direction)
    ifsc = _IFSC.search(text)
    txn = ParsedTxn(
        template=template,
        institution=institution,
        direction=direction,
        amount_minor=amount,
        occurred_at=received_at,
        time_known=True,
        status="failed" if _FAILED.search(text) else "success",
        rail="billpay" if recharge else _rail(text),
        account_hint=account_hint,
        card_last4=card.group(1) if card else None,
        reference=reference,
        counterparty_name=name,
        counterparty_vpa=vpa,
        counterparty_ifsc=ifsc.group(1) if ifsc else None,
        balance_after_minor=_balance(text, account_hint),
        extra={"sender": sender.strip().upper()},
    )
    return ParseResult("transaction", template=template, txn=txn)
