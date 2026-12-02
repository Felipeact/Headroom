"""Chequing parser checks C5-C9 (spec 17c). Synthetic statements only: invented names and amounts."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.modules.bank_import.parsers import chequing_rbc as parser
from app.modules.bank_import.parsers.words import Word

PAGE_EDGES_1 = {"Withdrawals": 373.0, "Deposits": 465.0, "Balance": 593.0}
PAGE_EDGES_2 = {"Withdrawals": 345.0, "Deposits": 437.0, "Balance": 565.0}


@dataclass(frozen=True)
class Row:
    """One invented transaction. `cents` is our sign; `col` picks the table column."""

    day: str | None  # e.g. "26OCT", printed on the first row of a day
    text: str
    cents: int
    show_balance: bool = False


def _word(text: str, x0: float, x1: float, top: float) -> Word:
    return Word(text=text, x0=x0, x1=x1, top=top)


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{sign}{value // 100:,}.{value % 100:02d}"


def _page(
    rows: list[Row],
    edges: dict[str, float],
    balances: list[int],
    *,
    first: bool,
    summary: dict[str, int] | None = None,
) -> list[Word]:
    """Build one page of words. `balances` holds the printed balance for each row flagged show_balance."""
    words: list[Word] = []
    if first:
        words.append(_word("Your RBC personal banking", 286, 436, 54.8))
        words.append(_word("account statement", 440, 542, 54.8))
        words.append(_word("00000-1234567", 536, 593, 148.4))
    if first and summary is not None:
        words.append(_word("From", 286, 300, 110))
        words.append(_word("October1,2026to", 300, 400, 110))
        words.append(_word("October31,2026", 400, 500, 110))
        words.append(
            _word(
                "$" + _money(summary["opening"]).lstrip("-"),
                320,
                368.7,
                130,
            )
        )
        words.append(_word("+" + _money(summary["deposits"]), 320, 368.7, 144))
        words.append(
            _word("-" + _money(summary["withdrawals"]).lstrip("-"), 320, 368.7, 158)
        )
        words.append(_word("=$" + _money(summary["closing"]), 320, 368.5, 172))
    top = 200.0
    words.append(_word("Date", 45, 61, top))
    words.append(_word("Description", 90, 129, top))
    words.append(
        _word("Withdrawals($)", edges["Withdrawals"] - 54, edges["Withdrawals"], top)
    )
    words.append(_word("Deposits($)", edges["Deposits"] - 41, edges["Deposits"], top))
    words.append(_word("Balance($)", edges["Balance"] - 39, edges["Balance"], top))
    top += 14
    balance_iter = iter(balances)
    for row in rows:
        if row.day is not None:
            words.append(_word(row.day, 45, 70, top))
        words.append(_word(row.text, 90, 90 + 6 * len(row.text), top))
        amount = _money(row.cents)
        if row.cents < 0:
            words.append(
                _word(
                    amount.lstrip("-"),
                    edges["Withdrawals"] - 28,
                    edges["Withdrawals"],
                    top,
                )
            )
        else:
            words.append(_word(amount, edges["Deposits"] - 28, edges["Deposits"], top))
        if row.show_balance:
            balance = next(balance_iter)
            words.append(
                _word(_money(balance), edges["Balance"] - 28, edges["Balance"], top)
            )
        top += 14
    return words


def _statement(
    rows: list[Row],
    opening: int,
    *,
    split_at: int | None = None,
    tamper_balance_at: int | None = None,
) -> list[list[Word]]:
    """Build a two-page statement, or one page when split_at is None. Totals and balances follow the rows."""
    balance = opening
    deposits = withdrawals = 0
    balances: list[int] = []
    pending = 0
    for row in rows:
        balance += row.cents
        pending += row.cents
        if row.cents > 0:
            deposits += row.cents
        else:
            withdrawals += -row.cents
        if row.show_balance:
            balances.append(balance)
    if tamper_balance_at is not None:
        balances[tamper_balance_at] += 1
    summary = {
        "opening": opening,
        "deposits": deposits,
        "withdrawals": withdrawals,
        "closing": balance,
    }
    if split_at is None:
        return [_page(rows, PAGE_EDGES_1, balances, first=True, summary=summary)]
    first_rows, second_rows = rows[:split_at], rows[split_at:]
    first_balances = [
        b for r, b in zip(rows[:split_at], balances, strict=False) if r.show_balance
    ]
    second_balances = balances[len(first_balances) :]
    return [
        _page(first_rows, PAGE_EDGES_1, first_balances, first=True, summary=summary),
        _page(second_rows, PAGE_EDGES_2, second_balances, first=False),
    ]


SAMPLE_ROWS = [
    Row("26OCT", "Invented payroll", 150_000, show_balance=True),
    Row(None, "Invented rent", -90_000),
    Row("27OCT", "Invented grocer", -12_345, show_balance=True),
    Row("28OCT", "Invented refund", 2_500),
    Row(None, "Invented fuel", -4_100, show_balance=True),
]
SAMPLE_OPENING = 100_000


def test_summary_totals() -> None:
    """C5: the summary block gives opening, deposits, withdrawals, closing and the period."""
    result = parser.parse(_statement(SAMPLE_ROWS, SAMPLE_OPENING))
    assert result.opening_cents == SAMPLE_OPENING
    assert result.deposits_cents == 152_500
    assert result.withdrawals_cents == 106_445
    assert result.closing_cents == SAMPLE_OPENING + 152_500 - 106_445
    assert str(result.period_start) == "2026-10-01"
    assert str(result.period_end) == "2026-10-31"


def test_column_sign() -> None:
    """C6: withdrawals read from the Withdrawals column are negative, deposits positive."""
    result = parser.parse(_statement(SAMPLE_ROWS, SAMPLE_OPENING))
    by_text = {t.description: t.amount_cents for t in result.transactions}
    assert by_text["Invented payroll"] == 150_000
    assert by_text["Invented rent"] == -90_000
    assert by_text["Invented refund"] == 2_500


def test_column_offsets_per_page() -> None:
    """C7: a page with different column edges still assigns each amount to its own column."""
    result = parser.parse(_statement(SAMPLE_ROWS, SAMPLE_OPENING, split_at=2))
    by_text = {t.description: t.amount_cents for t in result.transactions}
    assert by_text["Invented grocer"] == -12_345
    assert by_text["Invented refund"] == 2_500
    assert len(result.transactions) == len(SAMPLE_ROWS)


def test_reconciles() -> None:
    """C8: the rows add up to the totals, and the closing balance follows from them, in cents."""
    result = parser.parse(_statement(SAMPLE_ROWS, SAMPLE_OPENING))
    assert (
        sum(t.amount_cents for t in result.transactions)
        == result.closing_cents - result.opening_cents
    )
    assert result.transactions[-1].balance_cents == result.closing_cents


def test_running_balance_mismatch_names_the_row() -> None:
    """C9: a printed balance one cent off fails, and the error names the transaction's position."""
    pages = _statement(SAMPLE_ROWS, SAMPLE_OPENING, tamper_balance_at=1)
    with pytest.raises(parser.ReconciliationError, match="transaction 3"):
        parser.parse(pages)


def test_missing_summary_refuses() -> None:
    """No summary block means nothing can be checked, so the statement is refused."""
    pages = _statement(SAMPLE_ROWS, SAMPLE_OPENING)
    pages[0] = [w for w in pages[0] if not w.text.startswith(("+", "-", "=", "$"))]
    with pytest.raises(parser.StatementParseError):
        parser.parse(pages)


def test_totals_mismatch_refuses() -> None:
    """Rows that do not add up to the summary totals are refused, not saved."""
    pages = _statement(SAMPLE_ROWS, SAMPLE_OPENING)
    grocer_top = next(w.top for w in pages[0] if w.text == "Invented grocer")
    pages[0] = [w for w in pages[0] if w.top != grocer_top]
    with pytest.raises(parser.ReconciliationError):
        parser.parse(pages)


def test_account_mask_is_the_last_four_digits() -> None:
    """The statement's account number is reduced to its last four digits."""
    assert parser.parse(_statement(SAMPLE_ROWS, SAMPLE_OPENING)).account_mask == "4567"
