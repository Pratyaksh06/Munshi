"""Characters on a page → words with positions. Plain geometry: no PDF library.

A word is a run of characters on one line with no space and no gap wider than ``TOLERANCE``
between them. The rules (and the order words come out in) follow ``pdfplumber``'s default
``extract_words`` (MIT licence), which the statement readers were written against, so stored
layouts and newly read ones stay alike.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from munshi.domain.layout import Word

TOLERANCE = 3.0  # points: the widest gap inside a word, and the most a line may wobble

_LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}


@dataclass(frozen=True)
class Char:
    text: str
    x0: float
    x1: float
    top: float  # measured down from the top of the page
    bottom: float
    upright: bool = True  # False for text printed sideways


def words(chars: Iterable[Char]) -> list[Word]:
    """The words of one page. ``chars`` come in the order the page draws them."""
    out: list[Word] = []
    for upright, run in itertools.groupby(chars, key=lambda c: c.upright):
        for line in _lines(list(run), upright):
            out.extend(_split(line, upright))
    return out


def _lines(chars: list[Char], upright: bool) -> Iterator[list[Char]]:
    """Characters sharing a line, lines in order, each sorted in reading order. Upright text
    runs left to right and lines stack downwards; sideways text runs downwards."""

    def across(c: Char) -> float:
        return c.top if upright else c.x0

    line_of: dict[float, int] = {}
    number, last = 0, None
    for value in sorted({across(c) for c in chars}):
        if last is not None and value > last + TOLERANCE:
            number += 1
        line_of[value] = number
        last = value

    def along(c: Char) -> tuple[float, float]:
        return (c.x0, c.x0) if upright else (c.top, c.bottom)

    ordered = sorted(chars, key=lambda c: line_of[across(c)])
    for _, line in itertools.groupby(ordered, key=lambda c: line_of[across(c)]):
        yield sorted(line, key=along)


def _split(line: list[Char], upright: bool) -> Iterator[Word]:
    current: list[Char] = []
    for char in line:
        if char.text.isspace():
            if current:
                yield _join(current)
            current = []
        elif current and _starts_word(current[-1], char, upright):
            yield _join(current)
            current = [char]
        else:
            current.append(char)
    if current:
        yield _join(current)


def _starts_word(prev: Char, char: Char, upright: bool) -> bool:
    if upright:
        start, end, at, drift = prev.x0, prev.x1, char.x0, abs(char.top - prev.top)
    else:
        start, end, at, drift = prev.top, prev.bottom, char.top, abs(char.x0 - prev.x0)
    return at < start or at > end + TOLERANCE or drift > TOLERANCE


def _join(chars: list[Char]) -> Word:
    return Word(
        "".join(_LIGATURES.get(c.text, c.text) for c in chars),
        round(min(c.x0 for c in chars), 1),
        round(max(c.x1 for c in chars), 1),
        round(min(c.top for c in chars), 1),
        round(max(c.bottom for c in chars), 1),
    )
