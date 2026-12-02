"""Saved statements as accounts the forecast reads (spec 17c, option A).

One connection per business with source "statement" holds one account per statement account
(type and last four digits) and one transaction per statement line. It is rebuilt whole from
the saved imports, so running it twice changes nothing; it never talks to Plaid. Called through
`bank_sync.service` (`refresh_from_statements`, `refresh_on_statements_imported`).
"""

import uuid
from datetime import UTC, datetime, time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import events
from app.db import get_sessionmaker
from app.modules.bank_import import service as bank_import_service
from app.modules.bank_sync import repository
from app.modules.bank_sync import service as sync
from app.modules.bank_sync.models import CASH_CURRENCY, BankAccount, BankTransaction

STATEMENT_INSTITUTION = "statement"
STATEMENT_INSTITUTION_NAME = "Imported statements"
_STATEMENT_ACCOUNTS = {
    "chequing_rbc": ("checking", "RBC chequing"),
    "visa_rbc": ("credit_card", "RBC Visa"),
}


def _statement_account_id(
    business_id: uuid.UUID, statement_type: str, mask: str
) -> str:
    return f"statement-{business_id}-{statement_type}-{mask}"


def _statement_balance(statement: bank_import_service.SavedStatement) -> int | None:
    """What the account holds as of the statement's end: cash in chequing, the amount owed on a card."""
    key = (
        "closing_cents" if statement.statement_type == "chequing_rbc" else "total_cents"
    )
    return statement.totals.get(key)


def _rebuild_statements(
    session: Session,
    business_id: uuid.UUID,
    saved: list[bank_import_service.SavedStatement],
    now: datetime,
) -> tuple[uuid.UUID | None, sync.SyncResult]:
    """Make the business's statement connection match its saved imports. Caller commits."""
    # Two rebuilds of one business (a save and a delete, or the hourly job) must run one after
    # the other: with no connection row yet there is nothing else to lock, and both would
    # insert it. Same lock style as AD-071.
    session.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(f"statement_accounts:{business_id}", 0)
            )
        )
    )
    connection = repository.statement_connection(
        session, business_id=business_id, lock=True
    )
    if connection is None and not saved:
        return None, sync.SyncResult(0, 0, 0, False)
    created = connection is None
    if connection is None:
        connection = repository.insert_connection(
            session,
            business_id=business_id,
            plaid_item_id=f"statement-{business_id}",
            plaid_institution_id=STATEMENT_INSTITUTION,
            institution_name=STATEMENT_INSTITUTION_NAME,
            access_token_ciphertext="",  # no token: nothing here is ever sent to Plaid
            source="statement",
        )
    accounts = repository.lock_accounts(session, business_id=business_id)
    own = {a.plaid_account_id: a for a in accounts if a.connection_id == connection.id}
    plaid_connections = {
        c.id
        for c in repository.connections(session, business_id=business_id)
        if c.source == "plaid"
    }
    plaid_cash = any(
        a.included and a.connection_id in plaid_connections for a in accounts
    )

    newest: dict[str, bank_import_service.SavedStatement] = {}
    for statement in saved:  # oldest period first, so the last one wins
        newest[
            _statement_account_id(
                business_id, statement.statement_type, statement.account_mask
            )
        ] = statement

    balances_changed = created
    new_accounts: list[BankAccount] = []
    for key, statement in newest.items():
        type_, label = _STATEMENT_ACCOUNTS[statement.statement_type]
        balance = _statement_balance(statement)
        account = own.get(key)
        if account is None:
            account = BankAccount(
                business_id=business_id,
                connection_id=connection.id,
                plaid_account_id=key,
                name=f"{label} ending {statement.account_mask}",
                type=type_,
                mask=statement.account_mask,
                currency=CASH_CURRENCY,
                balance_cents=balance,
                available_cents=None,
                # Chequing counts as cash by default; a card never can (spec 13). Not when the
                # business already counts a Plaid-connected account: the statement is probably
                # that same account again, and counting both would double its cash. The owner
                # can switch it on in Settings > Bank connections.
                included=type_ == "checking" and not plaid_cash,
                is_primary=False,
            )
            session.add(account)
            new_accounts.append(account)
            own[key] = account
            balances_changed = True
        elif account.balance_cents != balance:
            account.balance_cents = balance
            account.updated_at = func.now()
            balances_changed = True
    session.flush()

    removed_accounts = [a for key, a in own.items() if key not in newest]
    had_primary = any(a.is_primary for a in removed_accounts)
    removed = 0
    for account in removed_accounts:
        removed += repository.delete_account(
            session, business_id=business_id, account_id=account.id
        )
        own.pop(account.plaid_account_id)
        balances_changed = True

    desired: dict[str, dict[str, object]] = {}
    for statement in saved:
        account = own[
            _statement_account_id(
                business_id, statement.statement_type, statement.account_mask
            )
        ]
        for line in statement.transactions:
            desired[f"statement-{statement.import_id}-{line.position}"] = {
                "business_id": business_id,
                "account_id": account.id,
                "amount_cents": line.amount_cents,
                "currency": line.currency,
                "date": line.occurred_on,
                "pending": False,
                "description": line.description,
            }
    existing = {
        t.plaid_transaction_id: t
        for t in repository.business_transactions(session, business_id=business_id)
        if t.account_id in {a.id for a in own.values()}
    }
    added = modified = 0
    for plaid_id, values in desired.items():
        row = existing.get(plaid_id)
        if row is None:
            repository.insert_transaction(
                session,
                business_id=business_id,
                transaction=BankTransaction(plaid_transaction_id=plaid_id, **values),
            )
            added += 1
        elif any(getattr(row, field) != value for field, value in values.items()):
            for field, value in values.items():
                setattr(row, field, value)
            row.updated_at = func.now()
            modified += 1
    stale = [pid for pid in existing if pid not in desired]
    removed += repository.delete_transactions(
        session, business_id=business_id, plaid_transaction_ids=stale
    )
    session.flush()

    if not newest:
        repository.delete_connection(
            session, business_id=business_id, connection_id=connection.id
        )
    else:
        # "Synced" as of the newest statement's last day, so the forecast reads as incomplete
        # once that is more than 48 hours old (the existing staleness rule).
        connection.last_synced_at = datetime.combine(
            max(s.period_end for s in saved), time(23, 59, 59), tzinfo=UTC
        )
        connection.failed_nights = 0
        connection.updated_at = func.now()
    if new_accounts or had_primary:
        remaining = [
            a for a in repository.lock_accounts(session, business_id=business_id)
        ]
        sync._choose_primary(session, remaining, business_id=business_id)
    relabeled = sync._relabel(session, business_id, now)
    return connection.id, sync.SyncResult(
        added, modified, removed, balances_changed, relabeled
    )


def refresh(
    session: Session, *, business_id: uuid.UUID, now: datetime | None = None
) -> sync.SyncResult:
    """Rebuild the business's statement accounts from its saved imports and announce it."""
    when = now or datetime.now(UTC)
    try:
        saved = bank_import_service.saved_statements(session, business_id=business_id)
        connection_id, result = _rebuild_statements(session, business_id, saved, when)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    if connection_id is not None:
        sync._announce(business_id, connection_id, result)
    return result


def on_statements_imported(event: events.Event) -> None:
    """Event handler: a statement import was saved or deleted, so rebuild its accounts."""
    with get_sessionmaker()() as session:
        refresh(session, business_id=event.business_id)
