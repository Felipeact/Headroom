"""Visa parser checks C10-C13 (spec 17c). Synthetic statements only: invented names and amounts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pytest

from app.modules.bank_import.parsers import visa_rbc as parser
from app.modules.bank_import.parsers.words import Word


@dataclass(frozen=True)
class Row:
    """One invented transaction as printed: `cents` is an amount owed (purchase positive)."""

    occurred: str  # "OCT 14"
    posted: str  # "OCT 16"
    text: str
    cents: int
    interest: bool = False


SAMPLE_ROWS = [
    Row("OCT 09", "OCT 13", "INVENTED CAFE SPRINGFIELD", 458),
    Row("OCT 14", "OCT 15", "PAYMENT - THANK YOU", -100_000),
    Row("OCT 19", "OCT 20", "INVENTED MARKET SPRINGFIELD", 11_720),
    Row("OCT 25", "OCT 26", "INVENTED SHOP", 5_526),
    Row("NOV 01", "NOV 02", "PURCHASE INTEREST 20.99%", 1_234, interest=True),
    Row("NOV 01", "NOV 02", "INVENTED TRAVEL AGENCY", 195_900),
    Row("NOV 02", "NOV 03", "PAYMENT - THANK YOU", -50_000),
    Row("NOV 04", "NOV 05", "INVENTED PHARMACY", 800),
    Row("NOV 04", "NOV 05", "INVENTED BOOKS", 4_200),
]
PREVIOUS = 500_000
INSTALLMENTS = -700_000


def _w(text: str, x0: float, x1: float, top: float) -> Word:
    return Word(text, x0, x1, top)


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{sign}${value // 100:,}.{value % 100:02d}"


def _statement(
    rows: list[Row],
    *,
    previous: int = PREVIOUS,
    installments: int = INSTALLMENTS,
    period: str = "OCT 08 TO NOV 9, 2026",
    split_installments: bool = False,
    skip_row_words: int | None = None,
) -> list[list[Word]]:
    """One synthetic page-1 layout shaped like the real statement."""
    owed = sum(r.cents for r in rows)
    payments = sum(r.cents for r in rows if r.cents < 0)
    interest = sum(r.cents for r in rows if r.interest)
    purchases = sum(r.cents for r in rows if r.cents > 0 and not r.interest)
    total = previous + owed
    new_balance = total + installments

    words: list[Word] = []
    words.append(_w("RBC Rewards+ Visa", 60, 160, 80))
    # header: period, a secondary card first, then the primary card
    for i, token in enumerate(["STATEMENT", "FROM", *period.split()]):
        words.append(_w(token, 60 + 30 * i, 85 + 30 * i, 121))
    for i, token in enumerate(["1111", "22**", "****", "3333"]):
        words.append(_w(token, 140 + 22 * i, 160 + 22 * i, 160))
    for i, token in enumerate(["4444", "55**", "****", "6666", "-", "PRIMARY"]):
        words.append(_w(token, 140 + 22 * i, 160 + 22 * i, 180))

    for index, row in enumerate(rows):
        top = 208 + 19 * index
        o_month, o_day = row.occurred.split()
        p_month, p_day = row.posted.split()
        words += [
            _w(o_month, 59, 72, top),
            _w(o_day, 74, 82, top),
            _w(p_month, 95, 109, top),
            _w(p_day, 111, 119, top),
            _w(row.text, 128, 128 + 6 * len(row.text), top),
        ]
        if skip_row_words != index:
            words.append(_w(_money(row.cents), 310, 345, top))

    def summary(
        label: str, cents: int, top: float, label_x: float = 391, x1: float = 589
    ) -> None:
        words.append(_w(label, label_x, label_x + 6 * len(label), top))
        words.append(_w(_money(cents), x1 - 40, x1, top))

    # the summary shares lines with transaction rows (row 8 sits at top 360)
    summary("Previous Account Balance", previous, 360)
    summary("Payments & credits", payments, 370, 399, 544)
    summary("Purchases & debits", purchases, 379, 399, 544)
    summary("Cash advances", 0, 388, 399, 544)
    summary("Interest", interest, 397, 399, 544)
    summary("Fees", 0, 407, 399, 544)
    summary("Total Account Balance", total, 416)
    if split_installments:
        words.append(_w("Installments not yet due", 399, 489, 425))
        text = _money(installments)  # e.g. -$7,000.00 -> "-$7" and ",000.00"
        cut = text.index(",")
        words.append(_w(text[:cut], 504, 515, 425))
        words.append(_w(text[cut:], 518.2, 544, 425))
    else:
        summary("Installments not yet due", installments, 425, 399, 544)
    summary("NEW BALANCE*", new_balance, 439, 391, 589)
    return [words]


def test_summary_totals() -> None:
    """C10: every summary amount is read as integer cents, payments negative as printed."""
    result = parser.parse(_statement(SAMPLE_ROWS))
    assert result.previous_cents == PREVIOUS
    assert result.payments_credits_cents == -150_000
    assert result.purchases_debits_cents == 218_604
    assert result.cash_advances_cents == 0
    assert result.interest_cents == 1_234
    assert result.fees_cents == 0
    assert result.total_cents == PREVIOUS + sum(r.cents for r in SAMPLE_ROWS)
    assert result.installments_cents == INSTALLMENTS
    assert result.new_balance_cents == result.total_cents + INSTALLMENTS


def test_split_installment_amount_is_merged() -> None:
    """C10: an amount the PDF splits into two words (as on the real statement) is still read."""
    result = parser.parse(_statement(SAMPLE_ROWS, split_installments=True))
    assert result.installments_cents == INSTALLMENTS


def test_transaction_column_only() -> None:
    """C11: row amounts come from the transaction column, never from the summary on the same line."""
    result = parser.parse(_statement(SAMPLE_ROWS))
    # Row index 8 shares its line with "Previous Account Balance" and its amount.
    last = result.transactions[-1]
    assert last.description == "INVENTED BOOKS"
    assert last.amount_cents == -4_200
    assert len(result.transactions) == len(SAMPLE_ROWS)


def test_dates_and_signs() -> None:
    """C11: the transaction date and posting date are kept, and signs flip to ours."""
    result = parser.parse(_statement(SAMPLE_ROWS))
    first = result.transactions[0]
    assert first.occurred_on == date(2026, 10, 9)
    assert first.posted_on == date(2026, 10, 13)
    assert first.amount_cents == -458
    payment = result.transactions[1]
    assert payment.amount_cents == 100_000


def test_interest_rows_count_as_transactions() -> None:
    """C12: interest lines are rows, and identity (a) holds with them included."""
    result = parser.parse(_statement(SAMPLE_ROWS))
    interest = [
        t for t in result.transactions if t.description.startswith("PURCHASE INTEREST")
    ]
    assert [t.amount_cents for t in interest] == [-1_234]


def test_identity_a_fails_when_a_row_is_dropped() -> None:
    """C12: a row missing from the transactions breaks identity (a) and is refused."""
    pages = _statement(SAMPLE_ROWS)
    top = 208 + 19 * 2
    pages[0] = [w for w in pages[0] if w.top != top]
    with pytest.raises(parser.ReconciliationError, match=r"Identity \(a\)"):
        parser.parse(pages)


def test_identity_b_fails_on_wrong_installments() -> None:
    """C13: a wrong installments total breaks identity (b) and is refused."""
    pages = _statement(SAMPLE_ROWS)
    pages[0] = [
        _w("-$6,999.99", w.x0, w.x1, w.top) if w.text == _money(INSTALLMENTS) else w
        for w in pages[0]
    ]
    with pytest.raises(parser.ReconciliationError, match=r"Identity \(b\)"):
        parser.parse(pages)


def test_primary_card_mask() -> None:
    """The mask is the last four digits of the card marked PRIMARY, and nothing longer."""
    assert parser.parse(_statement(SAMPLE_ROWS)).account_mask == "6666"


def test_period_crossing_a_year() -> None:
    """A December-to-January statement puts December rows in the earlier year."""
    rows = [
        Row("DEC 28", "DEC 29", "INVENTED SHOP", 1_000),
        Row("JAN 02", "JAN 03", "INVENTED CAFE", 500),
    ]
    result = parser.parse(_statement(rows, period="DEC 15 TO JAN 14, 2027"))
    assert result.period_start == date(2026, 12, 15)
    assert result.transactions[0].occurred_on == date(2026, 12, 28)
    assert result.transactions[1].posted_on == date(2027, 1, 3)


def test_row_without_an_amount_is_refused() -> None:
    """A dated row with no amount is refused, never dropped."""
    with pytest.raises(parser.StatementParseError, match="no amount"):
        parser.parse(_statement(SAMPLE_ROWS, skip_row_words=3))


def test_missing_summary_is_refused() -> None:
    """Without the summary block nothing can be reconciled."""
    pages = _statement(SAMPLE_ROWS)
    pages[0] = [w for w in pages[0] if w.x0 < 385]
    with pytest.raises(parser.StatementParseError):
        parser.parse(pages)
