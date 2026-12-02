"""Statement import API (spec 17c, checks C14-C21, C23-C28, C35, C36). Synthetic data only."""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import events
from app.audit import AuditLog
from app.db import get_sessionmaker
from app.main import app
from app.modules.bank_import import service
from app.modules.bank_import.events import STATEMENTS_IMPORTED
from app.modules.bank_import.parsers import chequing_rbc, visa_rbc
from app.modules.bank_import.parsers.words import MAX_PDF_BYTES
from tests.bookkeeper_support import team
from tests.email_support import (  # noqa: F401 - fixture: fake sender and Clerk
    Mail,
    mail,
)
from tests.pdf_support import make_pdf
from tests.test_businesses import BAYVIEW, HARBOR, Caller, _owner
from tests.test_parse_chequing import SAMPLE_OPENING
from tests.test_parse_chequing import SAMPLE_ROWS as CHEQUING_ROWS
from tests.test_parse_chequing import _statement as chequing_statement
from tests.test_parse_visa import SAMPLE_ROWS as VISA_ROWS
from tests.test_parse_visa import _statement as visa_statement

pytestmark = pytest.mark.usefixtures("migrated_database")

client = TestClient(app)

CHEQUING = chequing_rbc.parse(chequing_statement(CHEQUING_ROWS, SAMPLE_OPENING))
VISA = visa_rbc.parse(visa_statement(VISA_ROWS))
DRAFT_KEYS = {
    "id",
    "statement_type",
    "account_mask",
    "period_start",
    "period_end",
    "currency",
    "status",
    "totals",
    "transaction_count",
    "created_at",
    "confirmed_at",
    "transactions",
}


def base(business_id: str) -> str:
    return f"/v1/businesses/{business_id}/statement-imports"


def upload(caller: Caller, business_id: str, body: bytes = b"%PDF-1.4 stub") -> Any:
    return client.post(
        base(business_id),
        files={"file": ("statement.pdf", body, "application/pdf")},
        headers=caller.headers,
    )


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """The parser's answer for the next upload: swap `chosen["value"]` between tests."""
    chosen: dict[str, Any] = {"value": CHEQUING}
    monkeypatch.setattr(service, "read_statement", lambda _data: chosen["value"])
    yield chosen


@pytest.fixture
def published() -> Iterator[list[events.Event]]:
    seen: list[events.Event] = []
    events.subscribe(STATEMENTS_IMPORTED, seen.append)
    yield seen
    events.unsubscribe(STATEMENTS_IMPORTED, seen.append)


@pytest.fixture
def owner_a() -> tuple[Caller, str]:
    return _owner(HARBOR)


@pytest.fixture
def owner_b() -> tuple[Caller, str]:
    return _owner(BAYVIEW)


def count(table: str, business_id: str) -> int:
    with get_sessionmaker()() as session:
        return int(
            session.execute(
                text(f"SELECT count(*) FROM {table} WHERE business_id = :b"),
                {"b": uuid.UUID(business_id)},
            ).scalar_one()
        )


def test_upload_returns_a_draft(
    parsed: dict[str, Any], owner_a: tuple[Caller, str]
) -> None:
    """C18: an upload returns the reconciled draft, with only the last four digits."""
    owner, business_id = owner_a
    response = upload(owner, business_id)
    assert response.status_code == 201
    body = response.json()
    assert set(body) == DRAFT_KEYS
    assert body["status"] == "draft"
    assert body["statement_type"] == "chequing_rbc"
    assert body["account_mask"] == "4567"
    assert body["confirmed_at"] is None
    assert (
        body["transaction_count"]
        == len(CHEQUING.transactions)
        == len(body["transactions"])
    )
    assert body["totals"]["closing_cents"] == CHEQUING.closing_cents
    assert [t["amount_cents"] for t in body["transactions"]] == [
        t.amount_cents for t in CHEQUING.transactions
    ]
    assert "00000-1234567" not in response.text


def test_visa_draft_keeps_both_dates_and_our_sign(
    parsed: dict[str, Any], owner_a: tuple[Caller, str]
) -> None:
    """A card draft carries the posting date, and purchases are negative."""
    parsed["value"] = VISA
    owner, business_id = owner_a
    body = upload(owner, business_id).json()
    assert body["statement_type"] == "visa_rbc"
    assert body["account_mask"] == "6666"
    first = body["transactions"][0]
    assert first["posted_on"] is not None
    assert first["amount_cents"] == -458


