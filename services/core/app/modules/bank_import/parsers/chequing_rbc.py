"""RBC personal chequing statement parser (spec 17c, checks C3-C9).

Amounts are read by column: each money token belongs to the table column whose
header right edge it sits against, never by its text. A transaction's date is
printed once per day, so it carries forward. A balance is printed only on the
last transaction of a day, so the running check runs between printed balances.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise

from app.modules.bank_import.parsers.common import (
    MONEY,
    ReconciliationError,
    StatementParseError,
    month_number,
    to_cents,
)
from app.modules.bank_import.parsers.words import Word, group_lines, line_text

STATEMENT_TYPE = "chequing_rbc"
# A money token belongs to a column when its right edge is within this many points.
COLUMN_TOLERANCE = 4.0
DATE_LEFT = re.compile(r"^(\d{1,2})\s*([A-Za-z]{3})$")


@dataclass(frozen=True)
class ChequingTransaction:
    """One parsed row. `amount_cents` is in our sign: money in positive, out negative."""

    posted_on: date
    description: str
    amount_cents: int
    balance_cents: int | None


@dataclass(frozen=True)
class ParsedChequing:
    """A reconciled chequing statement."""

    statement_type: str
    account_mask: str
    period_start: date
    period_end: date
    opening_cents: int
    closing_cents: int
    deposits_cents: int
    withdrawals_cents: int
    transactions: list[ChequingTransaction] = field(default_factory=list)


def _table_top(page: list[Word]) -> float:
    tops = [w.top for w in page if w.text.startswith(("Withdrawals", "Deposits"))]
    return min(tops) if tops else float("inf")


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _summary(pages: list[list[Word]]) -> tuple[date, date, int, int, int, int]:
    """Read the period and the four summary amounts, found by their place in the summary column.

    The summary block lists, top to bottom: opening balance, total deposits (+),
    total withdrawals (-), closing balance (=). Labels are not matched as text:
    pdfplumber fuses them into long tokens, so the column and its order are used.
    """
    first = pages[0] if pages else []
    header_tops = [
        w.top
        for w in first
        if w.text.startswith("Withdrawals") or w.text.startswith("Deposits")
    ]
    table_top = min(header_tops) if header_tops else float("inf")
    period_match = re.search(
        r"From([A-Za-z]+)(\d{1,2}),(\d{4})to([A-Za-z]+)(\d{1,2}),(\d{4})",
        _squash(" ".join(line_text(line) for line in group_lines(first))),
    )
    if period_match is None:
        raise StatementParseError("The statement period could not be read.")
    period_start = date(
        int(period_match.group(3)),
        month_number(period_match.group(1)),
        int(period_match.group(2)),
    )
    period_end = date(
        int(period_match.group(6)),
        month_number(period_match.group(4)),
        int(period_match.group(5)),
    )

    money = [
        w
        for w in first
        if w.top < table_top and re.match(r"^[+=-]?\$?[\d,]+\.\d{2}$", w.text)
    ]
    # The summary amounts share one right edge (within 3 points); keep the largest group.
    if not money:
        raise StatementParseError("The statement summary could not be read.")
    column = max(
        ([v for v in money if abs(v.x1 - w.x1) <= 3.0] for w in money),
        key=len,
    )
    column.sort(key=lambda w: w.top)
    signs = [w.text[0] if w.text[0] in "+-=" else "" for w in column]
    if len(column) != 4 or signs[1:] != ["+", "-", "="]:
        raise StatementParseError("The statement summary is missing a required total.")
    opening = to_cents(column[0].text)
    deposits = to_cents(column[1].text)
    withdrawals = abs(to_cents(column[2].text))
    closing = to_cents(column[3].text)
    return period_start, period_end, opening, closing, deposits, withdrawals


ACCOUNT_NUMBER = re.compile(r"^\d{3,6}-(\d{4,10})$")


def _account_mask(first: list[Word], table_top: float) -> str:
    """Last four digits of the account number printed above the table. Never the full number."""
    for word in sorted(first, key=lambda w: (w.top, w.x0)):
        if word.top < table_top:
            match = ACCOUNT_NUMBER.match(word.text)
            if match is not None:
                return match.group(1)[-4:]
    raise StatementParseError("The account number could not be read.")


def _header(page: list[Word]) -> tuple[dict[str, float], float] | None:
    """Right edges of the Withdrawals, Deposits and Balance headers, and the header's top, if present."""
    for line in group_lines(page):
        edges: dict[str, float] = {}
        for word in line:
            for name in ("Withdrawals", "Deposits", "Balance"):
                if word.text.startswith(name):
                    edges[name] = word.x1
        if len(edges) == 3:
            return edges, line[0].top
    return None


