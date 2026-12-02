"""Type detection and refusals (spec 17c, checks C3, C4, C14-C17). Synthetic data only."""

from __future__ import annotations

import pytest

from app.modules.bank_import import intake
from app.modules.bank_import.parsers import chequing_rbc, visa_rbc
from app.modules.bank_import.parsers.words import (
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    extract_pages,
)
from tests.pdf_support import make_pdf, make_positioned_pdf
from tests.test_parse_chequing import SAMPLE_OPENING
from tests.test_parse_chequing import SAMPLE_ROWS as CHEQUING_ROWS
from tests.test_parse_chequing import _statement as chequing_statement
from tests.test_parse_visa import SAMPLE_ROWS as VISA_ROWS
from tests.test_parse_visa import _statement as visa_statement

CHEQUING_HEADER = [
    "Your RBC personal banking",
    "account statement",
    "Date Description Withdrawals($) Deposits($) Balance($)",
    *[f"Invented line number {i} with some filler words" for i in range(6)],
]
FILLER = [f"Invented line number {i} with some filler words" for i in range(6)]


def test_detects_known_types() -> None:
    """C3: the chequing and Visa layouts are named, and an unrelated text file is not."""
    assert intake.detect_statement_type(
        chequing_statement(CHEQUING_ROWS, SAMPLE_OPENING)
    ) == (chequing_rbc.STATEMENT_TYPE)
    assert (
        intake.detect_statement_type(visa_statement(VISA_ROWS))
        == visa_rbc.STATEMENT_TYPE
    )
    assert intake.detect_statement_type(extract_pages(make_pdf(FILLER))) is None


def test_detection_uses_text_not_file_names() -> None:
    """C4: detection takes only the pages' words, so a file name cannot change the answer."""
    pdf = make_pdf(CHEQUING_HEADER)
    # `read_statement` and `detect_statement_type` accept no name; the same bytes give one answer.
    assert (
        intake.detect_statement_type(extract_pages(pdf)) == chequing_rbc.STATEMENT_TYPE
    )
    visa_like = make_pdf(
        ["RBC Rewards+ Visa", "STATEMENT FROM OCT 08 TO NOV 9, 2026", *FILLER]
    )
    assert (
        intake.detect_statement_type(extract_pages(visa_like))
        == visa_rbc.STATEMENT_TYPE
    )


def test_scanned_pdf_is_refused_without_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C14: a PDF with no text layer is refused with the exact message, and no parser runs."""

    def boom(_pages: object) -> None:
        raise AssertionError("a parser ran on a PDF with no text")

    monkeypatch.setattr(chequing_rbc, "parse", boom)
    monkeypatch.setattr(visa_rbc, "parse", boom)
    with pytest.raises(intake.NoTextLayer) as error:
        intake.read_statement(make_pdf())
    assert error.value.status == 422
    assert error.value.detail == (
        "This PDF has no text. Upload a statement downloaded from online banking."
    )


def test_not_a_pdf_is_refused() -> None:
    """C15: bytes that do not start with %PDF- are refused, and so is an empty upload."""
    for body in (b"hello world", b"", b"<html></html>"):
        with pytest.raises(intake.NotAPdf) as error:
            intake.read_statement(body)
        assert error.value.status == 415
        assert error.value.detail == "Upload a PDF statement."


def test_too_large_is_refused_before_anything_else() -> None:
    """C16: a file over 10 MB is refused with 413, even though it starts like a PDF."""
    with pytest.raises(intake.TooLarge) as error:
        intake.read_statement(b"%PDF-1.4\n" + b"0" * MAX_PDF_BYTES)
    assert error.value.status == 413
    assert error.value.detail == "That file is larger than 10 MB."


def test_unknown_type_is_refused() -> None:
    """C17: a readable PDF of another kind is refused, with the exact message."""
    with pytest.raises(intake.UnknownStatement) as error:
        intake.read_statement(make_pdf(FILLER))
    assert error.value.status == 422
    assert error.value.detail == (
        "We don't recognise this statement yet. Upload a RBC chequing or Visa statement."
    )


def test_damaged_pdf_is_refused() -> None:
    """A file that starts like a PDF but is cut short is refused, not an unhandled error."""
    with pytest.raises(intake.UnreadablePdf) as error:
        intake.read_statement(make_pdf(FILLER)[:60])
    assert error.value.status == 422


def test_recognised_type_with_no_summary_is_a_parse_error_not_unknown() -> None:
    """A chequing header with no summary is a parse failure, so the owner learns what is wrong."""
    pdf = make_pdf(CHEQUING_HEADER)
    with pytest.raises(chequing_rbc.StatementParseError) as error:
        intake.read_statement(pdf)
    assert not isinstance(error.value, intake.UnknownStatement)


def _pages(count: int) -> bytes:
    return make_positioned_pdf(
        [
            [
                (f"Invented line {i} with some filler words", 40, 100 + 14 * i)
                for i in range(30)
            ]
        ]
        * count
    )


def test_a_pdf_with_too_many_pages_is_refused_quickly() -> None:
    """A statement is a few pages; thousands would tie up a worker for a minute and a half."""
    assert MAX_PDF_PAGES == 40
    with pytest.raises(
        intake.UnknownStatement
    ):  # at the limit it is read, and is not a statement
        intake.read_statement(_pages(MAX_PDF_PAGES))
    with pytest.raises(intake.TooManyPages) as error:
        intake.read_statement(_pages(MAX_PDF_PAGES + 1))
    assert error.value.status == 422
    assert error.value.detail == (
        "This PDF has too many pages for one statement. Upload a single statement."
    )
