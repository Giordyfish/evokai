"""inherited settings: what an application's agents inherit, a part of its policy

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-29 10:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evokai_applications") as t:
        t.add_column(sa.Column("settings", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evokai_applications") as t:
        t.drop_column("settings")
