"""A business with only saved statements gets a real forecast (spec 17c, option A)."""

from typing import Any

import pytest

from tests.test_businesses import Caller
from tests.test_forecast_recompute import (
    _registered_and_clock,  # noqa: F401 - autouse: every handler subscribed, clock fixed
)
from tests.test_statement_accounts import (
    owner_a,  # noqa: F401 - fixture: an owner with a business
    parsed,  # noqa: F401 - fixture: the parser's answer for the next upload
    save,
)
from tests.test_statement_api import CHEQUING, VISA, client

pytestmark = pytest.mark.usefixtures("migrated_database")


def test_forecast_and_dashboard_read_the_saved_statement(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """Saving a chequing statement computes a 13-week forecast from its closing balance."""
    owner, business_id = owner_a
    save(owner, business_id)
    forecast = client.get(
        f"/v1/businesses/{business_id}/forecast", headers=owner.headers
    ).json()
    assert forecast["opening_balance_cents"] == CHEQUING.closing_cents
    assert len(forecast["weeks"]) == 13
    dashboard = client.get(
        f"/v1/businesses/{business_id}/dashboard", headers=owner.headers
    ).json()
    assert dashboard["cash_on_hand_cents"] == CHEQUING.closing_cents
    (account,) = dashboard["accounts"]
    assert account["institution_name"] == "Imported statements"
    assert account["included"] is True


def test_a_card_statement_never_counts_as_cash(
    parsed: dict[str, Any],  # noqa: F811
    owner_a: tuple[Caller, str],  # noqa: F811
) -> None:
    """The Visa's balance is listed but is not cash on hand."""
    owner, business_id = owner_a
    save(owner, business_id)
    parsed["value"] = VISA
    save(owner, business_id)
    dashboard = client.get(
        f"/v1/businesses/{business_id}/dashboard", headers=owner.headers
    ).json()
    assert dashboard["cash_on_hand_cents"] == CHEQUING.closing_cents
    assert {a["type"] for a in dashboard["accounts"]} == {"checking", "credit_card"}
