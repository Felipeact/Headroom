"""Database access for statement imports. Every function takes the business and filters on it."""

import uuid
from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.bank_import.models import StatementImport, StatementTransaction


def insert_import(
    session: Session,
    *,
    business_id: uuid.UUID,
    uploaded_by: uuid.UUID,
    statement_type: str,
    account_mask: str,
    period_start: date,
    period_end: date,
    totals: dict[str, int],
    transaction_count: int,
) -> StatementImport:
    """Add a draft import. The caller adds its rows and commits."""
    statement = StatementImport(
        business_id=business_id,
        uploaded_by=uploaded_by,
        statement_type=statement_type,
        account_mask=account_mask,
        period_start=period_start,
        period_end=period_end,
        totals=totals,
        transaction_count=transaction_count,
    )
    session.add(statement)
    session.flush()
    session.refresh(statement)
    return statement


def insert_transactions(session: Session, rows: Sequence[StatementTransaction]) -> None:
    session.add_all(rows)
    session.flush()


def get_import(
    session: Session, *, business_id: uuid.UUID, import_id: uuid.UUID
) -> StatementImport | None:
    return session.scalar(
        select(StatementImport).where(
            StatementImport.business_id == business_id,
            StatementImport.id == import_id,
        )
    )


def list_imports(
    session: Session, *, business_id: uuid.UUID
) -> Sequence[StatementImport]:
    """The business's imports, newest first."""
    return session.scalars(
        select(StatementImport)
        .where(StatementImport.business_id == business_id)
        .order_by(StatementImport.created_at.desc(), StatementImport.id.desc())
    ).all()


def list_transactions(
    session: Session, *, business_id: uuid.UUID, import_id: uuid.UUID
) -> Sequence[StatementTransaction]:
    """One import's rows in statement order."""
    return session.scalars(
        select(StatementTransaction)
        .where(
            StatementTransaction.business_id == business_id,
            StatementTransaction.import_id == import_id,
        )
        .order_by(StatementTransaction.position)
    ).all()


def find_saved_duplicate(
    session: Session,
    *,
    business_id: uuid.UUID,
    statement_type: str,
    account_mask: str,
    period_start: date,
    period_end: date,
) -> StatementImport | None:
    """A saved import of the same account and period, if one exists."""
    return session.scalar(
        select(StatementImport).where(
            StatementImport.business_id == business_id,
            StatementImport.statement_type == statement_type,
            StatementImport.account_mask == account_mask,
            StatementImport.period_start == period_start,
            StatementImport.period_end == period_end,
            StatementImport.status == "saved",
        )
    )


def find_saved_overlap(
    session: Session,
    *,
    business_id: uuid.UUID,
    statement_type: str,
    account_mask: str,
    period_start: date,
    period_end: date,
) -> StatementImport | None:
    """A saved import of the same account whose period overlaps this one, if any.

    Two statements of one account that share a day would count that day's transactions twice.
    """
    return session.scalar(
        select(StatementImport)
        .where(
            StatementImport.business_id == business_id,
            StatementImport.statement_type == statement_type,
            StatementImport.account_mask == account_mask,
            StatementImport.status == "saved",
            StatementImport.period_start <= period_end,
            StatementImport.period_end >= period_start,
        )
        .limit(1)
    )


def saved_imports(
    session: Session, *, business_id: uuid.UUID
) -> Sequence[StatementImport]:
    """The business's saved imports, oldest period first."""
    return session.scalars(
        select(StatementImport)
        .where(
            StatementImport.business_id == business_id,
            StatementImport.status == "saved",
        )
        .order_by(StatementImport.period_end, StatementImport.id)
    ).all()


def mark_saved(
    session: Session, statement: StatementImport, *, now: datetime
) -> StatementImport:
    """Turn a draft into a saved import. A statement already saved is left as it is."""
    if statement.status != "saved":
        statement.status = "saved"
        statement.confirmed_at = now
        session.flush()
    return statement


def count_transactions(
    session: Session, *, business_id: uuid.UUID, import_id: uuid.UUID
) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(StatementTransaction)
            .where(
                StatementTransaction.business_id == business_id,
                StatementTransaction.import_id == import_id,
            )
        )
        or 0
    )


def delete_import(
    session: Session, *, business_id: uuid.UUID, import_id: uuid.UUID
) -> int:
    """Delete an import and its rows. Returns how many rows went; 0 if there was no import."""
    removed = count_transactions(session, business_id=business_id, import_id=import_id)
    result = session.execute(
        delete(StatementImport).where(
            StatementImport.business_id == business_id,
            StatementImport.id == import_id,
        )
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        return 0
    return removed


def delete_drafts_created_before(session: Session, *, cutoff: datetime) -> int:
    """Delete every draft import older than `cutoff`, across businesses. Returns how many went.

    The one cross-business write in this module, for the hourly job (spec 17c). Only drafts:
    a saved import is never touched. A draft's rows go with it (cascade).
    """
    result = session.execute(
        delete(StatementImport).where(
            StatementImport.status == "draft",
            StatementImport.created_at < cutoff,
        )
    )
    return int(result.rowcount)  # type: ignore[attr-defined]
