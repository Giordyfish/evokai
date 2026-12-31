"""call amounts: what people's tool calls moved, for the ask rules that limit a total

Revision ID: rules1
Revises: 0047
Create Date: 2026-12-31 20:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "rules1"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_call_amounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False, server_default=""),
        sa.Column("call_id", sa.String(200), nullable=False),
        sa.Column("tool", sa.String(200), nullable=False),
        sa.Column("argument", sa.String(200), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default=""),
        sa.Column("amount", sa.String(64), nullable=False),
        sa.Column("counted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_evokai_call_amounts_person", "evokai_call_amounts", ["application_id", "subject", "at"]
    )
    op.create_index("ix_evokai_call_amounts_at", "evokai_call_amounts", ["at"])


def downgrade() -> None:
    op.drop_index("ix_evokai_call_amounts_at", "evokai_call_amounts")
    op.drop_index("ix_evokai_call_amounts_person", "evokai_call_amounts")
    op.drop_table("evokai_call_amounts")
