"""unanswered questions: what the knowledge bases could not answer, grouped by subject

Revision ID: 0059
Revises: 0058
Create Date: 2026-12-31 10:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_question_groups",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(8), nullable=False, server_default="open"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(200), nullable=False, server_default=""),
        sa.Column("draft", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_evokai_question_groups_app", "evokai_question_groups", ["application_id"])
    op.create_table(
        "evokai_unanswered_questions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("group_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("agent_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("subject_text", sa.Text, nullable=False),
        sa.Column("signals", sa.JSON, nullable=False),
        sa.Column("vector", sa.LargeBinary, nullable=True),
        sa.Column("vector_model", sa.String(140), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for name, columns in (
        ("app", ["application_id", "created_at"]),
        ("group", ["group_id"]),
        ("session", ["session_id"]),
    ):
        op.create_index(
            f"ix_evokai_unanswered_questions_{name}", "evokai_unanswered_questions", columns
        )


def downgrade() -> None:
    for name in ("session", "group", "app"):
        op.drop_index(f"ix_evokai_unanswered_questions_{name}", "evokai_unanswered_questions")
    op.drop_table("evokai_unanswered_questions")
    op.drop_index("ix_evokai_question_groups_app", "evokai_question_groups")
    op.drop_table("evokai_question_groups")
