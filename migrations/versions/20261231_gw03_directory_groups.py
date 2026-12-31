"""directory groups: what the company's directory says of a gateway person

Revision ID: gw03
Revises: gw02
Create Date: 2026-12-31 03:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "gw03"
down_revision = "gw02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evokai_api_keys", sa.Column("directory", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evokai_api_keys") as t:
        t.drop_column("directory")
