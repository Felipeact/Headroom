"""Positioned words from a text PDF. The only module that touches pdfplumber."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Final

import pdfplumber

# Maximum bytes a statement may occupy (spec 17c, check C16).
MAX_PDF_BYTES: Final[int] = 10 * 1024 * 1024
# A monthly statement is a few pages (a business one with cheque images may run longer). Reading
# costs about 30 ms a page, so a cap keeps one upload from tying up a worker.
MAX_PDF_PAGES: Final[int] = 40


class PageLimitExceeded(ValueError):
    """The PDF has more pages than a statement can."""


@dataclass(frozen=True)
class Word:
    """One word on a page, in PDF points from the top-left corner."""

    text: str
    x0: float
    x1: float
    top: float


def extract_pages(pdf_bytes: bytes) -> list[list[Word]]:
    """Return the words of every page, in reading order within each page."""
    pages: list[list[Word]] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        if len(pdf.pages) > MAX_PDF_PAGES:
            raise PageLimitExceeded
        for page in pdf.pages:
            pages.append(
                [
                    Word(
                        str(w["text"]), float(w["x0"]), float(w["x1"]), float(w["top"])
                    )
                    for w in page.extract_words()
                ]
            )
    return pages


def group_lines(words: list[Word], tolerance: float = 2.0) -> list[list[Word]]:
    """Group words whose vertical position is within `tolerance`, sorted left to right."""
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.top, w.x0)):
        if lines and abs(lines[-1][0].top - word.top) <= tolerance:
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda w: w.x0)
    return lines


def line_text(line: list[Word]) -> str:
    """The words of one line joined with single spaces."""
    return " ".join(w.text for w in line)
