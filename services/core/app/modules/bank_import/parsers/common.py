"""Pieces shared by every statement parser: errors, money and month parsing."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

MONTHS: Final[dict[str, int]] = {
    m: i
    for i, m in enumerate(
        [
            "JAN",
            "FEB",
            "MAR",
            "APR",
            "MAY",
            "JUN",
            "JUL",
            "AUG",
            "SEP",
            "OCT",
            "NOV",
            "DEC",
        ],
        1,
    )
}
# A money token: optional sign and $, thousands commas, exactly two decimals.
MONEY: Final = re.compile(r"^[+=-]?\$?\d{1,3}(?:,\d{3})*\.\d{2}$|^[+=-]?\$?\d+\.\d{2}$")


class StatementParseError(ValueError):
    """The statement could not be read. The message is safe to show the owner."""


class ReconciliationError(StatementParseError):
    """The statement's own totals or balances do not agree with its rows."""


def to_cents(text: str) -> int:
    """Parse a money token to integer cents, sign included. Never a float."""
    cleaned = text.replace("$", "").replace(",", "").replace("=", "").replace("+", "")
    value = Decimal(cleaned)
    return int((value * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def month_number(name: str) -> int:
    """Month number from a three-letter or longer English month name, any case."""
    key = name[:3].upper()
    if key not in MONTHS:
        raise StatementParseError("A month in the statement could not be read.")
    return MONTHS[key]
