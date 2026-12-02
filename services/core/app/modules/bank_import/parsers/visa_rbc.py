"""RBC Visa statement parser (spec 17c, checks C10-C13).

The statement has a transaction column on the left and a summary column on the
right, sharing lines. Amounts are read by x-position: a transaction amount sits
left of `SUMMARY_X`, a summary amount to its right. Card amounts are printed as
amounts owed (purchases positive, payments negative); rows are returned in our
sign (money out negative) and reconciled in the statement's own sign.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.modules.bank_import.parsers.common import (
    MONEY,
    ReconciliationError,
    StatementParseError,
    month_number,
    to_cents,
)
from app.modules.bank_import.parsers.words import Word, group_lines, line_text

STATEMENT_TYPE = "visa_rbc"
# Words starting at or right of this x belong to the summary column, not a transaction.
SUMMARY_X = 385.0
# A transaction amount ends left of this x; a summary amount ends right of SUMMARY_AMOUNT_X.
TRANSACTION_AMOUNT_MAX_X = 370.0
SUMMARY_AMOUNT_X = 500.0
# The date columns end at this x; the description starts after it.
DESCRIPTION_X = 125.0
MON = re.compile(r"^[A-Z]{3}$")
DAY = re.compile(r"^\d{1,2}$")
PERIOD = re.compile(r"STATEMENTFROM([A-Z]{3})(\d{1,2})TO([A-Z]{3})(\d{1,2}),(\d{4})")
CARD_NUMBER = re.compile(r"^\d{4}$")

SUMMARY_LABELS = {
    "previousaccountbalance": "previous",
    "payments&credits": "payments_credits",
    "purchases&debits": "purchases_debits",
    "cashadvances": "cash_advances",
    "interest": "interest",
    "fees": "fees",
    "totalaccountbalance": "total",
    "installmentsnotyetdue": "installments",
    "newbalance": "new_balance",
}


@dataclass(frozen=True)
class CardTransaction:
    """One parsed row. `amount_cents` is in our sign: a purchase is negative, a payment positive."""

    occurred_on: date
    posted_on: date
    description: str
    amount_cents: int


@dataclass(frozen=True)
class ParsedVisa:
    """A reconciled card statement. Summary amounts are as printed (amounts owed)."""

    statement_type: str
    account_mask: str
    period_start: date
    period_end: date
    previous_cents: int
    payments_credits_cents: int
    purchases_debits_cents: int
    cash_advances_cents: int
    interest_cents: int
    fees_cents: int
    total_cents: int
    installments_cents: int
    new_balance_cents: int
    transactions: list[CardTransaction] = field(default_factory=list)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _merge_fragments(words: list[Word]) -> list[Word]:
    """Join a money amount the PDF split in two (for example `-$7` and `,029.68`)."""
    merged: list[Word] = []
    for word in words:
        if merged and word.x0 - merged[-1].x1 < 5.0:
            candidate = merged[-1].text + word.text
            if MONEY.match(candidate) and not MONEY.match(merged[-1].text):
                merged[-1] = Word(candidate, merged[-1].x0, word.x1, merged[-1].top)
                continue
        merged.append(word)
    return merged


def _period(first: list[Word]) -> tuple[date, date]:
    text = _squash(" ".join(line_text(line) for line in group_lines(first))).upper()
    match = PERIOD.search(text)
    if match is None:
        raise StatementParseError("The statement period could not be read.")
    end = date(int(match.group(5)), month_number(match.group(3)), int(match.group(4)))
    start_month = month_number(match.group(1))
    start_year = end.year if start_month <= end.month else end.year - 1
    return date(start_year, start_month, int(match.group(2))), end


def _account_mask(first: list[Word]) -> str:
    """Last four digits of the card marked PRIMARY, else of the first masked card number."""
    cards: list[tuple[str, bool]] = []
    for line in group_lines(first):
        digits = [w.text for w in line if CARD_NUMBER.match(w.text)]
        masked = any("*" in w.text for w in line)
        if masked and digits:
            cards.append((digits[-1], any(w.text == "PRIMARY" for w in line)))
    if not cards:
        raise StatementParseError("The card number could not be read.")
    for last4, primary in cards:
        if primary:
            return last4
    return cards[0][0]


def _summary(first: list[Word]) -> dict[str, int]:
    """Summary amounts, matched by label in the right-hand column. First occurrence wins."""
    found: dict[str, int] = {}
    for line in group_lines(first):
        right = _merge_fragments([w for w in line if w.x0 >= SUMMARY_X])
        amounts = [w for w in right if MONEY.match(w.text) and w.x1 >= SUMMARY_AMOUNT_X]
        if not amounts:
            continue
        label = (
            _squash("".join(w.text for w in right if w not in amounts))
            .lower()
            .rstrip("*")
        )
        key = SUMMARY_LABELS.get(label)
        if key is not None and key not in found:
            found[key] = to_cents(amounts[-1].text)
    for required in ("previous", "total", "new_balance"):
        if required not in found:
            raise StatementParseError(
                "The statement summary is missing a required total."
            )
    return found


def _row_date(month: str, day: str, end: date) -> date:
    """A row's date: the statement's end year, or the year before for a month after the end month."""
    number = month_number(month)
    year = end.year if number <= end.month else end.year - 1
    return date(year, number, int(day))


def parse(pages: list[list[Word]]) -> ParsedVisa:
    """Parse and reconcile an RBC Visa statement from its positioned words."""
    if not pages:
        raise StatementParseError("The statement has no pages.")
    first = pages[0]
    period_start, period_end = _period(first)
    mask = _account_mask(first)
    summary = _summary(first)

    rows: list[CardTransaction] = []
    for page in pages:
        for line in group_lines(page):
            left = [w for w in line if w.x0 < SUMMARY_X]
            if len(left) < 5 or left[0].x0 > 70:
                continue
            a, b, c, d = left[0], left[1], left[2], left[3]
            if not (
                MON.match(a.text)
                and DAY.match(b.text)
                and MON.match(c.text)
                and DAY.match(d.text)
            ):
                continue
            amounts = [
                w
                for w in left[4:]
                if MONEY.match(w.text) and w.x1 <= TRANSACTION_AMOUNT_MAX_X
            ]
            if not amounts:
                raise StatementParseError("A transaction has no amount.")
            amount = amounts[-1]
            description = " ".join(
                w.text for w in left[4:] if w is not amount and w.x0 >= DESCRIPTION_X
            )
            occurred = _row_date(a.text, b.text, period_end)
            posted = _row_date(c.text, d.text, period_end)
            if posted < occurred:
                posted = date(posted.year + 1, posted.month, posted.day)
            # Printed amounts are amounts owed; our sign is the opposite.
            rows.append(
                CardTransaction(occurred, posted, description, -to_cents(amount.text))
            )

    _reconcile(rows, summary)
    return ParsedVisa(
        statement_type=STATEMENT_TYPE,
        account_mask=mask,
        period_start=period_start,
        period_end=period_end,
        previous_cents=summary["previous"],
        payments_credits_cents=summary.get("payments_credits", 0),
        purchases_debits_cents=summary.get("purchases_debits", 0),
        cash_advances_cents=summary.get("cash_advances", 0),
        interest_cents=summary.get("interest", 0),
        fees_cents=summary.get("fees", 0),
        total_cents=summary["total"],
        installments_cents=summary.get("installments", 0),
        new_balance_cents=summary["new_balance"],
        transactions=rows,
    )


def _reconcile(rows: list[CardTransaction], summary: dict[str, int]) -> None:
    """Identity (a): previous + rows = total. Identity (b): total + installments = new balance."""
    owed = sum(-r.amount_cents for r in rows)
    if summary["previous"] + owed != summary["total"]:
        raise ReconciliationError(
            "Identity (a) failed: the previous balance plus the transactions "
            "does not equal the total account balance."
        )
    if summary["total"] + summary.get("installments", 0) != summary["new_balance"]:
        raise ReconciliationError(
            "Identity (b) failed: the total account balance less installments "
            "not yet due does not equal the new balance."
        )
