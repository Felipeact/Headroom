"""Saved statements become accounts and transactions in bank_sync (spec 17c, option A)."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from app import events
from app.db import get_sessionmaker
from app.modules.bank_import.events import STATEMENTS_IMPORTED
from app.modules.bank_import.parsers.chequing_rbc import ChequingTransaction
from app.modules.bank_sync import repository, service
from app.modules.bank_sync.events import TRANSACTIONS_SYNCED
from tests.test_businesses import Caller
from tests.test_statement_api import (
    CHEQUING,
    VISA,
    base,
    client,
    owner_a,  # noqa: F401 - fixture: an owner with a business
    owner_b,  # noqa: F401 - fixture: a second owner
    parsed,  # noqa: F401 - fixture: the parser's answer for the next upload
    upload,
)

pytestmark = pytest.mark.usefixtures("migrated_database")


@pytest.fixture(autouse=True)
def _rebuild_on_import() -> Iterator[None]:
    """Subscribe the handler the app registers at startup (the test client does not run it)."""
    events.subscribe(STATEMENTS_IMPORTED, service.refresh_on_statements_imported)
    yield
    events.unsubscribe(STATEMENTS_IMPORTED, service.refresh_on_statements_imported)


@pytest.fixture
def synced() -> Iterator[list[events.Event]]:
    seen: list[events.Event] = []
    events.subscribe(TRANSACTIONS_SYNCED, seen.append)
    yield seen
    events.unsubscribe(TRANSACTIONS_SYNCED, seen.append)


def save(caller: Caller, business_id: str) -> dict[str, Any]:
    """Upload the parser's current statement and save it."""
    draft = upload(caller, business_id).json()
    response = client.post(
        f"{base(business_id)}/{draft['id']}/confirm", headers=caller.headers
    )
    assert response.status_code == 200
    return dict(draft)


def connections(caller: Caller, business_id: str) -> list[dict[str, Any]]:
    response = client.get(
        f"/v1/businesses/{business_id}/bank/connections", headers=caller.headers
    )
    assert response.status_code == 200
    return list(response.json()["items"])


def all_rows(business_id: str) -> list[Any]:
    with get_sessionmaker()() as session:
        return repository.business_transactions(
            session, business_id=uuid.UUID(business_id)
        )


