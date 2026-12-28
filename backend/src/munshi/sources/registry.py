"""The list of sources the app knows about, and how they get there.

Sources come from two places, loaded in this order (later ones win when two claim the same
sender, so you can override one):

1. entry points  any installed package that declares ``[project.entry-points."munshi.sources"]``
2. your folder   ``<data dir>/sources/*.toml`` and ``*.py`` (see ``MUNSHI_SOURCES_DIR``)

No bank is built in. The sender addresses the user added (``set_senders``) are read by the
generic email reader, and the generic SMS and statement readers need no source at all.

A broken plugin is recorded in ``problems`` and skipped. It never stops the others, or the app.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import logging
import re
import sys
import threading
from collections.abc import Callable, Iterable
from importlib import metadata
from pathlib import Path
from typing import Any

from munshi.domain.banks import abbreviates
from munshi.sources.base import (
    AlertQuirks,
    Confirmation,
    CsvHints,
    EmailSource,
    LoadProblem,
    SmsSource,
    Source,
    SourceSummary,
    StatementSource,
    sender_matches,
)

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "munshi.sources"

# How an alert of some kind repeats another, for any bank: keyed by the part of the template name
# after its first dot. A source's own quirks for a template come first.
_REPEATS = {
    "generic_success": Confirmation(
        window_minutes=5,
        note=(
            "A separate 'Transaction Successful' email for the same amount arrived "
            "within minutes; treated as a duplicate notification, not a second payment."
        ),
        separate_note=(
            "Your bank statement shows this 'Transaction Successful' email was a separate "
            "movement of money, not a duplicate alert."
        ),
        unknown_direction_note=(
            "The bank's 'Transaction Successful' email doesn't say whether money came in or "
            "went out."
        ),
    ),
    "recharge": Confirmation(
        window_minutes=30, note="Matched with the recharge confirmation email."
    ),
}
_AMBIGUOUS_REPEATS = frozenset({"nach_debit"})  # an auto-debit advice sent twice, or two debits
_NICKNAMES = frozenset({"upi_failed"})


def _kind(template: str) -> str:
    return template.partition(".")[2]


class Registry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded = False
        self._origin = "built in"
        # (address or "@domain", bank name, institution) for each sender the user added.
        self.saved: tuple[tuple[str, str, str], ...] = ()
        self.email: list[EmailSource] = []
        self.sms: list[SmsSource] = []
        self.statements: list[StatementSource] = []
        self.csv_hints: list[CsvHints] = []
        self.problems: list[LoadProblem] = []
        self._user_dirs: list[Path] = []

    # ---------------------------------------------------------------- adding

    def add(self, obj: Any) -> None:
        """Register a source class, a source instance or a ``CsvHints``."""
        if isinstance(obj, type):
            obj = obj()
        with self._lock:
            placed = False
            if isinstance(obj, EmailSource):
                self._check(obj, ("senders",))
                self.email.append(obj)
                placed = True
            if isinstance(obj, SmsSource):
                self._check(obj, ("headers",))
                self.sms.append(obj)
                placed = True
            if isinstance(obj, StatementSource):
                self._check(obj)
                self.statements.append(obj)
                placed = True
            if isinstance(obj, CsvHints):
                obj.origin = obj.origin or self._origin
                self.csv_hints.append(obj)
                placed = True
            if not placed:
                raise TypeError(f"{obj!r} is not a source")
            if isinstance(obj, Source) and not obj.origin:
                obj.origin = self._origin

    @staticmethod
    def _check(src: Source, lists: tuple[str, ...] = ()) -> None:
        if not src.id or not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", src.id):
            raise ValueError(f"source id {src.id!r} must be lowercase letters, digits, - or _")
        if not src.institution:
            raise ValueError(f"source {src.id!r} has no institution")
        for attr in lists:
            if not getattr(src, attr):
                raise ValueError(f"source {src.id!r} has an empty {attr}")

    # ---------------------------------------------------------------- loading

    def load_defaults(self) -> None:
        """Entry-point sources. Safe to call repeatedly."""
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            self._load_entry_points()

    # ---------------------------------------------------------------- the user's own banks

    def set_senders(self, saved: Iterable[tuple[str, str, str]] | None) -> None:
        """The alert senders the user added: (address, bank name, institution)."""
        self.saved = tuple(saved or ())

    def bank_for(self, sender: str) -> str | None:
        """The institution of the saved sender that ``sender`` matches, if any."""
        for address, _, institution in reversed(self.saved):
            if sender_matches(sender, (address,)):
                return institution
        return None

    def saved_bank_codes(self) -> list[tuple[str, str]]:
        """(SMS header prefix, institution): a bank added by email is known in texts too."""
        # A header's bank code is at most six characters long.
        codes = {(re.sub(r"[^A-Z0-9]", "", i.upper())[:6], i) for _, _, i in self.saved}
        return sorted((c, i) for c, i in codes if len(c) >= 3)

    def bank_for_code(self, code: str) -> str | None:
        """The one added bank whose name ``code`` is short for, if exactly one fits."""
        found = {institution for _, bank, institution in self.saved if abbreviates(code, bank)}
        return found.pop() if len(found) == 1 else None

    def bank_for_ifsc(self, ifsc: str) -> str:
        """The institution behind an IFSC: from your sources, else an added bank its first four
        letters are short for, else those letters themselves."""
        prefix = ifsc[:4].upper()
        known = self.extra_ifsc_prefixes().get(prefix) or self.bank_for_code(prefix)
        return known or prefix.lower()

    def apply(self, saved: Iterable[tuple[str, str, str]] | None, folder: Path | None) -> None:
        """Start-up: the senders the user added, then their own sources folder."""
        self.set_senders(saved)
        self.load_user_dir(folder)

    def load_user_dir(self, folder: Path | None) -> None:
        """Your own sources: ``*.toml`` and ``*.py`` in ``folder``."""
        self.load_defaults()
        if folder is None or not folder.is_dir():
            return
        with self._lock:
            if folder.resolve() in self._user_dirs:
                return
            self._user_dirs.append(folder.resolve())
            self._load_dir(folder, "yours")

    def reload(self, folder: Path | None) -> None:
        """Forget everything and read it all again (after you edit a source file)."""
        self.reset()
        self.load_user_dir(folder)

    def _load_dir(self, folder: Path, label: str) -> None:
        from munshi.sources import declarative

        if not folder.is_dir():
            return
        for path in sorted(folder.glob("*.toml")):
            self._origin = f"{label}: {path.name}"
            try:
                for obj in declarative.load(path):
                    obj.origin = self._origin
                    self.add(obj)
            except Exception as exc:  # a bad file must not stop the rest
                self._problem(str(path), exc)
        for path in sorted(folder.glob("*.py")):
            if path.name.startswith("_"):
                continue
            self._origin = f"{label}: {path.name}"
            try:
                self._run_python_file(path)
            except Exception as exc:
                self._problem(str(path), exc)
        self._origin = "built in"

    def _run_python_file(self, path: Path) -> None:
        name = f"munshi_user_source_{path.stem}"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        _current.append(self)
        try:
            spec.loader.exec_module(module)  # runs your code: that is the point of a plugin file
        finally:
            _current.pop()

    def _load_entry_points(self) -> None:
        for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
            self._origin = f"package: {ep.name}"
            try:
                _current.append(self)
                try:
                    obj = ep.load()
                finally:
                    _current.pop()
                # A module registers itself with @register; a class or instance is added here.
                if isinstance(obj, type | Source | CsvHints):
                    self.add(obj)
            except Exception as exc:
                self._problem(f"entry point {ep.name}", exc)
        self._origin = "built in"

    def _problem(self, where: str, exc: Exception) -> None:
        log.warning("source %s could not be loaded: %s", where, exc)
        self.problems.append(LoadProblem(where, f"{type(exc).__name__}: {exc}"))

    def reset(self) -> None:
        with self._lock:
            self._loaded = False
            self.email, self.sms, self.statements = [], [], []
            self.csv_hints, self.problems = [], []
            self._user_dirs = []

    # ---------------------------------------------------------------- lookups

    def email_source_for(self, sender: str) -> EmailSource | None:
        self.load_defaults()
        for src in reversed(self.email):  # later wins
            if src.handles(sender):
                return src
        return None

    def _quirks(self) -> list[AlertQuirks]:
        self.load_defaults()
        return [s.quirks for s in (*self.email, *self.sms, *self.statements)]

    def is_ambiguous_repeat(self, template: str) -> bool:
        return _kind(template) in _AMBIGUOUS_REPEATS or any(
            template in q.ambiguous_repeats for q in self._quirks()
        )

    def confirmation_for(self, template: str) -> Confirmation | None:
        """How an alert of this template repeats another alert, if it does (later source wins)."""
        found = [q.confirmations[template] for q in self._quirks() if template in q.confirmations]
        return found[-1] if found else _REPEATS.get(_kind(template))

    def has_nicknames(self, template: str) -> bool:
        return _kind(template) in _NICKNAMES or any(
            template in q.nickname_templates for q in self._quirks()
        )

    def email_senders(self) -> list[str]:
        """Every address mail is fetched from: the sources' and the user's own."""
        self.load_defaults()
        all_senders = [s for src in self.email for s in src.senders]
        all_senders += [address for address, _, _ in self.saved]
        return sorted({s.strip().lower() for s in all_senders if s.strip()})

    def sms_headers(self) -> list[tuple[str, str]]:
        """(header prefix, institution) pairs from plugins, longest prefix first."""
        self.load_defaults()
        pairs = [(h.upper(), src.institution) for src in self.sms for h in src.headers]
        return sorted(pairs, key=lambda p: -len(p[0]))

    def sms_source_for(self, institution: str) -> list[SmsSource]:
        self.load_defaults()
        return [s for s in reversed(self.sms) if s.institution == institution]

    def statement_decoder(
        self, institution: str
    ) -> Callable[[str, str | None], dict[str, Any] | None] | None:
        """The bank's own way of reading a statement narration, if a source supplies one."""
        self.load_defaults()
        for src in reversed(self.statements):
            if (
                src.institution == institution
                and type(src).describe is not StatementSource.describe
            ):
                return src.describe
        return None

    def statement_sources(self) -> list[StatementSource]:
        self.load_defaults()
        return list(reversed(self.statements))

    def column_aliases(self) -> dict[str, list[str]]:
        self.load_defaults()
        out: dict[str, list[str]] = {}
        for h in self.csv_hints:
            for role, words in h.columns.items():
                out.setdefault(role, []).extend(w.lower() for w in words)
        return out

    def date_formats_for(self, institution: str) -> tuple[str, ...]:
        """Date formats declared for one bank's statements (never applied to other banks')."""
        self.load_defaults()
        return tuple(
            f for h in self.csv_hints if h.institution == institution for f in h.date_formats
        )

    def extra_bank_names(self) -> list[tuple[re.Pattern[str], str]]:
        self.load_defaults()
        named = [(p, h.institution) for h in self.csv_hints for p in h.bank_names]
        named += [(rf"\b{re.escape(bank)}\b", institution) for _, bank, institution in self.saved]
        return [(re.compile(p, re.IGNORECASE), institution) for p, institution in named]

    def extra_ifsc_prefixes(self) -> dict[str, str]:
        self.load_defaults()
        return {p.upper(): h.institution for h in self.csv_hints for p in h.ifsc_prefixes}

    # ---------------------------------------------------------------- reporting

    def summaries(self) -> list[SourceSummary]:
        self.load_defaults()
        by_id: dict[str, SourceSummary] = {}
        groups = (("email", self.email), ("sms", self.sms), ("statement", self.statements))
        for kind, group in groups:
            for src in group:
                item = by_id.setdefault(
                    src.id,
                    SourceSummary(
                        id=src.id,
                        name=src.label,
                        institution=src.institution,
                        kinds=[],
                        origin=src.origin,
                        version=src.parser_version,
                    ),
                )
                item.kinds.append(kind)
                item.senders += list(getattr(src, "senders", ()))
                item.headers += list(getattr(src, "headers", ()))
        for hint in self.csv_hints:
            item = by_id.setdefault(
                hint.id,
                SourceSummary(hint.id, hint.id, hint.institution, [], hint.origin),
            )
            item.kinds.append("csv hints")
        return sorted(by_id.values(), key=lambda s: s.id)

    def fingerprint(self) -> str:
        """Changes when a source is added, removed or has its version bumped. The server compares
        it with the one from its last start and re-reads stored mail when it differs."""
        self.load_defaults()
        parts = sorted(
            f"{kind}:{s.id}:{s.parser_version}:{','.join(getattr(s, 'senders', ()))}"
            f":{','.join(getattr(s, 'headers', ()))}"
            for kind, group in (("e", self.email), ("s", self.sms), ("t", self.statements))
            for s in group
        )
        parts += sorted(f"m:{address}:{institution}" for address, _, institution in self.saved)
        parts += sorted(
            f"h:{h.id}:{h.columns}:{h.date_formats}:{h.bank_names}:{h.ifsc_prefixes}"
            for h in self.csv_hints
        )
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


registry = Registry()
# While a plugin file is being imported, ``@register`` adds to the registry that is loading it.
_current: list[Registry] = []


def register(obj: Any) -> Any:
    """Decorator (or plain call) that adds a source class, instance or ``CsvHints``."""
    (_current[-1] if _current else registry).add(obj)
    return obj


def register_many(items: Iterable[Any]) -> None:
    for item in items:
        register(item)
