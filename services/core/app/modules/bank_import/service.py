"""Statement imports: upload a PDF as a draft, confirm it, list it, delete it (spec 17c).

An upload is parsed and reconciled in one request and stored as a draft; nothing counts
toward the forecast until the owner or bookkeeper confirms it. Every function takes the
business and filters on it. The PDF's bytes are read in memory and never stored.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, events
from app.modules.bank_import import repository
from app.modules.bank_import.events import STATEMENTS_IMPORTED
from app.modules.bank_import.intake import ParsedStatement, read_statement
from app.modules.bank_import.models import StatementImport, StatementTransaction
from app.modules.bank_import.parsers.chequing_rbc import ParsedChequing

# A statement line's description is kept to this many characters.
DESCRIPTION_LIMIT = 500
# A draft nobody saved is deleted after this long (spec 17c).
DRAFT_LIFETIME = timedelta(hours=24)


class ImportNotFoundError(Exception):
    """No import with this id belongs to the business."""


class DuplicateStatementError(Exception):
    """A saved import of the same account already covers some of this period."""


@dataclass(frozen=True)
class TransactionView:
    position: int
    occurred_on: date
    posted_on: date | None
    description: str
    amount_cents: int
    currency: str
    balance_cents: int | None


@dataclass(frozen=True)
class ImportView:
    id: uuid.UUID
    statement_type: str
    account_mask: str
    period_start: date
    period_end: date
    currency: str
    status: str
    totals: dict[str, int]
    transaction_count: int
    created_at: datetime
    confirmed_at: datetime | None


@dataclass(frozen=True)
class ImportDetail:
    statement: ImportView
    transactions: list[TransactionView]


def _view(statement: StatementImport) -> ImportView:
    return ImportView(
        id=statement.id,
        statement_type=statement.statement_type,
        account_mask=statement.account_mask,
        period_start=statement.period_start,
        period_end=statement.period_end,
        currency=statement.currency,
        status=statement.status,
        totals=dict(statement.totals),
        transaction_count=statement.transaction_count,
        created_at=statement.created_at,
        confirmed_at=statement.confirmed_at,
    )


def _row_view(row: StatementTransaction) -> TransactionView:
    return TransactionView(
        position=row.position,
        occurred_on=row.occurred_on,
        posted_on=row.posted_on,
        description=row.description,
        amount_cents=row.amount_cents,
        currency=row.currency,
        balance_cents=row.balance_cents,
    )


def _totals(parsed: ParsedStatement) -> dict[str, int]:
    if isinstance(parsed, ParsedChequing):
        return {
            "opening_cents": parsed.opening_cents,
            "deposits_cents": parsed.deposits_cents,
            "withdrawals_cents": parsed.withdrawals_cents,
            "closing_cents": parsed.closing_cents,
        }
    return {
        "previous_cents": parsed.previous_cents,
        "payments_credits_cents": parsed.payments_credits_cents,
        "purchases_debits_cents": parsed.purchases_debits_cents,
        "cash_advances_cents": parsed.cash_advances_cents,
        "interest_cents": parsed.interest_cents,
        "fees_cents": parsed.fees_cents,
        "total_cents": parsed.total_cents,
        "installments_cents": parsed.installments_cents,
        "new_balance_cents": parsed.new_balance_cents,
    }


def _rows(
    parsed: ParsedStatement, *, import_id: uuid.UUID, business_id: uuid.UUID
) -> list[StatementTransaction]:
    rows: list[StatementTransaction] = []
    if isinstance(parsed, ParsedChequing):
        for position, line in enumerate(parsed.transactions):
            rows.append(
                StatementTransaction(
                    import_id=import_id,
                    business_id=business_id,
                    position=position,
                    occurred_on=line.posted_on,
                    posted_on=None,
                    description=line.description[:DESCRIPTION_LIMIT],
                    amount_cents=line.amount_cents,
                    balance_cents=line.balance_cents,
                )
            )
        return rows
    for position, card_line in enumerate(parsed.transactions):
        rows.append(
            StatementTransaction(
                import_id=import_id,
                business_id=business_id,
                position=position,
                occurred_on=card_line.occurred_on,
                posted_on=card_line.posted_on,
                description=card_line.description[:DESCRIPTION_LIMIT],
                amount_cents=card_line.amount_cents,
                balance_cents=None,
            )
        )
    return rows


def upload(
    session: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    pdf_bytes: bytes,
) -> ImportDetail:
    """Parse, reconcile and store an uploaded statement as a draft.

    Raises `StatementParseError` (or a refusal) when the file cannot be used, and
    `DuplicateStatementError` when a saved import of the same account and period exists.
    Nothing is stored in either case.
    """
    parsed = read_statement(pdf_bytes)
    if (
        repository.find_saved_overlap(
            session,
            business_id=business_id,
            statement_type=parsed.statement_type,
            account_mask=parsed.account_mask,
            period_start=parsed.period_start,
            period_end=parsed.period_end,
        )
        is not None
    ):
        raise DuplicateStatementError
    statement = repository.insert_import(
        session,
        business_id=business_id,
        uploaded_by=user_id,
        statement_type=parsed.statement_type,
        account_mask=parsed.account_mask,
        period_start=parsed.period_start,
        period_end=parsed.period_end,
        totals=_totals(parsed),
        transaction_count=len(parsed.transactions),
    )
    rows = _rows(parsed, import_id=statement.id, business_id=business_id)
    repository.insert_transactions(session, rows)
    audit.record(
        session,
        action="statement_import.created",
        business_id=business_id,
        actor_user_id=str(user_id),
        target_type="statement_import",
        target_id=str(statement.id),
        details={
            "statement_type": parsed.statement_type,
            "account_mask": parsed.account_mask,
            "transaction_count": len(rows),
        },
    )
    detail = ImportDetail(_view(statement), [_row_view(r) for r in rows])
    session.commit()
    return detail


def list_imports(session: Session, *, business_id: uuid.UUID) -> list[ImportView]:
    """The business's imports, newest first, without their rows."""
    return [_view(s) for s in repository.list_imports(session, business_id=business_id)]


