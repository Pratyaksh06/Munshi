"""The old home of the parsed types, kept because source plugins import it from here.

They live in ``munshi.domain.parsed`` now. Plugins written against this path keep working;
inside Munshi, import from ``domain``.
"""

from munshi.domain.parsed import (
    EmailMessage,
    ParsedBalance,
    ParsedTxn,
    ParseResult,
    StatementResult,
    StatementRow,
    TrimError,
)

__all__ = [
    "EmailMessage",
    "ParseResult",
    "ParsedBalance",
    "ParsedTxn",
    "StatementResult",
    "StatementRow",
    "TrimError",
]
