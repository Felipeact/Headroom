"""Synthetic statement PDFs for tests (spec 17c, check C1).

Every name, number and amount is invented. The layouts copy the structure of the real
RBC statements (columns, where amounts and dates sit, how the summary shares lines with
transactions) but none of their content. Built from text at test time and never saved
into the repo, so the same code gives the same bytes every run.
"""

from dataclasses import dataclass
from datetime import date

from tests.pdf_support import Placed, make_positioned_pdf, right_aligned, width_of


def money(cents: int) -> str:
    """`1,234.56`, with a leading minus when negative."""
    sign = "-" if cents < 0 else ""
    value = abs(cents)
    return f"{sign}{value // 100:,}.{value % 100:02d}"


# ---------------------------------------------------------------- chequing


@dataclass(frozen=True)
class ChequingLine:
    day: str | None  # "26Oct", printed on the first line of a day only
    text: str
    cents: int  # our sign: money in positive
    show_balance: bool = False


CHEQUING_OPENING = 100_000
CHEQUING_LINES = [
    ChequingLine("26Oct", "Invented grocer", -4_580),
    ChequingLine(None, "Invented fuel", -6_000, show_balance=True),
    ChequingLine("27Oct", "Invented payroll", 250_000, show_balance=True),
    ChequingLine("28Oct", "Invented rent", -120_000),
    ChequingLine(None, "Invented phone", -7_550, show_balance=True),
    # page break after this line: the second page has its own column edges and date column
    ChequingLine("30Oct", "Invented refund", 2_500, show_balance=True),
    ChequingLine("31Oct", "Invented cafe", -1_230),
    ChequingLine(None, "Invented pharmacy", -3_310, show_balance=True),
    ChequingLine("03Nov", "Invented payroll", 250_000),
    ChequingLine(None, "Invented insurance", -14_000, show_balance=True),
]
# The expected dates of the lines above, in order, for tests to check against.
CHEQUING_DATES = [
    date(2026, 10, 26),
    date(2026, 10, 26),
    date(2026, 10, 27),
    date(2026, 10, 28),
    date(2026, 10, 28),
    date(2026, 10, 30),
    date(2026, 10, 31),
    date(2026, 10, 31),
    date(2026, 11, 3),
    date(2026, 11, 3),
]
CHEQUING_PERIOD = (date(2026, 10, 23), date(2026, 11, 24))
CHEQUING_MASK = "4567"
CHEQUING_FIRST_PAGE_LINES = 5

# (date column x, description x, withdrawals edge, deposits edge, balance edge) per page
_CHEQUING_COLUMNS = [
    (45.0, 90.0, 373.0, 465.0, 593.0),
    (17.0, 62.0, 345.0, 437.0, 565.0),
]


def _chequing_totals() -> tuple[int, int, int]:
    deposits = sum(line.cents for line in CHEQUING_LINES if line.cents > 0)
    withdrawals = -sum(line.cents for line in CHEQUING_LINES if line.cents < 0)
    return deposits, withdrawals, CHEQUING_OPENING + deposits - withdrawals


def _table_header(page: int, top: float) -> list[Placed]:
    date_x, desc_x, w_edge, d_edge, b_edge = _CHEQUING_COLUMNS[page]
    return [
        ("Date", date_x, top),
        ("Description", desc_x, top),
        right_aligned("Withdrawals($)", w_edge, top),
        right_aligned("Deposits($)", d_edge, top),
        right_aligned("Balance($)", b_edge, top),
    ]


def chequing_pdf() -> bytes:
    """A two-page chequing statement with invented data."""
    deposits, withdrawals, closing = _chequing_totals()
    summary_edge = 369.0
    first: list[Placed] = [
        ("Your RBC personal banking", 286, 55),
        ("account statement", 286, 68),
        ("From October 23, 2026 to November 24, 2026", 286, 110),
        ("Your account number:", 394, 148),
        right_aligned("00000-1234567", 593, 148),
        ("Your opening balance on October 23, 2026", 40, 200),
        right_aligned(f"${money(CHEQUING_OPENING)}", summary_edge, 200),
        ("Total deposits into your account", 40, 214),
        right_aligned(f"+{money(deposits)}", summary_edge, 214),
        ("Total withdrawals from your account", 40, 228),
        right_aligned(f"-{money(withdrawals)}", summary_edge, 228),
        ("Your closing balance on November 24, 2026", 40, 242),
        right_aligned(f"=${money(closing)}", summary_edge, 242),
    ]
    first += _table_header(0, 300)
    first.append(("Opening Balance", 90, 314))
    first.append(right_aligned(money(CHEQUING_OPENING), 593, 314))
    pages: list[list[Placed]] = [first, []]

    balance = CHEQUING_OPENING
    tops = [328.0, 100.0 + 14]
    pages[1] += _table_header(1, 100)
    for index, line in enumerate(CHEQUING_LINES):
        page = 0 if index < CHEQUING_FIRST_PAGE_LINES else 1
        date_x, desc_x, w_edge, d_edge, b_edge = _CHEQUING_COLUMNS[page]
        top = tops[page]
        tops[page] += 14
        balance += line.cents
        words = pages[page]
        if line.day is not None:
            words.append((line.day, date_x, top))
        words.append((line.text, desc_x, top))
        edge = d_edge if line.cents > 0 else w_edge
        words.append(right_aligned(money(abs(line.cents)), edge, top))
        if line.show_balance:
            words.append(right_aligned(money(balance), b_edge, top))
    # A tidy-up of the margin: some statements print a stray reference at the far left.
    pages[0].append(("-51-677-2-00-ref", 15, 470))
    last = tops[1] + 14
    pages[1].append(("Closing Balance", 62, last))
    pages[1].append(right_aligned(f"${money(closing)}", 565, last))
    return make_positioned_pdf(pages)


