"""improvements: changes to an agent proposed from what went wrong, for a person to decide

Revision ID: 0060
Revises: 0059
Create Date: 2026-12-31 11:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_improvements",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("agent_name", sa.String(80), nullable=False),
        sa.Column("base_version", sa.String(40), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False, server_default=""),
        sa.Column("changes", sa.JSON, nullable=False),
        sa.Column("dropped", sa.JSON, nullable=False),
        sa.Column("cases", sa.JSON, nullable=False),
        sa.Column("chosen", sa.JSON, nullable=False),
        sa.Column("version", sa.String(40), nullable=True),
        sa.Column("eval_run_id", sa.String(36), nullable=True),
        sa.Column("model", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(200), nullable=False, server_default=""),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_evokai_improvements_agent",
        "evokai_improvements",
        ["application_id", "agent_name", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_evokai_improvements_agent", "evokai_improvements")
    op.drop_table("evokai_improvements")
