"""approval corrections: the proposal an approver may correct, its schema and what was changed

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-10 12:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

COLUMNS = ("edit_schema", "edit_fields", "proposal", "corrected", "changes")


def upgrade() -> None:
    with op.batch_alter_table("evokai_workflow_approvals") as t:
        for name in COLUMNS:
            t.add_column(sa.Column(name, sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evokai_workflow_approvals") as t:
        for name in reversed(COLUMNS):
            t.drop_column(name)
