"""Positioned words of a statement page: the plain data a PDF is reduced to.

Parsers read this, not the PDF, so stored evidence can be read again without the file or its
password. Extracting it from a PDF is ``munshi.ingest.pdf_layout``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Layout:
    pages: list[list[Word]]

    def lines(self, page: int, tolerance: float = 2.0) -> list[list[Word]]:
        """Words of one page grouped into visual lines (top to bottom, left to right)."""
        out: list[list[Word]] = []
        for word in sorted(self.pages[page], key=lambda w: (w.top, w.x0)):
            if out and abs(out[-1][0].top - word.top) <= tolerance:
                out[-1].append(word)
            else:
                out.append([word])
        return [sorted(line, key=lambda w: w.x0) for line in out]

    def text(self) -> str:
        return "\n".join(
            " ".join(w.text for w in line)
            for page in range(len(self.pages))
            for line in self.lines(page)
        )

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": 1,
                "pages": [
                    [[w.text, w.x0, w.x1, w.top, w.bottom] for w in page] for page in self.pages
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, raw: str) -> Layout:
        data: dict[str, Any] = json.loads(raw)
        return cls(
            pages=[
                [Word(str(t), float(a), float(b), float(c), float(d)) for t, a, b, c, d in page]
                for page in data["pages"]
            ]
        )
