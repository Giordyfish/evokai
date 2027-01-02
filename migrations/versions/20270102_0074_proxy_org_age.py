"""gateway proxy: when a provider last named an account's organisation

Revision ID: 0074
Revises: 0073
Create Date: 2027-01-02 14:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None

TABLE = "evokai_gateway_proxy_identities"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("org_at", sa.DateTime(timezone=True), nullable=True))
    # What is stored counts from now: nobody is refused by the update itself.
    table = sa.table(TABLE, sa.column("org_id", sa.String), sa.column("org_at", sa.DateTime))
    op.execute(table.update().where(table.c.org_id.isnot(None)).values(org_at=sa.func.now()))


def downgrade() -> None:
    op.drop_column(TABLE, "org_at")
