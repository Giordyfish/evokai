"""conversation files: files the agent made for the person, kept with the attachments

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-13 12:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evokai_attachments") as t:
        t.add_column(sa.Column("origin", sa.String(16), nullable=False, server_default="person"))


def downgrade() -> None:
    with op.batch_alter_table("evokai_attachments") as t:
        t.drop_column("origin")
