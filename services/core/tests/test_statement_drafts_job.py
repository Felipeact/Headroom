"""The hourly job that deletes stale statement drafts (spec 17c, check C27)."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app import events
from app.db import get_sessionmaker
from app.jobs.statement_drafts import statement_drafts
from app.modules.bank_import import repository
from app.modules.bank_import.events import STATEMENTS_IMPORTED
from app.modules.bank_import.models import StatementTransaction

pytestmark = pytest.mark.usefixtures("isolated_database")

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
UPLOADER = uuid.uuid4()


def make(
    business_id: uuid.UUID, *, age: timedelta, status: str, mask: str
) -> uuid.UUID:
    """An import (with two rows) that was created `age` before NOW."""
    with get_sessionmaker()() as session:
        statement = repository.insert_import(
            session,
            business_id=business_id,
            uploaded_by=UPLOADER,
            statement_type="chequing_rbc",
            account_mask=mask,
            period_start=date(2026, 10, 23),
            period_end=date(2026, 11, 24),
            totals={},
            transaction_count=2,
        )
        repository.insert_transactions(
            session,
            [
                StatementTransaction(
                    import_id=statement.id,
                    business_id=business_id,
                    position=i,
                    occurred_on=date(2026, 10, 24),
                    description="Invented row",
                    amount_cents=-100,
                )
                for i in range(2)
            ],
        )
        session.execute(
            text(
                "UPDATE statement_imports SET created_at = :c, status = :s WHERE id = :i"
            ),
            {"c": NOW - age, "s": status, "i": statement.id},
        )
        session.commit()
        return statement.id


def survivors() -> set[uuid.UUID]:
    with get_sessionmaker()() as session:
        return {
            row[0] for row in session.execute(text("SELECT id FROM statement_imports"))
        }


def row_count() -> int:
    with get_sessionmaker()() as session:
        return int(
            session.execute(
                text("SELECT count(*) FROM statement_transactions")
            ).scalar_one()
        )


@pytest.fixture(autouse=True)
def _empty() -> None:
    with get_sessionmaker()() as session:
        session.execute(text("DELETE FROM statement_imports"))
        session.commit()


def test_only_drafts_older_than_a_day_are_deleted() -> None:
    """C27: a draft older than 24 hours goes; a newer one and every saved import stay."""
    business = uuid.uuid4()
    old_draft = make(business, age=timedelta(hours=25), status="draft", mask="1001")
    fresh_draft = make(business, age=timedelta(hours=23), status="draft", mask="1002")
    old_saved = make(business, age=timedelta(days=90), status="saved", mask="1003")
    assert statement_drafts(NOW) == {"statement_drafts_deleted": 1}
    assert survivors() == {fresh_draft, old_saved}
    assert old_draft not in survivors()


def test_the_rows_of_a_deleted_draft_go_with_it() -> None:
    """Deleting a draft removes its transactions, and only its own."""
    business = uuid.uuid4()
    make(business, age=timedelta(hours=30), status="draft", mask="2001")
    make(business, age=timedelta(hours=1), status="draft", mask="2002")
    assert row_count() == 4
    statement_drafts(NOW)
    assert row_count() == 2


def test_it_clears_every_business_and_is_safe_to_run_twice() -> None:
    """The job runs for all businesses at once; a second run deletes nothing more."""
    for mask in ("3001", "3002", "3003"):
        make(uuid.uuid4(), age=timedelta(hours=48), status="draft", mask=mask)
    assert statement_drafts(NOW) == {"statement_drafts_deleted": 3}
    assert statement_drafts(NOW) == {"statement_drafts_deleted": 0}
    assert survivors() == set()


def test_exactly_a_day_old_is_kept() -> None:
    """The cutoff is strictly older than 24 hours."""
    make(uuid.uuid4(), age=timedelta(hours=24), status="draft", mask="4001")
    assert statement_drafts(NOW) == {"statement_drafts_deleted": 0}


def test_it_publishes_nothing() -> None:
    """A draft never counted toward the forecast, so removing it tells nobody."""
    seen: list[events.Event] = []
    events.subscribe(STATEMENTS_IMPORTED, seen.append)
    try:
        make(uuid.uuid4(), age=timedelta(hours=40), status="draft", mask="5001")
        statement_drafts(NOW)
    finally:
        events.unsubscribe(STATEMENTS_IMPORTED, seen.append)
    assert seen == []