def test_draft_is_not_counted_until_confirmed(
    parsed: dict[str, Any],
    published: list[events.Event],
    owner_a: tuple[Caller, str],
) -> None:
    """C23, C24: an upload publishes nothing; confirming publishes once."""
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    assert published == []
    confirmed = client.post(
        f"{base(business_id)}/{draft['id']}/confirm", headers=owner.headers
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "saved"
    assert confirmed.json()["confirmed_at"] is not None
    assert len(published) == 1
    assert published[0].payload == {
        "import_id": draft["id"],
        "added": len(CHEQUING.transactions),
        "removed": 0,
    }
    assert str(published[0].business_id) == business_id


def test_confirming_twice_changes_nothing(
    parsed: dict[str, Any],
    published: list[events.Event],
    owner_a: tuple[Caller, str],
) -> None:
    """C25: a second confirm answers the same and publishes nothing more."""
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    path = f"{base(business_id)}/{draft['id']}/confirm"
    first = client.post(path, headers=owner.headers).json()
    second = client.post(path, headers=owner.headers)
    assert second.status_code == 200
    assert second.json() == first
    assert len(published) == 1


def test_deleting_a_saved_import_removes_its_rows_and_says_so(
    parsed: dict[str, Any],
    published: list[events.Event],
    owner_a: tuple[Caller, str],
) -> None:
    """C26: delete removes the import and rows together and publishes the count removed."""
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    client.post(f"{base(business_id)}/{draft['id']}/confirm", headers=owner.headers)
    published.clear()
    assert count("statement_transactions", business_id) == len(CHEQUING.transactions)
    deleted = client.delete(f"{base(business_id)}/{draft['id']}", headers=owner.headers)
    assert deleted.status_code == 204
    assert count("statement_imports", business_id) == 0
    assert count("statement_transactions", business_id) == 0
    assert published[0].payload == {
        "import_id": draft["id"],
        "added": 0,
        "removed": len(CHEQUING.transactions),
    }


def test_deleting_a_draft_publishes_nothing(
    parsed: dict[str, Any],
    published: list[events.Event],
    owner_a: tuple[Caller, str],
) -> None:
    """A draft never counted, so removing it tells nobody."""
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    assert (
        client.delete(
            f"{base(business_id)}/{draft['id']}", headers=owner.headers
        ).status_code
        == 204
    )
    assert published == []


def test_an_empty_statement_is_still_announced(
    parsed: dict[str, Any],
    published: list[events.Event],
    owner_a: tuple[Caller, str],
) -> None:
    """C28 (changed): a statement with no lines still carries a balance, so saving it and
    deleting it are announced, with a count of 0."""
    parsed["value"] = chequing_rbc.parse(chequing_statement([], SAMPLE_OPENING))
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    assert draft["transaction_count"] == 0
    assert (
        client.post(
            f"{base(business_id)}/{draft['id']}/confirm", headers=owner.headers
        ).status_code
        == 200
    )
    assert [e.payload["added"] for e in published] == [0]
    client.delete(f"{base(business_id)}/{draft['id']}", headers=owner.headers)
    assert [e.payload["removed"] for e in published] == [0, 0]


def test_same_statement_twice_is_refused_once_saved(
    parsed: dict[str, Any], owner_a: tuple[Caller, str]
) -> None:
    """C21: a second upload of a saved statement is a 409 with the exact message."""
    owner, business_id = owner_a
    first = upload(owner, business_id).json()
    second_draft = upload(owner, business_id).json()  # drafts may repeat
    client.post(f"{base(business_id)}/{first['id']}/confirm", headers=owner.headers)
    again = upload(owner, business_id)
    assert again.status_code == 409
    assert again.json()["detail"] == (
        "This statement overlaps one you already imported. Delete the earlier import to replace it."
    )
    blocked = client.post(
        f"{base(business_id)}/{second_draft['id']}/confirm", headers=owner.headers
    )
    assert blocked.status_code == 409
    assert count("statement_imports", business_id) == 2


def test_bookkeeper_may_import(
    parsed: dict[str, Any],
    mail: Mail,  # noqa: F811
) -> None:
    """C19: a bookkeeper with access can upload and confirm; a stranger gets 404."""
    group = team(mail)
    assert upload(group.bookkeeper, group.business_id).status_code == 201
    stranger = upload(group.stranger, group.business_id)
    assert stranger.status_code == 404
    assert stranger.json()["detail"] == "Business not found."
    assert count("statement_imports", group.business_id) == 1


def test_another_business_cannot_reach_an_import(
    parsed: dict[str, Any],
    owner_a: tuple[Caller, str],
    owner_b: tuple[Caller, str],
) -> None:
    """C19, C20, C35: every route answers 404 for another business's import, and changes nothing."""
    owner, business_id = owner_a
    other, other_business = owner_b
    draft = upload(owner, business_id).json()
    mine = f"{base(business_id)}/{draft['id']}"
    through_other = f"{base(other_business)}/{draft['id']}"
    for method, path in (
        ("GET", through_other),
        ("POST", through_other + "/confirm"),
        ("DELETE", through_other),
        ("GET", mine),
        ("POST", mine + "/confirm"),
        ("DELETE", mine),
    ):
        response = client.request(method, path, headers=other.headers)
        assert response.status_code == 404, (method, path)
    assert client.get(base(other_business), headers=other.headers).json() == {
        "items": []
    }
    assert count("statement_imports", business_id) == 1
    assert client.get(mine, headers=owner.headers).json()["status"] == "draft"


def test_list_is_the_callers_business_only(
    parsed: dict[str, Any],
    owner_a: tuple[Caller, str],
    owner_b: tuple[Caller, str],
) -> None:
    """C20: the list holds only this business's imports, newest first, without rows."""
    owner, business_id = owner_a
    other, other_business = owner_b
    first = upload(owner, business_id).json()
    second = upload(owner, business_id).json()
    upload(other, other_business)
    items = client.get(base(business_id), headers=owner.headers).json()["items"]
    assert [i["id"] for i in items] == [second["id"], first["id"]]
    assert all("transactions" not in i for i in items)


def test_unauthenticated_upload_is_401(owner_a: tuple[Caller, str]) -> None:
    """C36: no token, no upload, and the file is not read."""
    _, business_id = owner_a
    response = client.post(
        base(business_id), files={"file": ("s.pdf", b"%PDF-1.4", "application/pdf")}
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert count("statement_imports", business_id) == 0


@pytest.mark.parametrize(
    ("body", "code", "detail"),
    [
        (b"hello", 415, "Upload a PDF statement."),
        (b"%PDF-1.4\n" + b"0" * MAX_PDF_BYTES, 413, "That file is larger than 10 MB."),
        (
            make_pdf(),
            422,
            "This PDF has no text. Upload a statement downloaded from online banking.",
        ),
        (
            make_pdf([f"Invented line {i} with some filler words" for i in range(8)]),
            422,
            "We don't recognise this statement yet. Upload a RBC chequing or Visa statement.",
        ),
    ],
)
def test_refusals_come_back_as_problem_details(
    body: bytes, code: int, detail: str, owner_a: tuple[Caller, str]
) -> None:
    """C14-C17 through the API: the real intake runs, and nothing is saved."""
    owner, business_id = owner_a
    response = upload(owner, business_id, body)
    assert response.status_code == code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == detail
    assert count("statement_imports", business_id) == 0


def test_a_statement_that_does_not_reconcile_is_422(
    monkeypatch: pytest.MonkeyPatch, owner_a: tuple[Caller, str]
) -> None:
    """C8, C12 through the API: the parser's own message is the response detail."""

    def bad(_data: bytes) -> None:
        raise chequing_rbc.ReconciliationError("The transaction rows do not add up.")

    monkeypatch.setattr(service, "read_statement", bad)
    owner, business_id = owner_a
    response = upload(owner, business_id)
    assert response.status_code == 422
    assert response.json()["detail"] == "The transaction rows do not add up."
    assert count("statement_imports", business_id) == 0


def test_missing_file_is_a_validation_error(owner_a: tuple[Caller, str]) -> None:
    """A request with no file part is the usual 422 validation problem."""
    owner, business_id = owner_a
    response = client.post(base(business_id), headers=owner.headers)
    assert response.status_code == 422


def test_audit_entries_hold_no_descriptions(
    parsed: dict[str, Any], owner_a: tuple[Caller, str]
) -> None:
    """C34: the audit trail names the import and counts, never a transaction description."""
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    client.post(f"{base(business_id)}/{draft['id']}/confirm", headers=owner.headers)
    client.delete(f"{base(business_id)}/{draft['id']}", headers=owner.headers)
    with get_sessionmaker()() as session:
        rows = (
            session.query(AuditLog)
            .filter(AuditLog.business_id == uuid.UUID(business_id))
            .filter(AuditLog.action.like("statement_import.%"))
            .all()
        )
        assert sorted(r.action for r in rows) == [
            "statement_import.confirmed",
            "statement_import.created",
            "statement_import.deleted",
        ]
        blob = " ".join(str(r.details) for r in rows)
    assert "Invented" not in blob
    assert "1234567" not in blob


def test_real_pdfs_upload_review_and_save_end_to_end(
    published: list[events.Event], owner_a: tuple[Caller, str]
) -> None:
    """No stand-in parser: generated chequing and Visa PDFs go through the whole API."""
    from tests.fixtures.statements import build

    owner, business_id = owner_a
    chequing = upload(owner, business_id, build.chequing_pdf())
    assert chequing.status_code == 201
    draft = chequing.json()
    assert draft["statement_type"] == "chequing_rbc"
    assert draft["account_mask"] == build.CHEQUING_MASK
    assert [t["occurred_on"] for t in draft["transactions"]] == [
        d.isoformat() for d in build.CHEQUING_DATES
    ]
    assert [t["amount_cents"] for t in draft["transactions"]] == [
        line.cents for line in build.CHEQUING_LINES
    ]

    visa = upload(owner, business_id, build.visa_pdf())
    assert visa.status_code == 201
    card = visa.json()
    assert card["statement_type"] == "visa_rbc"
    assert card["totals"]["new_balance_cents"] == build.visa_totals()["new_balance"]
    assert [t["amount_cents"] for t in card["transactions"]] == [
        -line.cents for line in build.VISA_LINES
    ]

    for statement in (draft, card):
        saved = client.post(
            f"{base(business_id)}/{statement['id']}/confirm", headers=owner.headers
        )
        assert saved.status_code == 200
        assert saved.json()["status"] == "saved"
    assert [e.payload["added"] for e in published] == [
        len(build.CHEQUING_LINES),
        len(build.VISA_LINES),
    ]
    again = upload(owner, business_id, build.chequing_pdf())
    assert again.status_code == 409


def test_an_overlapping_period_is_refused_but_the_next_one_is_not(
    parsed: dict[str, Any], owner_a: tuple[Caller, str]
) -> None:
    """A statement sharing any day with a saved one of the same account would count it twice."""
    from dataclasses import replace
    from datetime import timedelta

    owner, business_id = owner_a
    first = upload(owner, business_id).json()
    client.post(f"{base(business_id)}/{first['id']}/confirm", headers=owner.headers)
    end = CHEQUING.period_end
    parsed["value"] = replace(
        CHEQUING,
        period_start=end - timedelta(days=3),
        period_end=end + timedelta(days=28),
    )
    overlapping = upload(owner, business_id)
    assert overlapping.status_code == 409
    assert "overlaps" in overlapping.json()["detail"]
    parsed["value"] = replace(
        CHEQUING,
        period_start=end + timedelta(days=1),
        period_end=end + timedelta(days=32),
    )
    assert upload(owner, business_id).status_code == 201


def test_other_modules_see_only_saved_statements(
    parsed: dict[str, Any], owner_a: tuple[Caller, str]
) -> None:
    """`saved_statements` hides drafts and other businesses' imports."""
    owner, business_id = owner_a
    draft = upload(owner, business_id).json()
    with get_sessionmaker()() as session:
        assert (
            service.saved_statements(session, business_id=uuid.UUID(business_id)) == []
        )
    client.post(f"{base(business_id)}/{draft['id']}/confirm", headers=owner.headers)
    other, other_business = _owner(BAYVIEW)
    upload(other, other_business)
    with get_sessionmaker()() as session:
        saved = service.saved_statements(session, business_id=uuid.UUID(business_id))
        others = service.saved_statements(
            session, business_id=uuid.UUID(other_business)
        )
    assert [s.import_id for s in saved] == [uuid.UUID(draft["id"])]
    assert len(saved[0].transactions) == len(CHEQUING.transactions)
    assert others == []