def _column(x1: float, edges: dict[str, float]) -> str | None:
    best: str | None = None
    best_gap = COLUMN_TOLERANCE
    for name, edge in edges.items():
        gap = abs(x1 - edge)
        if gap <= best_gap:
            best, best_gap = name, gap
    return best


def _year_for(month: int, day: int, start: date, end: date) -> date:
    """A row's year: the period's start year, unless the row falls in the period's later part."""
    if date(start.year, month, day) >= start:
        candidate = date(start.year, month, day)
    else:
        candidate = date(end.year, month, day)
    if candidate > end:
        raise ReconciliationError(
            "A transaction date falls after the statement period."
        )
    return candidate


def parse(pages: list[list[Word]]) -> ParsedChequing:
    """Parse and reconcile a chequing statement from its positioned words."""
    period_start, period_end, opening, closing, deposits, withdrawals = _summary(pages)

    transactions: list[ChequingTransaction] = []
    pending_text: list[str] = []
    pending_date: tuple[int, int] | None = None
    edges: dict[str, float] | None = None
    in_table = False

    for page in pages:
        header = _header(page)
        if header is not None:
            edges, header_top = header
            in_table = True
        else:
            header_top = -1.0
        if not in_table or edges is None:
            continue
        for line in group_lines(page):
            if line[0].top <= header_top:
                continue  # the table's own header line and anything above it
            text = line_text(line)
            if _squash(text).lower().startswith("closingbalance"):
                in_table = False
                break
            if _squash(text).lower().startswith("openingbalance"):
                continue
            if any(
                w.text.startswith(("Withdrawals", "Deposits", "Balance")) for w in line
            ):
                continue
            amount_col: str | None = None
            amount_text = ""
            balance_text: str | None = None
            desc_words: list[str] = []
            for word in line:
                if word.x0 < 30 and not DATE_LEFT.match(word.text.replace(" ", "")):
                    continue  # margin artefacts; dates sit this far left on continuation pages
                col = _column(word.x1, edges) if MONEY.match(word.text) else None
                if col == "Balance":
                    balance_text = word.text
                elif col in ("Withdrawals", "Deposits"):
                    amount_col, amount_text = col, word.text
                elif word.x0 < 60 and DATE_LEFT.match(word.text.replace(" ", "")):
                    match = DATE_LEFT.match(word.text.replace(" ", ""))
                    assert match is not None
                    pending_date = (month_number(match.group(2)), int(match.group(1)))
                else:
                    desc_words.append(word.text)
            pending_text.extend(desc_words)
            if amount_col is None:
                continue
            if pending_date is None:
                raise StatementParseError("A transaction has no date.")
            posted = _year_for(
                pending_date[0], pending_date[1], period_start, period_end
            )
            cents = to_cents(amount_text)
            if amount_col == "Withdrawals":
                cents = -abs(cents)
            else:
                cents = abs(cents)
            transactions.append(
                ChequingTransaction(
                    posted_on=posted,
                    description=" ".join(pending_text).strip(),
                    amount_cents=cents,
                    balance_cents=to_cents(balance_text) if balance_text else None,
                )
            )
            pending_text = []

    _reconcile(transactions, opening, closing, deposits, withdrawals)
    return ParsedChequing(
        statement_type=STATEMENT_TYPE,
        account_mask=_account_mask(pages[0], _table_top(pages[0])),
        period_start=period_start,
        period_end=period_end,
        opening_cents=opening,
        closing_cents=closing,
        deposits_cents=deposits,
        withdrawals_cents=withdrawals,
        transactions=transactions,
    )


def _reconcile(
    rows: list[ChequingTransaction],
    opening: int,
    closing: int,
    deposits: int,
    withdrawals: int,
) -> None:
    """Totals first, then every printed balance against the running sum of rows."""
    money_in = sum(r.amount_cents for r in rows if r.amount_cents > 0)
    money_out = -sum(r.amount_cents for r in rows if r.amount_cents < 0)
    if money_in != deposits or money_out != withdrawals:
        raise ReconciliationError(
            "The transaction rows do not add up to the statement's totals."
        )
    if opening + deposits - withdrawals != closing:
        raise ReconciliationError(
            "The opening and closing balances do not match the totals."
        )
    if any(a.posted_on > b.posted_on for a, b in pairwise(rows)):
        raise ReconciliationError("The transactions are not in date order.")
    running = opening
    pending = 0
    for index, row in enumerate(rows):
        pending += row.amount_cents
        if row.balance_cents is not None:
            if running + pending != row.balance_cents:
                raise ReconciliationError(
                    f"The printed balance after transaction {index + 1} does not match its rows."
                )
            running = row.balance_cents
            pending = 0
    if running + pending != closing:
        raise ReconciliationError(
            "The last printed balance does not reach the closing balance."
        )
