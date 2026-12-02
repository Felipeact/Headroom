"""add source to bank connections

Revision ID: 2e95bf8339e5
Revises: 4b97465ca710
Create Date: 2026-12-02 02:28:19.010064

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2e95bf8339e5"
down_revision: str | Sequence[str] | None = "4b97465ca710"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "bank_connections",
        sa.Column(
            "source", sa.Text(), server_default=sa.text("'plaid'"), nullable=False
        ),
    )
    # Alembic does not detect check constraints, so this one is written by hand.
    op.create_check_constraint(
        op.f("ck_bank_connections_source"),
        "bank_connections",
        "source IN ('plaid', 'statement')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    # A statement connection has no Plaid item; dropping the column would turn it into a
    # broken Plaid connection, so refuse while any exists (delete the statements first).
    bind = op.get_bind()
    if bind.execute(
        sa.text("SELECT 1 FROM bank_connections WHERE source = 'statement' LIMIT 1")
    ).first():
        raise RuntimeError(
            "Delete the saved statement imports before downgrading: "
            "statement connections have no Plaid item."
        )
    op.drop_constraint(
        op.f("ck_bank_connections_source"), "bank_connections", type_="check"
    )
    op.drop_column("bank_connections", "source")
