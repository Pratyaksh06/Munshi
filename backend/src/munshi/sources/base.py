"""What a transaction source looks like.

A source turns something a bank sent you into rows the ledger understands. There are three
kinds, and one plugin can provide any mix of them:

* ``EmailSource``     alert emails from a sender address
* ``SmsSource``       alert SMS from a sender header (the generic SMS reader handles most banks;
                      this is for banks whose wording it gets wrong)
* ``StatementSource`` PDF or CSV statements

``CsvHints`` is a lighter touch: it doesn't parse anything, it only teaches the generic statement
reader a bank's column names, date format or IFSC prefix.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from munshi.domain.parsed import EmailMessage, ParseResult, StatementResult

if TYPE_CHECKING:
    from munshi.domain.layout import Layout


@dataclass(frozen=True)
class Confirmation:
    """An alert that only re-announces a payment another alert already reported (a generic
    "transaction successful" mail, a recharge receipt). The ledger counts the payment once."""

    # How close in time the alert it repeats must be.
    window_minutes: int
    # Added to the payment's explanation when the two were matched.
    note: str
    # When a statement row carries this alert's reference, the bank really moved money twice:
    # the alert is then its own payment, and this is its explanation. Empty: no such rule.
    separate_note: str = ""
    # Shown when the alert can't be matched and doesn't say whether money came in or went out.
    unknown_direction_note: str = ""


@dataclass(frozen=True)
class AlertQuirks:
    """How a bank's alert wording changes the way the ledger must read them. The pipeline knows
    nothing about any bank: a source says it here, by template name."""

    # Identical alerts of these templates may be one debit announced twice, or separate real
    # debits of the same amount (the alert has no per-payment reference): count one and ask.
    ambiguous_repeats: frozenset[str] = frozenset()
    # Templates that only repeat another alert.
    confirmations: Mapping[str, Confirmation] = field(default_factory=lambda: MappingProxyType({}))
    # Templates whose payee field may be the owner's own nickname for a family member
    # ("Asha Rao Mother"), from which a person is suggested.
    nickname_templates: frozenset[str] = frozenset()


NO_QUIRKS = AlertQuirks()


class Source:
    """Fields every source has."""

    id: str = ""
    name: str = ""
    institution: str = ""
    # Bump when a change to the parser should make already-stored mail be read again.
    parser_version: int = 1
    # Filled in by the registry: "entry point <name>" or the file it came from.
    origin: str = ""
    quirks: AlertQuirks = NO_QUIRKS

    @property
    def label(self) -> str:
        return self.name or self.id


def sender_matches(sender: str, senders: Iterable[str]) -> bool:
    """Whether ``sender`` is one of ``senders``: a full address, or "@domain" for every address
    on a domain and its subdomains."""
    sender = sender.strip().lower()
    for s in senders:
        s = s.strip().lower()
        if s.startswith("@"):
            if sender.endswith(s) or sender.endswith("." + s[1:]):
                return True
        elif sender == s:
            return True
    return False


class EmailSource(Source):
    """Alert emails. ``senders`` are full addresses, or ``@domain`` to take a whole domain."""

    senders: tuple[str, ...] = ()

    def handles(self, sender: str) -> bool:
        return sender_matches(sender, self.senders)

    def parse(self, msg: EmailMessage) -> ParseResult:
        raise NotImplementedError


class SmsSource(Source):
    """Alert SMS. ``headers`` are sender-header codes such as ``EXMPBK`` (matched by prefix on the
    six-character code, so ``VM-EXMPBK-S`` and ``EXMPBK`` both match)."""

    headers: tuple[str, ...] = ()

    def parse(self, sender: str, body: str, received_at: datetime) -> ParseResult | None:
        """Return a result, or None to let the generic SMS reader try."""
        return None


class StatementSource(Source):
    """PDF and/or CSV statements."""

    def detects_pdf(self, layout: Layout) -> bool:
        return False

    def parse_pdf(self, layout: Layout) -> StatementResult:
        raise NotImplementedError

    def trim_pdf(self, layout: Layout, cut: date) -> Layout | None:
        """The statement without its rows dated before ``cut``, in this bank's own layout (raise
        ``TrimError`` if it can't be done safely). None: not supported here, so the generic
        reader's trimmer is used."""
        return None

    def describe(self, description: str, bank_ref: str | None) -> dict[str, Any] | None:
        """Decode this bank's statement narration ("UPI/shop/...") into ``ParsedTxn`` fields
        (rail, reference, counterparty...), for the generic CSV and PDF reader. None: use the
        generic decoder."""
        return None

    def detects_csv(self, text: str) -> bool:
        return False

    def parse_csv(self, text: str) -> StatementResult:
        raise NotImplementedError


@dataclass
class CsvHints:
    """Extra knowledge for the generic CSV/PDF statement reader."""

    id: str = ""
    institution: str = ""
    origin: str = ""
    # Words in the file that identify the bank ("example bank"), case-insensitive regexes.
    bank_names: list[str] = field(default_factory=list)
    # First four letters of the bank's IFSC codes.
    ifsc_prefixes: list[str] = field(default_factory=list)
    # Header words per column role: date, desc, ref, debit, credit, amount, balance, drcr.
    columns: dict[str, list[str]] = field(default_factory=dict)
    # strptime formats tried after the built-in day-first ones.
    date_formats: list[str] = field(default_factory=list)


@dataclass
class LoadProblem:
    """A plugin that could not be loaded. Shown to the user; never stops the app."""

    where: str
    message: str


@dataclass
class SourceSummary:
    id: str
    name: str
    institution: str
    kinds: list[str]
    origin: str
    senders: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    version: int = 1
