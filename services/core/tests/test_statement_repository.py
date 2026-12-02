"""Statement tables and their repository (spec 17c, doors 1 and 3). Synthetic data only."""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_sessionmaker
from app.modules.bank_import import repository
from app.modules.bank_import.models import StatementTransaction

pytestmark = pytest.mark.usefixtures("migrated_database")

_OPEN: list[Session] = []


@pytest.fixture(autouse=True)
def _close_sessions() -> Iterator[None]:
    """Close every session a test opened, so dropping the test database finds none."""
    yield
    while _OPEN:
        _OPEN.pop().close()


HARBOR = uuid.uuid4()
BAYVIEW = uuid.uuid4()
UPLOADER = uuid.uuid4()
PERIOD = {"period_start": date(2026, 10, 23), "period_end": date(2026, 11, 24)}


def _draft(business_id: uuid.UUID, *, mask: str = "1234", rows: int = 2):  # type: ignore[no-untyped-def]
    session = get_sessionmaker()()
    _OPEN.append(session)
    statement = repository.insert_import(
        session,
        business_id=business_id,
        uploaded_by=UPLOADER,
        statement_type="chequing_rbc",
        account_mask=mask,
        totals={"opening_cents": 100, "closing_cents": 50},
        transaction_count=rows,
        **PERIOD,
    )
    repository.insert_transactions(
        session,
        [
            StatementTransaction(
                import_id=statement.id,
                business_id=business_id,
                position=i,
                occurred_on=date(2026, 10, 24),
                description=f"Invented row {i}",
                amount_cents=-100 * (i + 1),
            )
            for i in range(rows)
        ],
    )
    session.commit()
    return session, statement


def test_import_and_rows_round_trip() -> None:
    """Rows come back in statement order with integer cents and no float anywhere."""
    session, statement = _draft(HARBOR, mask="2001")
    rows = repository.list_transactions(
        session, business_id=HARBOR, import_id=statement.id
    )
    assert [r.position for r in rows] == [0, 1]
    assert [r.amount_cents for r in rows] == [-100, -200]
    assert all(isinstance(r.amount_cents, int) for r in rows)
    assert statement.status == "draft"
    assert statement.currency == "CAD"
    assert statement.totals == {"opening_cents": 100, "closing_cents": 50}


def test_another_business_sees_nothing() -> None:
    """Door 1: every read filters on the business, so a second business finds no row."""
    session, statement = _draft(HARBOR, mask="2002")
    assert (
        repository.get_import(session, business_id=BAYVIEW, import_id=statement.id)
        is None
    )
    assert (
        repository.list_transactions(
            session, business_id=BAYVIEW, import_id=statement.id
        )
        == []
    )
    assert statement.id not in [
        s.id for s in repository.list_imports(session, business_id=BAYVIEW)
    ]
    assert (
        repository.delete_import(session, business_id=BAYVIEW, import_id=statement.id)
        == 0
    )
    assert (
        repository.get_import(session, business_id=HARBOR, import_id=statement.id)
        is not None
    )


def test_delete_removes_rows_and_counts_them() -> None:
    """Deleting an import removes its rows with it and reports how many went."""
    session, statement = _draft(HARBOR, mask="2003", rows=3)
    assert (
        repository.delete_import(session, business_id=HARBOR, import_id=statement.id)
        == 3
    )
    session.commit()
    remaining = session.execute(
        text("select count(*) from statement_transactions where import_id = :i"),
        {"i": statement.id},
    ).scalar_one()
    assert remaining == 0


def test_saved_period_is_unique_but_drafts_may_repeat() -> None:
    """A saved statement is unique per account and period; two drafts of it are allowed."""
    first_session, first = _draft(HARBOR, mask="2004")
    second_session, second = _draft(HARBOR, mask="2004")
    repository.mark_saved(first_session, first, now=datetime.now(UTC))
    first_session.commit()
    assert (
        repository.find_saved_duplicate(
            first_session,
            business_id=HARBOR,
            statement_type="chequing_rbc",
            account_mask="2004",
            **PERIOD,
        ).id
        == first.id
    )
    with pytest.raises(IntegrityError):
        repository.mark_saved(second_session, second, now=datetime.now(UTC))
        second_session.commit()
    second_session.rollback()


def test_mark_saved_twice_changes_nothing() -> None:
    """Saving an already saved import keeps its first confirmation time."""
    session, statement = _draft(HARBOR, mask="2005")
    first = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    repository.mark_saved(session, statement, now=first)
    repository.mark_saved(session, statement, now=datetime(2026, 12, 2, tzinfo=UTC))
    assert statement.confirmed_at == first


@pytest.mark.parametrize(
    "bad",
    [
        {"account_mask": "12"},
        {"account_mask": "12345"},
        {"account_mask": "abcd"},
        {"statement_type": "mystery"},
        {"status": "pending"},
        {"currency": "USD"},
        {"transaction_count": -1},
    ],
)
def test_the_database_refuses_bad_values(bad: dict[str, object]) -> None:
    """Check constraints hold even for code that skips the service."""
    session = get_sessionmaker()()
    _OPEN.append(session)
    values: dict[str, object] = {
        "business_id": HARBOR,
        "uploaded_by": UPLOADER,
        "statement_type": "chequing_rbc",
        "account_mask": "9999",
        "totals": {},
        "transaction_count": 0,
        **PERIOD,
    }
    values.update(bad)
    from app.modules.bank_import.models import StatementImport

    session.add(StatementImport(**values))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_period_cannot_end_before_it_starts() -> None:
    """A reversed period is refused by the database."""
    from app.modules.bank_import.models import StatementImport

    session = get_sessionmaker()()
    _OPEN.append(session)
    session.add(
        StatementImport(
            business_id=HARBOR,
            uploaded_by=UPLOADER,
            statement_type="visa_rbc",
            account_mask="4321",
            period_start=date(2026, 11, 9),
            period_end=date(2026, 10, 8),
            totals={},
            transaction_count=0,
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
