"""Transaction sources: how bank emails, SMS and statements become ledger rows.

To add a bank, see docs/adding-a-source.md. The short version: drop a ``.toml`` file (or a
``.py`` file) into ``<data dir>/sources/`` and restart, or press "Reload sources" on the
Sources page.
"""

from munshi.sources.base import (
    AlertQuirks,
    Confirmation,
    CsvHints,
    EmailSource,
    SmsSource,
    Source,
    StatementSource,
)
from munshi.sources.registry import register, registry

__all__ = [
    "AlertQuirks",
    "Confirmation",
    "CsvHints",
    "EmailSource",
    "SmsSource",
    "Source",
    "StatementSource",
    "register",
    "registry",
]
