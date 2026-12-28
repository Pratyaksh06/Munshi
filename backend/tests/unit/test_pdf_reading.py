"""Reading words off a PDF page: grouping, page geometry and password protection."""

from __future__ import annotations

import hashlib

import pytest

from munshi.ingest import pdf_layout, pdf_words
from munshi.ingest.pdf_words import Char

_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def _rc4(key: bytes, data: bytes) -> bytes:
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key[i % len(key)]) % 256
        box[i], box[j] = box[j], box[i]
    out, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + box[i]) % 256
        box[i], box[j] = box[j], box[i]
        out.append(byte ^ box[(box[i] + box[j]) % 256])
    return bytes(out)


def _pdf(content: bytes, *, page: bytes = b"/MediaBox[0 0 600 800]", password: str = "") -> bytes:
    """A one-page PDF; with a password it uses the standard 40-bit protection."""
    file_id, permissions = b"0123456789abcdef", -4
    encrypt, key = b"", b""
    if password:
        padded = (password.encode() + _PAD)[:32]
        owner = _rc4(hashlib.md5(padded, usedforsecurity=False).digest()[:5], padded)
        key = hashlib.md5(
            padded + owner + permissions.to_bytes(4, "little", signed=True) + file_id,
            usedforsecurity=False,
        ).digest()[:5]
        encrypt = b"<</Filter/Standard/V 1/R 2/O<%s>/U<%s>/P %d>>" % (
            owner.hex().encode(),
            _rc4(key, _PAD).hex().encode(),
            permissions,
        )
        salt = (4).to_bytes(3, "little") + bytes(2)  # the content stream is object 4
        content = _rc4(hashlib.md5(key + salt, usedforsecurity=False).digest()[:10], content)
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
        b"<</Type/Page/Parent 2 0 R%s/Resources<</Font<</F1 5 0 R>>>>/Contents 4 0 R>>" % page,
        b"<</Length %d>>stream\n%s\nendstream" % (len(content), content),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    if encrypt:
        objects.append(encrypt)
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    trailer = b"/Size %d/Root 1 0 R" % (len(objects) + 1)
    if encrypt:
        hex_id = file_id.hex().encode()
        trailer += b"/Encrypt 6 0 R/ID[<%s><%s>]" % (hex_id, hex_id)
    out += b"trailer\n<<%s>>\nstartxref\n%d\n%%%%EOF" % (trailer, xref)
    return bytes(out)


HELLO = b"BT /F1 10 Tf 100 700 Td (UPI paid) Tj 200 0 Td (1,250.00) Tj ET"


def _chars(text: str, x: float, top: float = 10.0, width: float = 5.0) -> list[Char]:
    return [Char(c, x + i * width, x + (i + 1) * width, top, top + 10) for i, c in enumerate(text)]


def test_words_split_at_spaces_and_wide_gaps_and_read_left_to_right() -> None:
    page = [*_chars("Dr", 100), *_chars("UPI paid", 10), *_chars("next", 10, top=30)]
    assert [w.text for w in pdf_words.words(page)] == ["UPI", "paid", "Dr", "next"]


def test_a_slightly_uneven_line_stays_one_word_and_ligatures_are_spelled_out() -> None:
    page = [*_chars("pro", 10, top=10), *_chars("ﬁt", 25, top=12.5)]
    (word,) = pdf_words.words(page)
    assert (word.text, word.x0, word.x1, word.top, word.bottom) == ("profit", 10, 35, 10, 22.5)


def test_positions_are_measured_from_the_top_left_of_the_page() -> None:
    (first, *_) = pdf_layout.read_words(_pdf(HELLO))[0]
    assert (first.text, first.x0) == ("UPI", 100)
    assert first.bottom == pytest.approx(102, abs=1)  # 800 - 700, plus the font's descent
    shifted = pdf_layout.read_words(_pdf(HELLO, page=b"/MediaBox[10 20 610 820]"))[0][0]
    assert (shifted.x0, shifted.bottom) == (first.x0, first.bottom)


def test_a_rotated_page_is_read_as_it_is_shown() -> None:
    sideways = b"BT /F1 10 Tf 0 1 -1 0 300 100 Tm (Balance) Tj ET"
    page = b"/MediaBox[0 0 600 800]/Rotate 90"
    (word,) = pdf_layout.read_words(_pdf(sideways, page=page))[0]
    assert word.text == "Balance"
    assert word.x1 - word.x0 > word.bottom - word.top  # upright once the page is turned


def test_password_protected_pdfs() -> None:
    locked = _pdf(HELLO, password="s3cret")
    assert [w.text for w in pdf_layout.read_words(locked, "s3cret")[0]][:2] == ["UPI", "paid"]
    with pytest.raises(pdf_layout.PdfPasswordRequired, match="password-protected"):
        pdf_layout.read_words(locked)
    with pytest.raises(pdf_layout.PdfPasswordRequired, match="didn't open"):
        pdf_layout.read_words(locked, "wrong")
