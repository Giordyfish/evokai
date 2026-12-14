"""eval turns and scores: cases of several turns, graded rubric scores

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-14 16:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("evokai_eval_cases") as t:
        t.add_column(sa.Column("turns", sa.JSON(), nullable=True))
    with op.batch_alter_table("evokai_eval_results") as t:
        t.add_column(sa.Column("turns", sa.JSON(), nullable=True))
        t.add_column(sa.Column("score", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evokai_eval_results") as t:
        t.drop_column("score")
        t.drop_column("turns")
    with op.batch_alter_table("evokai_eval_cases") as t:
        t.drop_column("turns")
