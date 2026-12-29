"""gateway rules: what holds for one person, and the computers with Evokai Desktop

Revision ID: 0045
Revises: 0043
Create Date: 2026-12-29 16:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evokai_api_keys") as t:
        t.add_column(sa.Column("rules", sa.JSON(), nullable=True))
    op.create_table(
        "evokai_desktop_computers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("key_id", sa.String(36), nullable=False),
        sa.Column("version", sa.String(40), nullable=False),
        sa.Column("system", sa.String(16), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_evokai_desktop_computers_key", "evokai_desktop_computers", ["key_id"])


def downgrade() -> None:
    op.drop_index("ix_evokai_desktop_computers_key", "evokai_desktop_computers")
    op.drop_table("evokai_desktop_computers")
    with op.batch_alter_table("evokai_api_keys") as t:
        t.drop_column("rules")