# -------------------------------------------------------------------- visa


@dataclass(frozen=True)
class CardLine:
    occurred: str  # "OCT 09"
    posted: str
    text: str
    cents: int  # as printed: an amount owed, purchases positive
    interest: bool = False


VISA_PREVIOUS = 500_000
VISA_INSTALLMENTS = -100_000
VISA_LINES = [
    CardLine("OCT 09", "OCT 13", "INVENTED CAFE SPRINGFIELD", 458),
    CardLine("OCT 14", "OCT 15", "PAYMENT - THANK YOU", -100_000),
    CardLine("OCT 19", "OCT 20", "INVENTED MARKET", 11_720),
    CardLine("OCT 25", "OCT 26", "INVENTED SHOP", 5_526),
    CardLine("NOV 01", "NOV 02", "PURCHASE INTEREST 20.99%", 1_234, interest=True),
    CardLine("NOV 01", "NOV 02", "INVENTED TRAVEL AGENCY", 195_900),
    CardLine("NOV 02", "NOV 03", "PAYMENT - THANK YOU", -50_000),
    CardLine("NOV 04", "NOV 05", "INVENTED PHARMACY", 800),
]
VISA_FIRST_PAGE_LINES = 7
VISA_PERIOD = (date(2026, 10, 8), date(2026, 11, 9))
VISA_MASK = "6666"
# The expected (transaction date, posting date) of each line, in order.
VISA_DATES = [
    (date(2026, 10, 9), date(2026, 10, 13)),
    (date(2026, 10, 14), date(2026, 10, 15)),
    (date(2026, 10, 19), date(2026, 10, 20)),
    (date(2026, 10, 25), date(2026, 10, 26)),
    (date(2026, 11, 1), date(2026, 11, 2)),
    (date(2026, 11, 1), date(2026, 11, 2)),
    (date(2026, 11, 2), date(2026, 11, 3)),
    (date(2026, 11, 4), date(2026, 11, 5)),
]


def visa_totals() -> dict[str, int]:
    """The statement's summary, worked out from the lines."""
    payments = sum(line.cents for line in VISA_LINES if line.cents < 0)
    interest = sum(line.cents for line in VISA_LINES if line.interest)
    purchases = sum(
        line.cents for line in VISA_LINES if line.cents > 0 and not line.interest
    )
    total = VISA_PREVIOUS + sum(line.cents for line in VISA_LINES)
    return {
        "previous": VISA_PREVIOUS,
        "payments": payments,
        "purchases": purchases,
        "interest": interest,
        "total": total,
        "new_balance": total + VISA_INSTALLMENTS,
    }


def _card_row(line: CardLine, top: float) -> list[Placed]:
    o_month, o_day = line.occurred.split()
    p_month, p_day = line.posted.split()
    amount = (
        f"-${money(abs(line.cents))}" if line.cents < 0 else f"${money(line.cents)}"
    )
    return [
        (o_month, 40, top),
        (o_day, 62, top),
        (p_month, 84, top),
        (p_day, 106, top),
        (line.text, 128, top),
        right_aligned(amount, 345, top),
    ]


def visa_pdf() -> bytes:
    """A two-page Visa statement with invented data; its summary shares lines with the rows."""
    totals = visa_totals()
    page1: list[Placed] = [
        ("RBC Rewards+ Visa", 60, 80),
        ("STATEMENT FROM OCT 08 TO NOV 9, 2026", 60, 121),
        ("INVENTED PERSON", 60, 140),
        ("1111 22** **** 3333", 140, 160),
        ("4444 55** **** 6666 - PRIMARY", 140, 180),
    ]
    summary = [
        ("Previous Account Balance", 391, 589, totals["previous"]),
        ("Payments & credits", 399, 589, totals["payments"]),
        ("Purchases & debits", 399, 589, totals["purchases"]),
        ("Cash advances", 399, 589, 0),
        ("Interest", 399, 589, totals["interest"]),
        ("Fees", 399, 589, 0),
        ("Total Account Balance", 391, 589, totals["total"]),
        ("Installments not yet due", 399, 589, VISA_INSTALLMENTS),
        ("NEW BALANCE*", 391, 589, totals["new_balance"]),
    ]
    for index, (label, label_x, edge, cents) in enumerate(summary):
        top = 208.0 + 19 * index
        page1.append((label, label_x, top))
        text = f"-${money(abs(cents))}" if cents < 0 else f"${money(cents)}"
        if label.startswith("Installments"):
            # The real statement's PDF splits this amount in two words ("-$7" and ",029.68").
            cut = text.index(",")
            head, tail = text[:cut], text[cut:]
            tail_x = edge - width_of(tail)
            page1.append((head, tail_x - 3.4 - width_of(head), top))
            page1.append((tail, tail_x, top))
        else:
            page1.append(right_aligned(text, edge, top))
    page2: list[Placed] = [("STATEMENT FROM OCT 08 TO NOV 9, 2026", 60, 121)]
    for index, line in enumerate(VISA_LINES):
        if index < VISA_FIRST_PAGE_LINES:
            page1 += _card_row(line, 208.0 + 19 * index)
        else:
            page2 += _card_row(line, 200.0 + 19 * (index - VISA_FIRST_PAGE_LINES))
    return make_positioned_pdf([page1, page2])


def build_all() -> dict[str, bytes]:
    """Every fixture PDF, by file name. Mastercard waits for a sample of its layout."""
    return {"chequing_cad.pdf": chequing_pdf(), "visa_cad.pdf": visa_pdf()}
