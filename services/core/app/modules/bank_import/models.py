import uuid
from datetime import date, datetime
from typing import Any, Literal, get_args

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

StatementType = Literal["chequing_rbc", "visa_rbc"]
STATEMENT_TYPES: tuple[str, ...] = get_args(StatementType)
ImportStatus = Literal["draft", "saved"]
IMPORT_STATUSES: tuple[str, ...] = get_args(ImportStatus)
# Statements are Canadian dollars only in v1 (AD-029).
IMPORT_CURRENCY = "CAD"


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class StatementImport(Base):
    """One uploaded statement: one account, one period, reconciled before it is stored.

    `business_id` and `uploaded_by` have no foreign keys: `businesses` and `users` belong
    to the accounts module. The PDF itself is never stored, only what was parsed from it.
    """

    __tablename__ = "statement_imports"
    __table_args__ = (
        CheckConstraint(
            f"statement_type IN ({_in(STATEMENT_TYPES)})", name="statement_type"
        ),
        CheckConstraint(f"status IN ({_in(IMPORT_STATUSES)})", name="status"),
        CheckConstraint("account_mask ~ '^[0-9]{4}$'", name="account_mask"),
        CheckConstraint("period_end >= period_start", name="period_order"),
        CheckConstraint(f"currency = '{IMPORT_CURRENCY}'", name="currency"),
        CheckConstraint("transaction_count >= 0", name="transaction_count"),
        # A saved statement is unique per account and period; drafts may repeat.
        Index(
            "uq_statement_imports_saved_period",
            "business_id",
            "statement_type",
            "account_mask",
            "period_start",
            "period_end",
            unique=True,
            postgresql_where=text("status = 'saved'"),
        ),
        Index(
            "ix_statement_imports_business_id_created_at", "business_id", "created_at"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    statement_type: Mapped[str] = mapped_column(Text)
    # The last four digits only; the full number is never stored (AGENTS.md).
    account_mask: Mapped[str] = mapped_column(Text)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(
        Text, default=IMPORT_CURRENCY, server_default=IMPORT_CURRENCY
    )
    status: Mapped[str] = mapped_column(Text, default="draft", server_default="draft")
    # The statement's own totals as integer cents, keyed by name (opening_cents, ...).
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB)
    transaction_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StatementTransaction(Base):
    """One parsed line of a statement, in our sign: money in positive, money out negative."""

    __tablename__ = "statement_transactions"
    __table_args__ = (
        UniqueConstraint(
            "import_id", "position", name="uq_statement_transactions_import_id_position"
        ),
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint(f"currency = '{IMPORT_CURRENCY}'", name="currency"),
        Index(
            "ix_statement_transactions_business_id_occurred_on",
            "business_id",
            "occurred_on",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("statement_imports.id", ondelete="CASCADE")
    )
    business_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # Row order on the statement, from 0.
    position: Mapped[int] = mapped_column(Integer)
    occurred_on: Mapped[date] = mapped_column(Date)
    # Card statements print a second (posting) date; chequing rows have one date.
    posted_on: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(
        Text, default=IMPORT_CURRENCY, server_default=IMPORT_CURRENCY
    )
    # The balance the statement printed after this row, when it printed one (chequing).
    balance_cents: Mapped[int | None] = mapped_column(BigInteger)
