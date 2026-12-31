"""interface components: the groups a conversation's agent opened

Revision ID: 0072
Revises: 0071
Create Date: 2026-12-31 02:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evokai_sessions") as t:
        t.add_column(sa.Column("components", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evokai_sessions") as t:
        t.drop_column("components")
