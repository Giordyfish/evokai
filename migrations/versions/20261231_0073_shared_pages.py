"""shared pages: an agent's page that opens with a link

Revision ID: 0073
Revises: 0072
Create Date: 2026-12-31 05:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_shared_pages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("agent", sa.String(80), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("welcome", sa.String(600), nullable=False),
        sa.Column("look", sa.JSON, nullable=False),
        sa.Column("notice_url", sa.String(500), nullable=True),
        sa.Column("sign_in", sa.Boolean, nullable=False),
        sa.Column("changes", sa.Boolean, nullable=False),
        sa.Column("visitor_hourly", sa.Integer, nullable=False),
        sa.Column("address_daily", sa.Integer, nullable=False),
        sa.Column("daily", sa.Integer, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_evokai_shared_pages_app", "evokai_shared_pages", ["application_id"])


def downgrade() -> None:
    op.drop_index("ix_evokai_shared_pages_app", "evokai_shared_pages")
    op.drop_table("evokai_shared_pages")