def test_saving_a_chequing_statement_creates_an_included_cash_account(
    parsed: dict[str, Any],  # noqa: F811
    synced: list[events.Event],
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """The account counts as cash, holds the closing balance, and the forecast is told."""
    owner, business_id = owner_a
    save(owner, business_id)
    (connection,) = connections(owner, business_id)
    assert connection["source"] == "statement"
    assert connection["status"] == "synced"
    assert connection["institution_name"] == "Imported statements"
    (account,) = connection["accounts"]
    assert account["type"] == "checking"
    assert account["included"] is True
    assert account["primary"] is True
    assert account["mask"] == "4567"
    assert account["balance_cents"] == CHEQUING.closing_cents
    # As of the statement's last day, so the forecast reads as incomplete once it is old.
    assert datetime.fromisoformat(connection["last_synced_at"]) == datetime.combine(
        CHEQUING.period_end, datetime.max.time().replace(microsecond=0), tzinfo=UTC
    )
    rows = all_rows(business_id)
    assert sorted(r.amount_cents for r in rows) == sorted(
        t.amount_cents for t in CHEQUING.transactions
    )
    assert {r.date for r in rows} == {t.posted_on for t in CHEQUING.transactions}
    assert all(r.pending is False for r in rows)
    assert len(synced) == 1
    assert synced[0].payload["added"] == len(CHEQUING.transactions)
    assert synced[0].payload["balances_changed"] is True


def test_a_card_statement_is_a_card_and_never_cash(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """A Visa statement becomes a credit card account, owed amount as its balance, not cash."""
    parsed["value"] = VISA
    owner, business_id = owner_a
    save(owner, business_id)
    (connection,) = connections(owner, business_id)
    (account,) = connection["accounts"]
    assert account["type"] == "credit_card"
    assert account["included"] is False
    assert account["primary"] is False
    assert account["balance_cents"] == VISA.total_cents
    assert account["mask"] == "6666"


def test_a_chequing_payment_to_the_card_is_a_transfer_not_spending(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """The existing pairing rule labels both halves, so nothing is counted twice."""
    owner, business_id = owner_a
    parsed["value"] = replace(
        CHEQUING,
        transactions=[
            ChequingTransaction(
                date(2026, 10, 14), "Invented card payment", -100_000, None
            ),
            ChequingTransaction(date(2026, 10, 20), "Invented grocer", -4_000, None),
        ],
    )
    save(owner, business_id)
    parsed["value"] = VISA
    save(owner, business_id)
    by_amount = {}
    for row in all_rows(business_id):
        by_amount.setdefault(row.amount_cents, []).append(row)
    chequing_payment = next(r for r in by_amount[-100_000])
    card_credit = next(r for r in by_amount[100_000])
    assert chequing_payment.label == "card_payment"
    assert card_credit.label == "card_payment"
    assert chequing_payment.linked_transaction_id == card_credit.id
    assert by_amount[-4_000][0].label == "normal"
    purchases = [r for r in all_rows(business_id) if r.label == "card_purchase"]
    assert len(purchases) == len([t for t in VISA.transactions if t.amount_cents < 0])


def test_saving_again_changes_nothing_and_publishes_nothing(
    parsed: dict[str, Any],  # noqa: F811
    synced: list[events.Event],
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """The rebuild is idempotent: a second run finds nothing to change."""
    owner, business_id = owner_a
    save(owner, business_id)
    synced.clear()
    with get_sessionmaker()() as session:
        result = service.refresh_from_statements(
            session, business_id=uuid.UUID(business_id)
        )
    assert (result.added, result.modified, result.removed) == (0, 0, 0)
    assert result.changed is False
    assert synced == []
    assert len(all_rows(business_id)) == len(CHEQUING.transactions)


def test_deleting_the_only_statement_removes_the_account_and_connection(
    parsed: dict[str, Any],  # noqa: F811
    synced: list[events.Event],
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """Delete a saved statement and its account, transactions and connection go too."""
    owner, business_id = owner_a
    draft = save(owner, business_id)
    synced.clear()
    assert (
        client.delete(
            f"{base(business_id)}/{draft['id']}", headers=owner.headers
        ).status_code
        == 204
    )
    assert connections(owner, business_id) == []
    assert all_rows(business_id) == []
    assert len(synced) == 1
    assert synced[0].payload["removed"] == len(CHEQUING.transactions)


def test_deleting_one_of_two_statements_keeps_the_other(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """Only the deleted statement's account and lines go; the card stays."""
    owner, business_id = owner_a
    chequing = save(owner, business_id)
    parsed["value"] = VISA
    save(owner, business_id)
    client.delete(f"{base(business_id)}/{chequing['id']}", headers=owner.headers)
    (connection,) = connections(owner, business_id)
    assert [a["type"] for a in connection["accounts"]] == ["credit_card"]
    assert len(all_rows(business_id)) == len(VISA.transactions)


def test_a_second_period_of_the_same_account_adds_lines_and_moves_the_balance(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """Next month's statement joins the same account; the newest closing balance wins."""
    owner, business_id = owner_a
    save(owner, business_id)
    later = replace(
        CHEQUING,
        period_start=date(2026, 11, 25),
        period_end=date(2026, 12, 24),
        closing_cents=777_00,
        transactions=[
            ChequingTransaction(date(2026, 12, 1), "Invented later row", -500, 77_700)
        ],
    )
    parsed["value"] = later
    save(owner, business_id)
    (connection,) = connections(owner, business_id)
    (account,) = connection["accounts"]
    assert account["balance_cents"] == 77_700
    assert len(all_rows(business_id)) == len(CHEQUING.transactions) + 1


def test_statement_connections_cannot_be_repaired_disconnected_or_synced_through_plaid(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """Every Plaid-facing route answers 404 for a statement connection."""
    owner, business_id = owner_a
    save(owner, business_id)
    (connection,) = connections(owner, business_id)
    path = f"/v1/businesses/{business_id}/bank/connections/{connection['id']}"
    for method, tail in (("POST", "/link-token"), ("POST", "/repair"), ("DELETE", "")):
        response = client.request(method, path + tail, headers=owner.headers)
        assert response.status_code == 404, (method, tail)
    assert len(connections(owner, business_id)) == 1


def test_the_nightly_job_never_picks_up_a_statement_connection(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """There is no Plaid item to sync, so the job must not try."""
    owner, business_id = owner_a
    save(owner, business_id)
    with get_sessionmaker()() as session:
        mine = [
            c
            for c in repository.nightly_candidates(session)
            if str(c.business_id) == business_id
        ]
    assert mine == []


def test_another_business_sees_none_of_it(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
    owner_b: tuple[Caller, str],  # noqa: F811
) -> None:
    """Statement accounts are tenant data like any other."""
    owner, business_id = owner_a
    other, other_business = owner_b
    save(owner, business_id)
    assert connections(other, other_business) == []
    assert all_rows(other_business) == []


def test_a_statement_with_no_lines_still_becomes_an_account_with_its_balance(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """A quiet account (no lines in the period) still holds a balance that counts as cash."""
    from app.modules.bank_import.parsers import chequing_rbc
    from tests.test_statement_api import SAMPLE_OPENING, chequing_statement

    owner, business_id = owner_a
    parsed["value"] = chequing_rbc.parse(chequing_statement([], SAMPLE_OPENING))
    draft = save(owner, business_id)
    (connection,) = connections(owner, business_id)
    (account,) = connection["accounts"]
    assert account["balance_cents"] == SAMPLE_OPENING
    assert account["included"] is True
    assert all_rows(business_id) == []
    client.delete(f"{base(business_id)}/{draft['id']}", headers=owner.headers)
    assert connections(owner, business_id) == []


def test_two_rebuilds_at_once_both_finish_and_leave_one_connection(
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """The first rebuild of a business has no connection row to lock; a per-business lock
    makes the second wait instead of failing on the duplicate."""
    import threading

    from tests.test_statement_repository import _draft

    owner, business_id = owner_a
    biz = uuid.UUID(business_id)
    for mask in ("1111", "2222"):
        session, statement = _draft(biz, mask=mask, rows=1)
        from app.modules.bank_import import repository as import_repository

        import_repository.mark_saved(session, statement, now=datetime.now(UTC))
        session.commit()
    failures: list[BaseException] = []
    barrier = threading.Barrier(2)

    def rebuild() -> None:
        with get_sessionmaker()() as session:
            barrier.wait()
            try:
                service.refresh_from_statements(session, business_id=biz)
            except BaseException as error:  # noqa: BLE001 - the test reports whatever happened
                failures.append(error)

    threads = [threading.Thread(target=rebuild) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == []
    (connection,) = connections(owner, business_id)
    assert len(connection["accounts"]) == 2
    assert len(all_rows(business_id)) == 2


def test_a_statement_account_is_not_cash_when_a_plaid_account_already_is(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """Counting a connected account and its own statement would double the cash, so the
    statement account starts excluded; the owner can turn it on."""
    from app.main import app
    from app.modules.bank_sync.plaid import get_plaid_client
    from tests.test_bank_connect import FakePlaid, connect

    plaid = FakePlaid()
    app.dependency_overrides[get_plaid_client] = lambda: plaid
    try:
        owner, business_id = owner_a
        assert connect(owner, business_id).status_code == 201
        save(owner, business_id)
    finally:
        app.dependency_overrides.pop(get_plaid_client, None)
    statement = next(
        c for c in connections(owner, business_id) if c["source"] == "statement"
    )
    (account,) = statement["accounts"]
    assert account["type"] == "checking"
    assert account["included"] is False
    assert account["primary"] is False
    # Switching it on is the owner's choice, through the usual account settings route.
    patched = client.patch(
        f"/v1/businesses/{business_id}/bank/accounts/{account['id']}",
        json={"included": True},
        headers=owner.headers,
    )
    assert patched.status_code == 200
    assert patched.json()["included"] is True
