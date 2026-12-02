"""Delete statement imports nobody saved within a day (spec 17c)."""

from datetime import datetime

from app.db import get_sessionmaker
from app.modules.bank_import import service


def statement_drafts(now: datetime) -> dict[str, int]:
    """Delete drafts older than 24 hours; returns how many. Safe to run again."""
    with get_sessionmaker()() as session:
        return {
            "statement_drafts_deleted": service.delete_expired_drafts(session, now=now)
        }
