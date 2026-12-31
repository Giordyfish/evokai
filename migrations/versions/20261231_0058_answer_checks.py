"""answer checks: whether what was read supports an answer

Revision ID: 0058
Revises: 0047
Create Date: 2026-12-31 09:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_answer_checks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=True),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("agent_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("agent_version", sa.String(40), nullable=False, server_default=""),
        sa.Column("mode", sa.String(8), nullable=False, server_default="monitor"),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(16), nullable=True),
        sa.Column("claims", sa.Integer, nullable=False, server_default="0"),
        sa.Column("supported", sa.Integer, nullable=False, server_default="0"),
        sa.Column("unsupported", sa.Integer, nullable=False, server_default="0"),
        sa.Column("unchecked", sa.Integer, nullable=False, server_default="0"),
        sa.Column("items", sa.JSON, nullable=True),
        sa.Column("model", sa.String(200), nullable=False, server_default=""),
        sa.Column("latency_ms", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_evokai_answer_checks_app", "evokai_answer_checks", ["application_id", "created_at"]
    )
    op.create_index("ix_evokai_answer_checks_session", "evokai_answer_checks", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_evokai_answer_checks_session", "evokai_answer_checks")
    op.drop_index("ix_evokai_answer_checks_app", "evokai_answer_checks")
    op.drop_table("evokai_answer_checks")
