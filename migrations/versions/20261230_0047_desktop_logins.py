"""desktop logins: the keys of computers joined with a work account, and the rules each one has

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-30 17:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evokai_desktop_computers") as t:
        t.add_column(sa.Column("revision", sa.String(64), nullable=False, server_default=""))
    op.create_table(
        "evokai_desktop_logins",
        sa.Column("prefix", sa.String(16), primary_key=True),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column("key_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_evokai_desktop_logins_key", "evokai_desktop_logins", ["key_id"])


def downgrade() -> None:
    op.drop_index("ix_evokai_desktop_logins_key", "evokai_desktop_logins")
    op.drop_table("evokai_desktop_logins")
    with op.batch_alter_table("evokai_desktop_computers") as t:
        t.drop_column("revision")
