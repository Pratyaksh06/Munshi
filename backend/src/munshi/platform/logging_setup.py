"""Logging with redaction of financial identifiers.

Defence in depth: code should not log financial content in the first place, but if a message
does contain amounts, account numbers, UPI IDs or emails, they are masked before output.
"""

from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Every pattern must run in time proportional to the line: anyone who reaches the port chooses
# what the access log holds, and the server waits while a line is cleaned.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # A request's query string (search words, file names): the access log writes whole URLs.
    (re.compile(r"(?<=[^\s\"'])\?[^\s\"']+"), "?<query>"),
    (re.compile(r"(?<![\w.\-+])[\w.\-+]+@[\w.\-]+"), "<id@redacted>"),  # emails and UPI VPAs
    (re.compile(r"(?:₹|\bINR|\bRs\.?)\s*[\d,]+(?:\.\d+)?", re.IGNORECASE), "<amount>"),
    # Account, card and reference numbers (6+ chars of digits/mask chars, at least one digit).
    (re.compile(r"(?<![\w*])(?=[Xx*\d]*\d)[Xx*\d]{6,}(?![\w*])"), "<number>"),
]


# SQLAlchemy errors append the bound row values: "[parameters: (12000, 'RAHUL MEHTA', ...)]".
_SQL_PARAMETERS = re.compile(r"\[parameters: .*?\](?=\s*(?:\(Background|\n|$))", re.DOTALL)


def redact(message: str) -> str:
    message = _SQL_PARAMETERS.sub("[parameters: <redacted>]", message)
    for pattern, replacement in _PATTERNS:
        message = pattern.sub(replacement, message)
    return message


_plain = logging.Formatter()


class RedactingFilter(logging.Filter):
    """Masks the message and any traceback. The exception type, the SQL statement's shape and
    line numbers stay; values bound into the SQL and financial identifiers do not."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = redact(_plain.formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


def configure_logging(logs_dir: Path | None, level: int = logging.INFO) -> None:
    handlers: list[logging.Handler] = []
    # pythonw.exe (used by the background task) has no console: sys.stderr is None there.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                logs_dir / "munshi.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
            )
        )
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    redactor = RedactingFilter()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(redactor)
    logging.basicConfig(level=level, handlers=handlers, force=True)
