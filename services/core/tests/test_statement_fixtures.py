"""Synthetic statement PDFs, end to end through the real reader (spec 17c, checks C1-C3, C6-C13)."""

import re

from app.modules.bank_import import intake
from app.modules.bank_import.parsers import chequing_rbc, visa_rbc
from app.modules.bank_import.parsers.words import extract_pages, group_lines, line_text
from tests.fixtures.statements import build


def test_fixtures_are_deterministic() -> None:
    """C1: building twice gives byte-identical files."""
    assert build.build_all() == build.build_all()
    assert set(build.build_all()) == {"chequing_cad.pdf", "visa_cad.pdf"}


def test_fixtures_hold_no_card_numbers_and_only_invented_names() -> None:
    """C2: no run of 13 or more digits, and every description is plainly invented.

    The real names and numbers are not listed here (they must not enter the repository), so
    this checks the fixtures by their own vocabulary instead.
    """
    for name, pdf in build.build_all().items():
        text = " ".join(
            line_text(line) for page in extract_pages(pdf) for line in group_lines(page)
        )
        assert not re.search(r"\d{13,}", text.replace(" ", "")), name
        assert re.search(r"[Ii]nvented|INVENTED", text), name


def test_detects_both_types_from_the_real_pdfs() -> None:
    """C3: detection reads text out of an actual PDF."""
    chequing, visa = build.chequing_pdf(), build.visa_pdf()
    assert intake.detect_statement_type(extract_pages(chequing)) == "chequing_rbc"
    assert intake.detect_statement_type(extract_pages(visa)) == "visa_rbc"


def test_chequing_pdf_reads_to_the_same_lines_that_made_it() -> None:
    """C5-C8: rows, signs, totals and the mask come back exactly."""
    parsed = intake.read_statement(build.chequing_pdf())
    assert isinstance(parsed, chequing_rbc.ParsedChequing)
    assert parsed.account_mask == build.CHEQUING_MASK
    assert (parsed.period_start, parsed.period_end) == build.CHEQUING_PERIOD
    assert [t.amount_cents for t in parsed.transactions] == [
        line.cents for line in build.CHEQUING_LINES
    ]
    assert [t.description for t in parsed.transactions] == [
        line.text for line in build.CHEQUING_LINES
    ]
    deposits = sum(line.cents for line in build.CHEQUING_LINES if line.cents > 0)
    assert parsed.deposits_cents == deposits
    assert parsed.closing_cents == build.CHEQUING_OPENING + sum(
        line.cents for line in build.CHEQUING_LINES
    )


def test_chequing_dates_are_right_on_the_second_page() -> None:
    """C6: the second page prints its dates far to the left; they must still be read.

    A parser that skips words near the left margin keeps the first page's last date for every
    line below it, and reconciliation cannot notice: the amounts still add up.
    """
    parsed = intake.read_statement(build.chequing_pdf())
    assert [t.posted_on for t in parsed.transactions] == build.CHEQUING_DATES


def test_chequing_balances_are_read_where_printed() -> None:
    """C9: a balance is printed on the last line of each day only."""
    parsed = intake.read_statement(build.chequing_pdf())
    assert [t.balance_cents is not None for t in parsed.transactions] == [
        line.show_balance for line in build.CHEQUING_LINES
    ]


def test_visa_pdf_reads_to_the_same_lines_that_made_it() -> None:
    """C10-C13: rows, both dates, our sign, interest rows and both identities."""
    parsed = intake.read_statement(build.visa_pdf())
    assert isinstance(parsed, visa_rbc.ParsedVisa)
    assert parsed.account_mask == build.VISA_MASK
    assert (parsed.period_start, parsed.period_end) == build.VISA_PERIOD
    assert [t.amount_cents for t in parsed.transactions] == [
        -line.cents for line in build.VISA_LINES
    ]
    assert [
        (t.occurred_on, t.posted_on) for t in parsed.transactions
    ] == build.VISA_DATES
    totals = build.visa_totals()
    assert parsed.previous_cents == totals["previous"]
    assert parsed.interest_cents == totals["interest"]
    assert parsed.total_cents == totals["total"]
    assert (
        parsed.installments_cents == build.VISA_INSTALLMENTS
    )  # the amount the PDF splits in two
    assert parsed.new_balance_cents == totals["new_balance"]


def test_visa_summary_shares_lines_with_rows_without_leaking_into_them() -> None:
    """C11: the summary amount on a row's line is never taken as the row's amount."""
    parsed = intake.read_statement(build.visa_pdf())
    amounts = {t.amount_cents for t in parsed.transactions}
    summary = build.visa_totals()
    assert summary["previous"] not in amounts
    assert -summary["total"] not in amounts