def get_import(
    session: Session, *, business_id: uuid.UUID, import_id: uuid.UUID
) -> ImportDetail:
    """One import with its rows. Raises `ImportNotFoundError` for another business's id."""
    statement = repository.get_import(
        session, business_id=business_id, import_id=import_id
    )
    if statement is None:
        raise ImportNotFoundError
    rows: Sequence[StatementTransaction] = repository.list_transactions(
        session, business_id=business_id, import_id=import_id
    )
    return ImportDetail(_view(statement), [_row_view(r) for r in rows])


def confirm(
    session: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    import_id: uuid.UUID,
    now: datetime | None = None,
) -> ImportDetail:
    """Save a draft. Confirming a saved import again returns it and changes nothing."""
    statement = repository.get_import(
        session, business_id=business_id, import_id=import_id
    )
    if statement is None:
        raise ImportNotFoundError
    if statement.status == "saved":
        return get_import(session, business_id=business_id, import_id=import_id)
    duplicate = repository.find_saved_overlap(
        session,
        business_id=business_id,
        statement_type=statement.statement_type,
        account_mask=statement.account_mask,
        period_start=statement.period_start,
        period_end=statement.period_end,
    )
    if duplicate is not None:
        raise DuplicateStatementError
    repository.mark_saved(session, statement, now=now or datetime.now(UTC))
    audit.record(
        session,
        action="statement_import.confirmed",
        business_id=business_id,
        actor_user_id=str(user_id),
        target_type="statement_import",
        target_id=str(statement.id),
        details={"transaction_count": statement.transaction_count},
    )
    try:
        session.commit()
    except IntegrityError:
        # Two confirms of the same account and period raced; the database kept one.
        session.rollback()
        raise DuplicateStatementError from None
    detail = get_import(session, business_id=business_id, import_id=import_id)
    if detail.statement.transaction_count > 0:
        events.publish(
            events.Event(
                name=STATEMENTS_IMPORTED,
                business_id=business_id,
                payload={
                    "import_id": str(import_id),
                    "added": detail.statement.transaction_count,
                    "removed": 0,
                },
            )
        )
    return detail


def delete(
    session: Session,
    *,
    business_id: uuid.UUID,
    user_id: uuid.UUID,
    import_id: uuid.UUID,
) -> None:
    """Delete an import and its rows. A saved import tells the other modules its rows went."""
    statement = repository.get_import(
        session, business_id=business_id, import_id=import_id
    )
    if statement is None:
        raise ImportNotFoundError
    status_before = statement.status
    removed = repository.delete_import(
        session, business_id=business_id, import_id=import_id
    )
    audit.record(
        session,
        action="statement_import.deleted",
        business_id=business_id,
        actor_user_id=str(user_id),
        target_type="statement_import",
        target_id=str(import_id),
        details={
            "status": status_before,
            "removed": removed,
        },
    )
    session.commit()
    if status_before == "saved" and removed > 0:
        events.publish(
            events.Event(
                name=STATEMENTS_IMPORTED,
                business_id=business_id,
                payload={"import_id": str(import_id), "added": 0, "removed": removed},
            )
        )


def delete_expired_drafts(session: Session, *, now: datetime) -> int:
    """Delete drafts older than `DRAFT_LIFETIME`, in every business; returns how many.

    Idempotent: a second run at the same time finds nothing. Drafts never counted toward the
    forecast, so no event is published.
    """
    removed = repository.delete_drafts_created_before(
        session, cutoff=now - DRAFT_LIFETIME
    )
    session.commit()
    return removed


@dataclass(frozen=True)
class SavedStatement:
    """A saved import with its rows, for the module that turns statements into accounts."""

    import_id: uuid.UUID
    statement_type: str
    account_mask: str
    period_start: date
    period_end: date
    confirmed_at: datetime
    totals: dict[str, int]
    transactions: list[TransactionView]


def saved_statements(
    session: Session, *, business_id: uuid.UUID
) -> list[SavedStatement]:
    """Every saved import of the business with its rows, oldest period first.

    The one read other modules use (`bank_sync` builds statement accounts from it); drafts
    are never included, so nothing unconfirmed can reach the forecast.
    """
    result: list[SavedStatement] = []
    for statement in repository.saved_imports(session, business_id=business_id):
        rows = repository.list_transactions(
            session, business_id=business_id, import_id=statement.id
        )
        result.append(
            SavedStatement(
                import_id=statement.id,
                statement_type=statement.statement_type,
                account_mask=statement.account_mask,
                period_start=statement.period_start,
                period_end=statement.period_end,
                confirmed_at=statement.confirmed_at or statement.created_at,
                totals=dict(statement.totals),
                transactions=[_row_view(r) for r in rows],
            )
        )
    return result
