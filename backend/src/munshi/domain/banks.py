"""How a bank is told apart, without a list of banks.

The app ships no bank's name. A bank is known by what you add (its alert address and name) and by
the short code its text messages and IFSC codes carry.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# Words banks add to their codes; what is left is the bank.
_CODE_SUFFIXES = ("bank", "bnk", "bk", "upi", "inb")


def short_code(code: str) -> str:
    """A text header's or IFSC's code without the words any bank adds ("EXMPBK" is "exmp")."""
    letters = re.sub(r"[^a-z]", "", code.lower())
    stripped = True
    while stripped:
        stripped = False
        for suffix in _CODE_SUFFIXES:
            if letters.endswith(suffix) and len(letters) - len(suffix) >= 3:
                letters, stripped = letters[: -len(suffix)], True
    return letters


def abbreviates(code: str, name: str) -> bool:
    """Whether ``code`` reads as short for the bank's name: the same first letter, and the rest
    in order ("EXMPBK" for "Example Bank")."""
    short = short_code(code)
    full = re.sub(r"[^a-z]", "", name.lower())
    if len(short) < 3 or not full.startswith(short[0]):
        return False
    rest = iter(full)
    return all(letter in rest for letter in short)


# Mail hosts anyone can have an address on: taking a whole one would download personal mail.
_SHARED_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com",
        "yahoo.co.in", "icloud.com", "proton.me", "protonmail.com", "rediffmail.com",
        "yahoo.in", "ymail.com", "outlook.in", "hotmail.co.uk", "me.com", "aol.com", "pm.me",
        "zoho.com", "zohomail.in", "gmx.com", "mail.com", "yandex.com", "rediff.com",
        # suffixes shared by unrelated owners
        "co.in", "net.in", "org.in", "gov.in", "bank.in", "co.uk", "com.au", "co.nz", "co.za",
    }
)  # fmt: skip
# A full address, or "@domain". Nothing else may reach the Gmail search.
_SENDER = re.compile(r"(?:[a-z0-9._%+-]+)?@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")


def sender_problem(address: str) -> str | None:
    """Why ``address`` can't be a bank's alert sender, in words for the user; None if it can."""
    if len(address) > 120 or not _SENDER.fullmatch(address):
        return "Enter an address like alerts@yourbank.com, or @yourbank.com for all its mail."
    if address.startswith("@") and address[1:] in _SHARED_DOMAINS:
        return f"{address} would read mail from anyone there. Enter the bank's full address."
    return None


def institution_of(name: str, known: Iterable[str] = ()) -> str:
    """The ledger's name for a bank the user typed. An institution already in use (in
    ``known``) that the name mentions is reused, so its accounts stay together."""
    words = " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())
    for institution in sorted(set(known), key=len, reverse=True):
        if re.search(rf"\b{re.escape(institution)}\b", words):
            return institution
    slug = "".join(w for w in words.split() if w not in ("bank", "ltd", "limited", "the"))
    return slug[:20] or "bank"
