"""The hourly jobs (spec 15): `python -m app.jobs.run_due` runs every job in `JOBS`.

A job is a function of the current time. It decides for itself what is due then, gives
the same result if it runs twice, and returns counts for the run's log line.
"""

from collections.abc import Callable
from datetime import datetime

from app.jobs.email_retries import email_retries
from app.jobs.forecast_accuracy import forecast_accuracy
from app.jobs.nightly import nightly_bank_sync
from app.jobs.statement_accounts import statement_accounts
from app.jobs.statement_drafts import statement_drafts
from app.jobs.weekly_digest import weekly_digest
from app.jobs.weekly_metrics import weekly_metrics

Job = Callable[[datetime], dict[str, int]]

# The nightly sync first, so a fresh balance is there when both are due (AD-085). The
# metrics report follows the accuracy job, whose Tuesday records it averages (spec 32). The
# digest follows the accuracy job, which pins this Monday's forecast, and precedes the
# retries so a digest that fails to send is tried again within the hour. Statement
# accounts are rebuilt after the syncs (a failed rebuild after a save is healed here, spec 17c) and
# stale statement drafts are cleared last: nothing else reads them.
JOBS: tuple[Job, ...] = (
    nightly_bank_sync,
    forecast_accuracy,
    weekly_metrics,
    weekly_digest,
    email_retries,
    statement_accounts,
    statement_drafts,
)
