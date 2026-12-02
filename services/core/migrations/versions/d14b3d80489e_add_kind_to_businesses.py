"""add kind to businesses

Revision ID: d14b3d80489e
Revises: 2e95bf8339e5
Create Date: 2026-12-02 03:52:16.224832

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d14b3d80489e"
down_revision: str | Sequence[str] | None = "2e95bf8339e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "businesses",
        sa.Column(
            "kind", sa.Text(), server_default=sa.text("'business'"), nullable=False
        ),
    )
    # Alembic does not detect check constraints, so this one is written by hand.
    op.create_check_constraint(
        op.f("ck_businesses_kind"), "businesses", "kind IN ('business', 'personal')"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_businesses_kind"), "businesses", type_="check")
    op.drop_column("businesses", "kind")
