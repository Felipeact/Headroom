"""Rebuild statement accounts every hour, healing any rebuild that failed (spec 17c).

The rebuild that follows a saved or deleted import runs in an event handler, and the event
bus logs a failing handler and moves on, so nothing else would ever redo it. This job does:
it runs the same idempotent rebuild for every business, which changes (and announces)
nothing when the accounts are already right, and returns at once for a business with no
statements. It walks the businesses through the accounts module's list rather than a new
cross-business query on bank_sync's tables (spec 15's "one cross-business read" rule); cost
grows with the number of businesses, a few small queries each, which is fine at pilot scale.
"""

from datetime import datetime

import structlog

from app.db import get_sessionmaker
from app.modules.accounts import service as accounts_service
from app.modules.bank_sync import service as bank_sync_service

log = structlog.get_logger(__name__)


def statement_accounts(now: datetime) -> dict[str, int]:
    """Rebuild every business's statement accounts; returns how many were rebuilt, how many
    changed, and how many failed (a failure never stops the others)."""
    with get_sessionmaker()() as session:
        businesses = sorted(accounts_service.all_business_zones(session))
    rebuilt = changed = failed = 0
    for business_id in businesses:
        with get_sessionmaker()() as session:
            try:
                result = bank_sync_service.refresh_from_statements(
                    session, business_id=business_id, now=now
                )
            except Exception as exc:  # noqa: BLE001 - one business must not stop the rest
                failed += 1
                log.error(
                    "statement_accounts.rebuild_failed",
                    business_id=str(business_id),
                    error_type=type(exc).__name__,
                )
                continue
        rebuilt += 1
        changed += result.changed
    return {
        "statement_accounts_rebuilt": rebuilt,
        "statement_accounts_changed": changed,
        "statement_accounts_failed": failed,
    }
