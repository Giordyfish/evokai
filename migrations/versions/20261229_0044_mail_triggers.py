"""mail triggers: the folders workflows watch, and what was already done to a message

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-29 15:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "evokai_mail_watches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("workflow_id", sa.String(36), nullable=False),
        sa.Column("server_id", sa.String(36), nullable=False),
        sa.Column("folder", sa.String(200), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, server_default=""),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(24), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("failing_since", TS, nullable=True),
        sa.Column("notice", sa.String(16), nullable=True),
        sa.Column("notice_at", TS, nullable=True),
        sa.Column("started", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.JSON(), nullable=False),
        sa.Column("checked_at", TS, nullable=True),
        sa.Column("last_message_at", TS, nullable=True),
        sa.Column("next_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint(
            "application_id", "workflow_id", "server_id", "folder", name="uq_evokai_mail_watch"
        ),
    )
    op.create_table(
        "evokai_mail_actions",
        sa.Column("application_id", sa.String(36), primary_key=True),
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index("ix_evokai_mail_actions_updated", "evokai_mail_actions", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_evokai_mail_actions_updated", table_name="evokai_mail_actions")
    op.drop_table("evokai_mail_actions")
    op.drop_table("evokai_mail_watches")
