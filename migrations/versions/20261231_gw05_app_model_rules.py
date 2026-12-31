"""model_rules: the rules on models of an application

Revision ID: gw05
Revises: gw04
Create Date: 2026-12-31 05:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "gw05"
down_revision = "gw04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evokai_applications", sa.Column("model_rules", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evokai_applications") as t:
        t.drop_column("model_rules")
