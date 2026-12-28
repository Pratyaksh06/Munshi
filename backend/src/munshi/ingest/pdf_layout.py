"""PDF → positioned words. The only module that touches a PDF library.

Statement parsers work on this layout (word text plus coordinates) rather than on the PDF, so
the stored evidence is plain data that can be re-parsed later without the file or its password,
and parsers can be tested with synthetic layouts.
"""

from __future__ import annotations

import io
import logging
import multiprocessing
from collections.abc import Callable
from multiprocessing.connection import Connection

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar, LTContainer
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser

from munshi.domain.layout import Layout, Word
from munshi.ingest import pdf_words
from munshi.ingest.memory_limit import limit_memory

log = logging.getLogger(__name__)

MAX_PAGES = 300
EXTRACT_TIMEOUT = 60.0  # seconds
MAX_WORKER_BYTES = 1536 * 1024 * 1024  # far more than any statement needs


class PdfError(Exception):
    """The file can't be read as a statement PDF; the message is safe to show the user."""


class PdfPasswordRequired(PdfError):
    pass


def extract(data: bytes, password: str | None = None, timeout: float = EXTRACT_TIMEOUT) -> Layout:
    """Read every page's words. Raises ``PdfError`` with a user-facing message on failure.

    The PDF is untrusted (it may be a forwarded "statement"), so it is read in a separate
    process that is killed after ``timeout`` seconds: a hostile or broken file can neither hang
    the server nor take it down.
    """
    if not data.startswith(b"%PDF"):
        raise PdfError("This file is not a PDF.")
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=_WORKER, args=(sender, data, password), daemon=True)
    worker.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise PdfError("The PDF took too long to read.")
        kind, payload = receiver.recv()
    except EOFError:  # the worker died (e.g. out of memory) without answering
        raise PdfError("The PDF couldn't be read (damaged or unsupported).") from None
    finally:
        if worker.is_alive():
            worker.kill()
        worker.join(5)
        receiver.close()
    if kind == "password":
        raise PdfPasswordRequired(payload)
    if kind == "error":
        raise PdfError(payload)
    return Layout([[Word(*w) for w in page] for page in payload])


def _work(conn: Connection, data: bytes, password: str | None) -> None:
    """Runs in the worker process: read the words and send them back as plain tuples."""
    limit_memory(MAX_WORKER_BYTES)
    try:
        pages = read_words(data, password)
        conn.send(("ok", [[(w.text, w.x0, w.x1, w.top, w.bottom) for w in p] for p in pages]))
    except PdfPasswordRequired as exc:
        conn.send(("password", str(exc)))
    except PdfError as exc:
        conn.send(("error", str(exc)))
    finally:
        conn.close()


_WORKER: Callable[[Connection, bytes, str | None], None] = _work  # replaced in tests


def read_words(data: bytes, password: str | None = None) -> list[list[Word]]:
    """The reading itself (in-process; ``extract`` wraps it in a worker)."""
    try:
        document = PDFDocument(PDFParser(io.BytesIO(data)), password=password or "")
        resources = PDFResourceManager()
        pages: list[list[Word]] = []
        for number, page in enumerate(PDFPage.create_pages(document), 1):
            if number > MAX_PAGES:
                raise PdfError(f"The PDF has more than {MAX_PAGES} pages.")
            pages.append(pdf_words.words(_chars(page, resources)))
    except PdfError:
        raise
    except MemoryError as exc:
        raise PdfError("The PDF needs far more memory than a statement should.") from exc
    except Exception as exc:
        if b"/Encrypt" in data:
            if password:
                raise PdfPasswordRequired("That password didn't open the PDF.") from exc
            raise PdfPasswordRequired(
                "This PDF is password-protected. Enter its password."
            ) from exc
        log.warning("could not read PDF: %s", type(exc).__name__)
        raise PdfError("The PDF couldn't be read (damaged or unsupported).") from exc
    if not any(pages):
        raise PdfError("The PDF has no text (is it a scanned image?). Download it again as text.")
    return pages


def _chars(page: PDFPage, resources: PDFResourceManager) -> list[pdf_words.Char]:
    """Every character a page draws, placed from the top left corner of the page as shown."""
    device = PDFPageAggregator(resources)
    PDFPageInterpreter(resources, device).process_page(page)
    x0, y0, x1, y1 = page.mediabox
    left, right = sorted((x0, x1))
    low, high = sorted((y0, y1))
    if page.rotate % 360 in (90, 270):
        left, low, right, high = low, left, high, right
    height = high - low
    out: list[pdf_words.Char] = []

    def walk(item: object) -> None:
        if isinstance(item, LTChar):
            out.append(
                pdf_words.Char(
                    item.get_text(),
                    item.x0 + left,
                    item.x1 + left,
                    height - item.y1 - low,
                    height - item.y0 - low,
                    bool(item.upright),
                )
            )
        elif isinstance(item, LTContainer):  # the page itself, and figures inside it
            for child in item:
                walk(child)

    walk(device.get_result())
    return out
