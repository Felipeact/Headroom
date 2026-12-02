"""The hourly job that rebuilds statement accounts and heals a missed rebuild (spec 17c, F4)."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import text

from app.db import get_sessionmaker
from app.jobs.statement_accounts import statement_accounts
from app.modules.bank_import import repository as import_repository
from app.modules.bank_import.models import StatementTransaction
from app.modules.bank_sync import repository as sync_repository
from app.modules.bank_sync import service
from tests.test_businesses import HARBOR, _owner

pytestmark = pytest.mark.usefixtures("isolated_database")

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def saved_import(business_id: uuid.UUID, mask: str = "1111") -> uuid.UUID:
    """A saved import with one line, written without the event that normally follows it."""
    with get_sessionmaker()() as session:
        statement = import_repository.insert_import(
            session,
            business_id=business_id,
            uploaded_by=uuid.uuid4(),
            statement_type="chequing_rbc",
            account_mask=mask,
            period_start=date(2026, 10, 1),
            period_end=date(2026, 10, 31),
            totals={"closing_cents": 5000},
            transaction_count=1,
        )
        import_repository.insert_transactions(
            session,
            [
                StatementTransaction(
                    import_id=statement.id,
                    business_id=business_id,
                    position=0,
                    occurred_on=date(2026, 10, 2),
                    description="Invented row",
                    amount_cents=-100,
                )
            ],
        )
        import_repository.mark_saved(session, statement, now=NOW)
        session.commit()
        return statement.id


def new_business() -> uuid.UUID:
    _, business_id = _owner(HARBOR)
    return uuid.UUID(business_id)


def accounts_of(business_id: uuid.UUID) -> list[Any]:
    with get_sessionmaker()() as session:
        return sync_repository.accounts(session, business_id=business_id)


def test_it_builds_the_accounts_a_failed_handler_never_did() -> None:
    """A save whose rebuild failed (the event bus only logs it) is healed within the hour."""
    business = new_business()
    saved_import(business)
    assert accounts_of(business) == []
    counts = statement_accounts(NOW)
    assert counts["statement_accounts_failed"] == 0
    assert counts["statement_accounts_changed"] >= 1
    (account,) = accounts_of(business)
    assert account.balance_cents == 5000


def test_a_second_run_changes_nothing() -> None:
    """The job is idempotent: the accounts are already right, so nothing is announced."""
    business = new_business()
    saved_import(business)
    statement_accounts(NOW)
    again = statement_accounts(NOW)
    assert again["statement_accounts_changed"] == 0
    assert len(accounts_of(business)) == 1


def test_it_removes_accounts_whose_statements_were_deleted_without_an_event() -> None:
    """A statement connection with no saved imports left is cleaned up."""
    business = new_business()
    statement_id = saved_import(business)
    statement_accounts(NOW)
    with get_sessionmaker()() as session:
        session.execute(
            text("DELETE FROM statement_imports WHERE id = :i"), {"i": statement_id}
        )
        session.commit()
    assert len(accounts_of(business)) == 1
    statement_accounts(NOW)
    assert accounts_of(business) == []


def test_one_failing_business_does_not_stop_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failures are counted and logged; the next business is still rebuilt."""
    bad, good = new_business(), new_business()
    saved_import(bad)
    saved_import(good)
    real = service.refresh_from_statements

    def flaky(
        session: Any, *, business_id: uuid.UUID, now: datetime | None = None
    ) -> Any:
        if business_id == bad:
            raise RuntimeError("boom")
        return real(session, business_id=business_id, now=now)

    monkeypatch.setattr(service, "refresh_from_statements", flaky)
    counts = statement_accounts(NOW)
    assert counts["statement_accounts_failed"] >= 1
    assert len(accounts_of(good)) == 1
    assert accounts_of(bad) == []
