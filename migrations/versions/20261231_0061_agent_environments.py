"""environments: a version of an agent to test, and which environment a figure comes from

Revision ID: 0061
Revises: 0060
Create Date: 2026-12-31 13:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

STAMPED = ("evokai_sessions", "evokai_usage_records", "evokai_traces")


def upgrade() -> None:
    op.create_table(
        "evokai_agent_environments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("agent_name", sa.String(80), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column("version", sa.String(40), nullable=False),
        sa.Column("previous_version", sa.String(40), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(200), nullable=False, server_default=""),
        sa.UniqueConstraint(
            "application_id", "agent_name", "environment", name="uq_evokai_agent_environment"
        ),
    )
    for table in STAMPED:
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column(
                    "environment", sa.String(16), nullable=False, server_default="production"
                )
            )


def downgrade() -> None:
    for table in reversed(STAMPED):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("environment")
    op.drop_table("evokai_agent_environments")
