"""Money value type.

Amounts are integer minor units (paise for INR) plus an ISO 4217 currency code.
Floats are rejected everywhere: they cannot represent most decimal amounts exactly.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

# Minor-unit exponent per currency (ISO 4217): how many decimal places the currency has. Extend
# deliberately; unknown currencies are rejected.
MINOR_UNIT_EXPONENT: dict[str, int] = {
    **dict.fromkeys(
        [
            "INR",
            "USD",
            "EUR",
            "GBP",
            "AED",
            "AUD",
            "CAD",
            "CHF",
            "CNY",
            "CZK",
            "DKK",
            "HKD",
            "HUF",
            "IDR",
            "ILS",
            "MXN",
            "MYR",
            "NOK",
            "NZD",
            "PHP",
            "PKR",
            "PLN",
            "QAR",
            "RON",
            "RUB",
            "SAR",
            "SEK",
            "SGD",
            "THB",
            "TRY",
            "TWD",
            "UAH",
            "ZAR",
            "BDT",
            "LKR",
            "NPR",
            "EGP",
            "NGN",
            "KES",
            "BRL",
            "ARS",
            "COP",
            "PEN",
        ],
        2,
    ),
    **dict.fromkeys(["JPY", "KRW", "VND", "CLP", "ISK", "UGX", "PYG", "XAF", "XOF", "RWF"], 0),
    **dict.fromkeys(["BHD", "KWD", "OMR", "JOD", "TND"], 3),
}

DEFAULT_CURRENCY = "INR"

# A currency written before the number: "₹", "Rs.", "INR", "$", "USD ", "EUR".
_CURRENCY_PREFIX = re.compile(r"^(?:[A-Za-z]{3}\b\.?|Rs\.?|[^\w\s+\-.,]{1,3})\s*", re.IGNORECASE)
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)")


def is_supported(currency: str) -> bool:
    return currency in MINOR_UNIT_EXPONENT


# Currencies whose everyday amounts are large numbers (a coffee is 400 yen): the default
# thresholds below are scaled up for them.
_BIG_NUMBERS = frozenset(["JPY", "KRW", "VND", "IDR", "CLP", "PYG", "UGX", "HUF", "COP", "ARS"])


# Symbols that are unambiguous enough to print instead of the code.
SYMBOLS: dict[str, str] = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "KRW": "₩"}

# What "a meaningful amount" is in rupees, so the same rule of thumb (a payment worth flagging, a
# month's pace worth a tip) can be applied in another currency: scaled by how large that
# currency's everyday amounts are against the rupee's.
_INR_REVIEW_UNITS = 5_000


def scale_from_inr(minor_inr: int, currency: str) -> int:
    """An amount written for rupees (in paise) as the matching amount in ``currency`` (in its
    minor units). ``scale_from_inr(2_000_00, "USD")`` is 40.00 dollars."""
    if currency == DEFAULT_CURRENCY:
        return minor_inr
    ratio = default_amounts(currency)[0] / _INR_REVIEW_UNITS
    major = minor_inr / 100 * ratio
    return max(1, round(major * 10 ** minor_exponent(currency)))


def default_amounts(currency: str) -> tuple[int, int]:
    """Rough defaults, in whole units, for (review, salary_min) in a currency other than INR:
    transfers to or from people at or above the first need a look, a company transfer at or above
    the second is taken as salary. Changeable in Settings."""
    scale = 100 if currency in _BIG_NUMBERS else 1
    return 100 * scale, 150 * scale


class CurrencyMismatchError(ValueError):
    """Raised when combining amounts in different currencies."""


def minor_exponent(currency: str) -> int:
    try:
        return MINOR_UNIT_EXPONENT[currency]
    except KeyError:
        raise ValueError(f"unsupported currency: {currency!r}") from None


@dataclass(frozen=True, slots=True)
class Money:
    minor: int
    currency: str = DEFAULT_CURRENCY

    def __post_init__(self) -> None:
        if isinstance(self.minor, bool) or not isinstance(self.minor, int):
            raise TypeError(f"Money.minor must be int, got {type(self.minor).__name__}")
        minor_exponent(self.currency)

    # ---- construction -------------------------------------------------------------------

    @classmethod
    def zero(cls, currency: str = DEFAULT_CURRENCY) -> Money:
        return cls(0, currency)

    @classmethod
    def parse(cls, value: str | Decimal | int, currency: str = DEFAULT_CURRENCY) -> Money:
        """Parse a major-unit amount such as ``"1,23,456.78"``, ``"Rs. 500"`` or ``12.5``.

        Raises ``ValueError`` if the value carries more precision than the currency allows;
        amounts are never silently rounded.
        """
        if isinstance(value, bool | float):
            raise TypeError(f"{type(value).__name__} is not accepted for money")
        if isinstance(value, int):
            amount = Decimal(value)
        elif isinstance(value, Decimal):
            amount = value
        elif isinstance(value, str):
            # A sign may come before or after the currency symbol ("-₹5", "Rs. -5"), not both.
            text = value.strip()
            sign = ""
            if text.startswith(("+", "-")):
                sign, text = text[0], text[1:].lstrip()
            text = _CURRENCY_PREFIX.sub("", text).replace(",", "").replace(" ", "")
            if text.startswith(("+", "-")):
                if sign:
                    raise ValueError(f"not a monetary amount: {value!r}")
                sign, text = text[0], text[1:]
            text = sign + text
            if not _NUMBER.fullmatch(text):
                raise ValueError(f"not a monetary amount: {value!r}")
            amount = Decimal(text)
        else:
            raise TypeError(f"cannot parse money from {type(value).__name__}")

        if not amount.is_finite():
            raise ValueError(f"not a finite amount: {value!r}")
        scaled = amount.scaleb(minor_exponent(currency))
        if scaled != scaled.to_integral_value():
            raise ValueError(f"{value!r} has more precision than {currency} allows")
        return cls(int(scaled), currency)

    # ---- arithmetic ---------------------------------------------------------------------

    def _check(self, other: object) -> Money:
        if not isinstance(other, Money):
            raise TypeError(f"expected Money, got {type(other).__name__}")
        if other.currency != self.currency:
            raise CurrencyMismatchError(f"{self.currency} vs {other.currency}")
        return other

    def __add__(self, other: Money) -> Money:
        return Money(self.minor + self._check(other).minor, self.currency)

    def __sub__(self, other: Money) -> Money:
        return Money(self.minor - self._check(other).minor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.minor, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.minor), self.currency)

    def __mul__(self, factor: int) -> Money:
        if isinstance(factor, bool) or not isinstance(factor, int):
            raise TypeError("Money can only be multiplied by int; use allocate() for ratios")
        return Money(self.minor * factor, self.currency)

    __rmul__ = __mul__

    def __lt__(self, other: Money) -> bool:
        return self.minor < self._check(other).minor

    def __le__(self, other: Money) -> bool:
        return self.minor <= self._check(other).minor

    def __gt__(self, other: Money) -> bool:
        return self.minor > self._check(other).minor

    def __ge__(self, other: Money) -> bool:
        return self.minor >= self._check(other).minor

    def __bool__(self) -> bool:
        return self.minor != 0

    @property
    def is_negative(self) -> bool:
        return self.minor < 0

    def allocate(self, weights: Sequence[int]) -> list[Money]:
        """Split into parts proportional to integer ``weights``; parts always sum exactly.

        Uses the largest-remainder method; ties go to the earliest weight.
        """
        if not weights:
            raise ValueError("weights must not be empty")
        if any(isinstance(w, bool) or not isinstance(w, int) or w < 0 for w in weights):
            raise ValueError("weights must be non-negative ints")
        total = sum(weights)
        if total == 0:
            raise ValueError("weights must not all be zero")

        sign = -1 if self.minor < 0 else 1
        amount = abs(self.minor)
        shares = [amount * w // total for w in weights]
        remainders = [amount * w % total for w in weights]
        leftover = amount - sum(shares)
        order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
        for i in order[:leftover]:
            shares[i] += 1
        return [Money(sign * s, self.currency) for s in shares]

    # ---- presentation -------------------------------------------------------------------

    def to_decimal(self) -> Decimal:
        return Decimal(self.minor).scaleb(-minor_exponent(self.currency))

    def format(self) -> str:
        """Plain-text format: the currency's symbol where it has a well-known one (``$1,234.56``,
        ``€1,234.56``), else its code (``CHF 1,234.56``). INR uses Indian digit grouping
        (``₹1,23,456.78``); the others use western grouping."""
        exp = minor_exponent(self.currency)
        sign = "-" if self.minor < 0 else ""
        units, frac = divmod(abs(self.minor), 10**exp) if exp else (abs(self.minor), 0)
        frac_text = f".{frac:0{exp}d}" if exp else ""
        if self.currency == "INR":
            return f"{sign}₹{_indian_grouping(units)}{frac_text}"
        symbol = SYMBOLS.get(self.currency)
        return (
            f"{sign}{symbol}{units:,}{frac_text}"
            if symbol
            else (f"{sign}{self.currency} {units:,}{frac_text}")
        )

    def __str__(self) -> str:
        return self.format()


def _indian_grouping(units: int) -> str:
    digits = str(units)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def total(amounts: Iterable[Money], currency: str = DEFAULT_CURRENCY) -> Money:
    """Sum amounts; an empty iterable sums to zero in ``currency``."""
    result = Money.zero(currency)
    for amount in amounts:
        result = result + amount
    return result
