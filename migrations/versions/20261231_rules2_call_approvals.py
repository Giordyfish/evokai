"""call approvals: tool calls that wait for a manager, in the approvals queue of the workflows

Revision ID: rules2
Revises: rules1
Create Date: 2026-12-31 21:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "rules2"
down_revision = "rules1"
branch_labels = None
depends_on = None

TABLE = "evokai_workflow_approvals"
RUNS = "evokai_workflow_runs"
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as t:
        t.add_column(sa.Column("kind", sa.String(16), nullable=False, server_default="workflow"))
        t.add_column(sa.Column("session_id", sa.String(36)))
        t.add_column(sa.Column("turn_id", sa.String(36)))
        t.add_column(sa.Column("tool", sa.String(200)))
        t.add_column(sa.Column("call_encrypted", sa.Text()))
        t.add_column(sa.Column("call_digest", sa.String(64)))
        t.add_column(sa.Column("requester", sa.JSON()))
        t.add_column(sa.Column("decider", sa.JSON()))
        t.add_column(sa.Column("run_until", TS))
        t.add_column(sa.Column("outcome", sa.String(16)))
        t.add_column(sa.Column("ran_at", TS))
        t.add_column(sa.Column("asked_at", TS))
        t.add_column(sa.Column("told_at", TS))
        t.add_column(sa.Column("calls", sa.JSON()))
        t.create_index("ix_evokai_workflow_approvals_session_id", ["session_id"])
    op.add_column(RUNS, sa.Column("requester", sa.JSON()))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM evokai_workflow_approvals WHERE kind = 'tool'"))
    with op.batch_alter_table(RUNS) as t:
        t.drop_column("requester")
    with op.batch_alter_table(TABLE) as t:
        t.drop_index("ix_evokai_workflow_approvals_session_id")
        for name in (
            "calls",
            "told_at",
            "asked_at",
            "ran_at",
            "outcome",
            "run_until",
            "decider",
            "requester",
            "call_digest",
            "call_encrypted",
            "tool",
            "turn_id",
            "session_id",
            "kind",
        ):
            t.drop_column(name)
