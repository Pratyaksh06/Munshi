"""Pseudonyms for what identifies people, applied to everything on its way out.

Names from your registry become "Person 1", "Person 2", ...; UPI ids and long numbers (account
and reference numbers) are masked. Replies are translated back, so you read real names.
"""

from __future__ import annotations

import re

_UPI = re.compile(r"\b[\w.\-]{2,}@[a-z][a-z0-9]{1,}\b", re.IGNORECASE)
_LONG_NUMBER = re.compile(r"(?<![\d.])\d{10,}(?![\d.])")


class Redactor:
    def __init__(self, names: list[str], *, enabled: bool = True) -> None:
        self.enabled = enabled
        self._forward: list[tuple[re.Pattern[str], str]] = []
        self._back: dict[str, str] = {}
        if not enabled:
            return
        # Labels go to names in the order given (registry names first), so a person's own
        # spelling, not the bank's capitals, is what comes back in the reply.
        labelled: dict[str, str] = {}
        for name in (n.strip() for n in names):
            if len(name) >= 3 and name.lower() not in labelled:
                labelled[name.lower()] = f"Person {len(labelled) + 1}"
                self._back[labelled[name.lower()]] = name
        # Longest first, so "Asha Rao" is replaced before "Asha".
        for key in sorted(labelled, key=len, reverse=True):
            self._forward.append(
                (re.compile(rf"(?<!\w){re.escape(key)}(?!\w)", re.IGNORECASE), labelled[key])
            )

    def out(self, text: str) -> str:
        if not self.enabled:
            return text
        for pattern, label in self._forward:
            text = pattern.sub(label, text)
        text = _UPI.sub("[upi id]", text)
        return _LONG_NUMBER.sub("[number]", text)

    def back(self, text: str) -> str:
        for label, name in sorted(self._back.items(), key=lambda kv: -len(kv[0])):
            text = re.sub(rf"(?<!\w){re.escape(label)}(?!\d)", name, text)
        return text
