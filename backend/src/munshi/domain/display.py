"""Money in plain text, for the sentences the server writes (insights, tips, flags, exports).

Every request reads one currency (see ``db.scope_to_currency``); the sentences it produces say
amounts in that currency. The request's currency is carried here so the dozens of places that
write "₹1,23,456" don't each need it passed in.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from munshi.domain.money import DEFAULT_CURRENCY, Money, minor_exponent, scale_from_inr

_CURRENCY: ContextVar[str] = ContextVar("display_currency", default=DEFAULT_CURRENCY)


def currency() -> str:
    return _CURRENCY.get()


def set_currency(code: str) -> None:
    _CURRENCY.set(code)


@contextmanager
def using(code: str) -> Iterator[None]:
    token = _CURRENCY.set(code)
    try:
        yield
    finally:
        _CURRENCY.reset(token)


def text(minor: int, *, whole: bool = True, code: str | None = None) -> str:
    """``₹1,23,456`` / ``$1,234`` (``whole``: without the minor units when they are zero)."""
    cur = code or _CURRENCY.get()
    unit = 10 ** minor_exponent(cur)
    minor = int(minor)
    if whole:
        # Whole units: the minor part is dropped, as a bank's headline does (the same for a
        # negative amount as for a positive one).
        magnitude = abs(minor)
        minor = (magnitude - magnitude % unit) * (-1 if minor < 0 else 1)
    out = Money(minor, cur).format()
    zeros = "." + "0" * minor_exponent(cur)
    return out[: -len(zeros)] if unit > 1 and out.endswith(zeros) else out


def scaled(minor_inr: int) -> int:
    """A rupee-calibrated threshold (in paise) in the current currency's minor units."""
    return scale_from_inr(minor_inr, _CURRENCY.get())
