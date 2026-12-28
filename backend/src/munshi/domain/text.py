"""Email body → flat text. Pure string processing: nothing in an email is ever executed,
fetched or rendered."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_BLOCK_TAGS = {"p", "div", "br", "tr", "td", "th", "li", "table", "h1", "h2", "h3", "h4"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "head"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


_SPACE = re.compile(r"\s+")
_PUNCT_MAP = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', " ": " ", "*": " "})


def flatten(text: str) -> str:
    """Single-line, whitespace-collapsed text with markdown emphasis and smart quotes removed."""
    text = html.unescape(text).translate(_PUNCT_MAP)
    return _SPACE.sub(" ", text).strip()


def normalize_name(name: str) -> str:
    """Comparison key for person names: letters only, uppercase ("Asha Rao" == "ASHARAO")."""
    return re.sub(r"[^A-Z]", "", name.upper())
