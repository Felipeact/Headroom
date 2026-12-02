"""Turn an uploaded file into a reconciled statement, or refuse it with a clear reason.

Refusals carry the HTTP status and the exact message the API returns (spec 17c,
checks C14-C17). Statement type comes from the text inside the PDF, never from
the file name.
"""

from __future__ import annotations

import re
from typing import Final

from app.modules.bank_import.parsers import chequing_rbc, visa_rbc
from app.modules.bank_import.parsers.chequing_rbc import ParsedChequing
from app.modules.bank_import.parsers.common import StatementParseError
from app.modules.bank_import.parsers.visa_rbc import ParsedVisa
from app.modules.bank_import.parsers.words import (
    MAX_PDF_BYTES,
    PageLimitExceeded,
    Word,
    extract_pages,
    group_lines,
    line_text,
)

ParsedStatement = ParsedChequing | ParsedVisa

# A PDF with fewer words than this on all pages has no usable text layer.
MIN_WORDS: Final[int] = 20
CHEQUING_MARKERS: Final = (
    "rbcpersonalbanking",
    "accountstatement",
    "withdrawals($)",
    "deposits($)",
)
VISA_PERIOD: Final = re.compile(r"STATEMENTFROM[A-Z]{3}\d{1,2}TO[A-Z]{3}\d{1,2},\d{4}")


class StatementRefused(StatementParseError):
    """The upload was refused. `status` is the HTTP status; the message is the response detail."""

    status: int = 422

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotAPdf(StatementRefused):
    """The bytes are not a PDF, whatever the client said the content type was."""

    status = 415

    def __init__(self) -> None:
        super().__init__("Upload a PDF statement.")


class TooLarge(StatementRefused):
    """The file is larger than the upload limit."""

    status = 413

    def __init__(self) -> None:
        super().__init__("That file is larger than 10 MB.")


class NoTextLayer(StatementRefused):
    """A scanned or image-only PDF: there is no text to read."""

    status = 422

    def __init__(self) -> None:
        super().__init__(
            "This PDF has no text. Upload a statement downloaded from online banking."
        )


class UnknownStatement(StatementRefused):
    """A readable PDF that is not one of the statement types we parse."""

    status = 422

    def __init__(self) -> None:
        super().__init__(
            "We don't recognise this statement yet. Upload a RBC chequing or Visa statement."
        )


class TooManyPages(StatementRefused):
    """The PDF has more pages than any one statement."""

    status = 422

    def __init__(self) -> None:
        super().__init__(
            "This PDF has too many pages for one statement. Upload a single statement."
        )


class UnreadablePdf(StatementRefused):
    """The file starts like a PDF but is damaged."""

    status = 422

    def __init__(self) -> None:
        super().__init__(
            "We couldn't read this PDF. Download the statement again and retry."
        )


def _first_page_text(pages: list[list[Word]]) -> str:
    """The first page's text with all whitespace removed (labels can be fused or split)."""
    if not pages:
        return ""
    joined = " ".join(line_text(line) for line in group_lines(pages[0]))
    return re.sub(r"\s+", "", joined)


def detect_statement_type(pages: list[list[Word]]) -> str | None:
    """Name the statement type from the first page's text, or None if it is not one we parse."""
    text = _first_page_text(pages)
    lower = text.lower()
    # Chequing: the title words are not always adjacent in reading order, so each marker is
    # looked for separately, together with the table's own column headers.
    if all(m in lower for m in CHEQUING_MARKERS):
        return chequing_rbc.STATEMENT_TYPE
    if VISA_PERIOD.search(text.upper()) and "visa" in text.lower():
        return visa_rbc.STATEMENT_TYPE
    return None


def read_statement(pdf_bytes: bytes) -> ParsedStatement:
    """Check the upload, detect its type, parse and reconcile it. Raises StatementParseError."""
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise TooLarge
    if not pdf_bytes.startswith(b"%PDF-"):
        raise NotAPdf
    try:
        pages = extract_pages(pdf_bytes)
    except PageLimitExceeded:
        raise TooManyPages from None
    except Exception as error:  # pdfplumber/pdfminer raise many types on damaged files
        raise UnreadablePdf from error
    if sum(len(page) for page in pages) < MIN_WORDS:
        raise NoTextLayer
    kind = detect_statement_type(pages)
    if kind == chequing_rbc.STATEMENT_TYPE:
        return chequing_rbc.parse(pages)
    if kind == visa_rbc.STATEMENT_TYPE:
        return visa_rbc.parse(pages)
    raise UnknownStatement
